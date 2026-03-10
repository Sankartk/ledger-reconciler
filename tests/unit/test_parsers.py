"""
Unit tests for feed parsers.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ledger_reconciler.domain.models import TransactionSide
from ledger_reconciler.ingestion.parsers import CSVFeedParser, JSONFeedParser

INT = TransactionSide.INTERNAL
EXT = TransactionSide.EXTERNAL


VALID_CSV = """\
transaction_id,value_date,posting_date,amount,currency,reference,counterparty_name,description
TXN-001,2026-03-01,2026-03-01,1500.00,USD,REF-STRIPE-001,STRIPE PAYMENTS,Invoice #10001
TXN-002,2026-03-02,2026-03-02,-250.00,USD,REF-AWS-002,AMAZON WEB SERVICES,Invoice #10002
TXN-003,2026-03-03,2026-03-03,99999.99,EUR,REF-EU-003,SOME EU BANK,Wire transfer
"""

VALID_JSON = """\
{
  "transactions": [
    {
      "id": "OB-001",
      "value_date": "2026-03-01",
      "booking_date": "2026-03-01",
      "amount": {"value": "1500.00", "currency": "USD"},
      "remittance_info": "REF-001",
      "creditor_name": "STRIPE PAYMENTS"
    },
    {
      "id": "OB-002",
      "value_date": "2026-03-02",
      "booking_date": "2026-03-02",
      "amount": {"value": "-250.00", "currency": "USD"},
      "remittance_info": "REF-002",
      "creditor_name": "AWS"
    }
  ]
}
"""


class TestCSVFeedParser:
    def test_parses_valid_csv(self):
        parser = CSVFeedParser()
        txns = parser.parse(VALID_CSV, "ACC-001", INT)
        assert len(txns) == 3

    def test_amounts_are_decimal(self):
        parser = CSVFeedParser()
        txns = parser.parse(VALID_CSV, "ACC-001", INT)
        assert isinstance(txns[0].amount, Decimal)
        assert txns[0].amount == Decimal("1500.00")

    def test_negative_amount(self):
        parser = CSVFeedParser()
        txns = parser.parse(VALID_CSV, "ACC-001", INT)
        assert txns[1].amount == Decimal("-250.00")

    def test_currency_uppercased(self):
        parser = CSVFeedParser()
        txns = parser.parse(VALID_CSV, "ACC-001", INT)
        assert txns[2].currency == "EUR"

    def test_assigns_side_and_account(self):
        parser = CSVFeedParser()
        txns = parser.parse(VALID_CSV, "MY-ACCOUNT", EXT)
        for txn in txns:
            assert txn.side == EXT
            assert txn.account_id == "MY-ACCOUNT"

    def test_missing_column_raises(self):
        bad_csv = "value_date,amount\n2026-01-01,100\n"
        with pytest.raises(ValueError, match="missing required columns"):
            CSVFeedParser().parse(bad_csv, "ACC-001", INT)

    def test_invalid_amount_raises(self):
        bad_csv = VALID_CSV.replace("1500.00", "NOT_A_NUMBER")
        with pytest.raises(ValueError, match="invalid amount"):
            CSVFeedParser().parse(bad_csv, "ACC-001", INT)


class TestJSONFeedParser:
    def test_parses_valid_json(self):
        parser = JSONFeedParser()
        txns = parser.parse(VALID_JSON, "ACC-001", EXT)
        assert len(txns) == 2

    def test_amounts_are_decimal(self):
        txns = JSONFeedParser().parse(VALID_JSON, "ACC-001", EXT)
        assert txns[0].amount == Decimal("1500.00")

    def test_assigns_side(self):
        txns = JSONFeedParser().parse(VALID_JSON, "ACC-001", EXT)
        assert all(t.side == EXT for t in txns)

    def test_counterparty_mapped(self):
        txns = JSONFeedParser().parse(VALID_JSON, "ACC-001", EXT)
        assert txns[0].counterparty_name == "STRIPE PAYMENTS"
