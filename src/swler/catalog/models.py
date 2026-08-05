"""Domain models and catalog constants.

A child (channel or schedule) with a non-null ``source_key`` is source-owned:
refresh updates or hides it. A child with ``source_key`` NULL is user-added:
refresh never touches it and it can be hard-deleted.
"""

from __future__ import annotations

from dataclasses import dataclass

FREQ_MIN_HZ = 100_000
FREQ_MAX_HZ = 30_000_000

MODES = ("AM", "USB", "LSB", "CW")
MODE_PASSBAND_HZ = {"AM": 6000, "USB": 2400, "LSB": 2400, "CW": 500}

SOURCES = ("user", "eibi", "priyom")

# The approved station category vocabulary. v1 fixed the first eight; the
# region tags were added with the content-version-3 catalog expansion.
CATEGORY_TAGS = (
    "International",
    "Music",
    "Religious",
    "Time signals",
    "Numbers",
    "Utilities",
    "Pirates",
    "Aviation",
    "Africa",
    "Americas",
    "Asia",
    "Europe",
    "Middle East",
    "Oceania",
)

# Day-of-week bitmask: bit 0 = Monday ... bit 6 = Sunday (matches date.weekday()).
DAILY_MASK = 0b1111111  # 127
WEEKDAYS_MASK = 0b0011111  # Monday–Friday


@dataclass(frozen=True, slots=True)
class Station:
    id: int
    name: str
    country: str | None
    source: str
    source_key: str | None
    source_url: str | None
    detached: bool
    hidden: bool
    notes: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Channel:
    id: int
    station_id: int
    label: str | None
    frequency_hz: int
    mode: str
    passband_hz: int | None
    hidden: bool
    source_key: str | None
    created_at: str
    updated_at: str

    @property
    def effective_passband_hz(self) -> int:
        if self.passband_hz is not None:
            return self.passband_hz
        return MODE_PASSBAND_HZ[self.mode]


@dataclass(frozen=True, slots=True)
class Schedule:
    id: int
    channel_id: int
    days_mask: int
    start_min: int
    end_min: int
    valid_from: str | None
    valid_to: str | None
    season_code: str | None
    hidden: bool
    source_key: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Tag:
    id: int
    name: str
    created_at: str


@dataclass(frozen=True, slots=True)
class StationTag:
    station_id: int
    tag_id: int
    source: str


@dataclass(frozen=True, slots=True)
class SyncRun:
    id: int
    source: str
    season: str | None
    started_at: str
    finished_at: str | None
    status: str
    added: int
    updated: int
    hidden: int
    skipped: int
    message: str


@dataclass(frozen=True, slots=True)
class ScanSet:
    id: int
    name: str
    dwell_seconds: int
    loop: bool
    kind: str  # "channels" (explicit ordered list) or "category" (recipe)
    tags: tuple[str, ...]  # empty unless kind == "category"
    include_watch: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ScanSetChannel:
    scan_set_id: int
    channel_id: int
    position: int
