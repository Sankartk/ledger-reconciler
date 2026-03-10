"""
Command-line interface for the ledger reconciler.

Usage:
    python -m ledger_reconciler reconcile \\
        --account ACC-001 \\
        --internal data/samples/ACC-001_internal_20260309.csv \\
        --external data/samples/ACC-001_external_20260309.csv \\
        --start 2026-02-07 \\
        --end   2026-03-09

    python -m ledger_reconciler report --account ACC-001
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)


def cmd_reconcile(args: argparse.Namespace) -> None:
    from ledger_reconciler.reporting.orchestrator import run_reconciliation

    run_id = run_reconciliation(
        account_id=args.account,
        internal_feed=Path(args.internal),
        external_feed=Path(args.external),
        period_start=date.fromisoformat(args.start),
        period_end=date.fromisoformat(args.end),
        db_path=args.db,
    )
    print(f"\nReconciliation complete — run #{run_id}")
    print(f"Open dashboard: streamlit run dashboard/app.py")


def cmd_report(args: argparse.Namespace) -> None:
    """Print a plain-text break report to stdout."""
    import sqlite3
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        """
        SELECT category, COUNT(*) AS cnt, SUM(ABS(amount)) AS total,
               MAX(aging_days) AS max_age
        FROM breaks
        WHERE account_id = ? AND resolved = 0
        GROUP BY category
        ORDER BY cnt DESC
        """,
        (args.account,),
    ).fetchall()

    if not rows:
        print(f"No open breaks for account {args.account}")
        return

    print(f"\n{'='*60}")
    print(f"  OPEN BREAK REPORT — {args.account}")
    print(f"{'='*60}")
    print(f"  {'Category':<28} {'Count':>6}  {'Total Amount':>14}  {'Max Age':>7}")
    print(f"  {'-'*28} {'------':>6}  {'-'*14}  {'-'*7}")
    for r in rows:
        print(f"  {r['category']:<28} {r['cnt']:>6}  {r['total']:>14,.2f}  {r['max_age']:>6}d")
    print(f"{'='*60}\n")


def main() -> None:
    parser = argparse.ArgumentParser(prog="ledger-reconciler")
    parser.add_argument("--db", default="reconciler.db", help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    # reconcile sub-command
    rec = sub.add_parser("reconcile", help="Run a reconciliation pass")
    rec.add_argument("--account", required=True)
    rec.add_argument("--internal", required=True, help="Path to internal ledger feed")
    rec.add_argument("--external", required=True, help="Path to bank statement feed")
    rec.add_argument("--start", required=True, help="Period start date (YYYY-MM-DD)")
    rec.add_argument("--end", required=True, help="Period end date (YYYY-MM-DD)")

    # report sub-command
    rep = sub.add_parser("report", help="Print break report")
    rep.add_argument("--account", required=True)

    args = parser.parse_args()
    if args.command == "reconcile":
        cmd_reconcile(args)
    elif args.command == "report":
        cmd_report(args)


if __name__ == "__main__":
    main()
