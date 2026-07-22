"""Radio endpoints: GET /api/events (SSE) and POST /api/tune."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from swler.api.guards import require_same_origin_json
from swler.radio.client import RigError
from swler.radio.service import RadioService, RadioUnavailableError, TuneResult

router = APIRouter()


class TuneBody(BaseModel):
    """Strict: unknown fields, numeric strings, booleans, and floats are 422."""

    model_config = ConfigDict(extra="forbid", strict=True)

    frequency_hz: int
    mode: Literal["AM", "USB", "LSB", "CW"]
    passband_hz: int | None = None


@router.get("/api/events")
async def get_events(request: Request) -> StreamingResponse:
    service: RadioService = request.app.state.radio
    return StreamingResponse(
        sse_stream(service),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable proxy buffering for SSE
        },
    )


async def sse_stream(service: RadioService) -> AsyncIterator[str]:
    """SSE frames: initial status snapshot, then events, with heartbeats."""
    queue = service.events.subscribe()
    try:
        yield _frame("status", json.dumps(service.state.as_dict()))
        while True:
            try:
                async with asyncio.timeout(service.heartbeat_interval):
                    item = await queue.get()
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if item is None:  # broadcaster closed (shutdown)
                return
            event, payload = item
            yield f"event: {event}\ndata: {payload}\n\n"
    finally:
        service.events.unsubscribe(queue)


def _frame(event: str, payload: str) -> str:
    return f"event: {event}\ndata: {payload}\n\n"


@router.post("/api/tune", dependencies=[Depends(require_same_origin_json)])
async def post_tune(body: TuneBody, request: Request) -> dict[str, object]:
    service: RadioService = request.app.state.radio
    try:
        outcome = await service.tune(body.frequency_hz, body.mode, body.passband_hz)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RadioUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if isinstance(outcome, TuneResult):
        return {
            "status": "tuned",
            "requested": outcome.requested,
            "readback": outcome.readback,
            "verified": outcome.verified,
        }
    if outcome == "shutdown":
        raise HTTPException(status_code=503, detail="service shutting down")
    return {"status": "superseded"}
