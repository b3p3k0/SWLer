"""POST /api/sources/eibi/refresh — manual, on-demand EiBi seasonal refresh.

Same-origin JSON mutation guard (body ``{}``). Non-blocking single-flight: a
second concurrent refresh gets 409 immediately, never queued. Any failure
leaves every table byte-identical (the engine writes nothing on failure) and
returns 502; success returns the counts and publishes ``event: catalog``.
"""

from __future__ import annotations

from contextlib import closing

import anyio
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from swler.api.guards import require_same_origin_json
from swler.catalog.db import Database
from swler.catalog.eibi import EibiError, refresh
from swler.catalog.models import SyncRun

router = APIRouter()


class EmptyBody(BaseModel):
    """The refresh request body must be exactly ``{}`` — no extra fields.

    Declaring it as a Pydantic body makes FastAPI reject non-JSON (400) and any
    array/null/scalar/extra-key body (422) before this endpoint runs, so the
    single-flight lock is never acquired and no network work starts for a
    malformed request.
    """

    model_config = ConfigDict(extra="forbid", strict=True)


@router.post(
    "/api/sources/eibi/refresh",
    dependencies=[Depends(require_same_origin_json)],
)
async def refresh_eibi(request: Request, body: EmptyBody) -> JSONResponse:
    lock = request.app.state.refresh_lock
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="refresh already running")
    try:
        run = await anyio.to_thread.run_sync(_run_refresh, request.app)
    except EibiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    finally:
        lock.release()
    request.app.state.radio.events.publish("catalog", _summary(run))
    return JSONResponse(_summary(run), headers={"Cache-Control": "no-store"})


def _run_refresh(app: FastAPI) -> SyncRun:
    database: Database = app.state.db
    with closing(database.connect()) as conn:
        return refresh(conn)


def _summary(run: SyncRun) -> dict[str, object]:
    return {
        "status": "success",
        "season": run.season,
        "added": run.added,
        "updated": run.updated,
        "hidden": run.hidden,
        "skipped": run.skipped,
    }
