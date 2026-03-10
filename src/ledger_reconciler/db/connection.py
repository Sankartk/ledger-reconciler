"""
Database connection management.

Uses a single SQLite connection in WAL mode for local/dev.
Swap the factory for psycopg2 / asyncpg for production Postgres.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from ledger_reconciler.db.schema import ALL_STATEMENTS


_LOCAL = threading.local()


def _get_connection(db_path: str) -> sqlite3.Connection:
    """Return a thread-local connection keyed by db_path, creating one if needed."""
    if not hasattr(_LOCAL, "conns"):
        _LOCAL.conns: dict[str, sqlite3.Connection] = {}
    if db_path not in _LOCAL.conns:
        conn = sqlite3.connect(db_path, detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        _LOCAL.conns[db_path] = conn
    return _LOCAL.conns[db_path]


@contextmanager
def get_db(db_path: str = "reconciler.db") -> Generator[sqlite3.Connection, None, None]:
    """
    Context manager that yields a connection and commits on clean exit.
    Rolls back and re-raises on any exception.
    """
    conn = _get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db(db_path: str = "reconciler.db") -> None:
    """Create all tables and indexes. Idempotent."""
    with get_db(db_path) as conn:
        for stmt in ALL_STATEMENTS:
            conn.execute(stmt)
