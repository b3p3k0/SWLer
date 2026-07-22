"""Sync-run repository (refresh provenance). Populated by the Card 6 refresh."""

from __future__ import annotations

from swler.catalog.db import utcnow_iso
from swler.catalog.models import SyncRun
from swler.catalog.repositories.base import Repository, to_sync_run


class SyncRunRepository(Repository):
    def start(self, source: str, *, season: str | None = None) -> SyncRun:
        cur = self._conn.execute(
            "INSERT INTO sync_runs (source, season, started_at, status) "
            "VALUES (?, ?, ?, 'running')",
            (source, season, utcnow_iso()),
        )
        run = self.get(int(cur.lastrowid or 0))
        assert run is not None
        return run

    def get(self, run_id: int) -> SyncRun | None:
        row = self._conn.execute(
            "SELECT * FROM sync_runs WHERE id = ?", (run_id,)
        ).fetchone()
        return to_sync_run(row) if row is not None else None

    def latest(self) -> SyncRun | None:
        row = self._conn.execute(
            "SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return to_sync_run(row) if row is not None else None

    def finish(
        self,
        run_id: int,
        *,
        status: str,
        added: int = 0,
        updated: int = 0,
        skipped: int = 0,
        message: str = "",
    ) -> None:
        self._conn.execute(
            "UPDATE sync_runs SET status = ?, added = ?, updated = ?, skipped = ?, "
            "message = ?, finished_at = ? WHERE id = ?",
            (status, added, updated, skipped, message, utcnow_iso(), run_id),
        )

    def record_success(
        self,
        source: str,
        season: str | None,
        *,
        started_at: str,
        added: int,
        updated: int,
        hidden: int,
        skipped: int,
        message: str = "",
    ) -> SyncRun:
        """Insert one completed success row (used inside the merge transaction).

        Refresh failures write nothing at all — including here — so the audit
        trail only ever contains successes and ``last_refresh`` stays at the
        previous success after any failure.
        """
        cur = self._conn.execute(
            "INSERT INTO sync_runs (source, season, started_at, finished_at, "
            "status, added, updated, hidden, skipped, message) "
            "VALUES (?, ?, ?, ?, 'success', ?, ?, ?, ?, ?)",
            (
                source,
                season,
                started_at,
                utcnow_iso(),
                added,
                updated,
                hidden,
                skipped,
                message,
            ),
        )
        run = self.get(int(cur.lastrowid or 0))
        assert run is not None
        return run
