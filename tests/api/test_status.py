import time
from contextlib import closing

from swler.catalog.repositories import (
    ChannelRepository,
    StationRepository,
    SyncRunRepository,
)


def _wait_for_radio(client, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get("/api/status").json()
        if body["radio"]["connected"]:
            return body
        time.sleep(0.05)
    raise AssertionError("radio never connected")


def test_envelope_shape_is_stable(app_client):
    client, _app = app_client
    body = client.get("/api/status").json()
    assert set(body) == {"radio", "audio", "scan", "catalog", "last_refresh"}
    assert body["scan"] == {
        "state": "idle",
        "run_id": 0,
        "source": None,
        "queue_length": 0,
        "index": None,
        "dwell_seconds": 15,
        "loop": True,
        "current": None,
        "next": None,
        "phase_started_at": None,
        "phase_ends_at": None,
        "pause_reason": None,
        "error": None,
    }
    assert set(body["audio"]) == {
        "state",
        "listeners",
        "max_listeners",
        "source",
        "error",
        "started_at",
    }
    assert body["audio"]["state"] == "unconfigured"  # no audio_source configured
    assert body["audio"]["listeners"] == 0
    assert body["audio"]["source"] is None
    assert body["audio"]["started_at"] is None
    assert set(body["catalog"]) == {"ready", "stations", "channels"}
    assert body["catalog"]["ready"] is True
    assert set(body["radio"]) == {
        "connected",
        "frequency_hz",
        "mode",
        "passband_hz",
        "rf_gain",
        "squelch",
        "agc",
        "preamp",
        "attenuator_db",
        "noise_reduction",
        "noise_blanker",
        "auto_notch",
        "signal",
        "capabilities",
        "updated_at",
        "error",
    }
    assert set(body["radio"]["signal"]) == {
        "strength_db",
        "label",
        "overflow",
    }
    assert body["last_refresh"] is None


def test_radio_section_reflects_rig(app_client, fake_rig):
    client, _app = app_client
    body = _wait_for_radio(client)
    assert body["radio"]["frequency_hz"] == fake_rig.freq
    assert body["radio"]["mode"] == fake_rig.mode
    assert body["radio"]["passband_hz"] == fake_rig.passband
    assert body["radio"]["rf_gain"] == fake_rig.rf_gain
    assert body["radio"]["squelch"] == fake_rig.squelch
    assert body["radio"]["agc"] == "medium"
    assert body["radio"]["preamp"] == "off"
    assert body["radio"]["attenuator_db"] == fake_rig.attenuator_db
    assert body["radio"]["noise_reduction"] is False
    assert body["radio"]["noise_blanker"] is False
    assert body["radio"]["auto_notch"] is False
    assert body["radio"]["signal"] == {
        "strength_db": fake_rig.strength_db,
        "label": "S5",
        "overflow": fake_rig.overflow,
    }
    capabilities = body["radio"]["capabilities"]
    assert capabilities["profile"] == "ic7300"
    assert capabilities["profile_label"] == "Icom IC-7300"
    assert capabilities["compatibility"] == "verified"
    assert capabilities["modes"] == ["AM", "CW", "LSB", "USB"]
    assert capabilities["controls"]["rf_gain"] == {
        "read": True,
        "write": True,
    }
    assert capabilities["signal_meter"] is True
    assert capabilities["overflow"] is True
    assert capabilities["vfo_mode"] is False
    assert capabilities["discovered"] is True


def test_catalog_counts_visible_only(app_client):
    client, app = app_client
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        visible = stations.create("Visible", "user")
        channels.add(visible.id, 5_000_000, "AM")
        hidden_channel = channels.add(visible.id, 6_000_000, "AM")
        channels.set_hidden(hidden_channel.id, True)
        hidden_station = stations.create("Hidden", "user")
        channels.add(hidden_station.id, 7_000_000, "AM")  # parent hidden
        stations.set_hidden(hidden_station.id, True)
    body = client.get("/api/status").json()
    assert body["catalog"]["stations"] == 1
    # Only the visible channel of the visible station counts.
    assert body["catalog"]["channels"] == 1


def test_last_refresh_reports_latest_sync_run(app_client):
    client, app = app_client
    with closing(app.state.db.connect()) as conn:
        runs = SyncRunRepository(conn)
        run = runs.start("eibi", season="A26")
        runs.finish(run.id, status="success", added=5, skipped=2, message="ok")
    body = client.get("/api/status").json()
    refresh = body["last_refresh"]
    assert refresh["source"] == "eibi"
    assert refresh["season"] == "A26"
    assert refresh["status"] == "success"
    assert refresh["added"] == 5
    assert refresh["skipped"] == 2
    assert refresh["message"] == "ok"
    assert refresh["finished_at"] is not None
