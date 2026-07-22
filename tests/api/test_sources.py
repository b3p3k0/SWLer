"""POST /api/sources/eibi/refresh endpoint: guard, success, 502, 409."""

import threading
from contextlib import closing
from pathlib import Path

from swler.catalog.eibi import EibiError

_SAMPLE = Path(__file__).parent.parent / "catalog" / "fixtures" / "sked-a26-sample.csv"


def _seed(app):
    from swler.catalog.seed import apply_seed

    with closing(app.state.db.connect()) as conn:
        apply_seed(conn)


def test_refresh_success(app_client, monkeypatch):
    client, app = app_client
    _seed(app)
    monkeypatch.setattr(
        "swler.catalog.eibi.default_fetch",
        lambda url: _SAMPLE.read_text(encoding="latin-1"),
    )
    response = client.post("/api/sources/eibi/refresh", json={})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "success"
    assert body["season"] == "a26"
    assert set(body) == {"status", "season", "added", "updated", "hidden", "skipped"}
    # last_refresh in the status envelope now reflects the success.
    refresh = client.get("/api/status").json()["last_refresh"]
    assert refresh["source"] == "eibi"
    assert refresh["status"] == "success"
    assert "hidden" in refresh


def test_refresh_failure_returns_502_and_writes_nothing(app_client, monkeypatch):
    client, app = app_client
    _seed(app)

    def boom(url):
        raise EibiError("fetch failed")

    monkeypatch.setattr("swler.catalog.eibi.default_fetch", boom)
    response = client.post("/api/sources/eibi/refresh", json={})
    assert response.status_code == 502
    with closing(app.state.db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 0
    assert client.get("/api/status").json()["last_refresh"] is None


def test_refresh_single_flight_returns_409(app_client):
    client, app = app_client
    app.state.refresh_lock.acquire()  # simulate an in-progress refresh
    try:
        response = client.post("/api/sources/eibi/refresh", json={})
    finally:
        app.state.refresh_lock.release()
    assert response.status_code == 409
    assert isinstance(app.state.refresh_lock, type(threading.Lock()))


def test_refresh_rejects_malformed_and_non_object_bodies(app_client, monkeypatch):
    """The body must be syntactically valid JSON and exactly ``{}``. Anything
    else is rejected before the lock is taken and before any fetch begins."""
    client, app = app_client
    calls = []
    monkeypatch.setattr(
        "swler.catalog.eibi.default_fetch", lambda url: calls.append(url)
    )
    bodies = (
        b"{",  # syntactically invalid JSON
        b'{"a": }',  # syntactically invalid JSON
        b"",  # empty body is not a JSON object
        b"[]",  # array
        b"null",  # null
        b"1",  # scalar
        b'"x"',  # string scalar
        b"true",  # boolean scalar
        b'{"extra": 1}',  # unexpected key
        b'{"": null}',  # unexpected key (empty name)
    )
    for body in bodies:
        response = client.post(
            "/api/sources/eibi/refresh",
            content=body,
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 422, body
    assert calls == []  # the network fetcher was never invoked
    assert app.state.refresh_lock.acquire(blocking=False)  # lock never leaked
    app.state.refresh_lock.release()
    with closing(app.state.db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 0


def test_refresh_guard(app_client):
    client, _app = app_client
    assert client.post(
        "/api/sources/eibi/refresh",
        content=b"{}",
        headers={"content-type": "text/plain"},
    ).status_code == 415
    assert client.post(
        "/api/sources/eibi/refresh",
        json={},
        headers={"origin": "http://evil.example"},
    ).status_code == 403
