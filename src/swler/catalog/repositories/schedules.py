"""Schedule repository.

Same ownership rule as channels: a non-null ``source_key`` is source-owned and a
refresh may update or hide it; NULL is user-added and hard-deletable. Schedule
``hidden`` is user-owned and survives a refresh.
"""

from __future__ import annotations

from swler.catalog.db import utcnow_iso
from swler.catalog.models import Schedule
from swler.catalog.repositories.base import Repository, to_schedule


class ScheduleRepository(Repository):
    def add(
        self,
        channel_id: int,
        days_mask: int,
        start_min: int,
        end_min: int,
        *,
        valid_from: str | None = None,
        valid_to: str | None = None,
        season_code: str | None = None,
        source_key: str | None = None,
    ) -> Schedule:
        now = utcnow_iso()
        cur = self._conn.execute(
            "INSERT INTO schedules "
            "(channel_id, days_mask, start_min, end_min, valid_from, valid_to, "
            "season_code, source_key, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                channel_id,
                days_mask,
                start_min,
                end_min,
                valid_from,
                valid_to,
                season_code,
                source_key,
                now,
                now,
            ),
        )
        schedule = self.get(int(cur.lastrowid or 0))
        assert schedule is not None
        return schedule

    def get(self, schedule_id: int) -> Schedule | None:
        row = self._conn.execute(
            "SELECT * FROM schedules WHERE id = ?", (schedule_id,)
        ).fetchone()
        return to_schedule(row) if row is not None else None

    def get_by_source_key(self, channel_id: int, source_key: str) -> Schedule | None:
        row = self._conn.execute(
            "SELECT * FROM schedules WHERE channel_id = ? AND source_key = ?",
            (channel_id, source_key),
        ).fetchone()
        return to_schedule(row) if row is not None else None

    def update_source_fields(
        self,
        schedule_id: int,
        *,
        days_mask: int,
        start_min: int,
        end_min: int,
        valid_from: str | None,
        valid_to: str | None,
        season_code: str | None,
    ) -> bool:
        """Refresh source-owned fields in one guarded statement.

        Applies only to a source-keyed schedule whose parent station is
        source-backed and not detached; leaves user-owned ``hidden`` untouched.
        Returns False (no-op) for user-added schedules and detached stations.
        """
        cur = self._conn.execute(
            "UPDATE schedules SET days_mask = ?, start_min = ?, end_min = ?, "
            "valid_from = ?, valid_to = ?, season_code = ?, updated_at = ? "
            "WHERE id = ? AND source_key IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM channels c JOIN stations s ON s.id = c.station_id "
            "WHERE c.id = schedules.channel_id "
            "AND s.source != 'user' AND s.detached = 0)",
            (
                days_mask,
                start_min,
                end_min,
                valid_from,
                valid_to,
                season_code,
                utcnow_iso(),
                schedule_id,
            ),
        )
        return cur.rowcount > 0

    def update_user_fields(
        self,
        schedule_id: int,
        *,
        days_mask: int,
        start_min: int,
        end_min: int,
        valid_from: str | None,
        valid_to: str | None,
    ) -> bool:
        """Update a user-added schedule in place (id preserved).

        Applies only when ``source_key IS NULL``; returns False for source-owned
        schedules, whose timing fields are never user-editable.
        """
        cur = self._conn.execute(
            "UPDATE schedules SET days_mask = ?, start_min = ?, end_min = ?, "
            "valid_from = ?, valid_to = ?, updated_at = ? "
            "WHERE id = ? AND source_key IS NULL",
            (days_mask, start_min, end_min, valid_from, valid_to, utcnow_iso(), schedule_id),
        )
        return cur.rowcount > 0

    def list_for_channel(
        self, channel_id: int, *, include_hidden: bool = False
    ) -> list[Schedule]:
        hidden_clause = "" if include_hidden else " AND hidden = 0"
        rows = self._conn.execute(
            f"SELECT * FROM schedules WHERE channel_id = ?{hidden_clause} "
            "ORDER BY start_min, id",
            (channel_id,),
        ).fetchall()
        return [to_schedule(row) for row in rows]

    def set_hidden(self, schedule_id: int, hidden: bool) -> None:
        self._conn.execute(
            "UPDATE schedules SET hidden = ?, updated_at = ? WHERE id = ?",
            (int(hidden), utcnow_iso(), schedule_id),
        )

    def move_user_schedule(self, schedule_id: int, channel_id: int) -> bool:
        """Move a user-owned schedule without editing its timing or visibility."""
        cur = self._conn.execute(
            "UPDATE schedules SET channel_id = ?, updated_at = ? "
            "WHERE id = ? AND source_key IS NULL",
            (channel_id, utcnow_iso(), schedule_id),
        )
        return cur.rowcount > 0

    def delete(self, schedule_id: int) -> bool:
        """Hard-delete a user-added schedule, or hide a source-owned one."""
        schedule = self.get(schedule_id)
        if schedule is None:
            return False
        if schedule.source_key is None:
            self._conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            return True
        self.set_hidden(schedule_id, True)
        return False
