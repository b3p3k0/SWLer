import pytest

from swler.catalog.db import ensure_transaction, transaction

_TABLES = {
    "stations",
    "channels",
    "schedules",
    "tags",
    "station_tags",
    "sync_runs",
    "schema_migrations",
    "app_meta",
    "scan_sets",
    "scan_set_channels",
}


def test_empty_db_schema_and_pragmas(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert _TABLES <= tables
    assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 3
    # Card 6 added the hidden count column to sync_runs.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sync_runs)")}
    assert "hidden" in columns
    for table in _TABLES:
        assert conn.execute(f"SELECT COUNT(*) FROM {table} ").fetchone()[0] >= 0


def test_transaction_commit(conn):
    with transaction(conn):
        conn.execute("INSERT INTO tags (name, created_at) VALUES ('x', 't')")
    assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 1


def test_transaction_rollback(conn):
    with pytest.raises(RuntimeError), transaction(conn):
        conn.execute("INSERT INTO tags (name, created_at) VALUES ('x', 't')")
        raise RuntimeError("boom")
    assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0


def test_nested_transaction_rejected(conn):
    with transaction(conn):
        with pytest.raises(RuntimeError):
            with transaction(conn):
                pass


def test_connection_reusable_after_commit(conn):
    with transaction(conn):
        conn.execute("INSERT INTO tags (name, created_at) VALUES ('a', 't')")
    with transaction(conn):
        conn.execute("INSERT INTO tags (name, created_at) VALUES ('b', 't')")
    assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 2


def test_ensure_transaction_standalone_is_atomic(conn):
    with pytest.raises(RuntimeError), ensure_transaction(conn):
        conn.execute("INSERT INTO tags (name, created_at) VALUES ('x', 't')")
        raise RuntimeError("boom")
    assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0
    assert not conn.in_transaction  # committed/rolled back, not left open


def test_ensure_transaction_joins_outer_and_rolls_back_together(conn):
    with pytest.raises(RuntimeError), transaction(conn):
        conn.execute("INSERT INTO tags (name, created_at) VALUES ('a', 't')")
        with ensure_transaction(conn):  # joins, does not nest
            conn.execute("INSERT INTO tags (name, created_at) VALUES ('b', 't')")
        raise RuntimeError("boom")  # outer failure rolls back the joined work
    assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 0
