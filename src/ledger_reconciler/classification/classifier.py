"""
Break classifier — determines the root cause of each unmatched transaction.

Classification rules (evaluated in order):
  1. Duplicate detection — same amount+date+reference already seen on same side
  2. Timing — transaction is very recent (within time tolerance); likely pending
  3. Amount mismatch — a candidate on the other side exists with same ref but different amount
  4. Missing internal / missing external — one side simply has no candidate
  5. Unresolved — none of the above patterns fired
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Sequence

from ledger_reconciler.domain.models import (
    Break, BreakCategory, Transaction, TransactionSide,
)

logger = logging.getLogger(__name__)

# A transaction within this many days of run_date is "timing" — could still appear
_TIMING_WINDOW_DAYS = 3


class BreakClassifier:
    def __init__(self, run_date: date, run_id: int) -> None:
        self._run_date = run_date
        self._run_id = run_id

    def classify(
        self,
        unmatched_internals: Sequence[Transaction],
        unmatched_externals: Sequence[Transaction],
    ) -> list[Break]:
        breaks: list[Break] = []

        # Build lookup structures for cross-referencing
        ext_by_ref: dict[str, list[Transaction]] = {}
        for ext in unmatched_externals:
            ext_by_ref.setdefault(ext.reference.strip(), []).append(ext)

        int_by_ref: dict[str, list[Transaction]] = {}
        for txn in unmatched_internals:
            int_by_ref.setdefault(txn.reference.strip(), []).append(txn)

        # Classify internal breaks
        seen_int: set[tuple] = set()
        for txn in unmatched_internals:
            key = (txn.account_id, txn.value_date, txn.amount, txn.reference.strip())
            if key in seen_int:
                category, note = BreakCategory.DUPLICATE_INTERNAL, "Duplicate entry on internal side"
            else:
                seen_int.add(key)
                category, note = self._classify_single(txn, ext_by_ref, unmatched_externals)
            breaks.append(self._make_break(txn, category, note))

        # Classify external breaks
        seen_ext: set[tuple] = set()
        for txn in unmatched_externals:
            key = (txn.account_id, txn.value_date, txn.amount, txn.reference.strip())
            if key in seen_ext:
                category, note = BreakCategory.DUPLICATE_EXTERNAL, "Duplicate entry on external side"
            else:
                seen_ext.add(key)
                category, note = self._classify_single(txn, int_by_ref, unmatched_internals)
                # Flip missing category for external side
                if category == BreakCategory.MISSING_EXTERNAL:
                    category = BreakCategory.MISSING_INTERNAL
            breaks.append(self._make_break(txn, category, note))

        logger.info("Classified %d breaks", len(breaks))
        return breaks

    def _classify_single(
        self,
        txn: Transaction,
        other_by_ref: dict[str, list[Transaction]],
        other_all: Sequence[Transaction],
    ) -> tuple[BreakCategory, str]:
        # 1. Timing: transaction is very recent
        age = (self._run_date - txn.value_date).days
        if age <= _TIMING_WINDOW_DAYS:
            return (
                BreakCategory.TIMING,
                f"Value date {txn.value_date} is within {age}d of run date — likely pending on counterparty"
            )

        # 2. Amount mismatch: same reference exists on other side with different amount
        other_refs = other_by_ref.get(txn.reference.strip(), [])
        if other_refs:
            for other in other_refs:
                if other.amount != txn.amount:
                    delta = other.amount - txn.amount
                    return (
                        BreakCategory.AMOUNT_MISMATCH,
                        f"Reference found on other side but amount differs by {delta:+.2f} "
                        f"({txn.side.value}: {txn.amount}, other: {other.amount})"
                    )

        # 3. No candidate on other side at all
        if txn.side == TransactionSide.INTERNAL:
            return (
                BreakCategory.MISSING_EXTERNAL,
                f"No matching external transaction found for reference '{txn.reference}'"
            )
        else:
            return (
                BreakCategory.MISSING_INTERNAL,
                f"No matching internal transaction found for reference '{txn.reference}'"
            )

    def _make_break(self, txn: Transaction, category: BreakCategory, note: str) -> Break:
        aging = max(0, (self._run_date - txn.value_date).days)
        return Break(
            id=None,
            transaction_id=txn.id,
            side=txn.side,
            account_id=txn.account_id,
            value_date=txn.value_date,
            amount=txn.amount,
            currency=txn.currency,
            reference=txn.reference,
            category=category,
            aging_days=aging,
            notes=note,
            reconciliation_run_id=self._run_id,
        )
