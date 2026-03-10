"""
SQL DDL for the reconciliation schema.

Designed for SQLite (dev/CI) and PostgreSQL (production).
The only dialect differences are handled by the db layer.
"""

CREATE_TRANSACTIONS = """
CREATE TABLE IF NOT EXISTS transactions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    side                TEXT NOT NULL CHECK(side IN ('internal', 'external')),
    account_id          TEXT NOT NULL,
    value_date          DATE NOT NULL,
    posting_date        DATE NOT NULL,
    amount              NUMERIC(18, 6) NOT NULL,
    currency            CHAR(3) NOT NULL,
    reference           TEXT NOT NULL,
    counterparty_name   TEXT,
    description         TEXT,
    raw_source_id       TEXT NOT NULL,
    ingested_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status              TEXT NOT NULL DEFAULT 'unmatched'
                            CHECK(status IN ('matched','unmatched','partial','duplicate')),
    UNIQUE(side, account_id, raw_source_id)   -- idempotent re-ingestion
);
"""

CREATE_TRANSACTIONS_IDX = [
    "CREATE INDEX IF NOT EXISTS idx_txn_account_date  ON transactions(account_id, value_date);",
    "CREATE INDEX IF NOT EXISTS idx_txn_side_status   ON transactions(side, status);",
    "CREATE INDEX IF NOT EXISTS idx_txn_reference      ON transactions(reference);",
    "CREATE INDEX IF NOT EXISTS idx_txn_amount         ON transactions(amount);",
]

CREATE_RECONCILIATION_RUNS = """
CREATE TABLE IF NOT EXISTS reconciliation_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      TEXT NOT NULL,
    run_date        DATE NOT NULL,
    period_start    DATE NOT NULL,
    period_end      DATE NOT NULL,
    internal_count  INTEGER NOT NULL DEFAULT 0,
    external_count  INTEGER NOT NULL DEFAULT 0,
    matched_count   INTEGER NOT NULL DEFAULT 0,
    break_count     INTEGER NOT NULL DEFAULT 0,
    started_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at    TIMESTAMP,
    status          TEXT NOT NULL DEFAULT 'running'
);
"""

CREATE_MATCHES = """
CREATE TABLE IF NOT EXISTS reconciliation_matches (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    internal_txn_id         INTEGER NOT NULL REFERENCES transactions(id),
    external_txn_id         INTEGER NOT NULL REFERENCES transactions(id),
    match_method            TEXT NOT NULL,
    amount_delta            NUMERIC(18, 6) NOT NULL DEFAULT 0,
    date_delta_days         INTEGER NOT NULL DEFAULT 0,
    matched_at              TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reconciliation_run_id   INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    UNIQUE(internal_txn_id, external_txn_id)
);
"""

CREATE_BREAKS = """
CREATE TABLE IF NOT EXISTS breaks (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id          INTEGER NOT NULL REFERENCES transactions(id),
    side                    TEXT NOT NULL,
    account_id              TEXT NOT NULL,
    value_date              DATE NOT NULL,
    amount                  NUMERIC(18, 6) NOT NULL,
    currency                CHAR(3) NOT NULL,
    reference               TEXT NOT NULL,
    category                TEXT NOT NULL,
    aging_days              INTEGER NOT NULL DEFAULT 0,
    notes                   TEXT NOT NULL DEFAULT '',
    reconciliation_run_id   INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    created_at              TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved                BOOLEAN NOT NULL DEFAULT 0
);
"""

CREATE_BREAKS_IDX = [
    "CREATE INDEX IF NOT EXISTS idx_breaks_account   ON breaks(account_id, resolved);",
    "CREATE INDEX IF NOT EXISTS idx_breaks_category  ON breaks(category);",
    "CREATE INDEX IF NOT EXISTS idx_breaks_aging     ON breaks(aging_days DESC);",
]

ALL_STATEMENTS: list[str] = [
    CREATE_TRANSACTIONS,
    *CREATE_TRANSACTIONS_IDX,
    CREATE_RECONCILIATION_RUNS,
    CREATE_MATCHES,
    CREATE_BREAKS,
    *CREATE_BREAKS_IDX,
]
