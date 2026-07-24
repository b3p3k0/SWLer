"""GET /api/status — the stable status envelope.

The envelope grows additively as shared services are introduced.
``radio`` (live state), ``audio`` (the audio service state object), ``scan``,
``catalog`` (ready flag plus visible station/channel counts), ``last_refresh``
(latest sync-run summary or null; reading it never triggers a refresh).
"""

from __future__ import annotations

from contextlib import closing

from fastapi import APIRouter, Request

from swler.catalog.models import SyncRun
from swler.catalog.repositories import (
    ChannelRepository,
    StationRepository,
    SyncRunRepository,
)

router = APIRouter()


@router.get("/api/status")
def get_status(request: Request) -> dict[str, object]:
    radio_state = request.app.state.radio.state.as_dict()
    audio_state = request.app.state.audio.state.as_dict()
    with closing(request.app.state.db.connect()) as conn:
        stations = StationRepository(conn).count_visible()
        channels = ChannelRepository(conn).count_visible()
        latest = SyncRunRepository(conn).latest()
    return {
        "radio": radio_state,
        "audio": audio_state,
        "scan": request.app.state.scan.state.as_dict(),
        "catalog": {"ready": True, "stations": stations, "channels": channels},
        "last_refresh": None if latest is None else _refresh_summary(latest),
    }


def _refresh_summary(run: SyncRun) -> dict[str, object]:
    return {
        "source": run.source,
        "season": run.season,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "added": run.added,
        "updated": run.updated,
        "hidden": run.hidden,
        "skipped": run.skipped,
        "message": run.message,
    }
