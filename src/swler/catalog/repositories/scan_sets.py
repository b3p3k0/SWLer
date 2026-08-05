"""Server-shared scan-set persistence: ordered explicit channel membership
("channels" kind) or a category recipe resolved at scan start ("category")."""

from __future__ import annotations

import json
import sqlite3

from swler.catalog.db import ensure_transaction, utcnow_iso
from swler.catalog.models import CATEGORY_TAGS, ScanSet, ScanSetChannel
from swler.catalog.repositories.base import Repository, to_scan_set

MAX_SCAN_SET_CHANNELS = 500


class ScanSetNotFoundError(LookupError):
    """The requested set does not exist."""


class ScanSetConflictError(ValueError):
    """A name or channel appears more than once."""


class InvalidScanSetError(ValueError):
    """Scan-set fields or referenced channels are invalid."""


class ScanSetRepository(Repository):
    def create(
        self,
        name: str,
        dwell_seconds: int = 15,
        loop: bool = True,
        channel_ids: list[int] | tuple[int, ...] = (),
        *,
        kind: str = "channels",
        tags: list[str] | tuple[str, ...] = (),
        include_watch: bool = True,
    ) -> ScanSet:
        clean_name, ids, clean_tags = self._validate(
            name, dwell_seconds, channel_ids, kind, tags
        )
        now = utcnow_iso()
        try:
            with ensure_transaction(self._conn):
                cur = self._conn.execute(
                    "INSERT INTO scan_sets "
                    "(name, dwell_seconds, loop, kind, tags, include_watch, "
                    "created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        clean_name,
                        dwell_seconds,
                        int(loop),
                        kind,
                        json.dumps(list(clean_tags)) if clean_tags else None,
                        int(include_watch),
                        now,
                        now,
                    ),
                )
                scan_set_id = int(cur.lastrowid or 0)
                self._replace_channels(scan_set_id, ids)
        except sqlite3.IntegrityError as exc:
            if "scan_sets.name" in str(exc):
                raise ScanSetConflictError(
                    f"scan set named {clean_name!r} already exists"
                ) from exc
            raise
        result = self.get(scan_set_id)
        assert result is not None
        return result

    def get(self, scan_set_id: int) -> ScanSet | None:
        row = self._conn.execute(
            "SELECT * FROM scan_sets WHERE id = ?", (scan_set_id,)
        ).fetchone()
        return to_scan_set(row) if row is not None else None

    def list_all(self) -> list[ScanSet]:
        rows = self._conn.execute(
            "SELECT * FROM scan_sets ORDER BY name COLLATE NOCASE, id"
        ).fetchall()
        return [to_scan_set(row) for row in rows]

    def channels(self, scan_set_id: int) -> list[ScanSetChannel]:
        rows = self._conn.execute(
            "SELECT scan_set_id, channel_id, position "
            "FROM scan_set_channels WHERE scan_set_id = ? ORDER BY position",
            (scan_set_id,),
        ).fetchall()
        return [
            ScanSetChannel(
                scan_set_id=int(row["scan_set_id"]),
                channel_id=int(row["channel_id"]),
                position=int(row["position"]),
            )
            for row in rows
        ]

    def channel_ids(self, scan_set_id: int) -> list[int]:
        return [entry.channel_id for entry in self.channels(scan_set_id)]

    def replace(
        self,
        scan_set_id: int,
        *,
        name: str,
        dwell_seconds: int,
        loop: bool,
        channel_ids: list[int] | tuple[int, ...],
        kind: str = "channels",
        tags: list[str] | tuple[str, ...] = (),
        include_watch: bool = True,
    ) -> ScanSet:
        clean_name, ids, clean_tags = self._validate(
            name, dwell_seconds, channel_ids, kind, tags
        )
        if self.get(scan_set_id) is None:
            raise ScanSetNotFoundError(f"scan set {scan_set_id} not found")
        try:
            with ensure_transaction(self._conn):
                self._conn.execute(
                    "UPDATE scan_sets SET name = ?, dwell_seconds = ?, loop = ?, "
                    "kind = ?, tags = ?, include_watch = ?, "
                    "updated_at = ? WHERE id = ?",
                    (
                        clean_name,
                        dwell_seconds,
                        int(loop),
                        kind,
                        json.dumps(list(clean_tags)) if clean_tags else None,
                        int(include_watch),
                        utcnow_iso(),
                        scan_set_id,
                    ),
                )
                self._replace_channels(scan_set_id, ids)
        except sqlite3.IntegrityError as exc:
            if "scan_sets.name" in str(exc):
                raise ScanSetConflictError(
                    f"scan set named {clean_name!r} already exists"
                ) from exc
            raise
        result = self.get(scan_set_id)
        assert result is not None
        return result

    def delete(self, scan_set_id: int) -> bool:
        cur = self._conn.execute(
            "DELETE FROM scan_sets WHERE id = ?", (scan_set_id,)
        )
        return cur.rowcount > 0

    def _validate(
        self,
        name: str,
        dwell_seconds: int,
        channel_ids: list[int] | tuple[int, ...],
        kind: str,
        tags: list[str] | tuple[str, ...],
    ) -> tuple[str, tuple[int, ...], tuple[str, ...]]:
        clean_name = name.strip()
        if not 1 <= len(clean_name) <= 80:
            raise InvalidScanSetError("name must be 1 to 80 characters")
        if isinstance(dwell_seconds, bool) or not 15 <= dwell_seconds <= 60:
            raise InvalidScanSetError("dwell_seconds must be between 15 and 60")
        if kind not in {"channels", "category"}:
            raise InvalidScanSetError("kind must be 'channels' or 'category'")
        clean_tags = tuple(tags)
        if kind == "category":
            if channel_ids:
                raise InvalidScanSetError(
                    "a category recipe may not list channels"
                )
            if not clean_tags:
                raise InvalidScanSetError(
                    "a category recipe must name at least one tag"
                )
            if len(set(clean_tags)) != len(clean_tags):
                raise ScanSetConflictError("recipe tags must be unique")
            for tag in clean_tags:
                if tag not in CATEGORY_TAGS:
                    raise InvalidScanSetError(f"unknown tag: {tag}")
        elif clean_tags:
            raise InvalidScanSetError("a channel set may not carry tags")
        ids = tuple(channel_ids)
        if len(ids) > MAX_SCAN_SET_CHANNELS:
            raise InvalidScanSetError(
                f"scan set may contain at most {MAX_SCAN_SET_CHANNELS} channels"
            )
        if any(
            isinstance(channel_id, bool)
            or not isinstance(channel_id, int)
            or channel_id <= 0
            for channel_id in ids
        ):
            raise InvalidScanSetError("channel IDs must be positive integers")
        if len(set(ids)) != len(ids):
            raise ScanSetConflictError("channel IDs must be unique")
        if ids:
            placeholders = ",".join("?" for _ in ids)
            row = self._conn.execute(
                f"SELECT COUNT(*) FROM channels WHERE id IN ({placeholders})", ids
            ).fetchone()
            if int(row[0]) != len(ids):
                raise InvalidScanSetError("one or more channels do not exist")
        return clean_name, ids, clean_tags

    def _replace_channels(
        self, scan_set_id: int, channel_ids: tuple[int, ...]
    ) -> None:
        self._conn.execute(
            "DELETE FROM scan_set_channels WHERE scan_set_id = ?", (scan_set_id,)
        )
        self._conn.executemany(
            "INSERT INTO scan_set_channels "
            "(scan_set_id, channel_id, position) VALUES (?, ?, ?)",
            (
                (scan_set_id, channel_id, position)
                for position, channel_id in enumerate(channel_ids)
            ),
        )
