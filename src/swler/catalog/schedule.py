"""Pure UTC schedule evaluation.

A schedule's day-of-week and validity dates are anchored to the day the airing
starts. For a cross-midnight airing, the tail after 00:00 UTC belongs to the
previous day's schedule, so it is checked against the previous day's weekday and
validity window.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from swler.catalog.models import Schedule

DEFAULT_NEXT_OCCURRENCE_HORIZON = timedelta(days=7)


def _day_bit(weekday: int) -> int:
    # date.weekday(): Monday = 0 ... Sunday = 6, matching bit 0 = Monday.
    return 1 << weekday


def _date_valid(day: date, valid_from: str | None, valid_to: str | None) -> bool:
    iso = day.isoformat()
    if valid_from is not None and iso < valid_from:
        return False
    return not (valid_to is not None and iso > valid_to)


def is_active(schedule: Schedule, now_utc: datetime) -> bool:
    """Whether ``schedule`` is on the air at ``now_utc``.

    ``now_utc`` must be timezone-aware; naive datetimes are rejected. An aware
    datetime in another timezone is converted to UTC before evaluation.
    """
    if now_utc.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    now = now_utc.astimezone(UTC)
    minute = now.hour * 60 + now.minute
    today = now.date()
    start, end = schedule.start_min, schedule.end_min

    if end > start:
        # Non-wrapping window (includes all-day 0 -> 1440).
        if not schedule.days_mask & _day_bit(today.weekday()):
            return False
        if not (start <= minute < end):
            return False
        return _date_valid(today, schedule.valid_from, schedule.valid_to)

    # Cross-midnight window (end <= start).
    if (
        schedule.days_mask & _day_bit(today.weekday())
        and minute >= start
        and _date_valid(today, schedule.valid_from, schedule.valid_to)
    ):
        return True

    yesterday = today - timedelta(days=1)
    return bool(
        schedule.days_mask & _day_bit(yesterday.weekday())
        and minute < end
        and _date_valid(yesterday, schedule.valid_from, schedule.valid_to)
    )


def next_occurrence(
    schedule: Schedule,
    now_utc: datetime,
    horizon: timedelta = DEFAULT_NEXT_OCCURRENCE_HORIZON,
) -> datetime | None:
    """Return the next scheduled UTC start in the inclusive search horizon.

    Occurrences are anchored to their start day, exactly like ``is_active``.
    The returned datetime is always UTC. A start exactly at ``now_utc`` or
    exactly at ``now_utc + horizon`` is included; a start before ``now_utc`` is
    never returned, even when that airing is still active.
    """
    if now_utc.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    if horizon < timedelta(0):
        raise ValueError("horizon must not be negative")

    now = now_utc.astimezone(UTC)
    limit = now + horizon
    day = now.date()
    final_day = limit.date()
    while day <= final_day:
        if (
            schedule.days_mask & _day_bit(day.weekday())
            and _date_valid(day, schedule.valid_from, schedule.valid_to)
        ):
            candidate = datetime(
                day.year,
                day.month,
                day.day,
                tzinfo=UTC,
            ) + timedelta(minutes=schedule.start_min)
            if now <= candidate <= limit:
                return candidate
        day += timedelta(days=1)
    return None
