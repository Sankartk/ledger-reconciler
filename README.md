# Ledger Reconciler

**Automated bank reconciliation engine with multi-pass matching, root-cause break classification, and a real-time Streamlit dashboard.**

> Bank reconciliation is a process every financial institution runs daily. Raw transaction feeds from internal ledgers are compared against external bank statements. Every discrepancy — a missing transaction, a rounded amount, a 1-day posting lag — becomes a "break" that ops analysts investigate manually. At scale, this is hundreds of breaks per day, mostly caused by four or five repeating patterns that a machine should handle.
>
> This project replaces the manual triage spreadsheet with a configurable, SOLID-architecture Python engine.

---

## The Problem

Every bank, fintech, and payment processor reconciles daily. The real-world workflow looks like this:

```
08:00 — Internal ledger export lands (CSV / JSON)
08:05 — Bank statement feed arrives (MT940 / Open Banking API)
08:10 — Someone runs a VLOOKUP in Excel
08:30 — 60 rows don't match. Someone opens a ticket.
09:00 — Analyst figures out: 40 are timing differences, 15 are SWIFT reference truncations, 5 are real breaks
```

The investigation is almost entirely pattern matching. The same root causes repeat every single day. This engine automates the triage — it classifies every break before a human sees it and tells you *why* it didn't match, not just *that* it didn't.

---

## What It Does

```
┌──────────────────────────────────────────────────────────────────┐
│                       RECONCILIATION PIPELINE                     │
├────────────┬────────────┬─────────────────┬───────────┬──────────┤
│  Ingestion │  Matching  │  Classification │  Storage  │Dashboard │
│            │            │                 │           │          │
│ CSV / JSON │  Pass 1:   │  Timing         │  SQLite   │Streamlit │
│  parsers   │  Exact     │  Amt mismatch   │  (or PG)  │  break   │
│            │  Pass 2:   │  Missing int    │  via repo │  aging   │
│ Idempotent │  Amt+Date  │  Missing ext    │  pattern  │  charts  │
│ re-ingest  │  Pass 3:   │  Duplicate int  │           │  match   │
│            │  Ref+Amt   │  Duplicate ext  │           │  rates   │
│            │  Pass 4:   │  Unresolved     │           │          │
│            │  Fuzzy Amt │                 │           │          │
└────────────┴────────────┴─────────────────┴───────────┴──────────┘
```

### Ingestion
- Pluggable parser strategy: add new feed formats without touching the engine
- CSV: standard bank statement exports (signed amounts, ISO dates)
- JSON: Open Banking API response format
- Idempotent: re-ingesting the same file never creates duplicate rows (unique constraint on `side + account_id + raw_source_id`)

### Matching engine — 4 passes in order

| Pass | Strategy | Matches when |
|------|----------|-------------|
| 1 | **Exact** | Amount + value_date + reference all identical |
| 2 | **Amount + Date** | Amount + value_date match; reference differs (SWIFT truncation) |
| 3 | **Reference + Amount** | Reference + amount match; value_date within N days (timing drift) |
| 4 | **Fuzzy Amount** | Amount within 1% tolerance; date within 2 days (FX rounding) |

Each pass removes matched transactions from the candidate pool before the next pass runs. A transaction can only be matched once. The strictest method that applies is always recorded.

### Break classification

After all matching passes, unmatched transactions are classified by root cause:

| Category | Meaning |
|----------|---------|
| `timing` | Transaction is within 3 days of run date — likely still pending |
| `amount_mismatch` | Reference found on both sides but amounts differ |
| `missing_external` | Internal ledger has it; bank statement doesn't |
| `missing_internal` | Bank statement has it; ledger doesn't |
| `duplicate_internal` | Same amount+date+reference appears twice on internal side |
| `duplicate_external` | Same amount+date+reference appears twice on external side |
| `unresolved` | None of the above patterns matched |

### Data model

```sql
transactions          -- both sides; status tracks match lifecycle
reconciliation_runs   -- one row per execution; tracks counts + timing
reconciliation_matches -- each confirmed pair with match method + deltas
breaks                -- one row per unmatched transaction with root cause
```

