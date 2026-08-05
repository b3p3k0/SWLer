"""Shared repository base and row mappers."""

from __future__ import annotations

import json
import sqlite3

from swler.catalog.models import Channel, ScanSet, Schedule, Station, SyncRun, Tag


class Repository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn


def to_station(row: sqlite3.Row) -> Station:
    return Station(
        id=int(row["id"]),
        name=str(row["name"]),
        country=row["country"],
        source=str(row["source"]),
        source_key=row["source_key"],
        source_url=row["source_url"],
        detached=bool(row["detached"]),
        hidden=bool(row["hidden"]),
        notes=str(row["notes"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def to_channel(row: sqlite3.Row) -> Channel:
    return Channel(
        id=int(row["id"]),
        station_id=int(row["station_id"]),
        label=row["label"],
        frequency_hz=int(row["frequency_hz"]),
        mode=str(row["mode"]),
        passband_hz=row["passband_hz"],
        hidden=bool(row["hidden"]),
        source_key=row["source_key"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def to_schedule(row: sqlite3.Row) -> Schedule:
    return Schedule(
        id=int(row["id"]),
        channel_id=int(row["channel_id"]),
        days_mask=int(row["days_mask"]),
        start_min=int(row["start_min"]),
        end_min=int(row["end_min"]),
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        season_code=row["season_code"],
        hidden=bool(row["hidden"]),
        source_key=row["source_key"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def to_tag(row: sqlite3.Row) -> Tag:
    return Tag(id=int(row["id"]), name=str(row["name"]), created_at=str(row["created_at"]))


def to_sync_run(row: sqlite3.Row) -> SyncRun:
    return SyncRun(
        id=int(row["id"]),
        source=str(row["source"]),
        season=row["season"],
        started_at=str(row["started_at"]),
        finished_at=row["finished_at"],
        status=str(row["status"]),
        added=int(row["added"]),
        updated=int(row["updated"]),
        hidden=int(row["hidden"]),
        skipped=int(row["skipped"]),
        message=str(row["message"]),
    )


def to_scan_set(row: sqlite3.Row) -> ScanSet:
    raw_tags = row["tags"]
    return ScanSet(
        id=int(row["id"]),
        name=str(row["name"]),
        dwell_seconds=int(row["dwell_seconds"]),
        loop=bool(row["loop"]),
        kind=str(row["kind"]),
        tags=tuple(json.loads(raw_tags)) if raw_tags is not None else (),
        include_watch=bool(row["include_watch"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )
