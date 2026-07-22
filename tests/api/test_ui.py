"""Listen page shell and static assets."""

_FORBIDDEN = (
    "waterfall",
    "s-meter",
    "meter",
    "ptt",
    "transmit",
    "record",
    "amateur",
)


def test_listen_page_shell(app_client):
    client, _app = app_client
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    # Landmarks and required controls.
    assert "<nav" in body
    assert 'aria-label="Now listening"' in body
    assert 'id="btn-listen"' in body
    assert 'id="tune-form"' in body
    assert 'id="view-stations"' in body
    assert 'id="view-settings"' in body
    # Tune feedback is a real polite live region.
    assert '<p id="tune-status" class="tune-status" role="status" aria-live="polite">' in body
    # Manual tuning is a semantic disclosure; the summary holds exactly one
    # heading (valid summary content), with the hint outside it.
    assert '<details class="manual" id="manual-details" open>' in body
    assert '<summary class="manual-head"><h2>Manual tuning</h2></summary>' in body
    assert '<p class="manual-hint">' in body
    # The dead toast container is gone.
    assert 'id="messages"' not in body
    # All approved category chips, plus All.
    for chip in (
        "All",
        "International",
        "Music",
        "Religious",
        "Time signals",
        "Numbers",
        "Utilities",
        "Pirates",
        "Aviation",
    ):
        assert chip in body
    # All four modes, including CW.
    for mode in ("AM", "USB", "LSB", "CW"):
        assert f'data-mode="{mode}"' in mode or f'data-mode="{mode}"' in body
    lowered = body.lower()
    for term in _FORBIDDEN:
        assert term not in lowered, term
    # No dead Card 5 controls and no invented location pill.
    assert "Add station" not in body
    assert "FM05nc" not in body


def test_health_json_unchanged(app_client):
    client, _app = app_client
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"]


def test_static_assets_served(app_client):
    client, _app = app_client
    css = client.get("/static/css/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    for name in ("app", "state", "radio", "audio", "stations"):
        js = client.get(f"/static/js/{name}.js")
        assert js.status_code == 200, name
        assert "javascript" in js.headers["content-type"]
    # No external assets: the page references only local static paths.
    page = client.get("/").text
    assert "http://" not in page.replace("http://testserver", "")
    assert "https://" not in page


def test_static_source_assertions(app_client):
    """Static review of browser-JS behavior that has no Node test rig."""
    client, _app = app_client
    radio_js = client.get("/static/js/radio.js").text
    # Pending marker set on the triggering button and cleaned up in finally.
    assert 'trigger.setAttribute("aria-busy", "true")' in radio_js
    assert "finally" in radio_js
    # Removal is token-guarded per trigger (WeakMap), never unconditional:
    # an older request must not clear a newer request's pending marker.
    assert "new WeakMap()" in radio_js
    assert "pendingTokens.get(trigger) === token" in radio_js
    assert 'if (trigger) trigger.removeAttribute("aria-busy")' not in radio_js
    # Dead toast helper removed.
    assert "toast" not in radio_js
    stations_js = client.get("/static/js/stations.js").text
    # All-day schedules render as Continuous, not 0000–0000.
    assert 'return "Continuous"' in stations_js
    assert "start_min === 0 && entry.end_min === 1440" in stations_js
    css = client.get("/static/css/app.css").text
    # Overflow hardening for user/source-derived text.
    assert "overflow-wrap: anywhere" in css
    assert "min-width: 0" in css
    assert ".toast" not in css
    app_js = client.get("/static/js/app.js").text
    # One initial matchMedia decision for the manual-tuning disclosure.
    assert "manual-details" in app_js
    assert "matchMedia" in app_js
