"""
Unit tests for the multi-pass matching engine.

Tests each strategy independently, then tests the full engine
to verify that transactions are not double-matched across passes.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ledger_reconciler.domain.models import MatchMethod, Transaction, TransactionSide
from ledger_reconciler.matching.engine import (
    AmountDateMatchStrategy,
    ExactMatchStrategy,
    FuzzyAmountMatchStrategy,
    MatchConfig,
    ReferenceAmountMatchStrategy,
    ReconciliationEngine,
)


def make_txn(
    txn_id: int,
    side: TransactionSide,
    value_date: date,
    amount: Decimal,
    reference: str,
    currency: str = "USD",
) -> Transaction:
    return Transaction(
        id=txn_id,
        side=side,
        account_id="TEST-001",
        value_date=value_date,
        posting_date=value_date,
        amount=amount,
        currency=currency,
        reference=reference,
        counterparty_name=None,
        description=None,
        raw_source_id=f"SRC-{txn_id}",
    )


INT = TransactionSide.INTERNAL
EXT = TransactionSide.EXTERNAL
D = date(2026, 3, 1)


class TestExactMatchStrategy:
    def test_matches_identical_txns(self):
        i = make_txn(1, INT, D, Decimal("1000.00"), "REF-001")
        e = make_txn(2, EXT, D, Decimal("1000.00"), "REF-001")
        results = ExactMatchStrategy().match([i], [e])
        assert len(results) == 1
        assert results[0].method == MatchMethod.EXACT
        assert results[0].amount_delta == Decimal("0")

    def test_no_match_different_reference(self):
        i = make_txn(1, INT, D, Decimal("1000.00"), "REF-001")
        e = make_txn(2, EXT, D, Decimal("1000.00"), "REF-002")
        results = ExactMatchStrategy().match([i], [e])
        assert results == []

    def test_no_match_different_amount(self):
        i = make_txn(1, INT, D, Decimal("1000.00"), "REF-001")
        e = make_txn(2, EXT, D, Decimal("1001.00"), "REF-001")
        results = ExactMatchStrategy().match([i], [e])
        assert results == []

    def test_no_double_match(self):
        """One external cannot match two internals."""
        i1 = make_txn(1, INT, D, Decimal("500.00"), "REF-001")
        i2 = make_txn(2, INT, D, Decimal("500.00"), "REF-001")
        e  = make_txn(3, EXT, D, Decimal("500.00"), "REF-001")
        results = ExactMatchStrategy().match([i1, i2], [e])
        assert len(results) == 1


class TestAmountDateMatchStrategy:
    def test_matches_truncated_reference(self):
        i = make_txn(1, INT, D, Decimal("2500.00"), "REF-LONGNAME-TRUNCATED-BY-SWIFT")
        e = make_txn(2, EXT, D, Decimal("2500.00"), "REF-LONGNAME-TRUN")
        results = AmountDateMatchStrategy().match([i], [e])
        assert len(results) == 1
        assert results[0].method == MatchMethod.AMOUNT_DATE

    def test_no_match_different_date(self):
        i = make_txn(1, INT, D, Decimal("2500.00"), "REF-X")
        e = make_txn(2, EXT, date(2026, 3, 5), Decimal("2500.00"), "REF-X")
        results = AmountDateMatchStrategy().match([i], [e])
        assert results == []


class TestReferenceAmountMatchStrategy:
    def test_matches_within_tolerance(self):
        cfg = MatchConfig(reference_amount_day_tolerance=3)
        i = make_txn(1, INT, date(2026, 3, 1), Decimal("750.00"), "REF-PAY-42")
        e = make_txn(2, EXT, date(2026, 3, 3), Decimal("750.00"), "REF-PAY-42")
        results = ReferenceAmountMatchStrategy(cfg).match([i], [e])
        assert len(results) == 1
        assert results[0].date_delta_days == 2

    def test_no_match_outside_tolerance(self):
        cfg = MatchConfig(reference_amount_day_tolerance=3)
        i = make_txn(1, INT, date(2026, 3, 1), Decimal("750.00"), "REF-PAY-42")
        e = make_txn(2, EXT, date(2026, 3, 6), Decimal("750.00"), "REF-PAY-42")
        results = ReferenceAmountMatchStrategy(cfg).match([i], [e])
        assert results == []


class TestFuzzyAmountMatchStrategy:
    def test_matches_fx_rounded_amount(self):
        cfg = MatchConfig(fuzzy_amount_tolerance_pct=Decimal("0.01"), fuzzy_amount_day_tolerance=2)
        i = make_txn(1, INT, D, Decimal("10000.00"), "REF-FX", currency="USD")
        e = make_txn(2, EXT, D, Decimal("10047.00"), "REF-FX", currency="USD")  # 0.47% diff
        results = FuzzyAmountMatchStrategy(cfg).match([i], [e])
        assert len(results) == 1
        assert abs(results[0].amount_delta) == Decimal("47.00")

    def test_no_match_over_tolerance(self):
        cfg = MatchConfig(fuzzy_amount_tolerance_pct=Decimal("0.01"), fuzzy_amount_day_tolerance=2)
        i = make_txn(1, INT, D, Decimal("10000.00"), "REF-FX")
        e = make_txn(2, EXT, D, Decimal("10200.00"), "REF-FX")  # 2% diff — over 1% tolerance
        results = FuzzyAmountMatchStrategy(cfg).match([i], [e])
        assert results == []

    def test_no_match_different_currency(self):
        cfg = MatchConfig(fuzzy_amount_tolerance_pct=Decimal("0.01"), fuzzy_amount_day_tolerance=2)
        i = make_txn(1, INT, D, Decimal("100.00"), "REF-CURR", currency="USD")
        e = make_txn(2, EXT, D, Decimal("100.00"), "REF-CURR", currency="EUR")
        results = FuzzyAmountMatchStrategy(cfg).match([i], [e])
        assert results == []


class TestReconciliationEngine:
    def test_full_pass_exact_first(self):
        """Exact-matchable pairs should not consume pass-2+ budget."""
        i_exact = make_txn(1, INT, D, Decimal("100.00"), "REF-A")
        e_exact  = make_txn(2, EXT, D, Decimal("100.00"), "REF-A")
        i_trunc  = make_txn(3, INT, D, Decimal("200.00"), "REF-LONG-REFERENCE")
        e_trunc  = make_txn(4, EXT, D, Decimal("200.00"), "REF-LONG-REF")   # truncated

        engine = ReconciliationEngine()
        matches, unmatched_int, unmatched_ext = engine.reconcile(
            [i_exact, i_trunc], [e_exact, e_trunc], run_id=1
        )
        assert len(matches) == 2
        assert unmatched_int == []
        assert unmatched_ext == []

    def test_no_double_matching(self):
        """A single external transaction should never appear in two matches."""
        internals = [make_txn(i, INT, D, Decimal("500.00"), "REF-SAME") for i in range(1, 4)]
        external  = [make_txn(10, EXT, D, Decimal("500.00"), "REF-SAME")]

        engine = ReconciliationEngine()
        matches, _, _ = engine.reconcile(internals, external, run_id=1)

        ext_ids = [m.external_txn_id for m in matches]
        assert len(set(ext_ids)) == len(ext_ids), "External matched to multiple internals"

    def test_empty_inputs(self):
        engine = ReconciliationEngine()
        matches, ui, ue = engine.reconcile([], [], run_id=1)
        assert matches == [] and ui == [] and ue == []
