"""Manual EiBi seasonal refresh: season, fetch, two-tier parse, curated merge.

Strict zero-writes on any failure: the entire refresh runs inside one database
transaction that is only entered once fetching, parsing, and the plausibility
gate have all succeeded, and a fatal problem raises ``EibiError`` before or
during that transaction so nothing — including ``sync_runs`` — is written.

The network fetcher is injected; tests always pass a fixture, so no test and no
implicit code path touches the network.
"""

from __future__ import annotations

import math
import re
import sqlite3
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from swler.catalog.db import transaction, utcnow_iso
from swler.catalog.models import SyncRun
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    SyncRunRepository,
)
from swler.catalog.resources import read_json

_HOST = "www.eibispace.de"
_TIMEOUT = 20.0
_MAX_BYTES = 10 * 1024 * 1024
_MIN_DATA_LINES = 1000
# The receivable band, matching the channels.frequency_hz CHECK constraint: an
# out-of-band candidate is semantically invalid and must never reach SQLite.
_MIN_HZ = 100_000
_MAX_HZ = 30_000_000
# The only URL default_fetch will ever open: exact scheme, host, and path shape,
# no port, query, or fragment. season_url only ever generates this form.
_URL_RE = re.compile(r"^http://www\.eibispace\.de/dx/sked-[ab][0-9]{2}\.csv$")
_HEADER_NAMES = (
    "khz", "time(utc)", "days", "itu", "station",
    "lng", "target", "remarks", "p", "start", "stop",
)
_DAY_INDEX = {"Mo": 0, "Tu": 1, "We": 2, "Th": 3, "Fr": 4, "Sa": 5, "Su": 6}
_SKIP_DAY_MARKERS = frozenset(
    {"alt", "altFr", "harm", "imod", "irr", "tent", "test", "Test", "Tests",
     "spur", "Haj", "Ram"}
)
_DAY_ALT = "Mo|Tu|We|Th|Fr|Sa|Su"
_MONTH_ALT = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_DOM = "(?:[1-9]|[12][0-9]|3[01])"  # day of month, 1..31, no leading zero
# The known unsupported-but-legitimate Days token families observed in the
# official files: nth weekday of the month (1.Sa), last week / last weekday
# (Last7, LastSu), Mo-Fr bounded by a day of month (MF-15), and a single
# calendar date (15Sep). Anything else _parse_days rejects is malformed.
_DELIBERATE_DAY_RE = re.compile(
    rf"^(?:[1-5]\.(?:{_DAY_ALT})"
    rf"|Last(?:[1-7]|{_DAY_ALT})"
    rf"|MF-{_DOM}"
    rf"|{_DOM}(?:{_MONTH_ALT}))$"
)
FetchText = Callable[[str], str]


class EibiError(Exception):
    """Fatal refresh failure. No database changes occur."""


# -- season ----------------------------------------------------------------


def _last_sunday(year: int, month: int) -> date:
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def season_for(day: date) -> tuple[str, date, date]:
    """Return (code, season_from, season_to_inclusive) for ``day``.

    A season: last Sunday of March .. day before last Sunday of October.
    B season: last Sunday of October .. day before last Sunday of next March.
    """
    mar = _last_sunday(day.year, 3)
    oct_ = _last_sunday(day.year, 10)
    if mar <= day < oct_:
        return f"a{day.year % 100:02d}", mar, oct_ - timedelta(days=1)
    if day >= oct_:
        next_mar = _last_sunday(day.year + 1, 3)
        return f"b{day.year % 100:02d}", oct_, next_mar - timedelta(days=1)
    prev_oct = _last_sunday(day.year - 1, 10)
    return f"b{(day.year - 1) % 100:02d}", prev_oct, mar - timedelta(days=1)


def season_url(code: str) -> str:
    return f"http://{_HOST}/dx/sked-{code}.csv"


# -- fetch -----------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        raise EibiError("unexpected redirect from EiBi host")


def default_fetch(url: str) -> str:
    """Fixed-host plain-HTTP fetch. Redirects rejected, size and time capped.

    Plain HTTP is a deliberate, documented limitation: the EiBi host's TLS
    certificate is expired. The response is size-capped, parsed strictly, and
    never executed.
    """
    if _URL_RE.fullmatch(url) is None:
        # Reject any off-contract scheme/host/port/query/fragment/path before
        # touching the network.
        raise EibiError(f"refusing to fetch off-contract URL: {url!r}")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(url, timeout=_TIMEOUT) as response:
            raw = response.read(_MAX_BYTES + 1)
    except EibiError:
        raise
    except Exception as exc:  # urllib error hierarchy is broad
        raise EibiError(f"fetch failed: {exc}") from exc
    if len(raw) > _MAX_BYTES:
        raise EibiError("EiBi file exceeds size cap")
    text: str = raw.decode("latin-1")
    return text


