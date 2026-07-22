"""First-run idempotent catalog seeding from bundled JSON resources.

No network is ever involved. Each station/channel/schedule is inserted by its
source key, so an already-seeded (or partially-seeded) database converges
without duplicates. The Priyom resource is optional: if the CC BY-NC-SA data
file has been removed for redistribution, the rest of the catalog still seeds.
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

_SEED_VERSION = "1"
_RESOURCES = (
    ("seed_eibi.json", "eibi", True),
    ("seed_project.json", "user", True),
    ("seed_priyom.json", "priyom", False),  # optional CC BY-NC-SA data
)


def apply_seed(conn: sqlite3.Connection) -> bool:
    """Seed the catalog once. Returns True if seeding ran, False if already done."""
    row = conn.execute(
        "SELECT value FROM app_meta WHERE key = 'seed_version'"
    ).fetchone()
    if row is not None:
        return False
    with transaction(conn):
        for filename, source, required in _RESOURCES:
            data = read_json(filename) if required else optional_json(filename)
            if data is None:
                continue  # optional Priyom data removed — seed everything else
            for station in data["stations"]:
                _seed_station(conn, station, source)
        conn.execute(
            "INSERT INTO app_meta (key, value) VALUES ('seed_version', ?)",
            (_SEED_VERSION,),
        )
    return True


def _seed_station(conn: sqlite3.Connection, spec: dict[str, Any], source: str) -> None:
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    schedules = ScheduleRepository(conn)
    tags = TagRepository(conn)

    key = str(spec["key"])
    existing = stations.get_by_source_key(source, key)
    if existing is None:
        now = utcnow_iso()
        cur = conn.execute(
            "INSERT INTO stations (name, country, source, source_key, source_url, "
            "notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, '', ?, ?)",
            (spec["name"], spec.get("country"), source, key, spec.get("source_url"),
             now, now),
        )
        station_id = int(cur.lastrowid or 0)
    else:
        station_id = existing.id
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
