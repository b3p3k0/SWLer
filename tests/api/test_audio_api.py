import asyncio

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from swler.api.audio import get_audio_stream
from swler.audio.service import AudioService
from swler.config import Settings
from swler.main import create_app
from swler.radio.events import EventBroadcaster
from tests.audio.fakes import SILENT, STEADY, make_service, script_argv, wait_for


def test_unconfigured_returns_503(app_client):
    client, _app = app_client  # app_client has no audio_source configured
    response = client.get("/api/audio/stream")
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]


def _request_for(app) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/audio/stream",
        "headers": [],
        "query_string": b"",
        "app": app,
    }
    return Request(scope)


class _FakeApp:
    """Minimal request.app stand-in carrying only state.audio."""

    class _State:
        pass

    def __init__(self, audio: AudioService) -> None:
        self.state = self._State()
        self.state.audio = audio


@pytest.mark.anyio
async def test_unconfigured_precedes_listener_limit():
    # Unconfigured wins deterministically even with a zero listener budget.
    service = AudioService(
        Settings(audio_source=None), EventBroadcaster(), max_listeners=0
    )
    with pytest.raises(HTTPException) as excinfo:
        await get_audio_stream(_request_for(_FakeApp(service)))
    assert excinfo.value.status_code == 503
    await service.stop()


@pytest.mark.anyio
async def test_listener_limit_returns_429():
    service = make_service(script_argv(STEADY), max_listeners=1)
    async with asyncio.timeout(6.0):
        held = await service.register()
        await held.queue.get()
        with pytest.raises(HTTPException) as excinfo:
            await get_audio_stream(_request_for(_FakeApp(service)))
        assert excinfo.value.status_code == 429
    await service.stop()


@pytest.mark.anyio
async def test_stream_headers_first_bytes_and_disconnect_cleanup():
    service = make_service(script_argv(STEADY))
    async with asyncio.timeout(8.0):
        response = await get_audio_stream(_request_for(_FakeApp(service)))
        assert response.headers["content-type"].startswith("audio/mpeg")
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-accel-buffering"] == "no"
        assert response.headers["x-content-type-options"] == "nosniff"
        stream = response.body_iterator
        first = await anext(stream)
        assert isinstance(first, bytes) and first
        assert service.state.listeners == 1
        # Client disconnect: closing the iterator must unregister the listener.
        await stream.aclose()
        assert service.state.listeners == 0
    await service.stop()


@pytest.mark.anyio
async def test_pre_response_cancellation_unregisters_listener():
    """Cancelling the request while it awaits the first chunk must unregister
    the listener (CancelledError preserved) and reach complete idle cleanup:
    zero listeners, retired supervisor, no idle timer."""
    service = make_service(
        script_argv(SILENT), first_byte_timeout=30.0, first_chunk_timeout=30.0
    )
    async with asyncio.timeout(10.0):
        request_task = asyncio.create_task(
            get_audio_stream(_request_for(_FakeApp(service)))
        )
        await wait_for(lambda: service.state.listeners == 1)
        request_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request_task
        await wait_for(lambda: service.state.listeners == 0)
        await wait_for(
            lambda: service._supervisor is None or service._supervisor.done()
        )
        assert service._idle_timer is None
        assert service.state.state == "stopped"
    await service.stop()


@pytest.mark.anyio
async def test_first_chunk_failure_leaks_nothing():
    service = make_service(
        script_argv(SILENT), first_byte_timeout=0.1, first_chunk_timeout=0.4
    )
    async with asyncio.timeout(8.0):
        with pytest.raises(HTTPException) as excinfo:
            await get_audio_stream(_request_for(_FakeApp(service)))
        assert excinfo.value.status_code == 503
        assert service.state.listeners == 0  # listener not leaked
        # With zero listeners the supervisor winds down; no idle timer leaks.
        await wait_for(
            lambda: service._supervisor is None or service._supervisor.done()
        )
        assert service._idle_timer is None
        assert service.state.state == "stopped"
    await service.stop()


@pytest.mark.anyio
async def test_stream_endpoint_through_real_app(tmp_path):
    """Full app wiring: lifespan-built service replaced with a fake encoder."""
    settings = Settings(db_path=str(tmp_path / "swler.db"))
    app = create_app(settings)
    async with asyncio.timeout(10.0):
        async with app.router.lifespan_context(app):
            # The lifespan-built service is unconfigured; swap in a fake one.
            replacement = make_service(script_argv(STEADY))
            original = app.state.audio
            app.state.audio = replacement
            try:
                response = await get_audio_stream(_request_for(app))
                stream = response.body_iterator
                assert await anext(stream)
                await stream.aclose()
            finally:
                app.state.audio = original
                await replacement.stop()