# -- parse (Tier 1 structural) --------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    khz: str
    time: str
    days: str
    itu: str
    station: str
    lng: str
    target: str
    remarks: str
    persistence: str
    start: str
    stop: str


def parse_rows(text: str) -> list[Row]:
    for ch in text:
        if ch == "\x00" or (ch < " " and ch not in "\r\n\t"):
            raise EibiError("disallowed control character in EiBi file")
    lines = text.splitlines()
    if not lines:
        raise EibiError("empty EiBi file")
    header = [part.split(":", 1)[0].strip().lower() for part in lines[0].split(";")]
    header = [name for name in header if name]
    if tuple(header) != _HEADER_NAMES:
        raise EibiError("unexpected EiBi header columns")
    rows: list[Row] = []
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split(";")
        if len(fields) != 11:
            raise EibiError("malformed EiBi row (wrong column count)")
        rows.append(Row(*(f.strip() for f in fields)))
    if len(rows) < _MIN_DATA_LINES:
        raise EibiError("implausibly small EiBi file")
    return rows


# -- selection / staging (Tier 2 semantic, per candidate) ------------------


@dataclass(frozen=True, slots=True)
class StagedSchedule:
    key: str
    days_mask: int
    start_min: int
    end_min: int
    valid_from: str | None
    valid_to: str | None


@dataclass(slots=True)
class StagedChannel:
    hz: int
    mode: str
    label: str | None
    schedules: dict[str, StagedSchedule] = field(default_factory=dict)


@dataclass(slots=True)
class StagedStation:
    channels: dict[str, StagedChannel] = field(default_factory=dict)


@dataclass(slots=True)
class Staging:
    stations: dict[str, StagedStation]
    selectors_with_candidates: int
    selected_channels: int
    skipped: int
    # A candidate is a row matching a selector's alias/language/target (rows
    # excluded by those are not candidates). ``invalid`` counts candidates that
    # are semantically malformed (unparseable time, frequency, day token, or
    # date); deliberate content exclusions (inactive/season, alt/harm/imod/
    # irr/tent/test day markers, digital modes) are candidates but never
    # invalid — they contribute to the denominator, not the numerator.
    candidates: int = 0
    invalid: int = 0


def _parse_time(token: str) -> tuple[int, int] | None:
    """Strict ``HHMM-HHMM``: raw components are validated before conversion,
    so an impossible minute (``1260``) can never normalize into a real time.
    Start is 0000..2359; end is 0001..2359 or exactly 2400."""
    if len(token) != 9 or token[4] != "-":
        return None
    start_tok, end_tok = token[:4], token[5:]
    if not (start_tok.isdecimal() and end_tok.isdecimal()):
        return None
    start_h, start_m = int(start_tok[:2]), int(start_tok[2:])
    end_h, end_m = int(end_tok[:2]), int(end_tok[2:])
    if start_h > 23 or start_m > 59:
        return None
    if end_tok == "2400":
        end = 1440
    elif end_h > 23 or end_m > 59:
        return None
    else:
        end = end_h * 60 + end_m
    start = start_h * 60 + start_m
    if end == 0 or start == end:
        return None
    return start, end


def _parse_days(token: str) -> int | None:
    if token == "" or token in ("USB", "LSB"):
        return 0b1111111
    if token in _SKIP_DAY_MARKERS:
        return None
    mask = 0
    if token.isdigit():
        for ch in token:
            if ch not in "1234567":
                return None
            mask |= 1 << (int(ch) - 1)
        return mask or None
    # Anything with an nth-weekday / month marker (1.Sa, Last7, MF-15, 15Sep)
    # falls through the weekday grammar below and returns None (unsupported).
    for part in token.split(","):
        if "-" in part:
            lo, hi = part.split("-", 1)
            if lo not in _DAY_INDEX or hi not in _DAY_INDEX:
                return None
            i, j = _DAY_INDEX[lo], _DAY_INDEX[hi]
            days = range(i, j + 1) if i <= j else [*range(i, 7), *range(0, j + 1)]
            for d in days:
                mask |= 1 << d
        else:
            chunk = _concat_days(part)
            if chunk is None:
                return None
            mask |= chunk
    return mask or None


