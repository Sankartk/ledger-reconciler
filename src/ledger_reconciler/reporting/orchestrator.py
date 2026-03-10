"""
Reconciliation orchestrator — ties ingestion, matching, classification,
and persistence together into a single run() call.

This is the entry point called by the CLI and by the scheduler.
"""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from ledger_reconciler.classification.classifier import BreakClassifier
from ledger_reconciler.db.connection import get_db, init_db
from ledger_reconciler.domain.models import (
    MatchStatus, ReconciliationRun, TransactionSide,
)
from ledger_reconciler.ingestion.parsers import CSVFeedParser, JSONFeedParser
from ledger_reconciler.ingestion.service import IngestionService
from ledger_reconciler.matching.engine import MatchConfig, ReconciliationEngine
from ledger_reconciler.repository.sqlite_repos import (
    SQLiteBreakRepository,
    SQLiteMatchRepository,
    SQLiteRunRepository,
    SQLiteTransactionRepository,
)

logger = logging.getLogger(__name__)


def run_reconciliation(
    account_id: str,
    internal_feed: Path,
    external_feed: Path,
    period_start: date,
    period_end: date,
    run_date: date | None = None,
    db_path: str = "reconciler.db",
    config: MatchConfig | None = None,
) -> int:
    """
    Full reconciliation pass for one account and one period.

    Returns the reconciliation run_id.
    """
    run_date = run_date or date.today()
    init_db(db_path)

    with get_db(db_path) as conn:
        txn_repo = SQLiteTransactionRepository(conn)
        match_repo = SQLiteMatchRepository(conn)
        break_repo = SQLiteBreakRepository(conn)
        run_repo = SQLiteRunRepository(conn)

        # ── 1. Create run record ────────────────────────────────────── #
        run = ReconciliationRun(
            id=None,
            account_id=account_id,
            run_date=run_date,
            period_start=period_start,
            period_end=period_end,
        )
        run_id = run_repo.create(run)
        logger.info("Started reconciliation run #%d for account %s", run_id, account_id)

        try:
            # ── 2. Ingest feeds ─────────────────────────────────────── #
            svc = IngestionService(txn_repo)
            internal_count = svc.ingest_file(internal_feed, account_id, TransactionSide.INTERNAL)
            external_count = svc.ingest_file(external_feed, account_id, TransactionSide.EXTERNAL)

            conn.execute(
                "UPDATE reconciliation_runs SET internal_count=?, external_count=? WHERE id=?",
                (internal_count, external_count, run_id),
            )

            # ── 3. Load unmatched transactions for the period ───────── #
            internals = txn_repo.get_unmatched(account_id, TransactionSide.INTERNAL, period_start, period_end)
            externals = txn_repo.get_unmatched(account_id, TransactionSide.EXTERNAL, period_start, period_end)
            logger.info("Loaded %d internal, %d external unmatched transactions", len(internals), len(externals))

            # ── 4. Run multi-pass matching engine ───────────────────── #
            engine = ReconciliationEngine(config)
            matches, unmatched_int, unmatched_ext = engine.reconcile(internals, externals, run_id)

            # ── 5. Persist matches, update transaction statuses ─────── #
            for match in matches:
                match_repo.insert(match)
            matched_int_ids = [m.internal_txn_id for m in matches]
            matched_ext_ids = [m.external_txn_id for m in matches]
            txn_repo.bulk_update_status(matched_int_ids, MatchStatus.MATCHED)
            txn_repo.bulk_update_status(matched_ext_ids, MatchStatus.MATCHED)

            # ── 6. Classify and persist breaks ──────────────────────── #
            classifier = BreakClassifier(run_date, run_id)
            breaks = classifier.classify(unmatched_int, unmatched_ext)
            for brk in breaks:
                break_repo.insert(brk)

            # ── 7. Mark duplicates ───────────────────────────────────── #
            from ledger_reconciler.domain.models import BreakCategory
            duplicate_txn_ids = [
                b.transaction_id for b in breaks
                if b.category in (BreakCategory.DUPLICATE_INTERNAL, BreakCategory.DUPLICATE_EXTERNAL)
            ]
            txn_repo.bulk_update_status(duplicate_txn_ids, MatchStatus.DUPLICATE)

            # ── 8. Complete run record ───────────────────────────────── #
            run_repo.complete(run_id, len(matches), len(breaks))
            logger.info(
                "Run #%d complete — %d matched, %d breaks",
                run_id, len(matches), len(breaks),
            )

        except Exception as exc:
            run_repo.fail(run_id, str(exc))
            logger.exception("Reconciliation run #%d failed", run_id)
            raise

    return run_id