Key SQL patterns used:
- **Window functions** (`ROW_NUMBER OVER PARTITION BY`) for duplicate detection
- **CTEs** for daily pivot summaries (internal vs external counts in one pass)
- **CASE WHEN bucketing** for break aging (same-day / 1-3d / 4-7d / 7d+)
- **ON CONFLICT DO NOTHING** for idempotent upserts
- **Partial indexes** on `(account_id, status)` for fast unmatched queries

---

## Project Structure

```
ledger-reconciler/
├── src/
│   └── ledger_reconciler/
│       ├── domain/
│       │   └── models.py          # Pure dataclasses — no DB, no ORM
│       ├── db/
│       │   ├── schema.py          # DDL — all CREATE TABLE / INDEX statements
│       │   └── connection.py      # Thread-local SQLite connection + WAL mode
│       ├── repository/
│       │   ├── protocols.py       # Typed Protocol interfaces (DIP)
│       │   └── sqlite_repos.py    # Concrete SQL implementations
│       ├── ingestion/
│       │   ├── parsers.py         # CSV + JSON feed parsers (Strategy pattern)
│       │   └── service.py         # Ingestion orchestration
│       ├── matching/
│       │   └── engine.py          # 4-pass matching engine (Strategy + Chain)
│       ├── classification/
│       │   └── classifier.py      # Root-cause break classification
│       ├── reporting/
│       │   └── orchestrator.py    # Full run orchestration (single entry point)
│       └── __main__.py            # CLI
├── dashboard/
│   └── app.py                     # Streamlit dashboard
├── scripts/
│   └── generate_sample_data.py    # Realistic test data generator
├── tests/
│   ├── unit/
│   │   ├── test_matching_engine.py
│   │   └── test_parsers.py
│   └── integration/
│       └── test_reconciliation.py
├── data/samples/                  # Generated sample feeds land here
└── pyproject.toml
```

---

## Design Decisions

### Why no ORM?
SQL is the most expressive tool for the analytical queries this system needs — daily pivots, window-function duplicate detection, aging buckets. Writing `ROW_NUMBER() OVER (PARTITION BY ...)` in SQLAlchemy is more complex than writing it directly. The repository pattern provides the abstraction without the overhead.

### Why Strategy pattern for matchers?
Each pass handles a distinct real-world failure mode. Adding a new matcher (e.g., a BBAN-normalisation pass for European transfers) means implementing one class and appending it to the engine's strategy list. No changes to the engine, the classifier, or the persistence layer.

### Why multi-pass instead of a single query?
A single SQL join would match greedily and miss the priority ordering. A reference+amount match from pass 3 should not consume a transaction that could have been exact-matched in pass 1. Removing matched IDs after each pass ensures the strictest applicable method always wins.

### Why Protocol interfaces for repositories?
The concrete repos are SQLite today. Swapping to PostgreSQL means writing `PostgresTransactionRepository` that satisfies the same Protocol — the orchestrator, engine, and classifier are completely unchanged. No base classes, no inheritance, no coupling.

---

## Quickstart

### 1. Install

```bash
git clone https://github.com/Sankartk/ledger-reconciler
cd ledger-reconciler
pip install -e ".[dev]"
```

### 2. Generate sample data

```bash
python scripts/generate_sample_data.py --account ACC-001 --days 30
# Writes: data/samples/ACC-001_internal_YYYYMMDD.csv
#         data/samples/ACC-001_external_YYYYMMDD.csv
```

Sample data includes deliberate imperfections:
- 70% exact matches
- 10% SWIFT-truncated references (pass 2)
- 8% timing shifts of 1-3 days (pass 3)
- 5% FX-rounded amounts within 1% (pass 4)
- 4% missing from external side (breaks)
- 3% duplicates

### 3. Run reconciliation

```bash
python -m ledger_reconciler reconcile \
  --account ACC-001 \
  --internal data/samples/ACC-001_internal_$(date +%Y%m%d).csv \
  --external data/samples/ACC-001_external_$(date +%Y%m%d).csv \
  --start 2026-02-07 \
  --end   2026-03-09
```