def _concat_days(part: str) -> int | None:
    """A single day (``Sa``) or concatenated days (``SaSu``) -> mask, else None."""
    if part in _DAY_INDEX:
        return 1 << _DAY_INDEX[part]
    if len(part) % 2 != 0:
        return None
    mask = 0
    for i in range(0, len(part), 2):
        code = part[i : i + 2]
        if code not in _DAY_INDEX:
            return None
        mask |= 1 << _DAY_INDEX[code]
    return mask


def _is_deliberate_days(token: str) -> bool:
    """True if ``_parse_days`` rejected ``token`` as a known EiBi content marker.

    Recognition is explicit: the fixed marker words plus the token families in
    ``_DELIBERATE_DAY_RE``. These are legitimate schedule qualifiers we cannot
    represent, not malformed data. Anything else that fails to parse (``9``,
    ``garbage9``, ``32Sep``) is semantically invalid and counts toward the >20%
    gate.
    """
    return (
        token in _SKIP_DAY_MARKERS
        or _DELIBERATE_DAY_RE.fullmatch(token) is not None
    )


def _parse_date_state(
    token: str, season_from: date, season_to: date
) -> tuple[str, date | None]:
    """Return ("absent"|"bad"|"ok", date).

    ``absent`` covers an empty field or a bracket-only last-heard note like
    ``[0726]``. Resolution only ever uses the season's own years: a year that
    places the date inside the season wins — every season year is tried before
    giving up, so a leap day like ``2902`` in a cross-year B season resolves via
    the one year of the pair in which it exists. The official files also carry
    everlasting (P=1) rows whose explicit windows lie outside the current
    season (a November..February rotation inside an A file, ~40% of A26
    candidates); those resolve deterministically to the season year nearest the
    season interval — never to a fabricated year outside the pair. ``bad``
    means no season year can form the calendar date at all.
    """
    clean = token.split("[", 1)[0].strip()
    if clean == "":
        return ("absent", None)
    if len(clean) != 4 or not clean.isdecimal():
        return ("bad", None)
    day, month = int(clean[:2]), int(clean[2:])
    off_season: list[date] = []
    for year in (season_from.year, season_to.year):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue  # e.g. 29 Feb in the non-leap year of the pair
        if season_from <= candidate <= season_to:
            return ("ok", candidate)
        off_season.append(candidate)
    if not off_season:
        return ("bad", None)
    return (
        "ok",
        min(
            off_season,
            key=lambda d: (season_from - d).days
            if d < season_from
            else (d - season_to).days,
        ),
    )


def _resolve_mode(row: Row, default_mode: str) -> str | None:
    if row.days in ("USB", "LSB"):
        return row.days
    if row.lng == "-CW":
        return "CW"
    if row.lng.startswith("-") and row.lng != "-TS":
        return None  # digital / teletype / HFDL etc.
    return default_mode


def _compute_validity(
    p: int, start: date | None, stop: date | None, season_from: date, season_to: date
) -> tuple[str | None, str | None]:
    if p == 6:
        # Part-season: dates are required (checked by the caller) and exact.
        assert start is not None and stop is not None
        return start.isoformat(), stop.isoformat()
    if p == 1:
        # Everlasting: any explicit Start/Stop bounds it; otherwise unbounded.
        return (
            start.isoformat() if start else None,
            stop.isoformat() if stop else None,
        )
    # Season-dependent (0, 2, 3, 4, 5): bound to the season, narrowed by dates.
    return (
        start.isoformat() if start else season_from.isoformat(),
        stop.isoformat() if stop else season_to.isoformat(),
    )


def _rank_key(
    hz: int, preferred: list[int], targets: list[str], target: str, airtime: int
) -> tuple[int, int, int, int]:
    khz = hz // 1000
    pref = preferred.index(khz) if khz in preferred else len(preferred)
    tgt = targets.index(target) if target in targets else len(targets)
    return (pref, tgt, -airtime, hz)


