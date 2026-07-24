"""Shared station serialization for the read and management APIs.

The Card 4 Listen projection is the subset of these keys it already used; every
Card 5 field is additive, so existing clients keep working. ``on_air`` is always
evaluated from visible (non-hidden) schedules, regardless of ``include_hidden``.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import cast

from swler.catalog.models import Channel, Schedule, Station
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    TagRepository,
)
from swler.catalog.schedule import is_active, next_occurrence


def serialize_station(
    conn: sqlite3.Connection,
    station: Station,
    now: datetime,
    *,
    include_hidden: bool,
) -> dict[str, object]:
    channels = ChannelRepository(conn)
    schedules = ScheduleRepository(conn)
    tags = TagRepository(conn)
    channel_dicts = [
        _channel_dict(
            channel,
            schedules.list_for_channel(channel.id, include_hidden=include_hidden),
            now,
        )
        for channel in channels.list_for_station(
            station.id, include_hidden=include_hidden
        )
    ]
    return {
        "id": station.id,
        "name": station.name,
        "country": station.country,
        "source": station.source,
        "detached": station.detached,
        "hidden": station.hidden,
        "notes": station.notes,
        "tags": [tag.name for tag in tags.tags_for_station(station.id)],
        "user_tags": tags.user_tag_names(station.id),
        "source_tags": tags.source_tag_names(station.id),
        "channels": channel_dicts,
    }


def aggregate_on_air(channels: list[dict[str, object]]) -> str:
    """Station-level tri-state over visible channels: yes | no | unknown."""
    values = [c["on_air"] for c in channels if not c["hidden"]]
    if any(value is True for value in values):
        return "yes"
    if any(value is False for value in values):
        return "no"
    return "unknown"


def station_matches(
    station: dict[str, object], *, q: str = "", tag: str | None = None
) -> bool:
    """Match the same station-level fields used by the Listen directory."""
    tags = cast("list[str]", station["tags"])
    channels = cast("list[dict[str, object]]", station["channels"])
    if tag is not None and tag not in tags:
        return False
    needle = q.strip().casefold()
    if not needle:
        return True
    haystack: list[str] = [
        str(station["name"]),
        str(station["country"] or ""),
        str(station["notes"]),
        *tags,
    ]
    for channel in channels:
        haystack.append(str(channel["label"] or ""))
        hz = int(cast("int", channel["frequency_hz"]))
        haystack.extend((f"{hz / 1e6:.3f}", str(hz)))
    return any(needle in field.casefold() for field in haystack)


def _channel_dict(
    channel: Channel, schedules: list[Schedule], now: datetime
) -> dict[str, object]:
    visible = [schedule for schedule in schedules if not schedule.hidden]
    schedule_state, next_on_air_at = _channel_schedule_state(visible, now)
    on_air: bool | None
    if schedule_state == "on_air":
        on_air = True
    elif schedule_state == "watch":
        on_air = None
    else:
        on_air = False
    return {
        "id": channel.id,
        "frequency_hz": channel.frequency_hz,
        "mode": channel.mode,
        "passband_hz": channel.effective_passband_hz,
        "label": channel.label,
        "hidden": channel.hidden,
        "user_added": channel.source_key is None,
        "on_air": on_air,
        "schedule_state": schedule_state,
        "next_on_air_at": next_on_air_at,
        "schedules": [_schedule_dict(schedule) for schedule in schedules],
    }


def _channel_schedule_state(
    schedules: list[Schedule], now: datetime
) -> tuple[str, str | None]:
    """Return state and earliest upcoming UTC start for visible schedules."""
    if not schedules:
        return "watch", None
    if any(is_active(schedule, now) for schedule in schedules):
        return "on_air", None

    upcoming = [
        occurrence
        for schedule in schedules
        if (occurrence := next_occurrence(schedule, now)) is not None
    ]
    if not upcoming:
        return "inactive", None
    earliest = min(upcoming)
    return "up_next", earliest.strftime("%Y-%m-%dT%H:%M:%SZ")


def _schedule_dict(schedule: Schedule) -> dict[str, object]:
    return {
        "id": schedule.id,
        "days_mask": schedule.days_mask,
        "start_min": schedule.start_min,
        "end_min": schedule.end_min,
        "valid_from": schedule.valid_from,
        "valid_to": schedule.valid_to,
        "hidden": schedule.hidden,
        "user_added": schedule.source_key is None,
    }
