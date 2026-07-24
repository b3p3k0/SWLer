"""GET /api/stations — station list with server-side filters.

The default call (no params) is byte-compatible with the Card 4 Listen view:
visible stations/channels/schedules only, tri-state per-channel ``on_air``.
Filters (`q`, `tag`, `hidden`, `on_air`) run on the server; the response object
is the shared serialization used by the management endpoints.
"""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from swler.catalog.models import CATEGORY_TAGS
from swler.catalog.repositories import StationRepository
from swler.catalog.view import aggregate_on_air, serialize_station, station_matches

router = APIRouter()


@router.get("/api/stations")
def list_stations(
    request: Request,
    q: str | None = None,
    tag: str | None = None,
    hidden: Literal["exclude", "include", "only"] = "exclude",
    on_air: Literal["any", "yes", "no", "unknown"] = Query("any"),
) -> JSONResponse:
    if tag is not None and tag not in CATEGORY_TAGS:
        raise HTTPException(status_code=422, detail=f"unknown tag: {tag}")
    needle = q.strip().casefold() if q else ""
    include_hidden = hidden in ("include", "only")
    now = datetime.now(UTC)  # one consistent instant for the whole response
    result: list[dict[str, object]] = []
    with closing(request.app.state.db.connect()) as conn:
        for station in StationRepository(conn).list_all(include_hidden=include_hidden):
            if hidden == "only" and not station.hidden:
                continue
            data = serialize_station(conn, station, now, include_hidden=include_hidden)
            channels = cast("list[dict[str, object]]", data["channels"])
            if not station_matches(data, q=needle, tag=tag):
                continue
            if on_air != "any" and aggregate_on_air(channels) != on_air:
                continue
            result.append(data)
    # on_air is time-dependent: responses must never be cached.
    return JSONResponse({"stations": result}, headers={"Cache-Control": "no-store"})
