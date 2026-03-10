"""
Integration test: full reconciliation pass end-to-end with a temp SQLite DB.
"""
from __future__ import annotations

import sqlite3
import tempfile
from datetime import date
from pathlib import Path

import pytest

from ledger_reconciler.reporting.orchestrator import run_reconciliation

INTERNAL_CSV = """\
transaction_id,value_date,posting_date,amount,currency,reference,counterparty_name,description
INT-001,2026-03-01,2026-03-01,1000.00,USD,REF-001,STRIPE,Invoice 1
INT-002,2026-03-01,2026-03-01,2000.00,USD,REF-002,AWS,Invoice 2
INT-003,2026-03-02,2026-03-02,3000.00,USD,REF-003,MSFT,Invoice 3
INT-004,2026-03-02,2026-03-02,500.00,USD,REF-004,OKTA,Invoice 4
INT-005,2026-03-03,2026-03-03,750.00,USD,REF-005-LONG-REF,GITHUB,Invoice 5
"""

# EXT has:
# REF-001 exact match, REF-002 exact match, REF-003 timing (+1 day),
# REF-004 missing (break), REF-005 truncated reference
EXTERNAL_CSV = """\
transaction_id,value_date,posting_date,amount,currency,reference,counterparty_name,description
EXT-001,2026-03-01,2026-03-01,1000.00,USD,REF-001,STRIPE,Invoice 1
EXT-002,2026-03-01,2026-03-01,2000.00,USD,REF-002,AWS,Invoice 2
EXT-003,2026-03-03,2026-03-03,3000.00,USD,REF-003,MSFT,Invoice 3
EXT-005,2026-03-03,2026-03-03,750.00,USD,REF-005-LONG,GITHUB,Invoice 5
"""


@pytest.fixture
def feed_files(tmp_path: Path) -> tuple[Path, Path]:
    internal = tmp_path / "internal.csv"
    external = tmp_path / "external.csv"
    internal.write_text(INTERNAL_CSV, encoding="utf-8")
    external.write_text(EXTERNAL_CSV, encoding="utf-8")
    return internal, external


def test_full_reconciliation(feed_files: tuple[Path, Path], tmp_path: Path) -> None:
    internal, external = feed_files
    db_path = str(tmp_path / "test.db")

    run_id = run_reconciliation(
        account_id="TEST-001",
        internal_feed=internal,
        external_feed=external,
        period_start=date(2026, 3, 1),
        period_end=date(2026, 3, 5),
        run_date=date(2026, 3, 9),
        db_path=db_path,
    )

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    run = conn.execute("SELECT * FROM reconciliation_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["status"] == "completed"

    # At least REF-001 and REF-002 should be exact matched
    matches = conn.execute(
        "SELECT * FROM reconciliation_matches WHERE reconciliation_run_id = ?", (run_id,)
    ).fetchall()
    assert len(matches) >= 2

    # REF-004 should be an unmatched break
    breaks = conn.execute(
        "SELECT * FROM breaks WHERE reconciliation_run_id = ?", (run_id,)
    ).fetchall()
    assert len(breaks) >= 1
    break_refs = [b["reference"] for b in breaks]
    assert "REF-004" in break_refs


def test_idempotent_ingestion(feed_files: tuple[Path, Path], tmp_path: Path) -> None:
    """Running the same feeds twice should not create duplicate transactions."""
    internal, external = feed_files
    db_path = str(tmp_path / "test_idem.db")

    run_reconciliation(
        account_id="TEST-002",
        internal_feed=internal,
        external_feed=external,
        period_start=date(2026, 3, 1),
        period_end=date(2026, 3, 5),
        run_date=date(2026, 3, 9),
        db_path=db_path,
    )
    run_reconciliation(
        account_id="TEST-002",
        internal_feed=internal,
        external_feed=external,
        period_start=date(2026, 3, 1),
        period_end=date(2026, 3, 5),
        run_date=date(2026, 3, 9),
        db_path=db_path,
    )

    conn = sqlite3.connect(db_path)
    count = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE account_id='TEST-002'"
    ).fetchone()[0]
    # Should be exactly 5 internal + 4 external = 9, not 18
    assert count == 9