Output:
```
09:15:32  INFO     Starting reconciliation run #1 for account ACC-001
09:15:32  INFO     Parsed 360 transactions from ACC-001_internal_20260309.csv
09:15:32  INFO     Parsed 374 transactions from ACC-001_external_20260309.csv
09:15:32  INFO     Pass exact                matched  252 pairs | remaining int=108 ext=122
09:15:32  INFO     Pass amount_date          matched   36 pairs | remaining int=72  ext=86
09:15:32  INFO     Pass ref_amount           matched   29 pairs | remaining int=43  ext=57
09:15:32  INFO     Pass fuzzy_amount         matched   18 pairs | remaining int=25  ext=39
09:15:32  INFO     Classified 64 breaks
09:15:32  INFO     Run #1 complete — 335 matched, 64 breaks

Reconciliation complete — run #1
Open dashboard: streamlit run dashboard/app.py
```

### 4. Print break report

```bash
python -m ledger_reconciler report --account ACC-001
```

```
============================================================
  OPEN BREAK REPORT — ACC-001
============================================================
  Category                      Count    Total Amount  Max Age
  ---------------------------- ------  --------------  -------
  missing_external                 25      127,450.00       28d
  timing                           18       63,200.00        3d
  duplicate_external               12       44,100.00       15d
  amount_mismatch                   7       19,875.00        8d
  unresolved                        2        5,200.00        1d
============================================================
```

### 5. Open dashboard

```bash
streamlit run dashboard/app.py
```

Dashboard features:
- KPI row: total transactions, matched, open breaks, duplicates, match rate %
- Daily match rate trend chart
- Break category bar chart
- Match method breakdown table (with avg amount delta per method)
- Open breaks table with aging colour-coding and category filter
- Break aging heatmap by category (same-day / 1-3d / 4-7d / >7d)

---

## Running Tests

```bash
pytest                          # all tests
pytest tests/unit               # unit tests only (no DB required)
pytest tests/integration        # end-to-end with temp SQLite
pytest --cov=ledger_reconciler  # with coverage
```

Expected output:
```
tests/unit/test_matching_engine.py   ............   12 passed
tests/unit/test_parsers.py           .......         7 passed
tests/integration/test_reconciliation.py  ..        2 passed
```

---

## Extending the Engine

### Add a new feed format

```python
# src/ledger_reconciler/ingestion/parsers.py
class MT940FeedParser:
    def parse(self, source, account_id, side) -> list[Transaction]:
        # parse SWIFT MT940 :61: and :86: fields
        ...
```

Register it in `IngestionService._PARSERS[".mt940"] = MT940FeedParser()`. Done.

### Add a new matching strategy

```python
# src/ledger_reconciler/matching/engine.py
class IBANNormalisationStrategy:
    method = MatchMethod.IBAN_NORM
    def match(self, internals, externals) -> list[MatchResult]:
        # strip spaces from IBAN references and try again
        ...
```

Append to `ReconciliationEngine._strategies`. No other changes.

### Swap to PostgreSQL

```python
# src/ledger_reconciler/repository/pg_repos.py
class PostgresTransactionRepository:
    # Same interface as SQLiteTransactionRepository
    # Change AUTOINCREMENT → SERIAL, adjust ON CONFLICT syntax
    ...
```

Pass the Postgres repo into the orchestrator. The engine, classifier, and dashboard are unchanged.

---

## Tech Stack

| Layer | Technology | Why |
|-------|-----------|-----|
| Language | Python 3.11 | `match` statement, `Self` type, `tomllib` stdlib |
| Database | SQLite (dev) / PostgreSQL (prod) | Zero-config local dev; enterprise-grade prod |
| SQL patterns | CTEs, window functions, ON CONFLICT | Expressive analytics without ORM overhead |
| Parsing | stdlib `csv`, `json` | No external dependencies for core logic |
| Dashboard | Streamlit + Pandas | Rapid ops tooling; no frontend dev required |
| Testing | pytest | Industry standard; clean fixture model |
| Packaging | pyproject.toml + setuptools | PEP 517 compliant |
| Architecture | Repository + Strategy + Protocol | SOLID; each concern independently testable and swappable |

---

## Author

**Sankar Kalyanakumar** — Software & Data Engineer  
[github.com/Sankartk](https://github.com/Sankartk) · [linkedin.com/in/sankartk11](https://linkedin.com/in/sankartk11) · karthicks399@gmail.com
