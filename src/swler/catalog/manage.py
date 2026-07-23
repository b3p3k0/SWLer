"""Station-management orchestration: validation, ownership, transactional apply.

Every request runs in one ``transaction`` so a validation or integrity failure
partway through rolls the whole thing back. Detach rules live in the
repositories; this layer only decides *when* to call them (a source-owned field
that actually changed) and enforces the payload contracts.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime

from swler.catalog.db import transaction
from swler.catalog.models import (
    CATEGORY_TAGS,
    FREQ_MAX_HZ,
    FREQ_MIN_HZ,
    Channel,
    Schedule,
    Station,
)
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)
from swler.catalog.view import serialize_station

_TIMING_FIELDS = frozenset(
    {"days_mask", "start_min", "end_min", "valid_from", "valid_to"}
)


class ManageError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ScheduleSpec:
    id: int | None
    days_mask: int | None
    start_min: int | None
    end_min: int | None
    valid_from: str | None
    valid_to: str | None
    hidden: bool
    fields_set: frozenset[str]


@dataclass(frozen=True, slots=True)
class ChannelSpec:
    id: int | None
    frequency_hz: int
    mode: str
    label: str | None
    hidden: bool
    schedules: tuple[ScheduleSpec, ...]


@dataclass(frozen=True, slots=True)
class StationCreate:
    name: str
    country: str | None
    notes: str
    tags: tuple[str, ...]
    channels: tuple[ChannelSpec, ...]


@dataclass(frozen=True, slots=True)
class StationUpdate:
    fields_set: frozenset[str]
    name: str | None
    country: str | None
    notes: str | None
    tags: tuple[str, ...] | None
    hidden: bool | None
    channels: tuple[ChannelSpec, ...] | None


def _norm(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


class StationManager:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._stations = StationRepository(conn)
        self._channels = ChannelRepository(conn)
        self._schedules = ScheduleRepository(conn)
        self._tags = TagRepository(conn)

    # -- endpoints ---------------------------------------------------------

    def create(self, spec: StationCreate) -> dict[str, object]:
        name = spec.name.strip()
        if not name:
            raise ManageError(422, "name is required")
        self._validate_tags(spec.tags)
        if not spec.channels:
            raise ManageError(422, "at least one channel is required")
        for channel in spec.channels:
            if channel.id is not None:
                raise ManageError(422, "new station channels cannot carry an id")
            self._validate_channel_static(channel)
        self._check_payload_duplicates(spec.channels)
        with transaction(self._conn):
            station = self._stations.create(
                name, "user", country=_norm(spec.country), notes=spec.notes
            )
            self._apply_tags(station.id, set(spec.tags))
            for channel in spec.channels:
                self._add_channel(station.id, channel)
            station_id = station.id
        return self._serialize(station_id)

    def update(self, station_id: int, spec: StationUpdate) -> dict[str, object]:
        station = self._stations.get(station_id)
        if station is None:
            raise ManageError(404, "station not found")
        if "name" in spec.fields_set:
            if spec.name is None or not spec.name.strip():
                raise ManageError(422, "name is required")
        if "notes" in spec.fields_set and spec.notes is None:
            raise ManageError(422, "notes cannot be null")
        # Explicit null means omission was intended but written wrong: reject
        # rather than silently treating it as "leave unchanged".
        if "tags" in spec.fields_set and spec.tags is None:
            raise ManageError(422, "tags cannot be null")
        if "channels" in spec.fields_set and spec.channels is None:
            raise ManageError(422, "channels cannot be null")
        if "hidden" in spec.fields_set and spec.hidden is None:
            raise ManageError(422, "hidden cannot be null")
        if spec.tags is not None:
            self._validate_tags(spec.tags)
        if spec.channels is not None:
            for channel in spec.channels:
                self._validate_channel_static(channel)
            self._check_payload_duplicates(spec.channels)
            self._check_duplicate_ids(spec.channels)
        with transaction(self._conn):
            # A full-form resubmission carries the current name/country; only a
            # real (normalized) change may invoke the detaching repo methods.
            if "name" in spec.fields_set and spec.name is not None:
                new_name = spec.name.strip()
                if new_name != station.name:
                    self._stations.rename(station_id, new_name)
            if "country" in spec.fields_set:
                new_country = _norm(spec.country)
                if new_country != station.country:
                    self._stations.set_country(station_id, new_country)
            if "notes" in spec.fields_set and spec.notes is not None:
                self._stations.set_notes(station_id, spec.notes)
            if "hidden" in spec.fields_set and spec.hidden is not None:
                self._stations.set_hidden(station_id, spec.hidden)
            if spec.tags is not None:
                self._apply_tags(station_id, set(spec.tags))
            if spec.channels is not None:
                self._apply_channels(station.id, station.source, spec.channels)
        return self._serialize(station_id)

    def delete(self, station_id: int) -> dict[str, object]:
        if self._stations.get(station_id) is None:
            raise ManageError(404, "station not found")
        with transaction(self._conn):
            hard = self._stations.delete(station_id)
        return {"status": "deleted" if hard else "hidden"}

    def restore(self, station_id: int) -> dict[str, object]:
        if self._stations.get(station_id) is None:
            raise ManageError(404, "station not found")
        with transaction(self._conn):
            self._stations.set_hidden(station_id, False)
        return self._serialize(station_id)

    def merge(self, canonical_id: int, duplicate_id: int) -> dict[str, object]:
        counts = {
            "channels_moved": 0,
            "channels_consolidated": 0,
            "schedules_moved": 0,
            "schedules_deduplicated": 0,
            "tags_added": 0,
            "notes_merged": 0,
        }
        with transaction(self._conn):
            canonical = self._stations.get(canonical_id)
            if canonical is None:
                raise ManageError(404, "canonical station not found")
            duplicate = self._stations.get(duplicate_id)
            if duplicate is None:
                raise ManageError(404, "duplicate station not found")
            if canonical_id == duplicate_id:
                raise ManageError(409, "a station cannot be merged into itself")
            if canonical.source == "user":
                raise ManageError(409, "canonical station must be source-backed")
            if duplicate.source != "user":
                raise ManageError(409, "duplicate station must be user-created")

            duplicate_channels = self._channels.list_for_station(
                duplicate_id, include_hidden=True
            )
            duplicate_schedules = {
                channel.id: self._schedules.list_for_channel(
                    channel.id, include_hidden=True
                )
                for channel in duplicate_channels
            }
            if any(
                channel.source_key is not None for channel in duplicate_channels
            ):
                raise ManageError(409, "duplicate contains a source-owned channel")
            if any(
                schedule.source_key is not None
                for schedules in duplicate_schedules.values()
                for schedule in schedules
            ):
                raise ManageError(409, "duplicate contains a source-owned schedule")

            self._merge_tags(canonical, duplicate, counts)
            self._merge_notes(canonical, duplicate, counts)
            self._merge_channels(
                canonical,
                duplicate_channels,
                duplicate_schedules,
                counts,
            )
            if not self._stations.delete(duplicate_id):
                raise ManageError(409, "duplicate station could not be deleted")
        return {"station": self._serialize(canonical_id), "counts": counts}

    # -- validation --------------------------------------------------------

    def _validate_tags(self, tags: tuple[str, ...]) -> None:
        for tag in tags:
            if tag not in CATEGORY_TAGS:
                raise ManageError(422, f"unknown tag: {tag}")

    def _validate_channel_static(self, spec: ChannelSpec) -> None:
        if not FREQ_MIN_HZ <= spec.frequency_hz <= FREQ_MAX_HZ:
            raise ManageError(
                422, f"frequency_hz must be {FREQ_MIN_HZ}..{FREQ_MAX_HZ}"
            )

    def _check_payload_duplicates(self, channels: tuple[ChannelSpec, ...]) -> None:
        seen: set[tuple[int, str]] = set()
        for channel in channels:
            pair = (channel.frequency_hz, channel.mode)
            if pair in seen:
                raise ManageError(
                    422, f"duplicate channel {pair[0]} Hz {pair[1]} in payload"
                )
            seen.add(pair)

    def _check_duplicate_ids(self, channels: tuple[ChannelSpec, ...]) -> None:
        """Reject duplicate ids before any mutation happens."""
        channel_ids = [c.id for c in channels if c.id is not None]
        if len(channel_ids) != len(set(channel_ids)):
            raise ManageError(422, "duplicate channel id in payload")
        for channel in channels:
            schedule_ids = [s.id for s in channel.schedules if s.id is not None]
            if len(schedule_ids) != len(set(schedule_ids)):
                raise ManageError(422, "duplicate schedule id in payload")

    def _validate_user_schedule(self, spec: ScheduleSpec) -> None:
        # The transport model keeps these optional (source-owned schedules are
        # {id, hidden} only), so user schedules must be checked for BOTH
        # presence and non-null here — real input validation, not an assert
        # (asserts disappear under ``python -O``).
        for field in ("days_mask", "start_min", "end_min"):
            if field not in spec.fields_set or getattr(spec, field) is None:
                raise ManageError(422, f"schedule.{field} is required")
        # Safe type-narrowing only: the loop above already guaranteed non-null.
        assert spec.days_mask is not None
        assert spec.start_min is not None
        assert spec.end_min is not None
        if not 1 <= spec.days_mask <= 127:
            raise ManageError(422, "days_mask must be 1..127")
        if not 0 <= spec.start_min <= 1439:
            raise ManageError(422, "start_min must be 0..1439")
        if not 1 <= spec.end_min <= 1440:
            raise ManageError(422, "end_min must be 1..1440")
        if spec.start_min == spec.end_min:
            raise ManageError(422, "start_min and end_min must differ")
        self._validate_dates(spec.valid_from, spec.valid_to)

    def _validate_dates(self, valid_from: str | None, valid_to: str | None) -> None:
        parsed_from = self._parse_date(valid_from)
        parsed_to = self._parse_date(valid_to)
        if parsed_from is not None and parsed_to is not None and parsed_from > parsed_to:
            raise ManageError(422, "valid_from must not be after valid_to")

    @staticmethod
    def _parse_date(value: str | None) -> date | None:
        if value is None or value == "":
            return None
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ManageError(422, f"invalid date: {value!r}") from exc

    # -- apply -------------------------------------------------------------

    def _apply_tags(self, station_id: int, desired: set[str]) -> None:
        current = set(self._tags.user_tag_names(station_id))
        for name in desired - current:
            tag = self._tags.get_or_create(name)
            self._tags.add_association(station_id, tag.id, "user")
        for name in current - desired:
            tag = self._tags.get_or_create(name)
            self._tags.remove_association(station_id, tag.id, "user")

    def _merge_tags(
        self,
        canonical: Station,
        duplicate: Station,
        counts: dict[str, int],
    ) -> None:
        current = set(self._tags.user_tag_names(canonical.id))
        incoming = set(self._tags.user_tag_names(duplicate.id))
        for name in incoming - current:
            tag = self._tags.get_or_create(name)
            self._tags.add_association(canonical.id, tag.id, "user")
            counts["tags_added"] += 1

    def _merge_notes(
        self,
        canonical: Station,
        duplicate: Station,
        counts: dict[str, int],
    ) -> None:
        duplicate_notes = duplicate.notes.strip()
        if not duplicate_notes:
            return
        canonical_notes = canonical.notes.strip()
        if not canonical_notes:
            self._stations.set_notes(canonical.id, duplicate.notes)
            counts["notes_merged"] = 1
            return
        if duplicate_notes in self._merged_note_texts(canonical.notes):
            return
        merged = (
            f"{canonical.notes.rstrip()}\n\n"
            f"[From merged station: {duplicate.name}]\n{duplicate.notes}"
        )
        self._stations.set_notes(canonical.id, merged)
        counts["notes_merged"] = 1

    @staticmethod
    def _merged_note_texts(notes: str) -> set[str]:
        """Return canonical and previously appended merge-note bodies."""
        parts = notes.split("\n\n[From merged station: ")
        texts = {parts[0].strip()}
        for part in parts[1:]:
            _label, separator, body = part.partition("]\n")
            texts.add((body if separator else part).strip())
        return texts

    def _merge_channels(
        self,
        canonical: Station,
        duplicate_channels: list[Channel],
        duplicate_schedules: dict[int, list[Schedule]],
        counts: dict[str, int],
    ) -> None:
        canonical_by_pair = {
            (channel.frequency_hz, channel.mode): channel
            for channel in self._channels.list_for_station(
                canonical.id, include_hidden=True
            )
        }
        for duplicate_channel in duplicate_channels:
            schedules = duplicate_schedules[duplicate_channel.id]
            pair = (duplicate_channel.frequency_hz, duplicate_channel.mode)
            canonical_channel = canonical_by_pair.get(pair)
            if canonical_channel is None:
                if not self._channels.move_user_channel(
                    duplicate_channel.id, canonical.id
                ):
                    raise ManageError(409, "duplicate channel could not be moved")
                canonical_by_pair[pair] = duplicate_channel
                counts["channels_moved"] += 1
                counts["schedules_moved"] += len(schedules)
                continue

            existing_keys = {
                self._schedule_key(schedule)
                for schedule in self._schedules.list_for_channel(
                    canonical_channel.id, include_hidden=True
                )
            }
            for schedule in schedules:
                key = self._schedule_key(schedule)
                if key in existing_keys:
                    if not self._schedules.delete(schedule.id):
                        raise ManageError(409, "duplicate schedule could not be deleted")
                    counts["schedules_deduplicated"] += 1
                    continue
                if not self._schedules.move_user_schedule(
                    schedule.id, canonical_channel.id
                ):
                    raise ManageError(409, "duplicate schedule could not be moved")
                existing_keys.add(key)
                counts["schedules_moved"] += 1
            if not self._channels.delete(duplicate_channel.id):
                raise ManageError(409, "duplicate channel could not be deleted")
            counts["channels_consolidated"] += 1

    @staticmethod
    def _schedule_key(schedule: Schedule) -> tuple[object, ...]:
        return (
            schedule.days_mask,
            schedule.start_min,
            schedule.end_min,
            schedule.valid_from,
            schedule.valid_to,
            schedule.hidden,
        )

    def _apply_channels(
        self, station_id: int, source: str, specs: tuple[ChannelSpec, ...]
    ) -> None:
        existing = {
            channel.id: channel
            for channel in self._channels.list_for_station(
                station_id, include_hidden=True
            )
        }
        incoming_ids = {spec.id for spec in specs if spec.id is not None}
        for cid in incoming_ids:
            if cid not in existing:
                raise ManageError(422, f"channel {cid} does not belong to this station")
        retained_source = [
            channel
            for channel in existing.values()
            if channel.id not in incoming_ids and channel.source_key is not None
        ]
        if source == "user" and not specs:
            raise ManageError(422, "a custom station must keep at least one channel")
        self._check_source_conflicts(specs, retained_source)
        for cid, channel in existing.items():
            if cid not in incoming_ids:
                self._channels.delete(cid)
        for spec in specs:
            if spec.id is None:
                self._add_channel(station_id, spec)
            else:
                self._update_channel(existing[spec.id], spec)

    def _check_source_conflicts(
        self, specs: tuple[ChannelSpec, ...], retained_source: list[Channel]
    ) -> None:
        incoming = {(spec.frequency_hz, spec.mode) for spec in specs}
        for channel in retained_source:
            if (channel.frequency_hz, channel.mode) in incoming:
                raise ManageError(
                    409,
                    f"{channel.frequency_hz} Hz {channel.mode} conflicts with a "
                    "hidden source channel",
                )

    def _add_channel(self, station_id: int, spec: ChannelSpec) -> None:
        channel = self._channels.add(
            station_id, spec.frequency_hz, spec.mode, label=_norm(spec.label)
        )
        if spec.hidden:
            self._channels.set_hidden(channel.id, True)
        for schedule in spec.schedules:
            if schedule.id is not None:
                raise ManageError(422, "new channel schedules cannot carry an id")
            self._add_user_schedule(channel.id, schedule)

    def _update_channel(self, existing: Channel, spec: ChannelSpec) -> None:
        if spec.frequency_hz != existing.frequency_hz or spec.mode != existing.mode:
            self._channels.edit_frequency_mode(
                existing.id, spec.frequency_hz, spec.mode
            )
        label = _norm(spec.label)
        if label != existing.label:
            self._channels.set_label(existing.id, label)
        if spec.hidden != existing.hidden:
            self._channels.set_hidden(existing.id, spec.hidden)
        self._apply_schedules(existing.id, spec.schedules)

    def _apply_schedules(
        self, channel_id: int, specs: tuple[ScheduleSpec, ...]
    ) -> None:
        existing = {
            schedule.id: schedule
            for schedule in self._schedules.list_for_channel(
                channel_id, include_hidden=True
            )
        }
        incoming_ids = {spec.id for spec in specs if spec.id is not None}
        for sid in incoming_ids:
            if sid not in existing:
                raise ManageError(422, f"schedule {sid} does not belong to this channel")
        for sid, schedule in existing.items():
            if sid not in incoming_ids:
                self._schedules.delete(sid)
        for spec in specs:
            if spec.id is None:
                self._add_user_schedule(channel_id, spec)
                continue
            current = existing[spec.id]
            if current.source_key is not None:
                if spec.fields_set & _TIMING_FIELDS:
                    raise ManageError(
                        422, "source-owned schedule timing is not editable"
                    )
                if spec.hidden != current.hidden:
                    self._schedules.set_hidden(spec.id, spec.hidden)
            else:
                self._validate_user_schedule(spec)
                assert spec.days_mask is not None
                assert spec.start_min is not None
                assert spec.end_min is not None
                self._schedules.update_user_fields(
                    spec.id,
                    days_mask=spec.days_mask,
                    start_min=spec.start_min,
                    end_min=spec.end_min,
                    valid_from=_norm(spec.valid_from),
                    valid_to=_norm(spec.valid_to),
                )
                if spec.hidden != current.hidden:
                    self._schedules.set_hidden(spec.id, spec.hidden)

    def _add_user_schedule(self, channel_id: int, spec: ScheduleSpec) -> None:
        self._validate_user_schedule(spec)
        assert spec.days_mask is not None
        assert spec.start_min is not None
        assert spec.end_min is not None
        schedule = self._schedules.add(
            channel_id,
            spec.days_mask,
            spec.start_min,
            spec.end_min,
            valid_from=_norm(spec.valid_from),
            valid_to=_norm(spec.valid_to),
        )
        if spec.hidden:
            self._schedules.set_hidden(schedule.id, True)

    def _serialize(self, station_id: int) -> dict[str, object]:
        station = self._stations.get(station_id)
        assert station is not None
        return serialize_station(
            self._conn, station, datetime.now(UTC), include_hidden=True
        )
