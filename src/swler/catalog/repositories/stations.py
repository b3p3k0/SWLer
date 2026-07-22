"""Station repository.

Source-owned fields (``name``, ``country``, ``source_url``) are refreshed only
while the station is not detached. User-owned state (``notes``, ``hidden``, and
user tags) always survives a refresh. A user edit to the station's identity
(``name``) detaches a source-backed station. Custom (``source='user'``) stations
are hard-deletable; deleting a source-backed station hides it instead.
"""

from __future__ import annotations

from swler.catalog.db import utcnow_iso
from swler.catalog.models import Station
from swler.catalog.repositories.base import Repository, to_station


class StationRepository(Repository):
    def create(
        self,
        name: str,
        source: str,
        *,
        country: str | None = None,
        source_key: str | None = None,
        source_url: str | None = None,
        notes: str = "",
    ) -> Station:
        now = utcnow_iso()
        cur = self._conn.execute(
            "INSERT INTO stations "
            "(name, country, source, source_key, source_url, notes, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (name, country, source, source_key, source_url, notes, now, now),
        )
        station = self.get(int(cur.lastrowid or 0))
        assert station is not None
        return station

    def get(self, station_id: int) -> Station | None:
        row = self._conn.execute(
            "SELECT * FROM stations WHERE id = ?", (station_id,)
        ).fetchone()
        return to_station(row) if row is not None else None

    def get_by_source_key(self, source: str, source_key: str) -> Station | None:
        row = self._conn.execute(
            "SELECT * FROM stations WHERE source = ? AND source_key = ?",
            (source, source_key),
        ).fetchone()
        return to_station(row) if row is not None else None

    def list_all(
        self, *, include_hidden: bool = False, source: str | None = None
    ) -> list[Station]:
        clauses: list[str] = []
        params: list[object] = []
        if not include_hidden:
            clauses.append("hidden = 0")
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM stations{where} ORDER BY name COLLATE NOCASE, id", params
        ).fetchall()
        return [to_station(row) for row in rows]

    def count_visible(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM stations WHERE hidden = 0"
        ).fetchone()
        return int(row[0])

    def rename(self, station_id: int, name: str) -> None:
        """User edit to identity; detaches a source-backed station."""
        self._conn.execute(
            "UPDATE stations SET name = ?, updated_at = ?, "
            "detached = CASE WHEN source = 'user' THEN detached ELSE 1 END "
            "WHERE id = ?",
            (name, utcnow_iso(), station_id),
        )

    def set_country(self, station_id: int, country: str | None) -> None:
        """User edit to identity; detaches a source-backed station."""
        self._conn.execute(
            "UPDATE stations SET country = ?, updated_at = ?, "
            "detached = CASE WHEN source = 'user' THEN detached ELSE 1 END "
            "WHERE id = ?",
            (country, utcnow_iso(), station_id),
        )

    def set_notes(self, station_id: int, notes: str) -> None:
        self._conn.execute(
            "UPDATE stations SET notes = ?, updated_at = ? WHERE id = ?",
            (notes, utcnow_iso(), station_id),
        )

    def set_hidden(self, station_id: int, hidden: bool) -> None:
        self._conn.execute(
            "UPDATE stations SET hidden = ?, updated_at = ? WHERE id = ?",
            (int(hidden), utcnow_iso(), station_id),
        )

    def mark_detached(self, station_id: int) -> None:
        self._conn.execute(
            "UPDATE stations SET detached = 1, updated_at = ? WHERE id = ?",
            (utcnow_iso(), station_id),
        )

    def update_source_fields(
        self,
        station_id: int,
        *,
        name: str,
        country: str | None,
        source_url: str | None,
    ) -> bool:
        """Refresh source-owned fields in one guarded statement.

        No-op (returns False) for custom (``source='user'``) or detached
        stations.
        """
        cur = self._conn.execute(
            "UPDATE stations SET name = ?, country = ?, source_url = ?, "
            "updated_at = ? "
            "WHERE id = ? AND source != 'user' AND detached = 0",
            (name, country, source_url, utcnow_iso(), station_id),
        )
        return cur.rowcount > 0

    def delete(self, station_id: int) -> bool:
        """Hard-delete a custom station, or hide a source-backed one.

        Returns True when the row was hard-deleted.
        """
        station = self.get(station_id)
        if station is None:
            return False
        if station.source == "user":
            self._conn.execute("DELETE FROM stations WHERE id = ?", (station_id,))
            return True
        self.set_hidden(station_id, True)
        return False
