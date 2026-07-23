import asyncio
import time

import pytest

from swler.config import Settings
from swler.main import create_app
from tests.radio.fake_rig import FakeRig


def _wait_connected(client, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.get("/api/status").json()["radio"]["connected"]:
            return
        time.sleep(0.05)
    raise AssertionError("radio never connected")


def test_tune_happy_path(app_client):
    client, _app = app_client
    _wait_connected(client)
    response = client.post(
        "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "tuned"
    assert body["verified"] is True
    assert body["requested"] == {
        "frequency_hz": 9_930_000,
        "mode": "AM",
        "passband_hz": 6000,
    }
    assert body["readback"] == body["requested"]


def test_tune_validation_rejected(app_client):
    client, _app = app_client
    _wait_connected(client)
    assert (
        client.post("/api/tune", json={"frequency_hz": 99, "mode": "AM"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/tune", json={"frequency_hz": 9_930_000, "mode": "FM"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/tune",
            json={"frequency_hz": 9_930_000, "mode": "AM", "passband_hz": 2400},
        ).status_code
        == 422
    )


def test_tune_guard_rejections(app_client):
    client, _app = app_client
    assert (
        client.post(
            "/api/tune",
            content=b"frequency_hz=1",
            headers={"content-type": "text/plain"},
        ).status_code
        == 415
    )
    assert (
        client.post(
            "/api/tune",
            json={"frequency_hz": 9_930_000, "mode": "AM"},
            headers={"origin": "http://evil.example"},
        ).status_code
        == 403
    )
    # A matching Origin is allowed (TestClient serves as http://testserver:80).
    _wait_connected(client)
    assert (
        client.post(
            "/api/tune",
            json={"frequency_hz": 9_930_000, "mode": "AM"},
            headers={"origin": "http://testserver"},
        ).status_code
        == 200
    )


def test_tune_strict_body_rejected_with_no_commands(app_client, fake_rig):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.received.clear()
    bad_bodies = [
        {"frequency_hz": "9930000", "mode": "AM"},  # numeric string
        {"frequency_hz": True, "mode": "AM"},  # boolean
        {"frequency_hz": 9930000.5, "mode": "AM"},  # float
        {"frequency_hz": 9930000, "mode": "AM", "bogus": 1},  # unknown field
        {"frequency_hz": 9930000, "mode": "AM", "passband_hz": "6000"},  # str pb
    ]
    for body in bad_bodies:
        assert client.post("/api/tune", json=body).status_code == 422, body
    # Zero set commands reached the rig for any rejected body.
    assert not any(line.startswith(("+M", "+F")) for line in fake_rig.received)


def test_tune_while_disconnected_returns_503(offline_client):
    client, _app = offline_client
    response = client.post(
        "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
    )
    assert response.status_code == 503


def test_tune_rig_error_returns_502(app_client, fake_rig):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.behaviors["F"] = "rprt_error"
    fake_rig.rprt_code = -9
    response = client.post(
        "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
    )
    assert response.status_code == 502
    assert "-9" in response.json()["detail"]


def test_superseded_and_shutdown_mappings(app_client, monkeypatch):
    client, app = app_client
    _wait_connected(client)

    async def fake_superseded(*args, **kwargs):
        return "superseded"

    monkeypatch.setattr(app.state.radio, "tune", fake_superseded)
    response = client.post(
        "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
    )
    assert response.status_code == 200
    assert response.json() == {"status": "superseded"}

    async def fake_shutdown(*args, **kwargs):
        return "shutdown"

    monkeypatch.setattr(app.state.radio, "tune", fake_shutdown)
    assert (
        client.post(
            "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
        ).status_code
        == 503
    )


@pytest.mark.anyio
async def test_events_endpoint_stream_and_disconnect_cleanup(tmp_path):
    """SSE endpoint: response wiring, first frame, and disconnect cleanup.

    Neither the sync TestClient (cannot cancel an infinite stream) nor httpx's
    ASGITransport (buffers the whole ASGI body before returning) can consume an
    endless SSE response, so this drives the endpoint handler's
    ``StreamingResponse`` body iterator directly. Closing that iterator is
    precisely what Starlette does when a client disconnects, so the production
    cleanup path (the generator's ``finally`` unsubscribe) is exercised
    unmodified. Hard-bounded so a lifecycle regression fails fast.
    """
    from starlette.requests import Request

    from swler.api.radio import get_events

    rig = FakeRig()
    await rig.start()
    try:
        async with asyncio.timeout(10.0):
            settings = Settings(
                db_path=str(tmp_path / "swler.db"),
                rigctld_host=rig.host,
                rigctld_port=rig.port,
            )
            app = create_app(settings)
            async with app.router.lifespan_context(app):
                service = app.state.radio
                while not service.state.connected:
                    await asyncio.sleep(0.02)
                scope = {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/events",
                    "headers": [],
                    "query_string": b"",
                    "app": app,
                }
                response = await get_events(Request(scope))
                assert response.headers["content-type"].startswith(
                    "text/event-stream"
                )
                assert response.headers["cache-control"] == "no-cache"
                assert response.headers["x-accel-buffering"] == "no"
                stream = response.body_iterator
                first = await anext(stream)
                assert first.startswith("event: status\n")
                assert '"connected": true' in first
                assert service.events.subscriber_count == 1
                # Simulate the client disconnect: Starlette closes the
                # response generator, which must unsubscribe.
                await stream.aclose()
                assert service.events.subscriber_count == 0
    finally:
        await rig.stop()


def test_api_route_allowlist(app_client):
    client, app = app_client
    expected = {
        "/api/status",
        "/api/events",
        "/api/tune",
        "/api/audio/stream",
        "/api/stations",
        "/api/stations/{station_id}",
        "/api/stations/{station_id}/merge",
        "/api/stations/{station_id}/restore",
        "/api/sources/eibi/refresh",
    }
    openapi_paths = set(client.get("/openapi.json").json()["paths"])
    assert {p for p in openapi_paths if p.startswith("/api/")} == expected
    route_paths = {getattr(route, "path", "") for route in app.routes}
    assert {p for p in route_paths if p.startswith("/api/")} <= expected
