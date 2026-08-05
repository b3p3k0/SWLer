from datetime import UTC, datetime

import pytest

from swler.catalog.models import DAILY_MASK
from swler.catalog.repositories import (
    ChannelRepository,
    ScanSetRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)
from swler.scan.queue import (
    build_category_queue,
    build_quick_queue,
    build_saved_queue,
)


NOW = datetime(2026, 7, 24, 12, 0, tzinfo=UTC)


def _station(conn, name, frequencies, *, tag=None, scheduled=False):
    station = StationRepository(conn).create(name, "user", country="US")
    channels = [
        ChannelRepository(conn).add(
            station.id,
            frequency,
            "AM",
            label=f"{name} {index}",
            passband_hz=9000 if index == 0 else None,
        )
        for index, frequency in enumerate(frequencies)
    ]
    if tag is not None:
        tags = TagRepository(conn)
        tags.add_association(station.id, tags.get_or_create(tag).id, "user")
    if scheduled:
        schedules = ScheduleRepository(conn)
        for channel in channels:
            schedules.add(channel.id, DAILY_MASK, 11 * 60, 13 * 60)
    return station, channels


def test_quick_queue_is_on_air_only_and_round_robins_stations(conn):
    _, alpha = _station(
        conn, "Alpha", [7_200_000, 5_000_000], tag="International", scheduled=True
    )
    _, bravo = _station(
        conn, "Bravo", [9_000_000, 6_000_000], tag="International", scheduled=True
    )
    _station(conn, "Watch only", [6_925_000], tag="Pirates")

    queue = build_quick_queue(conn, now=NOW)

    assert [item.channel_id for item in queue] == [
        alpha[1].id,
        bravo[1].id,
        alpha[0].id,
        bravo[0].id,
    ]
    assert queue[0].passband_hz == 6000
    assert queue[2].passband_hz == 9000


def test_quick_queue_optionally_includes_watch_and_reuses_directory_filters(conn):
    _station(conn, "Scheduled", [7_200_000], tag="International", scheduled=True)
    _, watch = _station(conn, "Night Owl", [6_925_000], tag="Pirates")

    assert build_quick_queue(conn, now=NOW, tag="Pirates") == []
    result = build_quick_queue(
        conn,
        now=NOW,
        q="6.925",
        tag="Pirates",
        include_watch=True,
    )

    assert [item.channel_id for item in result] == [watch[0].id]


def test_category_queue_unions_tags_and_includes_watch_by_default(conn):
    _, alpha = _station(
        conn, "Alpha", [7_200_000], tag="International", scheduled=True
    )
    _, pirate = _station(conn, "Night Owl", [6_925_000], tag="Pirates")
    _station(conn, "Untagged", [5_000_000], scheduled=True)

    result = build_category_queue(
        conn, now=NOW, tags=["International", "Pirates"]
    )
    assert [item.channel_id for item in result] == [alpha[0].id, pirate[0].id]

    on_air_only = build_category_queue(
        conn,
        now=NOW,
        tags=["International", "Pirates"],
        include_watch=False,
    )
    assert [item.channel_id for item in on_air_only] == [alpha[0].id]
    assert build_category_queue(conn, now=NOW, tags=["Music"]) == []


def test_quick_queue_skips_hidden_station_channel_and_inactive_schedule(conn):
    station, channels = _station(
        conn, "Mostly hidden", [5_000_000, 6_000_000], scheduled=True
    )
    ChannelRepository(conn).set_hidden(channels[0].id, True)
    assert [item.channel_id for item in build_quick_queue(conn, now=NOW)] == [
        channels[1].id
    ]
    StationRepository(conn).set_hidden(station.id, True)
    assert build_quick_queue(conn, now=NOW) == []

    _, inactive = _station(conn, "Expired", [8_000_000])
    ScheduleRepository(conn).add(
        inactive[0].id,
        DAILY_MASK,
        11 * 60,
        13 * 60,
        valid_to="2026-07-23",
    )
    assert build_quick_queue(conn, now=NOW) == []


def test_saved_queue_preserves_explicit_order_and_skips_hidden_members(conn):
    first_station, first = _station(conn, "First", [5_000_000, 6_000_000])
    _, second = _station(conn, "Second", [7_000_000])
    scan_set = ScanSetRepository(conn).create(
        "Mixed",
        channel_ids=[second[0].id, first[1].id, first[0].id],
    )

    ChannelRepository(conn).set_hidden(first[1].id, True)
    result = build_saved_queue(conn, scan_set.id)
    assert [item.channel_id for item in result] == [second[0].id, first[0].id]

    StationRepository(conn).set_hidden(first_station.id, True)
    assert [item.channel_id for item in build_saved_queue(conn, scan_set.id)] == [
        second[0].id
    ]


def test_saved_recipe_set_resolves_live_category_queue(conn):
    _, alpha = _station(
        conn, "Alpha", [7_200_000], tag="International", scheduled=True
    )
    _, pirate = _station(conn, "Night Owl", [6_925_000], tag="Pirates")
    recipe = ScanSetRepository(conn).create(
        "Live mix", kind="category", tags=["International", "Pirates"]
    )
    assert [
        item.channel_id for item in build_saved_queue(conn, recipe.id, now=NOW)
    ] == [
        alpha[0].id,
        pirate[0].id,
    ]
    no_watch = ScanSetRepository(conn).create(
        "On air only",
        kind="category",
        tags=["Pirates"],
        include_watch=False,
    )
    assert build_saved_queue(conn, no_watch.id, now=NOW) == []


def test_saved_queue_missing_set_is_distinct_from_empty_set(conn):
    empty = ScanSetRepository(conn).create("Empty")
    assert build_saved_queue(conn, empty.id) == []
    with pytest.raises(LookupError, match="not found"):
        build_saved_queue(conn, 999_999)
