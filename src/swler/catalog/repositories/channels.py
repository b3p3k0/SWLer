"""Channel repository.

A channel with a non-null ``source_key`` is source-owned; NULL means user-added.
Editing the frequency or mode of a source-owned channel detaches the whole
station. User-added channels are hard-deletable; source-owned channels hide.
Channel ``hidden`` is user-owned and survives a refresh.
"""

from __future__ import annotations

from swler.catalog.db import ensure_transaction, utcnow_iso
from swler.catalog.models import Channel
from swler.catalog.repositories.base import Repository, to_channel


class ChannelRepository(Repository):
    def add(
        self,
        station_id: int,
        frequency_hz: int,
        mode: str,
        *,
        label: str | None = None,
        passband_hz: int | None = None,
        source_key: str | None = None,
    ) -> Channel:
        now = utcnow_iso()
        cur = self._conn.execute(
            "INSERT INTO channels "
            "(station_id, label, frequency_hz, mode, passband_hz, source_key, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (station_id, label, frequency_hz, mode, passband_hz, source_key, now, now),
        )
        channel = self.get(int(cur.lastrowid or 0))
        assert channel is not None
        return channel

    def get(self, channel_id: int) -> Channel | None:
        row = self._conn.execute(
            "SELECT * FROM channels WHERE id = ?", (channel_id,)
        ).fetchone()
        return to_channel(row) if row is not None else None

    def list_for_station(
        self, station_id: int, *, include_hidden: bool = False
    ) -> list[Channel]:
        hidden_clause = "" if include_hidden else " AND hidden = 0"
        rows = self._conn.execute(
            f"SELECT * FROM channels WHERE station_id = ?{hidden_clause} "
            "ORDER BY frequency_hz, id",
            (station_id,),
        ).fetchall()
        return [to_channel(row) for row in rows]

    def count_visible(self) -> int:
        """Visible channels whose parent station is also visible."""
        row = self._conn.execute(
            "SELECT COUNT(*) FROM channels c "
            "JOIN stations s ON s.id = c.station_id "
            "WHERE c.hidden = 0 AND s.hidden = 0"
        ).fetchone()
        return int(row[0])

    def edit_frequency_mode(self, channel_id: int, frequency_hz: int, mode: str) -> None:
        """User edit; detaches the station when the channel is source-owned.

        The channel update and the parent detach are atomic: standalone this
        opens its own transaction, and inside a management request it joins the
        caller's transaction so the whole request commits or rolls back as one.
        """
        channel = self.get(channel_id)
        if channel is None:
            return
        with ensure_transaction(self._conn):
            self._apply_frequency_mode(channel_id, frequency_hz, mode)
            if channel.source_key is not None:
                self._detach_station(channel.station_id)

    def set_label(self, channel_id: int, label: str | None) -> None:
        """User edit; detaches the station when the channel is source-owned.

        Atomic and transaction-aware, like ``edit_frequency_mode``.
        """
        channel = self.get(channel_id)
        if channel is None:
            return
        with ensure_transaction(self._conn):
            self._conn.execute(
                "UPDATE channels SET label = ?, updated_at = ? WHERE id = ?",
                (label, utcnow_iso(), channel_id),
            )
            if channel.source_key is not None:
                self._detach_station(channel.station_id)

    def _apply_frequency_mode(
        self, channel_id: int, frequency_hz: int, mode: str
    ) -> None:
        self._conn.execute(
            "UPDATE channels SET frequency_hz = ?, mode = ?, updated_at = ? WHERE id = ?",
            (frequency_hz, mode, utcnow_iso(), channel_id),
        )

    def _detach_station(self, station_id: int) -> None:
        self._conn.execute(
            "UPDATE stations SET detached = 1, updated_at = ? WHERE id = ?",
            (utcnow_iso(), station_id),
        )

    def set_hidden(self, channel_id: int, hidden: bool) -> None:
        self._conn.execute(
            "UPDATE channels SET hidden = ?, updated_at = ? WHERE id = ?",
            (int(hidden), utcnow_iso(), channel_id),
        )

    def move_user_channel(self, channel_id: int, station_id: int) -> bool:
        """Move a user-owned channel without changing either station's identity."""
        cur = self._conn.execute(
            "UPDATE channels SET station_id = ?, updated_at = ? "
            "WHERE id = ? AND source_key IS NULL",
            (station_id, utcnow_iso(), channel_id),
        )
        return cur.rowcount > 0

    def update_source_fields(
        self,
        channel_id: int,
        *,
        label: str | None,
        frequency_hz: int,
        mode: str,
        passband_hz: int | None,
    ) -> bool:
        """Refresh source-owned fields in one guarded statement.

        Applies only to a source-keyed channel whose parent station is
        source-backed and not detached; leaves user-owned ``hidden`` untouched.
        Returns False (no-op) for user-added channels and detached stations.
        """
        cur = self._conn.execute(
            "UPDATE channels SET label = ?, frequency_hz = ?, mode = ?, "
            "passband_hz = ?, updated_at = ? "
            "WHERE id = ? AND source_key IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM stations s WHERE s.id = channels.station_id "
            "AND s.source != 'user' AND s.detached = 0)",
            (label, frequency_hz, mode, passband_hz, utcnow_iso(), channel_id),
        )
        return cur.rowcount > 0

    def delete(self, channel_id: int) -> bool:
        """Hard-delete a user-added channel, or hide a source-owned one."""
        channel = self.get(channel_id)
        if channel is None:
            return False
        if channel.source_key is None:
            self._conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
            return True
        self.set_hidden(channel_id, True)
        return False
