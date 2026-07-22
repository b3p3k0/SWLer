import sqlite3

import pytest

from swler.catalog.models import DAILY_MASK
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
)


def _channel(conn):
    station = StationRepository(conn).create("S", "user")
    return ChannelRepository(conn).add(station.id, 9_500_000, "AM")


def _source_channel(conn):
    station = StationRepository(conn).create("S", "eibi", source_key="s")
    channel = ChannelRepository(conn).add(station.id, 9_500_000, "AM", source_key="c")
    return station, channel


def test_add_and_list(conn):
    channel = _channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 1440)
    assert repo.list_for_channel(channel.id) == [schedule]


def test_zero_length_schedule_rejected(conn):
    channel = _channel(conn)
    repo = ScheduleRepository(conn)
    with pytest.raises(sqlite3.IntegrityError):
        repo.add(channel.id, DAILY_MASK, 600, 600)


def test_delete_user_schedule_hard(conn):
    channel = _channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 600)
    assert repo.delete(schedule.id) is True
    assert repo.get(schedule.id) is None


def test_delete_source_schedule_hides(conn):
    channel = _channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 600, source_key="k")
    assert repo.delete(schedule.id) is False
    assert repo.get(schedule.id).hidden is True


def test_list_excludes_hidden(conn):
    channel = _channel(conn)
    repo = ScheduleRepository(conn)
    visible = repo.add(channel.id, DAILY_MASK, 0, 600)
    hidden = repo.add(channel.id, DAILY_MASK, 700, 800, source_key="k")
    repo.set_hidden(hidden.id, True)
    assert [s.id for s in repo.list_for_channel(channel.id)] == [visible.id]
    assert len(repo.list_for_channel(channel.id, include_hidden=True)) == 2


def test_update_user_fields_only_touches_user_schedules(conn):
    channel = _channel(conn)
    repo = ScheduleRepository(conn)
    user = repo.add(channel.id, DAILY_MASK, 0, 600)
    assert repo.update_user_fields(
        user.id, days_mask=31, start_min=60, end_min=120,
        valid_from="2026-01-01", valid_to=None,
    ) is True
    updated = repo.get(user.id)
    assert updated.id == user.id  # id stable
    assert updated.days_mask == 31
    assert updated.start_min == 60
    assert updated.valid_from == "2026-01-01"
    # A source-owned schedule is never touched by this method.
    source = repo.add(channel.id, DAILY_MASK, 0, 600, source_key="k")
    assert repo.update_user_fields(
        source.id, days_mask=1, start_min=0, end_min=60, valid_from=None, valid_to=None
    ) is False
    assert repo.get(source.id).days_mask == DAILY_MASK


def test_get_by_source_key(conn):
    _, channel = _source_channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 600, source_key="k")
    assert repo.get_by_source_key(channel.id, "k") == schedule
    assert repo.get_by_source_key(channel.id, "missing") is None


def test_duplicate_source_key_rejected(conn):
    _, channel = _source_channel(conn)
    repo = ScheduleRepository(conn)
    repo.add(channel.id, DAILY_MASK, 0, 600, source_key="k")
    with pytest.raises(sqlite3.IntegrityError):
        repo.add(channel.id, DAILY_MASK, 700, 800, source_key="k")


def test_update_source_fields_applies_and_preserves_hidden(conn):
    _, channel = _source_channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 600, source_key="k")
    repo.set_hidden(schedule.id, True)
    applied = repo.update_source_fields(
        schedule.id,
        days_mask=1,
        start_min=100,
        end_min=200,
        valid_from="2026-01-01",
        valid_to="2026-06-30",
        season_code="A26",
    )
    assert applied is True
    got = repo.get(schedule.id)
    assert got.days_mask == 1
    assert got.start_min == 100
    assert got.season_code == "A26"
    assert got.hidden is True


def test_update_source_fields_noop_when_station_detached(conn):
    station, channel = _source_channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 600, source_key="k")
    StationRepository(conn).mark_detached(station.id)
    applied = repo.update_source_fields(
        schedule.id,
        days_mask=1,
        start_min=100,
        end_min=200,
        valid_from=None,
        valid_to=None,
        season_code=None,
    )
    assert applied is False
    assert repo.get(schedule.id).start_min == 0


def test_update_source_fields_noop_for_user_added(conn):
    _, channel = _source_channel(conn)
    repo = ScheduleRepository(conn)
    schedule = repo.add(channel.id, DAILY_MASK, 0, 600)  # user-added, no source_key
    applied = repo.update_source_fields(
        schedule.id,
        days_mask=1,
        start_min=100,
        end_min=200,
        valid_from=None,
        valid_to=None,
        season_code=None,
    )
    assert applied is False
    assert repo.get(schedule.id).start_min == 0
