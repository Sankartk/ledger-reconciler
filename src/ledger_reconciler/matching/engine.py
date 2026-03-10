"""
Multi-pass transaction matching engine.

Architecture: Strategy pattern.
  - MatchStrategy protocol defines what each pass does.
  - ReconciliationEngine iterates strategies in order, stopping on first match.
  - Passes run from most strict (exact) to most lenient (fuzzy amount).

Why multi-pass?
  Real-world feeds drift. References get truncated by SWIFT MT940 field limits.
  Value dates get adjusted by weekends and holidays. Amounts differ by a few cents
  due to FX rounding. Each pass handles one class of real-world imperfection.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Protocol, Sequence

from ledger_reconciler.domain.models import (
    MatchMethod, MatchStatus, ReconciliationMatch, Transaction,
)

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ #
#  Configuration                                                       #
# ------------------------------------------------------------------ #

@dataclass(frozen=True)
class MatchConfig:
    """
    Tune matching tolerances here — no magic numbers in the engine.
    All defaults reflect what most tier-2 bank ops teams actually use.
    """
    # Pass 3: maximum days between value_dates to still try reference+amount match
    reference_amount_day_tolerance: int = 3
    # Pass 4: maximum fractional difference in amount to still fire
    fuzzy_amount_tolerance_pct: Decimal = Decimal("0.01")   # 1%
    # Pass 4: maximum days between value_dates for the fuzzy pass
    fuzzy_amount_day_tolerance: int = 2


# ------------------------------------------------------------------ #
#  Strategy protocol                                                   #
# ------------------------------------------------------------------ #

@dataclass
class MatchResult:
    internal: Transaction
    external: Transaction
    method: MatchMethod
    amount_delta: Decimal
    date_delta_days: int


class MatchStrategy(Protocol):
    """Each strategy attempts to pair unmatched internals with unmatched externals."""
    @property
    def method(self) -> MatchMethod: ...

    def match(
        self,
        internals: list[Transaction],
        externals: list[Transaction],
    ) -> list[MatchResult]:
        """
        Return a list of MatchResult pairs.
        A transaction may appear in at most one result.
        """
        ...


# ------------------------------------------------------------------ #
#  Concrete strategies                                                 #
# ------------------------------------------------------------------ #

class ExactMatchStrategy:
    """
    Pass 1 — strictest.
    Matches on: amount == amount, value_date == value_date, reference == reference.
    """
    method = MatchMethod.EXACT

    def match(self, internals: list[Transaction], externals: list[Transaction]) -> list[MatchResult]:
        # Build a lookup keyed on (value_date, amount, reference) for O(n) matching
        ext_index: dict[tuple, Transaction] = {}
        for ext in externals:
            key = (ext.value_date, ext.amount, ext.reference.strip())
            if key not in ext_index:   # keep first occurrence; duplicates handled elsewhere
                ext_index[key] = ext

        results: list[MatchResult] = []
        matched_ext_ids: set[int] = set()

        for internal in internals:
            key = (internal.value_date, internal.amount, internal.reference.strip())
            ext = ext_index.get(key)
            if ext and ext.id not in matched_ext_ids:
                results.append(MatchResult(
                    internal=internal, external=ext,
                    method=MatchMethod.EXACT,
                    amount_delta=Decimal("0"),
                    date_delta_days=0,
                ))
                matched_ext_ids.add(ext.id)

        return results


class AmountDateMatchStrategy:
    """
    Pass 2 — amount + value_date match, reference is ignored.
    Catches cases where the reference was truncated or reformatted by SWIFT.
    """
    method = MatchMethod.AMOUNT_DATE

    def match(self, internals: list[Transaction], externals: list[Transaction]) -> list[MatchResult]:
        ext_index: dict[tuple, list[Transaction]] = {}
        for ext in externals:
            key = (ext.value_date, ext.amount)
            ext_index.setdefault(key, []).append(ext)

        results: list[MatchResult] = []
        matched_ext_ids: set[int] = set()

        for internal in internals:
            key = (internal.value_date, internal.amount)
            candidates = [e for e in ext_index.get(key, []) if e.id not in matched_ext_ids]
            if candidates:
                # Pick the candidate whose reference is most similar (simple prefix check)
                best = _best_reference_match(internal.reference, candidates)
                results.append(MatchResult(
                    internal=internal, external=best,
                    method=MatchMethod.AMOUNT_DATE,
                    amount_delta=Decimal("0"),
                    date_delta_days=0,
                ))
                matched_ext_ids.add(best.id)

        return results


class ReferenceAmountMatchStrategy:
    """
    Pass 3 — reference + amount match, value_date within N days.
    Catches timing differences: a transaction posted Friday on the internal ledger
    but Saturday (next business day) on the bank statement.
    """
    method = MatchMethod.REFERENCE_AMOUNT

    def __init__(self, config: MatchConfig) -> None:
        self._day_tolerance = config.reference_amount_day_tolerance

    def match(self, internals: list[Transaction], externals: list[Transaction]) -> list[MatchResult]:
        # Index externals by (reference, amount)
        ext_index: dict[tuple, list[Transaction]] = {}
        for ext in externals:
            key = (ext.reference.strip(), ext.amount)
            ext_index.setdefault(key, []).append(ext)

        results: list[MatchResult] = []
        matched_ext_ids: set[int] = set()

        for internal in internals:
            key = (internal.reference.strip(), internal.amount)
            for ext in ext_index.get(key, []):
                if ext.id in matched_ext_ids:
                    continue
                delta = abs((ext.value_date - internal.value_date).days)
                if delta <= self._day_tolerance:
                    results.append(MatchResult(
                        internal=internal, external=ext,
                        method=MatchMethod.REFERENCE_AMOUNT,
                        amount_delta=Decimal("0"),
                        date_delta_days=delta,
                    ))
                    matched_ext_ids.add(ext.id)
                    break

        return results


class FuzzyAmountMatchStrategy:
    """
    Pass 4 — most lenient.
    Amount within tolerance %, value_date within N days, reference match optional.
    Used for FX-rounded transactions and fee-inclusive postings.
    Records the amount delta so ops team can review.
    """
    method = MatchMethod.FUZZY_AMOUNT

    def __init__(self, config: MatchConfig) -> None:
        self._pct = config.fuzzy_amount_tolerance_pct
        self._day_tolerance = config.fuzzy_amount_day_tolerance

    def match(self, internals: list[Transaction], externals: list[Transaction]) -> list[MatchResult]:
        results: list[MatchResult] = []
        matched_ext_ids: set[int] = set()

        for internal in internals:
            best_match: MatchResult | None = None
            best_delta = Decimal("999999")

            for ext in externals:
                if ext.id in matched_ext_ids:
                    continue
                # Currency must match
                if ext.currency != internal.currency:
                    continue
                date_delta = abs((ext.value_date - internal.value_date).days)
                if date_delta > self._day_tolerance:
                    continue
                # Amount within tolerance
                if internal.abs_amount == Decimal("0"):
                    continue
                amt_delta = abs(ext.amount - internal.amount)
                pct_diff = amt_delta / internal.abs_amount
                if pct_diff <= self._pct and amt_delta < best_delta:
                    best_delta = amt_delta
                    best_match = MatchResult(
                        internal=internal, external=ext,
                        method=MatchMethod.FUZZY_AMOUNT,
                        amount_delta=ext.amount - internal.amount,
                        date_delta_days=date_delta,
                    )

            if best_match:
                results.append(best_match)
                matched_ext_ids.add(best_match.external.id)

        return results


# ------------------------------------------------------------------ #
#  Helpers                                                             #
# ------------------------------------------------------------------ #

def _best_reference_match(reference: str, candidates: list[Transaction]) -> Transaction:
    """
    From a set of amount+date matched candidates, prefer the one whose
    reference shares the longest common prefix with the internal reference.
    Falls back to first candidate.
    """
    ref = reference.strip().upper()
    best, best_len = candidates[0], 0
    for cand in candidates:
        cand_ref = cand.reference.strip().upper()
        common = sum(1 for a, b in zip(ref, cand_ref) if a == b)
        if common > best_len:
            best, best_len = cand, common
    return best


# ------------------------------------------------------------------ #
#  Reconciliation engine                                               #
# ------------------------------------------------------------------ #

class ReconciliationEngine:
    """
    Runs strategies in order. After each pass, matched transactions are
    removed from the candidate pools before the next pass starts.

    This ensures a transaction can only be matched once and the strictest
    method that applies is always recorded.
    """

    def __init__(self, config: MatchConfig | None = None) -> None:
        cfg = config or MatchConfig()
        self._strategies: list[MatchStrategy] = [
            ExactMatchStrategy(),
            AmountDateMatchStrategy(),
            ReferenceAmountMatchStrategy(cfg),
            FuzzyAmountMatchStrategy(cfg),
        ]

    def reconcile(
        self,
        internals: Sequence[Transaction],
        externals: Sequence[Transaction],
        run_id: int,
    ) -> tuple[list[ReconciliationMatch], list[Transaction], list[Transaction]]:
        """
        Returns:
            matches          — confirmed ReconciliationMatch objects
            unmatched_int    — internal transactions with no match
            unmatched_ext    — external transactions with no match
        """
        remaining_int = list(internals)
        remaining_ext = list(externals)
        all_matches: list[ReconciliationMatch] = []

        for strategy in self._strategies:
            if not remaining_int or not remaining_ext:
                break

            results = strategy.match(remaining_int, remaining_ext)
            matched_int_ids = {r.internal.id for r in results}
            matched_ext_ids = {r.external.id for r in results}

            for result in results:
                all_matches.append(ReconciliationMatch(
                    id=None,
                    internal_txn_id=result.internal.id,
                    external_txn_id=result.external.id,
                    match_method=result.method,
                    amount_delta=result.amount_delta,
                    date_delta_days=result.date_delta_days,
                    reconciliation_run_id=run_id,
                ))

            remaining_int = [t for t in remaining_int if t.id not in matched_int_ids]
            remaining_ext = [t for t in remaining_ext if t.id not in matched_ext_ids]

            logger.info(
                "Pass %-20s matched %3d pairs | remaining int=%d ext=%d",
                strategy.method.value, len(results),
                len(remaining_int), len(remaining_ext),
            )

        return all_matches, remaining_int, remaining_ext
