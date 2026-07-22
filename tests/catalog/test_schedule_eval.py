from datetime import UTC, datetime, timedelta, timezone

import pytest

from swler.catalog.models import DAILY_MASK, WEEKDAYS_MASK, Schedule
from swler.catalog.schedule import is_active

_MONDAY_BIT = 1 << 0
_SUNDAY_BIT = 1 << 6


def _schedule(**overrides):
    base = {
        "id": 1,
        "channel_id": 1,
        "days_mask": DAILY_MASK,
        "start_min": 0,
        "end_min": 1440,
        "valid_from": None,
        "valid_to": None,
        "season_code": None,
        "hidden": False,
        "source_key": None,
        "created_at": "t",
        "updated_at": "t",
    }
    base.update(overrides)
    return Schedule(**base)


def _at(year, month, day, hour, minute):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_all_day():
    schedule = _schedule(start_min=0, end_min=1440)
    assert is_active(schedule, _at(2026, 7, 22, 0, 0))
    assert is_active(schedule, _at(2026, 7, 22, 23, 59))


def test_start_inclusive_end_exclusive():
    schedule = _schedule(start_min=600, end_min=660)  # 10:00–11:00
    assert is_active(schedule, _at(2026, 7, 22, 10, 0))
    assert not is_active(schedule, _at(2026, 7, 22, 11, 0))
    assert not is_active(schedule, _at(2026, 7, 22, 9, 59))


def test_cross_midnight_next_day_tail():
    schedule = _schedule(start_min=1380, end_min=60)  # 23:00–01:00
    assert is_active(schedule, _at(2026, 7, 22, 23, 30))
    assert is_active(schedule, _at(2026, 7, 23, 0, 30))
    assert not is_active(schedule, _at(2026, 7, 23, 1, 0))


def test_sunday_to_monday_wrap_belongs_to_sunday():
    sunday = _schedule(days_mask=_SUNDAY_BIT, start_min=1380, end_min=60)
    assert is_active(sunday, _at(2026, 7, 26, 23, 30))  # Sunday night
    assert is_active(sunday, _at(2026, 7, 27, 0, 30))  # Monday tail is Sunday's
    monday = _schedule(days_mask=_MONDAY_BIT, start_min=1380, end_min=60)
    assert not is_active(monday, _at(2026, 7, 27, 0, 30))  # not Monday's airing


def test_weekdays_exclude_weekend():
    schedule = _schedule(days_mask=WEEKDAYS_MASK, start_min=0, end_min=1440)
    assert is_active(schedule, _at(2026, 7, 24, 12, 0))  # Friday
    assert not is_active(schedule, _at(2026, 7, 25, 12, 0))  # Saturday


def test_date_validity_inclusive():
    schedule = _schedule(valid_from="2026-07-01", valid_to="2026-07-31")
    assert is_active(schedule, _at(2026, 7, 1, 0, 0))
    assert is_active(schedule, _at(2026, 7, 31, 23, 59))
    assert not is_active(schedule, _at(2026, 6, 30, 12, 0))
    assert not is_active(schedule, _at(2026, 8, 1, 0, 0))


def test_open_ended_validity():
    schedule = _schedule(valid_from=None, valid_to="2026-07-31")
    assert is_active(schedule, _at(2020, 1, 1, 0, 0))
    assert not is_active(schedule, _at(2026, 8, 1, 0, 0))


def test_naive_datetime_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        is_active(_schedule(), datetime(2026, 7, 22, 10, 0))


def test_aware_non_utc_converted_to_utc():
    schedule = _schedule(start_min=600, end_min=660)  # 10:00–11:00 UTC
    plus2 = timezone(timedelta(hours=2))
    # 12:30+02:00 is 10:30 UTC -> active.
    assert is_active(schedule, datetime(2026, 7, 22, 12, 30, tzinfo=plus2))
    # 13:00+02:00 is 11:00 UTC -> end-exclusive, inactive.
    assert not is_active(schedule, datetime(2026, 7, 22, 13, 0, tzinfo=plus2))


def test_cross_midnight_tail_at_valid_to():
    schedule = _schedule(start_min=1380, end_min=60, valid_to="2026-07-22")
    # The 00:30 tail on 07-23 belongs to start day 07-22 (== valid_to): active.
    assert is_active(schedule, _at(2026, 7, 23, 0, 30))
    # A new airing starting 07-23 is past valid_to: inactive.
    assert not is_active(schedule, _at(2026, 7, 23, 23, 30))
