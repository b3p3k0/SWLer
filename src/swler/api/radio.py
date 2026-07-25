"""Receive-only radio endpoints and server-sent events."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from swler.api.guards import require_same_origin_json
from swler.radio.client import RigError, RigReportError
from swler.radio.service import (
    RadioService,
    RadioUnavailableError,
    ReceiverUnsupportedError,
    TuneDisposition,
    TuneResult,
)
from swler.scan.service import ScanService, ScanStateError

router = APIRouter()


class TuneBody(BaseModel):
    """Strict: unknown fields, numeric strings, booleans, and floats are 422."""

    model_config = ConfigDict(extra="forbid", strict=True)

    frequency_hz: int
    mode: Literal["AM", "USB", "LSB", "CW"]
    passband_hz: int | None = None


class ReceiverPatchBody(BaseModel):
    """Exactly one strictly typed receive-only field per request."""

    model_config = ConfigDict(extra="forbid", strict=True)

    rf_gain: float | None = None
    squelch: float | None = None
    passband_hz: int | None = None
    agc: Literal["fast", "medium", "slow"] | None = None
    preamp: Literal["off", "p1", "p2"] | None = None
    attenuator_db: Literal[0, 20] | None = None
    noise_reduction: bool | None = None
    noise_blanker: bool | None = None
    auto_notch: bool | None = None

    @field_validator("rf_gain", "squelch", mode="before")
    @classmethod
    def strict_fraction(cls, value: object) -> object:
        if value is None:
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("value must be a float within 0..1")
        numeric = float(value)
        if not 0.0 <= numeric <= 1.0:
            raise ValueError("value must be a float within 0..1")
        return numeric

    @model_validator(mode="after")
    def exactly_one_field(self) -> ReceiverPatchBody:
        if len(self.model_fields_set) != 1:
            raise ValueError("exactly one receiver field is required")
        field_name = next(iter(self.model_fields_set))
        if getattr(self, field_name) is None:
            raise ValueError("receiver field cannot be null")
        return self

    def change(self) -> tuple[str, object]:
        field_name = next(iter(self.model_fields_set))
        return field_name, getattr(self, field_name)


@router.get("/api/events")
async def get_events(request: Request) -> StreamingResponse:
    service: RadioService = request.app.state.radio
    return StreamingResponse(
        sse_stream(service, request.app.state.scan),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable proxy buffering for SSE
        },
    )


async def sse_stream(
    service: RadioService, scan: ScanService | None = None
) -> AsyncIterator[str]:
    """SSE frames: initial status snapshot, then events, with heartbeats."""
    queue = service.events.subscribe()
    try:
        yield _frame("status", json.dumps(service.state.as_dict()))
        if scan is not None:
            yield _frame("scan", json.dumps(scan.state.as_dict()))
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
        if request.app.state.scan.active:
            with suppress(ScanStateError):
                await request.app.state.scan.pause("manual_tune")
        outcome = await service.tune(body.frequency_hz, body.mode, body.passband_hz)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RadioUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RigReportError as exc:
        if exc.code in {-4, -11}:
            raise HTTPException(
                status_code=409, detail="receiver control unsupported"
            ) from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except RigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if isinstance(outcome, TuneResult):
        return {
            "status": "tuned",
            "generation": outcome.generation,
            "requested": outcome.requested,
            "readback": outcome.readback,
            "verified": outcome.verified,
        }
    assert isinstance(outcome, TuneDisposition)
    if outcome.status == "shutdown":
        raise HTTPException(status_code=503, detail="service shutting down")
    return {"status": "superseded", "generation": outcome.generation}


@router.patch(
    "/api/receiver", dependencies=[Depends(require_same_origin_json)]
)
async def patch_receiver(
    body: ReceiverPatchBody, request: Request
) -> dict[str, object]:
    service: RadioService = request.app.state.radio
    field_name, value = body.change()
    try:
        receiver = await service.set_receiver(field_name, value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RadioUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ReceiverUnsupportedError as exc:
        raise HTTPException(
            status_code=409, detail="receiver control unsupported"
        ) from exc
    except RigReportError as exc:
        if exc.code in {-4, -11}:
            raise HTTPException(
                status_code=409, detail="receiver control unsupported"
            ) from exc
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except RigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"changed": field_name, "receiver": receiver.as_dict()}
