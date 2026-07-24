"""Idempotent catalog content upgrades from bundled JSON resources.

No network is ever involved. Each station/channel/schedule is inserted by its
source key, so a fresh, older, or partially-seeded database converges without
duplicates. Existing identity fields and children are never rewritten; only
empty station notes receive newly bundled explanatory copy. The Priyom
resource is optional: if the CC BY-NC-SA data file has been removed for
redistribution, the rest of the catalog still seeds.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from swler.catalog.db import transaction, utcnow_iso
from swler.catalog.resources import optional_json, read_json
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)

_LEGACY_SEED_VERSION = "1"
_CONTENT_VERSION = 2
_RESOURCES = (
    ("seed_eibi.json", "eibi", True),
    ("seed_hfu.json", "user", True),
    ("seed_priyom.json", "priyom", False),  # optional CC BY-NC-SA data
)


def apply_seed(conn: sqlite3.Connection) -> bool:
    """Apply the current bundled content version transactionally.

    ``seed_version`` is retained as the historical v1 first-run marker.
    ``content_version`` advances independently without a schema migration.
    """
    row = conn.execute(
        "SELECT value FROM app_meta WHERE key = 'content_version'"
    ).fetchone()
    if (
        row is not None
        and _parse_content_version(str(row["value"])) >= _CONTENT_VERSION
    ):
        return False
    with transaction(conn):
        for filename, source, required in _RESOURCES:
            data = read_json(filename) if required else optional_json(filename)
            if data is None:
                continue  # optional Priyom data removed — seed everything else
            for station in data["stations"]:
                _seed_station(conn, station, source)
        conn.execute(
            "INSERT OR IGNORE INTO app_meta (key, value) VALUES ('seed_version', ?)",
            (_LEGACY_SEED_VERSION,),
        )
        conn.execute(
            "INSERT INTO app_meta (key, value) VALUES ('content_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(_CONTENT_VERSION),),
        )
    return True


def _parse_content_version(value: str) -> int:
    try:
        version = int(value)
    except ValueError as exc:
        raise RuntimeError("invalid catalog content_version marker") from exc
    if version < 0:
        raise RuntimeError("invalid catalog content_version marker")
    return version


def _seed_station(conn: sqlite3.Connection, spec: dict[str, Any], source: str) -> None:
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    schedules = ScheduleRepository(conn)
    tags = TagRepository(conn)

    key = str(spec["key"])
    bundled_notes = str(spec.get("notes", ""))
    existing = stations.get_by_source_key(source, key)
    if existing is None:
        now = utcnow_iso()
        cur = conn.execute(
            "INSERT INTO stations (name, country, source, source_key, source_url, "
            "notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                spec["name"],
                spec.get("country"),
                source,
                key,
                spec.get("source_url"),
                bundled_notes,
                now,
                now,
            ),
        )
        station_id = int(cur.lastrowid or 0)
    else:
        station_id = existing.id
        if existing.detached:
            return
        if existing.notes == "" and bundled_notes:
            conn.execute(
                "UPDATE stations SET notes = ?, updated_at = ? WHERE id = ?",
                (bundled_notes, utcnow_iso(), station_id),
            )
    for tag_name in spec.get("tags", []):
        tag = tags.get_or_create(str(tag_name))
        tags.add_association(station_id, tag.id, source)
    for channel in spec["channels"]:
        _seed_channel(channels, schedules, station_id, channel)


def _seed_channel(
    channels: ChannelRepository,
    schedules: ScheduleRepository,
    station_id: int,
    spec: dict[str, Any],
) -> None:
    hz = int(spec["hz"])
    mode = str(spec["mode"])
    channel_key = f"{hz}:{mode}"
    channel_id = None
    for channel in channels.list_for_station(station_id, include_hidden=True):
        if channel.source_key == channel_key:
            channel_id = channel.id
            break
    if channel_id is None:
        created = channels.add(
            station_id, hz, mode, label=spec.get("label"), source_key=channel_key
        )
        channel_id = created.id
    for schedule in spec.get("schedules", []):
        _seed_schedule(schedules, channel_id, schedule)


def _seed_schedule(
    schedules: ScheduleRepository, channel_id: int, spec: dict[str, Any]
) -> None:
    schedule_key = (
        f"{spec['time']}|{spec['days_token']}|{spec.get('valid_from')}"
        f"|{spec.get('valid_to')}"
    )
    if schedules.get_by_source_key(channel_id, schedule_key) is not None:
        return
    schedules.add(
        channel_id,
        int(spec["days_mask"]),
        int(spec["start_min"]),
        int(spec["end_min"]),
        valid_from=spec.get("valid_from"),
        valid_to=spec.get("valid_to"),
        source_key=schedule_key,
    )
