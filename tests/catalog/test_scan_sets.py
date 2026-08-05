import sqlite3

import pytest

from swler.catalog.repositories import (
    ChannelRepository,
    InvalidScanSetError,
    ScanSetConflictError,
    ScanSetNotFoundError,
    ScanSetRepository,
    StationRepository,
)


def _channels(conn, count=3):
    station = StationRepository(conn).create("Station", "user")
    return [
        ChannelRepository(conn).add(
            station.id, 5_000_000 + index * 1_000, "AM"
        )
        for index in range(count)
    ]


def test_create_list_replace_and_restart_persistence(conn):
    channels = _channels(conn)
    repo = ScanSetRepository(conn)
    created = repo.create(" Night broadcasters ", 15, True, [c.id for c in channels])
    assert created.name == "Night broadcasters"
    assert created.dwell_seconds == 15
    assert created.loop is True
    assert repo.channel_ids(created.id) == [c.id for c in channels]

    replaced = repo.replace(
        created.id,
        name="Night voices",
        dwell_seconds=60,
        loop=False,
        channel_ids=[channels[2].id, channels[0].id],
    )
    assert (replaced.name, replaced.dwell_seconds, replaced.loop) == (
        "Night voices",
        60,
        False,
    )
    assert repo.channel_ids(created.id) == [channels[2].id, channels[0].id]
    assert [item.name for item in repo.list_all()] == ["Night voices"]


def test_empty_set_allowed_but_validation_is_strict(conn):
    repo = ScanSetRepository(conn)
    assert repo.create("Empty").name == "Empty"
    for name in ("", " " * 3, "x" * 81):
        with pytest.raises(InvalidScanSetError):
            repo.create(name)
    for dwell in (14, 61, True):
        with pytest.raises(InvalidScanSetError):
            repo.create("Bad dwell", dwell)


def test_category_recipe_round_trips_and_converts(conn):
    channels = _channels(conn)
    repo = ScanSetRepository(conn)
    created = repo.create(
        "Evening pirates",
        30,
        True,
        kind="category",
        tags=["Pirates", "Americas"],
        include_watch=True,
    )
    assert created.kind == "category"
    assert created.tags == ("Pirates", "Americas")
    assert created.include_watch is True
    assert repo.channel_ids(created.id) == []
    fetched = repo.get(created.id)
    assert fetched is not None and fetched.tags == ("Pirates", "Americas")

    # A recipe can be replaced by a channel set and vice versa.
    as_channels = repo.replace(
        created.id,
        name="Evening pirates",
        dwell_seconds=30,
        loop=True,
        channel_ids=[channels[0].id],
    )
    assert as_channels.kind == "channels"
    assert as_channels.tags == ()
    back = repo.replace(
        created.id,
        name="Evening pirates",
        dwell_seconds=15,
        loop=False,
        channel_ids=[],
        kind="category",
        tags=["Numbers"],
        include_watch=False,
    )
    assert (back.kind, back.tags, back.include_watch) == (
        "category", ("Numbers",), False,
    )
    assert repo.channel_ids(created.id) == []


def test_recipe_validation_is_strict(conn):
    channels = _channels(conn)
    repo = ScanSetRepository(conn)
    with pytest.raises(InvalidScanSetError):
        repo.create("No tags", kind="category", tags=[])
    with pytest.raises(InvalidScanSetError):
        repo.create("Bad tag", kind="category", tags=["Nope"])
    with pytest.raises(ScanSetConflictError):
        repo.create("Dupe tags", kind="category", tags=["Pirates", "Pirates"])
    with pytest.raises(InvalidScanSetError):
        repo.create(
            "Recipe with channels",
            kind="category",
            tags=["Pirates"],
            channel_ids=[channels[0].id],
        )
    with pytest.raises(InvalidScanSetError):
        repo.create("Channels with tags", tags=["Pirates"])
    with pytest.raises(InvalidScanSetError):
        repo.create("Bad kind", kind="recipe")


def test_duplicate_names_and_channels_rejected_case_insensitively(conn):
    channel = _channels(conn, 1)[0]
    repo = ScanSetRepository(conn)
    repo.create("Numbers", channel_ids=[channel.id])
    with pytest.raises(ScanSetConflictError):
        repo.create("numbers")
    with pytest.raises(ScanSetConflictError):
        repo.create("Duplicate channels", channel_ids=[channel.id, channel.id])


def test_missing_channels_and_set_rejected(conn):
    repo = ScanSetRepository(conn)
    for channel_ids in ([999_999], [0], [True], ["1"], list(range(1, 502))):
        with pytest.raises(InvalidScanSetError):
            repo.create("Missing", channel_ids=channel_ids)
    with pytest.raises(ScanSetNotFoundError):
        repo.replace(
            999_999,
            name="Missing",
            dwell_seconds=15,
            loop=True,
            channel_ids=[],
        )


def test_channel_and_set_delete_cascade(conn):
    channels = _channels(conn, 2)
    repo = ScanSetRepository(conn)
    created = repo.create("Set", channel_ids=[c.id for c in channels])
    assert ChannelRepository(conn).delete(channels[0].id) is True
    assert repo.channel_ids(created.id) == [channels[1].id]
    assert repo.delete(created.id) is True
    assert repo.get(created.id) is None
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM scan_set_channels WHERE scan_set_id = ?",
            (created.id,),
        ).fetchone()[0]
        == 0
    )


def test_hidden_channel_reference_survives(conn):
    station = StationRepository(conn).create("Source", "eibi", source_key="s")
    channel = ChannelRepository(conn).add(
        station.id, 9_500_000, "AM", source_key="c"
    )
    repo = ScanSetRepository(conn)
    created = repo.create("Source watch", channel_ids=[channel.id])
    ChannelRepository(conn).set_hidden(channel.id, True)
    assert repo.channel_ids(created.id) == [channel.id]


def test_replace_rolls_back_metadata_and_membership(conn, monkeypatch):
    channels = _channels(conn, 2)
    repo = ScanSetRepository(conn)
    created = repo.create("Original", 15, True, [channels[0].id])

    def fail(*args, **kwargs):
        raise RuntimeError("injected membership failure")

    monkeypatch.setattr(repo, "_replace_channels", fail)
    with pytest.raises(RuntimeError, match="injected"):
        repo.replace(
            created.id,
            name="Changed",
            dwell_seconds=60,
            loop=False,
            channel_ids=[channels[1].id],
        )
    reloaded = repo.get(created.id)
    assert (reloaded.name, reloaded.dwell_seconds, reloaded.loop) == (
        "Original",
        15,
        True,
    )
    assert repo.channel_ids(created.id) == [channels[0].id]


def test_database_constraints_defend_direct_writes(conn):
    now = "2026-07-24T00:00:00Z"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO scan_sets "
            "(name, dwell_seconds, loop, created_at, updated_at) "
            "VALUES ('bad', 10, 1, ?, ?)",
            (now, now),
        )