def stage(
    rows: list[Row], selectors: dict[str, Any], season: tuple[str, date, date]
) -> Staging:
    code, season_from, season_to = season
    stations: dict[str, StagedStation] = {}
    with_candidates = 0
    total_channels = 0
    skipped = 0
    candidate_total = 0
    invalid_total = 0
    for key, selector in selectors.items():
        aliases = set(selector["aliases"])
        langs = selector["langs"]
        targets = selector["targets"] or []
        default_mode = selector["default_mode"]
        preferred = selector["preferred_khz"]
        cap = selector["max_channels"]
        # freq -> (mode, schedules, target, airtime)
        candidates: dict[int, StagedChannel] = {}
        cand_target: dict[int, str] = {}
        cand_airtime: dict[int, int] = {}
        for row in rows:
            if row.station not in aliases:
                continue
            if langs is not None and row.lng not in langs:
                continue
            if targets and row.target not in targets:
                continue
            candidate_total += 1  # matched alias/language/target
            category, staged_row = _classify(
                row, default_mode, code, season_from, season_to
            )
            if category == "deliberate":
                skipped += 1
                continue
            if category == "invalid":
                skipped += 1
                invalid_total += 1
                continue
            assert staged_row is not None
            skey = (
                f"{row.time}|{row.days}|{staged_row.valid_from}|{staged_row.valid_to}"
            )
            channel = candidates.setdefault(
                staged_row.hz,
                StagedChannel(hz=staged_row.hz, mode=staged_row.mode, label=None),
            )
            channel.schedules.setdefault(
                skey,
                StagedSchedule(
                    skey, staged_row.days_mask, staged_row.start_min,
                    staged_row.end_min, staged_row.valid_from, staged_row.valid_to,
                ),
            )
            cand_target[staged_row.hz] = row.target
            cand_airtime[staged_row.hz] = cand_airtime.get(staged_row.hz, 0) + (
                staged_row.end_min - staged_row.start_min
            ) % 1440
        # Every configured selector gets a (possibly empty) staged station so
        # the merge can hide source material a live season no longer lists;
        # only non-empty ones count toward the plausibility floors.
        staged = StagedStation()
        if candidates:
            with_candidates += 1
            ordered = sorted(
                candidates,
                key=lambda hz: _rank_key(
                    hz, preferred, targets, cand_target[hz], cand_airtime[hz]
                ),
            )[:cap]
            for hz in ordered:
                channel = candidates[hz]
                staged.channels[f"{hz}:{channel.mode}"] = channel
                total_channels += 1
        stations[key] = staged
    return Staging(
        stations, with_candidates, total_channels, skipped,
        candidates=candidate_total, invalid=invalid_total,
    )


@dataclass(frozen=True, slots=True)
class _StagedRow:
    hz: int
    mode: str
    days_mask: int
    start_min: int
    end_min: int
    valid_from: str | None
    valid_to: str | None


def _classify(
    row: Row, default_mode: str, code: str, season_from: date, season_to: date
) -> tuple[str, _StagedRow | None]:
    """Classify a candidate row as ``staged`` / ``deliberate`` / ``invalid``.

    Deliberate content exclusions (inactive/season persistence, digital mode,
    known day markers) are checked first, so a row we would never use is never
    counted as malformed. Only rows that pass those and then fail to parse a
    required field (persistence, mode, time, day token, frequency, or date) are
    invalid.
    """
    if not row.persistence.isdecimal():
        return ("invalid", None)  # strict digits: no sign/underscore forms
    p = int(row.persistence) % 90
    if p == 8:
        return ("deliberate", None)  # inactive
    is_a = code.startswith("a")
    if (is_a and p == 4) or (not is_a and p == 5):
        return ("deliberate", None)  # season-inactive (winter-only A / summer-only B)
    mode = _resolve_mode(row, default_mode)
    if mode is None:
        return ("deliberate", None)  # digital / teletype marker
    days_mask = _parse_days(row.days)
    if days_mask is None:
        return ("deliberate" if _is_deliberate_days(row.days) else "invalid", None)
    times = _parse_time(row.time)
    if times is None:
        return ("invalid", None)
    try:
        # OverflowError covers "1e400"-style inf; round(nan) raises ValueError.
        hz = int(round(float(row.khz) * 1000))
    except (ValueError, OverflowError):
        return ("invalid", None)
    if not _MIN_HZ <= hz <= _MAX_HZ:
        return ("invalid", None)  # outside the receivable band
    start_state, start_date = _parse_date_state(row.start, season_from, season_to)
    stop_state, stop_date = _parse_date_state(row.stop, season_from, season_to)
    if start_state == "bad" or stop_state == "bad":
        return ("invalid", None)
    if p == 6 and (start_date is None or stop_date is None):
        return ("invalid", None)  # part-season row missing a required date
    valid_from, valid_to = _compute_validity(
        p, start_date, stop_date, season_from, season_to
    )
    start_min, end_min = times
    return (
        "staged",
        _StagedRow(hz, mode, days_mask, start_min, end_min, valid_from, valid_to),
    )


