import time
from contextlib import closing

from swler.catalog.models import DAILY_MASK
from swler.catalog.repositories import (
    ChannelRepository,
    ScanSetRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)


def _wait_connected(client, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.get("/api/status").json()["radio"]["connected"]:
            return
        time.sleep(0.02)
    raise AssertionError("radio never connected")


def _catalog(app):
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        schedules = ScheduleRepository(conn)
        tags = TagRepository(conn)

        alpha = stations.create("Alpha", "user")
        alpha_one = channels.add(alpha.id, 5_000_000, "AM")
        alpha_two = channels.add(alpha.id, 7_000_000, "AM")
        for channel in (alpha_one, alpha_two):
            schedules.add(channel.id, DAILY_MASK, 0, 1439)
        tags.add_association(
            alpha.id, tags.get_or_create("International").id, "user"
        )

        bravo = stations.create("Bravo", "user")
        bravo_one = channels.add(bravo.id, 6_000_000, "AM")
        schedules.add(bravo_one.id, DAILY_MASK, 0, 1439)

        watch = stations.create("Pirate watch", "user")
        watch_one = channels.add(watch.id, 6_925_000, "USB")
        tags.add_association(
            watch.id, tags.get_or_create("Pirates").id, "user"
        )
    return alpha_one, alpha_two, bravo_one, watch_one


def _start_body(**overrides):
    body = {
        "source": {
            "kind": "quick",
            "q": "",
            "tag": None,
            "include_watch": False,
        },
        "dwell_seconds": 15,
        "loop": True,
        "replace_active": False,
        "passbands": {"AM": 6000, "USB": 2400, "LSB": 2400, "CW": 500},
    }
    body.update(overrides)
    return body


def test_scan_set_crud_order_and_restart_persistence(app_client):
    client, app = app_client
    channels = _catalog(app)
    payload = {
        "name": "Night voices",
        "dwell_seconds": 30,
        "loop": False,
        "channel_ids": [channels[2].id, channels[0].id],
    }
    created = client.post("/api/scan-sets", json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["channel_ids"] == [channels[2].id, channels[0].id]
    assert body["channel_count"] == 2

    listed = client.get("/api/scan-sets").json()["scan_sets"]
    assert [item["name"] for item in listed] == ["Night voices"]
    scan_set_id = body["id"]
    replacement = {
        **payload,
        "name": "Morning voices",
        "channel_ids": [channels[0].id, channels[2].id],
    }
    changed = client.patch(f"/api/scan-sets/{scan_set_id}", json=replacement)
    assert changed.status_code == 200
    assert changed.json()["channel_ids"] == replacement["channel_ids"]
    assert client.get(f"/api/scan-sets/{scan_set_id}").json()["name"] == (
        "Morning voices"
    )

    assert client.request(
        "DELETE", f"/api/scan-sets/{scan_set_id}", json={}
    ).status_code == 204
    assert client.get(f"/api/scan-sets/{scan_set_id}").status_code == 404
    assert client.request(
        "DELETE", f"/api/scan-sets/{scan_set_id}", json={}
    ).status_code == 404


def test_scan_set_strict_validation_conflicts_and_guards(app_client):
    client, app = app_client
    channel = _catalog(app)[0]
    valid = {
        "name": "One",
        "dwell_seconds": 15,
        "loop": True,
        "channel_ids": [channel.id],
    }
    assert client.post("/api/scan-sets", json=valid).status_code == 201
    assert client.post("/api/scan-sets", json=valid).status_code == 409
    assert client.post(
        "/api/scan-sets", json={**valid, "channel_ids": [channel.id, channel.id]}
    ).status_code == 409
    assert client.post(
        "/api/scan-sets", json={**valid, "channel_ids": [999_999]}
    ).status_code == 422
    for patch in (
        {"dwell_seconds": 14},
        {"dwell_seconds": "15"},
        {"loop": 1},
        {"channel_ids": [True]},
        {"extra": 1},
    ):
        assert client.post("/api/scan-sets", json={**valid, **patch}).status_code == 422
    assert client.post(
        "/api/scan-sets",
        content=b"{}",
        headers={"content-type": "text/plain"},
    ).status_code == 415
    assert client.post(
        "/api/scan-sets",
        json=valid,
        headers={"origin": "http://evil.example"},
    ).status_code == 403


def test_quick_start_shared_status_and_controls(app_client, fake_rig):
    client, app = app_client
    alpha_one, alpha_two, bravo_one, _watch = _catalog(app)
    _wait_connected(client)
    fake_rig.received.clear()

    started = client.post("/api/scan/start", json=_start_body())
    assert started.status_code == 200
    state = started.json()
    assert state["queue_length"] == 3
    assert state["current"]["channel_id"] == alpha_one.id
    assert state["next"]["channel_id"] == bravo_one.id
    status = client.get("/api/status").json()["scan"]
    assert status["run_id"] == state["run_id"]
    assert status["source"]["kind"] == "quick"

    paused = client.post("/api/scan/control", json={"action": "pause"})
    assert paused.status_code == 200
    assert paused.json()["state"] == "paused"
    stepped = client.post("/api/scan/control", json={"action": "next"})
    assert stepped.status_code == 200
    assert stepped.json()["current"]["channel_id"] == bravo_one.id
    assert client.post(
        "/api/scan/control", json={"action": "resume"}
    ).status_code == 200
    stopped = client.post("/api/scan/control", json={"action": "stop"})
    assert stopped.status_code == 200
    assert stopped.json()["state"] == "idle"
    assert fake_rig.freq in {
        alpha_one.frequency_hz,
        alpha_two.frequency_hz,
        bravo_one.frequency_hz,
    }


def test_quick_filters_watch_and_active_replacement(app_client):
    client, app = app_client
    _alpha_one, _alpha_two, _bravo_one, watch = _catalog(app)
    _wait_connected(client)

    watch_body = _start_body(
        source={
            "kind": "quick",
            "q": "Pirate",
            "tag": None,
            "include_watch": False,
        }
    )
    assert client.post("/api/scan/start", json=watch_body).status_code == 409
    watch_body["source"]["include_watch"] = True
    first = client.post("/api/scan/start", json=watch_body)
    assert first.status_code == 200
    assert first.json()["current"]["channel_id"] == watch.id
    assert client.post("/api/scan/start", json=watch_body).status_code == 409
    replacement = client.post(
        "/api/scan/start",
        json={**watch_body, "replace_active": True},
    )
    assert replacement.status_code == 200
    assert replacement.json()["run_id"] == first.json()["run_id"] + 1
    client.post("/api/scan/control", json={"action": "stop"})


def test_recipe_preset_crud_and_start(app_client):
    client, app = app_client
    _catalog(app)
    _wait_connected(client)

    created = client.post(
        "/api/scan-sets",
        json={
            "name": "Evening mix",
            "dwell_seconds": 30,
            "loop": True,
            "kind": "category",
            "tags": ["International", "Pirates"],
            "include_watch": True,
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["kind"] == "category"
    assert body["tags"] == ["International", "Pirates"]
    assert body["include_watch"] is True
    assert body["channel_ids"] == []

    started = client.post(
        "/api/scan/start",
        json=_start_body(source={"kind": "set", "scan_set_id": body["id"]}),
    )
    assert started.status_code == 200
    assert started.json()["queue_length"] == 3
    client.post("/api/scan/control", json={"action": "stop"})

    for bad in (
        {"kind": "category", "tags": []},
        {"kind": "category", "tags": ["Nope"]},
        {"kind": "category", "tags": ["Pirates"], "channel_ids": [1]},
        {"kind": "channels", "tags": ["Pirates"]},
        {"kind": "recipe", "tags": ["Pirates"]},
    ):
        response = client.post(
            "/api/scan-sets",
            json={"name": "Bad", "dwell_seconds": 15, "loop": True, **bad},
        )
        assert response.status_code == 422, bad

    # An existing channel set round-trips with default kind fields.
    plain = client.get(f"/api/scan-sets/{body['id']}").json()
    assert plain["kind"] == "category"


def test_category_start_unions_tags_and_defaults_to_watch(app_client):
    client, app = app_client
    alpha_one, alpha_two, _bravo_one, watch = _catalog(app)
    _wait_connected(client)

    started = client.post(
        "/api/scan/start",
        json=_start_body(
            source={"kind": "category", "tags": ["International", "Pirates"]}
        ),
    )
    assert started.status_code == 200
    assert started.json()["queue_length"] == 3
    client.post("/api/scan/control", json={"action": "stop"})

    pirates_only = _start_body(
        source={
            "kind": "category",
            "tags": ["Pirates"],
            "include_watch": False,
        }
    )
    assert client.post("/api/scan/start", json=pirates_only).status_code == 409


def test_saved_start_missing_empty_hidden_and_order(app_client):
    client, app = app_client
    channels = _catalog(app)
    _wait_connected(client)
    with closing(app.state.db.connect()) as conn:
        repo = ScanSetRepository(conn)
        empty = repo.create("Empty")
        ordered = repo.create(
            "Ordered", channel_ids=[channels[2].id, channels[0].id]
        )
        ChannelRepository(conn).set_hidden(channels[2].id, True)

    missing = _start_body(source={"kind": "set", "scan_set_id": 999_999})
    assert client.post("/api/scan/start", json=missing).status_code == 404
    assert client.post(
        "/api/scan/start",
        json=_start_body(source={"kind": "set", "scan_set_id": empty.id}),
    ).status_code == 409
    started = client.post(
        "/api/scan/start",
        json=_start_body(source={"kind": "set", "scan_set_id": ordered.id}),
    )
    assert started.status_code == 200
    assert started.json()["queue_length"] == 1
    assert started.json()["current"]["channel_id"] == channels[0].id
    client.post("/api/scan/control", json={"action": "stop"})


def test_start_and_control_strict_errors(app_client):
    client, app = app_client
    _catalog(app)
    _wait_connected(client)
    for patch in (
        {"dwell_seconds": 14},
        {"dwell_seconds": "15"},
        {"loop": 1},
        {"passbands": {"AM": 2400}},
        {"source": {"kind": "quick", "q": "", "unknown": True}},
        {"source": {"kind": "quick", "q": "", "tag": "Nope"}},
        {"source": {"kind": "category", "tags": []}},
        {"source": {"kind": "category", "tags": ["Nope"]}},
        {"source": {"kind": "category", "tags": ["Pirates", "Pirates"]}},
        {"source": {"kind": "category", "tags": ["Pirates"], "unknown": 1}},
        {"source": {"kind": "set", "scan_set_id": 0}},
        {"unknown": 1},
    ):
        assert client.post("/api/scan/start", json=_start_body(**patch)).status_code == 422
    assert client.post(
        "/api/scan/control", json={"action": "resume"}
    ).status_code == 409
    assert client.post(
        "/api/scan/control", json={"action": "pause"}
    ).status_code == 409
    stopped = client.post("/api/scan/control", json={"action": "stop"})
    assert stopped.status_code == 200
    assert stopped.json()["state"] == "idle"
    assert client.post(
        "/api/scan/control", json={"action": "bogus"}
    ).status_code == 422
    assert client.post(
        "/api/scan/control",
        content=b"{}",
        headers={"content-type": "text/plain"},
    ).status_code == 415


def test_manual_tune_pauses_active_scan(app_client):
    client, app = app_client
    _catalog(app)
    _wait_connected(client)
    assert client.post("/api/scan/start", json=_start_body()).status_code == 200

    tuned = client.post(
        "/api/tune", json={"frequency_hz": 9_930_000, "mode": "AM"}
    )
    assert tuned.status_code == 200
    scan = client.get("/api/status").json()["scan"]
    assert scan["state"] == "paused"
    assert scan["pause_reason"] == "manual_tune"
    client.post("/api/scan/control", json={"action": "stop"})


def test_start_offline_returns_503(offline_client):
    client, _app = offline_client
    response = client.post("/api/scan/start", json=_start_body())
    assert response.status_code == 503
