"""
Ingestion service — orchestrates parsing + deduplication + persistence.
"""
from __future__ import annotations

import logging
from pathlib import Path

from ledger_reconciler.domain.models import TransactionSide
from ledger_reconciler.ingestion.parsers import CSVFeedParser, FeedParser, JSONFeedParser
from ledger_reconciler.repository.sqlite_repos import SQLiteTransactionRepository

logger = logging.getLogger(__name__)

_PARSERS: dict[str, FeedParser] = {
    ".csv": CSVFeedParser(),
    ".json": JSONFeedParser(),
}


class IngestionService:
    def __init__(self, txn_repo: SQLiteTransactionRepository) -> None:
        self._repo = txn_repo

    def ingest_file(
        self,
        path: Path,
        account_id: str,
        side: TransactionSide,
        parser: FeedParser | None = None,
    ) -> int:
        """
        Parse a feed file and persist new transactions.
        Returns the number of new rows inserted (duplicates silently skipped).
        """
        resolved = Path(path)
        if parser is None:
            parser = _PARSERS.get(resolved.suffix.lower())
            if parser is None:
                raise ValueError(f"No parser registered for extension '{resolved.suffix}'")

        transactions = parser.parse(resolved, account_id, side)
        logger.info("Parsed %d transactions from %s", len(transactions), resolved.name)

        inserted = 0
        for txn in transactions:
            row_id = self._repo.upsert(txn)
            if row_id:
                inserted += 1

        logger.info(
            "Ingested %d new transactions (%d duplicates skipped)",
            inserted, len(transactions) - inserted,
        )
        return inserted
