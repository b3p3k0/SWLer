"""Schema migrations.

The ``schema_migrations`` table is the authoritative version record;
``PRAGMA user_version`` mirrors it for quick inspection. Each migration runs in
its own transaction, so a later failure never undoes an earlier committed step.
An existing populated database is snapshotted before it is upgraded.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from swler.catalog.db import transaction, utcnow_iso


@dataclass(frozen=True)
class Migration:
    version: int
    apply: Callable[[sqlite3.Connection], None]


_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE stations (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        country TEXT,
        source TEXT NOT NULL CHECK (source IN ('user', 'eibi', 'priyom')),
        source_key TEXT,
        source_url TEXT,
        detached INTEGER NOT NULL DEFAULT 0 CHECK (detached IN (0, 1)),
        hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX ix_stations_source_key
        ON stations (source, source_key)
        WHERE source_key IS NOT NULL
    """,
    """
    CREATE TABLE channels (
        id INTEGER PRIMARY KEY,
        station_id INTEGER NOT NULL REFERENCES stations (id) ON DELETE CASCADE,
        label TEXT,
        frequency_hz INTEGER NOT NULL
            CHECK (frequency_hz BETWEEN 100000 AND 30000000),
        mode TEXT NOT NULL CHECK (mode IN ('AM', 'USB', 'LSB', 'CW')),
        passband_hz INTEGER CHECK (passband_hz IS NULL OR passband_hz > 0),
        hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
        source_key TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX ix_channels_station ON channels (station_id)",
    "CREATE INDEX ix_channels_frequency ON channels (frequency_hz)",
    """
    CREATE UNIQUE INDEX ix_channels_source_key
        ON channels (station_id, source_key)
        WHERE source_key IS NOT NULL
    """,
    """
    CREATE TABLE schedules (
        id INTEGER PRIMARY KEY,
        channel_id INTEGER NOT NULL REFERENCES channels (id) ON DELETE CASCADE,
        days_mask INTEGER NOT NULL CHECK (days_mask BETWEEN 1 AND 127),
        start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
        end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
        valid_from TEXT,
        valid_to TEXT,
        season_code TEXT,
        hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
        source_key TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (start_min <> end_min)
    )
    """,
    "CREATE INDEX ix_schedules_channel ON schedules (channel_id)",
    """
    CREATE UNIQUE INDEX ix_schedules_source_key
        ON schedules (channel_id, source_key)
        WHERE source_key IS NOT NULL
    """,
    """
    CREATE TABLE tags (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE station_tags (
        station_id INTEGER NOT NULL REFERENCES stations (id) ON DELETE CASCADE,
        tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
        source TEXT NOT NULL CHECK (source IN ('user', 'eibi', 'priyom')),
        PRIMARY KEY (station_id, tag_id, source)
    )
    """,
    """
    CREATE TABLE sync_runs (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL CHECK (source IN ('eibi', 'priyom')),
        season TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL DEFAULT 'running'
            CHECK (status IN ('running', 'success', 'failed')),
        added INTEGER NOT NULL DEFAULT 0,
        updated INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0,
        message TEXT NOT NULL DEFAULT ''
    )
    """,
)


def _apply_v1(conn: sqlite3.Connection) -> None:
    for statement in _V1_STATEMENTS:
        conn.execute(statement)


def _apply_v2(conn: sqlite3.Connection) -> None:
    """Card 6: seed marker storage and an explicit hidden count on sync runs."""
    conn.execute(
        "CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    conn.execute(
        "ALTER TABLE sync_runs ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0"
    )


def _apply_v3(conn: sqlite3.Connection) -> None:
    """v1.3: server-shared named scan sets with explicit ordered channels."""
    conn.execute(
        """
        CREATE TABLE scan_sets (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL COLLATE NOCASE UNIQUE
                CHECK (length(trim(name)) BETWEEN 1 AND 80),
            dwell_seconds INTEGER NOT NULL DEFAULT 15
                CHECK (dwell_seconds BETWEEN 15 AND 60),
            loop INTEGER NOT NULL DEFAULT 1 CHECK (loop IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE scan_set_channels (
            scan_set_id INTEGER NOT NULL
                REFERENCES scan_sets (id) ON DELETE CASCADE,
            channel_id INTEGER NOT NULL
                REFERENCES channels (id) ON DELETE CASCADE,
            position INTEGER NOT NULL CHECK (position >= 0),
            PRIMARY KEY (scan_set_id, channel_id),
            UNIQUE (scan_set_id, position)
        )
        """
    )
    conn.execute(
        "CREATE INDEX ix_scan_set_channels_channel "
        "ON scan_set_channels (channel_id)"
    )


def _apply_v4(conn: sqlite3.Connection) -> None:
    """Preset recipes: a scan set may hold a category recipe instead of
    explicit channels."""
    conn.execute(
        "ALTER TABLE scan_sets ADD COLUMN kind TEXT NOT NULL "
        "DEFAULT 'channels' CHECK (kind IN ('channels', 'category'))"
    )
    conn.execute("ALTER TABLE scan_sets ADD COLUMN tags TEXT")
    conn.execute(
        "ALTER TABLE scan_sets ADD COLUMN include_watch INTEGER NOT NULL "
        "DEFAULT 1 CHECK (include_watch IN (0, 1))"
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, _apply_v1),
    Migration(2, _apply_v2),
    Migration(3, _apply_v3),
    Migration(4, _apply_v4),
)


def current_version(conn: sqlite3.Connection) -> int:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if exists is None:
        return 0
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0])


def backup_database(conn: sqlite3.Connection, db_path: Path) -> Path:
    """Snapshot ``db_path`` to a timestamped ``.bak-*`` file without overwriting."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    candidate = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = db_path.with_name(f"{db_path.name}.bak-{stamp}-{counter}")
        counter += 1
    dest = sqlite3.connect(str(candidate))
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return candidate


def migrate(conn: sqlite3.Connection, db_path: Path) -> None:
    current = current_version(conn)
    target = MIGRATIONS[-1].version
    if current >= target:
        return
    if current > 0:
        backup_database(conn, db_path)
    for migration in MIGRATIONS:
        if migration.version <= current:
            continue
        with transaction(conn):
            migration.apply(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (migration.version, utcnow_iso()),
            )
            conn.execute(f"PRAGMA user_version = {migration.version}")
