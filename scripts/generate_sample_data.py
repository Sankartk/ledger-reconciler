"""
Realistic transaction feed generator.

Produces a matched pair of CSV files (internal ledger + bank statement)
with deliberate imperfections:
  - 70% exact matches
  - 10% reference-truncated (SWIFT MT940 35-char limit)
  - 8% timing shifts (1-3 day value date difference)
  - 5% FX-rounded amount differences
  - 4% missing from one side (breaks)
  - 3% duplicates

Run:
    python scripts/generate_sample_data.py --account ACC-001 --days 30

Outputs:
    data/samples/ACC-001_internal_YYYYMMDD.csv
    data/samples/ACC-001_external_YYYYMMDD.csv
"""
from __future__ import annotations

import argparse
import csv
import random
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

OUTPUT_DIR = Path(__file__).parent.parent / "data" / "samples"

COUNTERPARTIES = [
    "AMAZON WEB SERVICES", "STRIPE PAYMENTS", "MICROSOFT CORP",
    "SALESFORCE INC", "TWILIO INC", "DATADOG INC", "SNOWFLAKE INC",
    "CLOUDFLARE INC", "HASHICORP INC", "OKTA INC", "GITHUB INC",
    "PAGERDUTY INC", "SPLUNK INC", "ELASTIC NV", "CONFLUENT INC",
]

CURRENCIES = ["USD", "EUR", "GBP"]


def random_amount() -> Decimal:
    dollars = random.choice([
        random.uniform(100, 999),
        random.uniform(1000, 9999),
        random.uniform(10000, 99999),
    ])
    return Decimal(str(round(dollars, 2)))


def truncate_swift(ref: str) -> str:
    """SWIFT MT940 field :86: is max 35 chars — simulate truncation."""
    return ref[:35]


def fx_round(amount: Decimal) -> Decimal:
    """Add/subtract up to 0.5% to simulate FX conversion rounding."""
    factor = Decimal(str(1 + random.uniform(-0.005, 0.005)))
    return (amount * factor).quantize(Decimal("0.01"))


def generate(account_id: str, days: int, seed: int = 42) -> tuple[list[dict], list[dict]]:
    random.seed(seed)
    today = date.today()
    start = today - timedelta(days=days)

    internal_rows: list[dict] = []
    external_rows: list[dict] = []

    for i in range(days * 12):   # ~12 transactions/day average
        txn_date = start + timedelta(days=random.randint(0, days - 1))
        amount = random_amount()
        currency = random.choice(CURRENCIES)
        ref = f"REF-{uuid.uuid4().hex[:12].upper()}"
        counterparty = random.choice(COUNTERPARTIES)
        description = f"Invoice #{random.randint(10000, 99999)}"
        src_id = f"INT-{i:06d}"

        internal_rows.append({
            "transaction_id": src_id,
            "value_date": txn_date.isoformat(),
            "posting_date": txn_date.isoformat(),
            "amount": str(amount),
            "currency": currency,
            "reference": ref,
            "counterparty_name": counterparty,
            "description": description,
        })

        # Decide what imperfection this transaction gets
        roll = random.random()

        if roll < 0.70:
            # Exact match
            external_rows.append({
                "transaction_id": f"EXT-{i:06d}-exact",
                "value_date": txn_date.isoformat(),
                "posting_date": txn_date.isoformat(),
                "amount": str(amount),
                "currency": currency,
                "reference": ref,
                "counterparty_name": counterparty,
                "description": description,
            })
        elif roll < 0.80:
            # Reference truncated (SWIFT-style)
            external_rows.append({
                "transaction_id": f"EXT-{i:06d}-truncref",
                "value_date": txn_date.isoformat(),
                "posting_date": txn_date.isoformat(),
                "amount": str(amount),
                "currency": currency,
                "reference": truncate_swift(ref),
                "counterparty_name": counterparty,
                "description": description,
            })
        elif roll < 0.88:
            # Timing shift: bank posts 1-3 days later
            shift = timedelta(days=random.randint(1, 3))
            external_rows.append({
                "transaction_id": f"EXT-{i:06d}-timing",
                "value_date": (txn_date + shift).isoformat(),
                "posting_date": (txn_date + shift).isoformat(),
                "amount": str(amount),
                "currency": currency,
                "reference": ref,
                "counterparty_name": counterparty,
                "description": description,
            })
        elif roll < 0.93:
            # FX rounded amount
            ext_amount = fx_round(amount)
            external_rows.append({
                "transaction_id": f"EXT-{i:06d}-fx",
                "value_date": txn_date.isoformat(),
                "posting_date": txn_date.isoformat(),
                "amount": str(ext_amount),
                "currency": currency,
                "reference": ref,
                "counterparty_name": counterparty,
                "description": description,
            })
        elif roll < 0.97:
            # Missing from external side (break: missing_external)
            pass  # no external row added
        else:
            # Duplicate on external side
            for suffix in ["a", "b"]:
                external_rows.append({
                    "transaction_id": f"EXT-{i:06d}-dup-{suffix}",
                    "value_date": txn_date.isoformat(),
                    "posting_date": txn_date.isoformat(),
                    "amount": str(amount),
                    "currency": currency,
                    "reference": ref,
                    "counterparty_name": counterparty,
                    "description": description,
                })

    return internal_rows, external_rows


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows):,} rows → {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate sample reconciliation feeds")
    parser.add_argument("--account", default="ACC-001")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    today = date.today().strftime("%Y%m%d")
    internal_rows, external_rows = generate(args.account, args.days, args.seed)

    write_csv(internal_rows, OUTPUT_DIR / f"{args.account}_internal_{today}.csv")
    write_csv(external_rows, OUTPUT_DIR / f"{args.account}_external_{today}.csv")

    print(f"\nGenerated {len(internal_rows)} internal, {len(external_rows)} external transactions")
    print(f"Expected breaks: ~{int(len(internal_rows) * 0.07)} (missing + duplicates)")


if __name__ == "__main__":
    main()
