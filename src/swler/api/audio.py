"""GET /api/audio/stream — near-live MP3 fan-out endpoint."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from swler.audio.service import (
    AudioService,
    AudioUnavailableError,
    Listener,
    ListenerLimitError,
)

router = APIRouter()

_STREAM_HEADERS = {
    "Cache-Control": "no-store",
    "X-Accel-Buffering": "no",  # disable proxy buffering
    "X-Content-Type-Options": "nosniff",
}


@router.get("/api/audio/stream")
async def get_audio_stream(request: Request) -> StreamingResponse:
    service: AudioService = request.app.state.audio
    # Deterministic precedence: unconfigured (503) before listener limit (429).
    if not service.configured:
        raise HTTPException(status_code=503, detail="audio source not configured")
    try:
        listener = await service.register()
    except ListenerLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except AudioUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # Await the first chunk before committing to a 200, so startup failures
    # produce a real error status and never leak the registered listener.
    # Until the StreamingResponse below owns the listener, every exit path —
    # timeout, cancellation, or any other exception — must unregister it.
    try:
        async with asyncio.timeout(service.first_chunk_timeout):
            first = await listener.queue.get()
    except TimeoutError:
        await service.unregister(listener)
        detail = service.failure_detail() or "audio pipeline failed to start"
        raise HTTPException(status_code=503, detail=detail) from None
    except BaseException:
        # CancelledError included and re-raised; cleanup runs as its own task
        # so a cancelled request can never strand the listener.
        service.unregister_soon(listener)
        raise
    if first is None:  # shutdown raced the request
        await service.unregister(listener)
        raise HTTPException(status_code=503, detail="service shutting down")

    return StreamingResponse(
        _stream(service, listener, first),
        media_type="audio/mpeg",
        headers=_STREAM_HEADERS,
    )


async def _stream(
    service: AudioService, listener: Listener, first: bytes
) -> AsyncIterator[bytes]:
    """Yields chunks; pauses (no timeout) across encoder respawns.

    Only the shutdown sentinel ends the stream from the server side; client
    disconnect runs the ``finally`` unregister.
    """
    try:
        yield first
        while True:
            chunk = await listener.queue.get()
            if chunk is None:
                return
            yield chunk
    finally:
        await service.unregister(listener)
