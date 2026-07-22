"""Connection management, transactions, and database initialization.

Connections run in SQLite autocommit mode; the ``transaction`` context manager
is the only thing that opens an explicit transaction, via ``BEGIN IMMEDIATE``.
Nesting is rejected rather than silently emulated with savepoints.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from swler.config import Settings, resolve_db_path


def utcnow_iso() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.autocommit = True
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    if conn.in_transaction:
        raise RuntimeError("nested transaction is not supported")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


@contextmanager
def ensure_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run in a transaction, joining an already-open one if present.

    A standalone caller gets the same atomic ``BEGIN IMMEDIATE`` contract as
    ``transaction``. When a caller already owns a transaction, this joins it as
    a pass-through so a multi-statement repository method stays part of the
    caller's single atomic unit — without the nesting that ``transaction``
    rejects.
    """
    if conn.in_transaction:
        yield conn
        return
    with transaction(conn):
        yield conn


class Database:
    """Handle to an initialized database file. Opens a fresh connection per use."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        return connect(self.path)


def initialize_database(settings: Settings) -> Database:
    """Resolve the DB path, create the parent directory, and run migrations."""
    from swler.catalog.migrations import migrate

    path = resolve_db_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        migrate(conn, path)
    finally:
        conn.close()
    return Database(path)
