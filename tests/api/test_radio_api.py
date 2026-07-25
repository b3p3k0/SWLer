import asyncio
import time

import pytest

from swler.config import Settings
from swler.main import create_app
from swler.radio.service import TuneDisposition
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
    assert body["generation"] == 1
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
        return TuneDisposition(42, "superseded")

    monkeypatch.setattr(app.state.radio, "tune", fake_superseded)
    response = client.post(
        "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
    )
    assert response.status_code == 200
    assert response.json() == {"status": "superseded", "generation": 42}

    async def fake_shutdown(*args, **kwargs):
        return TuneDisposition(42, "shutdown")

    monkeypatch.setattr(app.state.radio, "tune", fake_shutdown)
    assert (
        client.post(
            "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
        ).status_code
        == 503
    )


@pytest.mark.parametrize(
    ("patch", "wire_command", "expected"),
    [
        ({"rf_gain": 1}, "+L RF 1", 1.0),
        ({"rf_gain": 0.5}, "+L RF 0.5", 0.5),
        ({"squelch": 0}, "+L SQL 0", 0.0),
        ({"squelch": 0.25}, "+L SQL 0.25", 0.25),
        ({"passband_hz": 1800}, "+M USB 1800", 1800),
        ({"agc": "fast"}, "+L AGC 2", "fast"),
        ({"agc": "medium"}, "+L AGC 5", "medium"),
        ({"agc": "slow"}, "+L AGC 3", "slow"),
        ({"preamp": "off"}, "+L PREAMP 0", "off"),
        ({"preamp": "p1"}, "+L PREAMP 1", "p1"),
        ({"preamp": "p2"}, "+L PREAMP 2", "p2"),
        ({"attenuator_db": 20}, "+L ATT 20", 20),
        ({"noise_reduction": True}, "+U NR 1", True),
        ({"noise_blanker": True}, "+U NB 1", True),
        ({"auto_notch": True}, "+U ANF 1", True),
    ],
)
def test_receiver_patch_happy_path(
    app_client, fake_rig, patch, wire_command, expected
):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.received.clear()
    response = client.patch("/api/receiver", json=patch)
    assert response.status_code == 200
    body = response.json()
    field_name = next(iter(patch))
    assert body["changed"] == field_name
    assert body["receiver"][field_name] == expected
    assert set(body["receiver"]) == {
        "passband_hz",
        "rf_gain",
        "squelch",
        "agc",
        "preamp",
        "attenuator_db",
        "noise_reduction",
        "noise_blanker",
        "auto_notch",
    }
    assert wire_command in fake_rig.received


def test_receiver_patch_exactly_one_strict_field_and_no_set_commands(
    app_client, fake_rig
):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.received.clear()
    bad_bodies = [
        {},
        {"rf_gain": None},
        {"rf_gain": True},
        {"rf_gain": "0.5"},
        {"rf_gain": 1.1},
        {"passband_hz": "1800"},
        {"attenuator_db": 10},
        {"noise_reduction": 1},
        {"noise_reduction": "true"},
        {"agc": "off"},
        {"rf_gain": 0.5, "squelch": 0.1},
        {"rf_gain": 0.5, "bogus": False},
    ]
    for body in bad_bodies:
        response = client.patch("/api/receiver", json=body)
        assert response.status_code == 422, (body, response.text)
    assert not any(
        line.startswith(("+L", "+U", "+M")) for line in fake_rig.received
    )


def test_receiver_patch_rejects_filter_for_current_mode_without_setting(
    app_client, fake_rig
):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.received.clear()
    response = client.patch("/api/receiver", json={"passband_hz": 6000})
    assert response.status_code == 422
    assert "current mode USB" in response.json()["detail"]
    assert not any(
        line.startswith(("+L", "+U", "+M")) for line in fake_rig.received
    )


def test_receiver_patch_guard_rejections(app_client):
    client, _app = app_client
    response = client.patch(
        "/api/receiver",
        content=b"rf_gain=0.5",
        headers={"content-type": "text/plain"},
    )
    assert response.status_code == 415
    response = client.patch(
        "/api/receiver",
        json={"rf_gain": 0.5},
        headers={"origin": "http://evil.example"},
    )
    assert response.status_code == 403


def test_receiver_patch_while_disconnected_returns_503(offline_client):
    client, _app = offline_client
    response = client.patch("/api/receiver", json={"rf_gain": 0.5})
    assert response.status_code == 503


def test_receiver_patch_rig_error_returns_502(app_client, fake_rig):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.behaviors["L"] = "rprt_error"
    fake_rig.rprt_code = -9
    response = client.patch("/api/receiver", json={"rf_gain": 0.5})
    assert response.status_code == 502
    assert "-9" in response.json()["detail"]


@pytest.mark.parametrize("rprt_code", [-4, -11])
def test_receiver_patch_unsupported_capability_returns_409(
    app_client, fake_rig, rprt_code
):
    client, _app = app_client
    _wait_connected(client)
    fake_rig.behaviors["L"] = "rprt_error"
    fake_rig.rprt_code = rprt_code
    response = client.patch("/api/receiver", json={"rf_gain": 0.5})
    assert response.status_code == 409
    assert response.json()["detail"] == "receiver control unsupported"
    radio = client.get("/api/status").json()["radio"]
    assert radio["connected"] is True
    assert radio["capabilities"]["controls"]["rf_gain"]["write"] is False


def test_generic_profile_tunes_with_backend_default_and_rejects_ic_control(
    tmp_path, fake_rig
):
    from fastapi.testclient import TestClient

    settings = Settings(
        db_path=str(tmp_path / "generic.db"),
        rigctld_host=fake_rig.host,
        rigctld_port=fake_rig.port,
        radio_profile="generic",
        seed_catalog=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        _wait_connected(client)
        capabilities = client.get("/api/status").json()["radio"]["capabilities"]
        assert capabilities["profile"] == "generic"
        assert capabilities["controls"]["passband_hz"]["write"] is False
        assert capabilities["controls"]["preamp"]["write"] is False
        fake_rig.received.clear()
        response = client.post(
            "/api/tune",
            json={
                "frequency_hz": 9_930_000,
                "mode": "AM",
                "passband_hz": 3000,
            },
        )
        assert response.status_code == 200
        assert response.json()["requested"]["passband_hz"] == 0
        assert "+M AM 0" in fake_rig.received
        response = client.patch("/api/receiver", json={"preamp": "p1"})
        assert response.status_code == 409
        assert "+L PREAMP 1" not in fake_rig.received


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
        "/api/receiver",
        "/api/audio/stream",
        "/api/scan-sets",
        "/api/scan-sets/{scan_set_id}",
        "/api/scan/start",
        "/api/scan/control",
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
