"""Resolve immutable scan queues from current catalog data."""

from __future__ import annotations

import sqlite3
from collections import deque
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import cast

from swler.catalog.repositories import ScanSetRepository, StationRepository
from swler.catalog.view import serialize_station, station_matches

MAX_SCAN_CHANNELS = 500


@dataclass(frozen=True, slots=True)
class ScanChannel:
    channel_id: int
    station_id: int
    station_name: str
    frequency_hz: int
    mode: str
    passband_hz: int
    label: str | None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def build_quick_queue(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    q: str = "",
    tag: str | None = None,
    include_watch: bool = False,
) -> list[ScanChannel]:
    return _build_live_queue(
        conn,
        now,
        lambda data: station_matches(data, q=q, tag=tag),
        include_watch,
    )


def build_category_queue(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    tags: Collection[str],
    include_watch: bool = True,
) -> list[ScanChannel]:
    """A live queue over stations carrying any of the requested tags."""
    wanted = set(tags)

    def matches(data: dict[str, object]) -> bool:
        return not wanted.isdisjoint(cast("list[str]", data["tags"]))

    return _build_live_queue(conn, now, matches, include_watch)


def _build_live_queue(
    conn: sqlite3.Connection,
    now: datetime | None,
    matches: Callable[[dict[str, object]], bool],
    include_watch: bool,
) -> list[ScanChannel]:
    instant = datetime.now(UTC) if now is None else now
    by_station: list[list[ScanChannel]] = []
    for station in StationRepository(conn).list_all():
        data = serialize_station(conn, station, instant, include_hidden=False)
        if not matches(data):
            continue
        channels = cast("list[dict[str, object]]", data["channels"])
        eligible = [
            _scan_channel(station.id, station.name, channel)
            for channel in channels
            if channel["schedule_state"] == "on_air"
            or (include_watch and channel["schedule_state"] == "watch")
        ]
        if eligible:
            eligible.sort(key=lambda item: (item.frequency_hz, item.mode, item.channel_id))
            by_station.append(eligible)
    return _round_robin(by_station)[:MAX_SCAN_CHANNELS]


def build_saved_queue(
    conn: sqlite3.Connection, scan_set_id: int, *, now: datetime | None = None
) -> list[ScanChannel]:
    repo = ScanSetRepository(conn)
    scan_set = repo.get(scan_set_id)
    if scan_set is None:
        raise LookupError(f"scan set {scan_set_id} not found")
    if scan_set.kind == "category":
        return build_category_queue(
            conn,
            now=now,
            tags=scan_set.tags,
            include_watch=scan_set.include_watch,
        )
    ids = repo.channel_ids(scan_set_id)
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        "SELECT c.id AS channel_id, c.frequency_hz, c.mode, c.passband_hz, "
        "c.label, c.hidden AS channel_hidden, s.id AS station_id, "
        "s.name AS station_name, s.hidden AS station_hidden "
        "FROM channels c JOIN stations s ON s.id = c.station_id "
        f"WHERE c.id IN ({placeholders})",
        ids,
    ).fetchall()
    resolved = {
        int(row["channel_id"]): ScanChannel(
            channel_id=int(row["channel_id"]),
            station_id=int(row["station_id"]),
            station_name=str(row["station_name"]),
            frequency_hz=int(row["frequency_hz"]),
            mode=str(row["mode"]),
            passband_hz=int(
                row["passband_hz"]
                if row["passband_hz"] is not None
                else _default_passband(str(row["mode"]))
            ),
            label=row["label"],
        )
        for row in rows
        if not bool(row["channel_hidden"]) and not bool(row["station_hidden"])
    }
    return [resolved[channel_id] for channel_id in ids if channel_id in resolved][
        :MAX_SCAN_CHANNELS
    ]


def round_robin_channels(channels: list[ScanChannel]) -> list[ScanChannel]:
    grouped: dict[int, list[ScanChannel]] = {}
    names: dict[int, str] = {}
    for channel in channels:
        grouped.setdefault(channel.station_id, []).append(channel)
        names[channel.station_id] = channel.station_name
    groups = [
        sorted(grouped[station_id], key=lambda item: (item.frequency_hz, item.mode))
        for station_id in sorted(
            grouped, key=lambda item: (names[item].casefold(), item)
        )
    ]
    return _round_robin(groups)


def _round_robin(groups: list[list[ScanChannel]]) -> list[ScanChannel]:
    queues = [deque(group) for group in groups]
    result: list[ScanChannel] = []
    while queues:
        remaining: list[deque[ScanChannel]] = []
        for queue in queues:
            result.append(queue.popleft())
            if queue:
                remaining.append(queue)
        queues = remaining
    return result


def _scan_channel(
    station_id: int, station_name: str, channel: dict[str, object]
) -> ScanChannel:
    mode = str(channel["mode"])
    return ScanChannel(
        channel_id=int(cast("int", channel["id"])),
        station_id=station_id,
        station_name=station_name,
        frequency_hz=int(cast("int", channel["frequency_hz"])),
        mode=mode,
        passband_hz=int(cast("int", channel["passband_hz"])),
        label=cast("str | None", channel["label"]),
    )


def _default_passband(mode: str) -> int:
    from swler.catalog.models import MODE_PASSBAND_HZ

    return MODE_PASSBAND_HZ[mode]
