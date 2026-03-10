"""
Domain models for the ledger reconciliation engine.

These are pure dataclasses — no ORM, no DB concerns.
The repository layer translates between these and persistence.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional


class TransactionSide(str, enum.Enum):
    """Which side of the reconciliation a transaction belongs to."""
    INTERNAL = "internal"   # Our ledger / accounting system
    EXTERNAL = "external"   # Bank statement / counterparty feed


class MatchStatus(str, enum.Enum):
    MATCHED = "matched"
    UNMATCHED = "unmatched"
    PARTIAL = "partial"       # Amount matches but reference differs, or vice versa
    DUPLICATE = "duplicate"   # Same transaction appears more than once


class MatchMethod(str, enum.Enum):
    """Which pass of the matching engine produced this match."""
    EXACT = "exact"                     # Amount + value_date + reference all match
    AMOUNT_DATE = "amount_date"         # Amount + value_date match; reference differs
    REFERENCE_AMOUNT = "ref_amount"     # Reference + amount match; date within tolerance
    FUZZY_AMOUNT = "fuzzy_amount"       # Amount within tolerance band; date and ref match


class BreakCategory(str, enum.Enum):
    """Root-cause classification for unmatched breaks."""
    TIMING = "timing"                   # Transaction visible on one side, pending on other
    AMOUNT_MISMATCH = "amount_mismatch" # Both sides have the entry but amounts differ
    MISSING_INTERNAL = "missing_internal"  # Exists on statement, not in ledger
    MISSING_EXTERNAL = "missing_external"  # Exists in ledger, not on statement
    DUPLICATE_INTERNAL = "duplicate_internal"
    DUPLICATE_EXTERNAL = "duplicate_external"
    UNRESOLVED = "unresolved"           # Classifier could not determine root cause


@dataclass
class Transaction:
    """
    A single financial transaction from one side of the reconciliation.

    value_date: The date the transaction is effective (for matching).
    posting_date: When it was recorded in the source system (for aging).
    amount: Signed — credits positive, debits negative.
    currency: ISO 4217 code.
    reference: The payment reference / end-to-end ID from the feed.
    counterparty_name: Name of the sending/receiving party if available.
    raw_source_id: The unique ID from the source system (for deduplication).
    """
    id: Optional[int]
    side: TransactionSide
    account_id: str
    value_date: date
    posting_date: date
    amount: Decimal
    currency: str
    reference: str
    counterparty_name: Optional[str]
    description: Optional[str]
    raw_source_id: str           # Unique ID from the upstream feed
    ingested_at: datetime = field(default_factory=datetime.utcnow)
    status: MatchStatus = MatchStatus.UNMATCHED

    @property
    def abs_amount(self) -> Decimal:
        return abs(self.amount)


@dataclass
class ReconciliationMatch:
    """
    A confirmed match between one internal and one external transaction.
    Stores which method found it and any delta (for partial matches).
    """
    id: Optional[int]
    internal_txn_id: int
    external_txn_id: int
    match_method: MatchMethod
    amount_delta: Decimal          # external.amount - internal.amount; 0 for exact
    date_delta_days: int           # abs(external.value_date - internal.value_date)
    matched_at: datetime = field(default_factory=datetime.utcnow)
    reconciliation_run_id: int = 0


@dataclass
class Break:
    """
    An unresolved discrepancy after all matching passes have run.
    Classified by root cause for ops investigation.
    """
    id: Optional[int]
    transaction_id: int             # Which transaction has no match
    side: TransactionSide
    account_id: str
    value_date: date
    amount: Decimal
    currency: str
    reference: str
    category: BreakCategory
    aging_days: int                 # How long this break has been open
    notes: str
    reconciliation_run_id: int = 0
    created_at: datetime = field(default_factory=datetime.utcnow)
    resolved: bool = False


@dataclass
class ReconciliationRun:
    """Metadata for a single reconciliation job execution."""
    id: Optional[int]
    account_id: str
    run_date: date
    period_start: date
    period_end: date
    internal_count: int = 0
    external_count: int = 0
    matched_count: int = 0
    break_count: int = 0
    started_at: datetime = field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    status: str = "running"        # running | completed | failed
