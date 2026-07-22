"""Tag repository and station-tag associations.

Associations carry a ``source`` in their primary key, so the same tag can be
owned by both a user and a source. Removing a source's associations leaves
user-owned ones intact. Reads deduplicate by tag.
"""

from __future__ import annotations

from swler.catalog.db import utcnow_iso
from swler.catalog.models import StationTag, Tag
from swler.catalog.repositories.base import Repository, to_tag


class TagRepository(Repository):
    def get_or_create(self, name: str) -> Tag:
        row = self._conn.execute("SELECT * FROM tags WHERE name = ?", (name,)).fetchone()
        if row is not None:
            return to_tag(row)
        cur = self._conn.execute(
            "INSERT INTO tags (name, created_at) VALUES (?, ?)", (name, utcnow_iso())
        )
        created = self.get(int(cur.lastrowid or 0))
        assert created is not None
        return created

    def get(self, tag_id: int) -> Tag | None:
        row = self._conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
        return to_tag(row) if row is not None else None

    def list_all(self) -> list[Tag]:
        rows = self._conn.execute(
            "SELECT * FROM tags ORDER BY name COLLATE NOCASE, id"
        ).fetchall()
        return [to_tag(row) for row in rows]

    def add_association(self, station_id: int, tag_id: int, source: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO station_tags (station_id, tag_id, source) "
            "VALUES (?, ?, ?)",
            (station_id, tag_id, source),
        )

    def remove_association(self, station_id: int, tag_id: int, source: str) -> None:
        self._conn.execute(
            "DELETE FROM station_tags WHERE station_id = ? AND tag_id = ? AND source = ?",
            (station_id, tag_id, source),
        )

    def remove_source_associations(self, station_id: int, source: str) -> None:
        self._conn.execute(
            "DELETE FROM station_tags WHERE station_id = ? AND source = ?",
            (station_id, source),
        )

    def tag_ids_for_station(self, station_id: int) -> list[int]:
        rows = self._conn.execute(
            "SELECT DISTINCT tag_id FROM station_tags WHERE station_id = ? "
            "ORDER BY tag_id",
            (station_id,),
        ).fetchall()
        return [int(row["tag_id"]) for row in rows]

    def tags_for_station(self, station_id: int) -> list[Tag]:
        rows = self._conn.execute(
            "SELECT DISTINCT t.* FROM tags t "
            "JOIN station_tags st ON st.tag_id = t.id "
            "WHERE st.station_id = ? ORDER BY t.name COLLATE NOCASE, t.id",
            (station_id,),
        ).fetchall()
        return [to_tag(row) for row in rows]

    def _names_by_source(self, station_id: int, sources: tuple[str, ...]) -> list[str]:
        placeholders = ", ".join("?" for _ in sources)
        rows = self._conn.execute(
            "SELECT DISTINCT t.name FROM tags t "
            "JOIN station_tags st ON st.tag_id = t.id "
            f"WHERE st.station_id = ? AND st.source IN ({placeholders}) "
            "ORDER BY t.name COLLATE NOCASE",
            (station_id, *sources),
        ).fetchall()
        return [str(row["name"]) for row in rows]

    def user_tag_names(self, station_id: int) -> list[str]:
        return self._names_by_source(station_id, ("user",))

    def source_tag_names(self, station_id: int) -> list[str]:
        return self._names_by_source(station_id, ("eibi", "priyom"))

    def associations_for_station(self, station_id: int) -> list[StationTag]:
        rows = self._conn.execute(
            "SELECT station_id, tag_id, source FROM station_tags "
            "WHERE station_id = ? ORDER BY tag_id, source",
            (station_id,),
        ).fetchall()
        return [
            StationTag(
                station_id=int(row["station_id"]),
                tag_id=int(row["tag_id"]),
                source=str(row["source"]),
            )
            for row in rows
        ]
