"""
SQLite-backed repository implementations.

All SQL lives here — the rest of the codebase sees only domain models.
Heavy use of CTEs and window functions for the analytical queries.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from typing import Optional, Sequence

from ledger_reconciler.domain.models import (
    Break, BreakCategory, MatchMethod, MatchStatus,
    ReconciliationMatch, ReconciliationRun, Transaction,
    TransactionSide,
)


def _to_date(v: object) -> date:
    """Accept either a date object (PARSE_DECLTYPES) or an ISO string."""
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v))


def _to_datetime(v: object) -> datetime:
    if isinstance(v, datetime):
        return v
    return datetime.fromisoformat(str(v))


def _row_to_transaction(row: sqlite3.Row) -> Transaction:
    return Transaction(
        id=row["id"],
        side=TransactionSide(row["side"]),
        account_id=row["account_id"],
        value_date=_to_date(row["value_date"]),
        posting_date=_to_date(row["posting_date"]),
        amount=Decimal(str(row["amount"])),
        currency=row["currency"],
        reference=row["reference"],
        counterparty_name=row["counterparty_name"],
        description=row["description"],
        raw_source_id=row["raw_source_id"],
        ingested_at=_to_datetime(row["ingested_at"]),
        status=MatchStatus(row["status"]),
    )


class SQLiteTransactionRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def upsert(self, txn: Transaction) -> int:
        """
        Insert or ignore on duplicate (side, account_id, raw_source_id).
        Returns the row id — existing or newly created.
        """
        cursor = self._conn.execute(
            """
            INSERT INTO transactions
                (side, account_id, value_date, posting_date, amount, currency,
                 reference, counterparty_name, description, raw_source_id, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(side, account_id, raw_source_id) DO NOTHING
            """,
            (
                txn.side.value, txn.account_id,
                txn.value_date.isoformat(), txn.posting_date.isoformat(),
                str(txn.amount), txn.currency, txn.reference,
                txn.counterparty_name, txn.description, txn.raw_source_id,
                txn.status.value,
            ),
        )
        if cursor.lastrowid:
            return cursor.lastrowid
        row = self._conn.execute(
            "SELECT id FROM transactions WHERE side=? AND account_id=? AND raw_source_id=?",
            (txn.side.value, txn.account_id, txn.raw_source_id),
        ).fetchone()
        return row["id"]

    def get_by_id(self, txn_id: int) -> Optional[Transaction]:
        row = self._conn.execute(
            "SELECT * FROM transactions WHERE id = ?", (txn_id,)
        ).fetchone()
        return _row_to_transaction(row) if row else None

    def get_unmatched(
        self,
        account_id: str,
        side: TransactionSide,
        period_start: date,
        period_end: date,
    ) -> Sequence[Transaction]:
        rows = self._conn.execute(
            """
            SELECT * FROM transactions
            WHERE account_id = ?
              AND side = ?
              AND status = 'unmatched'
              AND value_date BETWEEN ? AND ?
            ORDER BY value_date, amount
            """,
            (account_id, side.value,
             period_start.isoformat(), period_end.isoformat()),
        ).fetchall()
        return [_row_to_transaction(r) for r in rows]

    def update_status(self, txn_id: int, status: MatchStatus) -> None:
        self._conn.execute(
            "UPDATE transactions SET status = ? WHERE id = ?",
            (status.value, txn_id),
        )

    def bulk_update_status(self, txn_ids: list[int], status: MatchStatus) -> None:
        if not txn_ids:
            return
        placeholders = ",".join("?" * len(txn_ids))
        self._conn.execute(
            f"UPDATE transactions SET status = ? WHERE id IN ({placeholders})",
            [status.value, *txn_ids],
        )

    # ------------------------------------------------------------------ #
    #  Analytical queries (used by the reporter)                           #
    # ------------------------------------------------------------------ #

    def get_daily_summary(self, account_id: str, period_start: date, period_end: date) -> list[dict]:
        """
        Per-day breakdown of transaction counts and amounts, both sides.
        Uses a CTE to pivot internal vs external in one pass.
        """
        rows = self._conn.execute(
            """
            WITH daily AS (
                SELECT
                    value_date,
                    side,
                    COUNT(*)          AS tx_count,
                    SUM(ABS(amount))  AS total_abs_amount,
                    SUM(CASE WHEN status = 'matched' THEN 1 ELSE 0 END) AS matched_count
                FROM transactions
                WHERE account_id = ?
                  AND value_date BETWEEN ? AND ?
                GROUP BY value_date, side
            )
            SELECT
                value_date,
                MAX(CASE WHEN side='internal' THEN tx_count       ELSE 0 END) AS internal_count,
                MAX(CASE WHEN side='external' THEN tx_count       ELSE 0 END) AS external_count,
                MAX(CASE WHEN side='internal' THEN total_abs_amount ELSE 0 END) AS internal_amount,
                MAX(CASE WHEN side='external' THEN total_abs_amount ELSE 0 END) AS external_amount,
                MAX(CASE WHEN side='internal' THEN matched_count  ELSE 0 END) AS internal_matched,
                MAX(CASE WHEN side='external' THEN matched_count  ELSE 0 END) AS external_matched
            FROM daily
            GROUP BY value_date
            ORDER BY value_date
            """,
            (account_id, period_start.isoformat(), period_end.isoformat()),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_duplicate_candidates(self, account_id: str, side: TransactionSide) -> list[dict]:
        """
        Window function: find transactions with the same amount + value_date + reference
        appearing more than once on the same side (classic duplicate detection).
        """
        rows = self._conn.execute(
            """
            WITH ranked AS (
                SELECT
                    id,
                    raw_source_id,
                    value_date,
                    amount,
                    reference,
                    ROW_NUMBER() OVER (
                        PARTITION BY account_id, side, value_date, amount, reference
                        ORDER BY ingested_at
                    ) AS rn,
                    COUNT(*) OVER (
                        PARTITION BY account_id, side, value_date, amount, reference
                    ) AS group_size
                FROM transactions
                WHERE account_id = ?
                  AND side = ?
            )
            SELECT * FROM ranked WHERE group_size > 1
            ORDER BY value_date, amount, rn
            """,
            (account_id, side.value),
        ).fetchall()
        return [dict(r) for r in rows]


class SQLiteMatchRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def insert(self, match: ReconciliationMatch) -> int:
        cursor = self._conn.execute(
            """
            INSERT OR IGNORE INTO reconciliation_matches
                (internal_txn_id, external_txn_id, match_method,
                 amount_delta, date_delta_days, reconciliation_run_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                match.internal_txn_id, match.external_txn_id,
                match.match_method.value, str(match.amount_delta),
                match.date_delta_days, match.reconciliation_run_id,
            ),
        )
        return cursor.lastrowid or 0

    def get_by_run(self, run_id: int) -> Sequence[ReconciliationMatch]:
        rows = self._conn.execute(
            "SELECT * FROM reconciliation_matches WHERE reconciliation_run_id = ?",
            (run_id,),
        ).fetchall()
        return [
            ReconciliationMatch(
                id=r["id"],
                internal_txn_id=r["internal_txn_id"],
                external_txn_id=r["external_txn_id"],
                match_method=MatchMethod(r["match_method"]),
                amount_delta=Decimal(str(r["amount_delta"])),
                date_delta_days=r["date_delta_days"],
                matched_at=_to_datetime(r["matched_at"]),
                reconciliation_run_id=r["reconciliation_run_id"],
            )
            for r in rows
        ]


class SQLiteBreakRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def insert(self, brk: Break) -> int:
        cursor = self._conn.execute(
            """
            INSERT INTO breaks
                (transaction_id, side, account_id, value_date, amount, currency,
                 reference, category, aging_days, notes, reconciliation_run_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                brk.transaction_id, brk.side.value, brk.account_id,
                brk.value_date.isoformat(), str(brk.amount), brk.currency,
                brk.reference, brk.category.value, brk.aging_days,
                brk.notes, brk.reconciliation_run_id,
            ),
        )
        return cursor.lastrowid or 0

    def get_open_by_account(self, account_id: str) -> Sequence[Break]:
        rows = self._conn.execute(
            """
            SELECT * FROM breaks
            WHERE account_id = ? AND resolved = 0
            ORDER BY aging_days DESC, amount DESC
            """,
            (account_id,),
        ).fetchall()
        return [self._row_to_break(r) for r in rows]

    def get_aging_summary(self, account_id: str) -> list[dict]:
        """
        Bucket open breaks by aging: <1d, 1-3d, 3-7d, >7d.
        Uses a CASE expression to replicate a bucket join without a lookup table.
        """
        rows = self._conn.execute(
            """
            SELECT
                category,
                SUM(CASE WHEN aging_days = 0          THEN 1 ELSE 0 END) AS same_day,
                SUM(CASE WHEN aging_days BETWEEN 1 AND 3 THEN 1 ELSE 0 END) AS one_to_three,
                SUM(CASE WHEN aging_days BETWEEN 4 AND 7 THEN 1 ELSE 0 END) AS four_to_seven,
                SUM(CASE WHEN aging_days > 7           THEN 1 ELSE 0 END) AS over_seven,
                COUNT(*)                                                   AS total,
                SUM(ABS(amount))                                           AS total_amount
            FROM breaks
            WHERE account_id = ? AND resolved = 0
            GROUP BY category
            ORDER BY total DESC
            """,
            (account_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def resolve(self, break_id: int) -> None:
        self._conn.execute(
            "UPDATE breaks SET resolved = 1 WHERE id = ?", (break_id,)
        )

    @staticmethod
    def _row_to_break(row: sqlite3.Row) -> Break:
        return Break(
            id=row["id"],
            transaction_id=row["transaction_id"],
            side=TransactionSide(row["side"]),
            account_id=row["account_id"],
            value_date=_to_date(row["value_date"]),
            amount=Decimal(str(row["amount"])),
            currency=row["currency"],
            reference=row["reference"],
            category=BreakCategory(row["category"]),
            aging_days=row["aging_days"],
            notes=row["notes"],
            reconciliation_run_id=row["reconciliation_run_id"],
            created_at=_to_datetime(row["created_at"]),
            resolved=bool(row["resolved"]),
        )


class SQLiteRunRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def create(self, run: ReconciliationRun) -> int:
        cursor = self._conn.execute(
            """
            INSERT INTO reconciliation_runs
                (account_id, run_date, period_start, period_end,
                 internal_count, external_count, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.account_id, run.run_date.isoformat(),
                run.period_start.isoformat(), run.period_end.isoformat(),
                run.internal_count, run.external_count, run.status,
            ),
        )
        return cursor.lastrowid

    def complete(self, run_id: int, matched: int, breaks: int) -> None:
        self._conn.execute(
            """
            UPDATE reconciliation_runs
            SET matched_count = ?, break_count = ?,
                completed_at = CURRENT_TIMESTAMP, status = 'completed'
            WHERE id = ?
            """,
            (matched, breaks, run_id),
        )

    def fail(self, run_id: int, reason: str) -> None:
        self._conn.execute(
            """
            UPDATE reconciliation_runs
            SET status = 'failed', completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (run_id,),
        )

    def get_by_id(self, run_id: int) -> Optional[ReconciliationRun]:
        row = self._conn.execute(
            "SELECT * FROM reconciliation_runs WHERE id = ?", (run_id,)
        ).fetchone()
        if not row:
            return None
        return ReconciliationRun(
            id=row["id"],
            account_id=row["account_id"],
            run_date=_to_date(row["run_date"]),
            period_start=_to_date(row["period_start"]),
            period_end=_to_date(row["period_end"]),
            internal_count=row["internal_count"],
            external_count=row["external_count"],
            matched_count=row["matched_count"],
            break_count=row["break_count"],
            started_at=_to_datetime(row["started_at"]),
            completed_at=_to_datetime(row["completed_at"]) if row["completed_at"] else None,
            status=row["status"],
        )