# -- merge -----------------------------------------------------------------


def _merge(
    conn: sqlite3.Connection, staging: Staging, season_code: str, started_at: str
) -> SyncRun:
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    schedules = ScheduleRepository(conn)
    added = updated = hidden = 0
    with transaction(conn):
        for key, staged in staging.stations.items():
            station = stations.get_by_source_key("eibi", key)
            if station is None:
                continue  # refresh never creates stations
            if station.detached:
                # Detachment stops ALL future source changes: no additions,
                # updates, or hides anywhere in this station's subtree.
                continue
            existing = {
                c.source_key: c
                for c in channels.list_for_station(station.id, include_hidden=True)
                if c.source_key is not None
            }
            for ckey, desired in staged.channels.items():
                current = existing.get(ckey)
                if current is None:
                    created = channels.add(
                        station.id, desired.hz, desired.mode,
                        label=desired.label, source_key=ckey,
                    )
                    added += 1
                    channel_id = created.id
                    current_scheds: dict[str, object] = {}
                else:
                    channel_id = current.id
                    current_scheds = {
                        s.source_key: s
                        for s in schedules.list_for_channel(
                            channel_id, include_hidden=True
                        )
                        if s.source_key is not None
                    }
                for skey, dsch in desired.schedules.items():
                    if skey not in current_scheds:
                        schedules.add(
                            channel_id, dsch.days_mask, dsch.start_min, dsch.end_min,
                            valid_from=dsch.valid_from, valid_to=dsch.valid_to,
                            source_key=skey,
                        )
                        added += 1
                for skey, sched in current_scheds.items():
                    if skey not in desired.schedules and not sched.hidden:  # type: ignore[attr-defined]
                        schedules.delete(sched.id)  # type: ignore[attr-defined]
                        hidden += 1
            for ckey, current in existing.items():
                if ckey not in staged.channels and not current.hidden:
                    channels.delete(current.id)  # hides a source channel
                    hidden += 1
        run = SyncRunRepository(conn).record_success(
            "eibi", season_code, started_at=started_at,
            added=added, updated=updated, hidden=hidden, skipped=staging.skipped,
            message=(
                f"selectors={staging.selectors_with_candidates} "
                f"candidates={staging.candidates} skipped={staging.skipped} "
                f"(invalid={staging.invalid})"
            ),
        )
    return run


# -- orchestration ---------------------------------------------------------


def _load_selectors() -> dict[str, Any]:
    selectors: dict[str, Any] = read_json("seed_eibi.json")["selectors"]
    return selectors


def refresh(
    conn: sqlite3.Connection,
    *,
    now: datetime | None = None,
    fetch_text: FetchText | None = None,
) -> SyncRun:
    """Run one EiBi refresh. Raises ``EibiError`` (no writes) on any failure.

    ``fetch_text`` is resolved at call time (defaulting to ``default_fetch``) so
    tests can inject a fixture by patching the module attribute and no test ever
    reaches the network.
    """
    fetcher = fetch_text if fetch_text is not None else default_fetch
    moment = now or datetime.now(UTC)
    started_at = utcnow_iso()
    code, season_from, season_to = season_for(moment.date())
    text = fetcher(season_url(code))
    rows = parse_rows(text)
    selectors = _load_selectors()
    staging = stage(rows, selectors, (code, season_from, season_to))
    if staging.selectors_with_candidates < math.ceil(0.6 * len(selectors)):
        raise EibiError("too few EiBi selectors matched; refusing to merge")
    seeded = _seeded_eibi_channel_count()
    if staging.selected_channels < math.ceil(0.5 * seeded):
        raise EibiError("too few EiBi channels selected; refusing to merge")
    # Reject a file whose selector-matched candidates are >20% semantically
    # invalid (strictly greater; exactly 20% is permitted). 5*invalid vs
    # candidates keeps the 1/5 comparison exact. Deliberate content exclusions
    # are candidates but never invalid, so a normal file (many alt/irr rows) is
    # unaffected while systemic corruption is caught.
    if staging.candidates and 5 * staging.invalid > staging.candidates:
        raise EibiError(
            f"too many malformed EiBi rows: {staging.invalid} of "
            f"{staging.candidates} candidates invalid; refusing to merge"
        )
    return _merge(conn, staging, code, started_at)


def _seeded_eibi_channel_count() -> int:
    data = read_json("seed_eibi.json")
    return sum(len(station["channels"]) for station in data["stations"])
