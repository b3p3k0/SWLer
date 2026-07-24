import sqlite3
from contextlib import closing

import pytest

from swler.catalog import migrations
from swler.catalog.migrations import (
    Migration,
    backup_database,
    current_version,
    migrate,
)


def test_fresh_init_at_latest_version(conn):
    assert current_version(conn) == migrations.MIGRATIONS[-1].version
    tables = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert {"scan_sets", "scan_set_channels"} <= tables


def test_backup_before_migration(db, monkeypatch):
    current = migrations.MIGRATIONS[-1].version
    nxt = current + 1
    with closing(db.connect()) as seed:
        seed.execute("INSERT INTO tags (name, created_at) VALUES ('seed', 't')")

    def add_table(c):
        c.execute("CREATE TABLE extra (id INTEGER PRIMARY KEY)")

    monkeypatch.setattr(
        migrations, "MIGRATIONS", migrations.MIGRATIONS + (Migration(nxt, add_table),)
    )
    with closing(db.connect()) as conn:
        migrate(conn, db.path)
        assert current_version(conn) == nxt

    backups = list(db.path.parent.glob(db.path.name + ".bak-*"))
    assert len(backups) == 1
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute("PRAGMA user_version").fetchone()[0] == current
        assert backup.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 1
        missing = backup.execute(
            "SELECT name FROM sqlite_master WHERE name = 'extra'"
        ).fetchone()
        assert missing is None


def test_backup_collision_does_not_overwrite(db):
    with closing(db.connect()) as conn:
        first = backup_database(conn, db.path)
        second = backup_database(conn, db.path)
    assert first != second
    assert first.exists()
    assert second.exists()


def test_rollback_on_failed_migration(db, monkeypatch):
    current = migrations.MIGRATIONS[-1].version
    with closing(db.connect()) as seed:
        seed.execute("INSERT INTO tags (name, created_at) VALUES ('keep', 't')")

    def failing(c):
        c.execute("CREATE TABLE broken (id INTEGER PRIMARY KEY)")
        raise RuntimeError("boom")

    monkeypatch.setattr(
        migrations,
        "MIGRATIONS",
        migrations.MIGRATIONS + (Migration(current + 1, failing),),
    )
    with closing(db.connect()) as conn:
        with pytest.raises(RuntimeError):
            migrate(conn, db.path)
        assert current_version(conn) == current
        assert conn.execute("PRAGMA user_version").fetchone()[0] == current
        assert (
            conn.execute("SELECT name FROM sqlite_master WHERE name = 'broken'").fetchone()
            is None
        )
        assert conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 1
