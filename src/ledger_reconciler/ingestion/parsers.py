"""
Feed parser protocol and concrete implementations.

Each parser reads a raw file and returns a list of Transaction objects.
New feed formats are added by implementing FeedParser — no changes elsewhere.
"""
from __future__ import annotations

import csv
import json
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Protocol, Sequence

from ledger_reconciler.domain.models import Transaction, TransactionSide


class FeedParser(Protocol):
    """Strategy interface for feed parsers."""
    def parse(self, source: str | Path, account_id: str, side: TransactionSide) -> list[Transaction]:
        """Parse a feed and return Transaction domain objects."""
        ...


# ------------------------------------------------------------------ #
#  CSV parser — handles the most common bank statement export format  #
# ------------------------------------------------------------------ #

REQUIRED_CSV_COLUMNS = {
    "value_date", "posting_date", "amount", "currency",
    "reference", "transaction_id",
}


class CSVFeedParser:
    """
    Parses bank statement CSV exports.

    Expected columns (case-insensitive, extra columns ignored):
        value_date, posting_date, amount, currency, reference,
        transaction_id, counterparty_name (optional), description (optional)

    Amounts: signed floats — positive = credit, negative = debit.
    Dates: ISO-8601 (YYYY-MM-DD). Other formats raise ValueError.
    """

    def parse(
        self,
        source: str | Path,
        account_id: str,
        side: TransactionSide,
    ) -> list[Transaction]:
        text = Path(source).read_text(encoding="utf-8") if isinstance(source, Path) else source
        reader = csv.DictReader(StringIO(text))

        # Normalise header names
        if reader.fieldnames is None:
            raise ValueError("CSV has no header row")
        normalised = {f.strip().lower(): f for f in reader.fieldnames}
        missing = REQUIRED_CSV_COLUMNS - set(normalised)
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        transactions: list[Transaction] = []
        for i, row in enumerate(reader, start=2):  # row 1 = header
            norm_row = {k.strip().lower(): v.strip() for k, v in row.items()}
            try:
                amount = Decimal(norm_row["amount"].replace(",", ""))
            except InvalidOperation as exc:
                raise ValueError(f"Row {i}: invalid amount '{norm_row['amount']}'") from exc

            transactions.append(
                Transaction(
                    id=None,
                    side=side,
                    account_id=account_id,
                    value_date=date.fromisoformat(norm_row["value_date"]),
                    posting_date=date.fromisoformat(norm_row["posting_date"]),
                    amount=amount,
                    currency=norm_row["currency"].upper(),
                    reference=norm_row["reference"],
                    counterparty_name=norm_row.get("counterparty_name") or None,
                    description=norm_row.get("description") or None,
                    raw_source_id=norm_row["transaction_id"],
                )
            )
        return transactions


# ------------------------------------------------------------------ #
#  JSON parser — Open Banking / internal ledger API response format   #
# ------------------------------------------------------------------ #

class JSONFeedParser:
    """
    Parses JSON transaction feeds in Open Banking-style format.

    Expected top-level structure:
        {
          "account_id": "...",          # overridden by caller if provided
          "transactions": [
            {
              "id": "...",
              "value_date": "YYYY-MM-DD",
              "booking_date": "YYYY-MM-DD",
              "amount": { "value": "123.45", "currency": "USD" },
              "remittance_info": "...",
              "creditor_name": "...",    # optional
              "debtor_name": "...",      # optional
              "additional_info": "..."   # optional
            }
          ]
        }
    """

    def parse(
        self,
        source: str | Path,
        account_id: str,
        side: TransactionSide,
    ) -> list[Transaction]:
        text = Path(source).read_text(encoding="utf-8") if isinstance(source, Path) else source
        payload = json.loads(text)
        raw_list = payload.get("transactions", payload) if isinstance(payload, dict) else payload

        transactions: list[Transaction] = []
        for i, item in enumerate(raw_list):
            amt_block = item.get("amount", {})
            try:
                amount = Decimal(str(amt_block.get("value", item.get("amount", "0"))).replace(",", ""))
            except InvalidOperation as exc:
                raise ValueError(f"Item {i}: invalid amount") from exc

            currency = (
                amt_block.get("currency") or item.get("currency", "USD")
            ).upper()

            counterparty = item.get("creditor_name") or item.get("debtor_name") or None
            value_date_str = item.get("value_date") or item.get("valueDate")
            booking_date_str = item.get("booking_date") or item.get("bookingDate") or value_date_str

            transactions.append(
                Transaction(
                    id=None,
                    side=side,
                    account_id=account_id,
                    value_date=date.fromisoformat(value_date_str),
                    posting_date=date.fromisoformat(booking_date_str),
                    amount=amount,
                    currency=currency,
                    reference=item.get("remittance_info") or item.get("reference") or str(uuid.uuid4()),
                    counterparty_name=counterparty,
                    description=item.get("additional_info") or item.get("description"),
                    raw_source_id=str(item.get("id") or item.get("transaction_id") or uuid.uuid4()),
                )
            )
        return transactions
