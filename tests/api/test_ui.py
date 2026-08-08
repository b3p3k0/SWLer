"""Listen page shell and static assets."""

from swler.catalog.models import CATEGORY_TAGS

_FORBIDDEN = (
    "waterfall",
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
    # Card 5 management shell: real controls and dialogs, no dead placeholder.
    assert 'id="btn-add-station"' in body
    assert 'id="show-hidden"' in body
    assert 'id="stations-list"' in body
    assert '<dialog id="station-dialog" class="dialog" aria-labelledby="dialog-title">' in body
    assert 'id="confirm-dialog"' in body
    assert 'id="merge-dialog"' in body
    assert 'id="merge-candidates"' in body
    assert 'id="merge-preview"' in body
    # Stations action feedback is a polite live region.
    assert (
        '<p id="stations-status" class="feedback" role="status" aria-live="polite">'
        in body
    )
    # Station-level detach warning names name and country explicitly.
    assert 'id="station-source-note"' in body
    assert "editing the name or country detaches" in body
    # Channel-level warning keeps naming frequency, mode, and label.
    assert "editing frequency, mode, or label detaches" in body.lower() or (
        "editing frequency, mode, or label" in body
    )
    assert 'id="station-detail"' in body
    assert 'id="stations-mobile-list"' in body
    assert 'id="tpl-station-index-row"' in body
    assert 'id="tpl-directory-station"' in body
    assert 'id="tpl-frequency-row"' in body
    assert 'id="onair-list"' in body
    assert 'id="up-next-list"' in body
    assert 'id="watch-list"' in body
    assert 'id="signal-meter"' in body
    assert 'id="receiver-details"' in body
    assert 'id="scan-run"' in body
    # Scan setup is a fixed chrome section, not a collapsible disclosure, and
    # it sits inside the pinned chrome ahead of the routed views.
    assert '<section id="scan-launch"' in body
    assert "<details class=\"scan-launch\"" not in body
    assert body.index('id="scan-launch"') < body.index('id="view-listen"')
    assert body.index('id="scan-presets"') < body.index('id="view-listen"')
    # Stations keeps its header, search, and category row pinned; sets are
    # reachable from there too.
    assert 'class="stations-sticky"' in body
    assert 'class="listen-sticky"' in body
    assert 'id="btn-manage-sets"' in body
    assert 'id="scan-source"' in body
    assert 'id="scan-toggle"' in body
    assert 'id="scan-sets-view"' in body
    assert 'id="scan-set-list"' in body
    assert 'id="scan-library-list"' in body
    assert 'id="scan-queue-list"' in body
    assert 'data-scan-action="pause"' in body
    # Stop lives in the combined start/stop toggle, not a separate button.
    assert 'data-scan-action="stop"' not in body
    assert ">Hold<" in body
    for control in (
        "filter-width",
        "rf-gain",
        "squelch",
        "agc",
        "preamp",
        "attenuator",
        "noise-reduction",
        "noise-blanker",
        "auto-notch",
    ):
        assert f'id="{control}"' in body
    assert body.count('class="secondary-action nudge"') == 4
    assert 'id="theme-select"' in body
    assert 'id="appearance-select"' in body
    assert 'id="tpl-channel-editor"' in body
    assert 'id="tpl-schedule-editor"' in body
    assert "Station management arrives" not in body  # placeholder removed
    # Card 6 Settings: manual EiBi refresh with attribution and a live region.
    assert 'id="btn-refresh-eibi"' in body
    assert 'id="set-last-refresh"' in body
    assert (
        '<p id="refresh-status" class="feedback" role="status" aria-live="polite">'
        in body
    )
    assert "EiBi" in body and "Priyom" in body and "CC BY-NC-SA" in body
    # Tune feedback is a real polite live region.
    assert '<p id="tune-status" class="feedback" role="status" aria-live="polite">' in body
    # Manual tuning is a semantic disclosure; the summary holds exactly one
    # heading (valid summary content), with the hint outside it.
    assert '<details class="manual" id="manual-details" open>' in body
    assert '<summary class="manual-head"><h2>Manual tuning</h2></summary>' in body
    assert '<p class="manual-hint">' in body
    # Global playback chrome sits outside every routed view, so it remains
    # present while Listen, Stations, or Settings content is swapped.
    assert 'class="app-chrome"' in body
    assert body.index('class="player"') < body.index('id="view-listen"')
    assert 'aria-label="Start listening"' in body
    # The dead toast container is gone.
    assert 'id="messages"' not in body
    # All approved category chips, plus All.
    assert "All" in body
    # Category-scan chips render for every approved tag, scoped apart from
    # the directory filter chips.
    assert 'id="scan-category-tags"' in body
    assert 'id="listen-filters"' in body
    for tag in CATEGORY_TAGS:
        assert f'data-tag="{tag}"' in body
        assert f'data-scan-tag="{tag}"' in body
        assert f'data-set-tag="{tag}"' in body
    # Preset row and save-as-preset controls.
    assert 'id="scan-presets"' in body
    assert 'id="scan-preset-save-row"' in body
    assert 'id="scan-set-recipe"' in body
    # All four modes, including CW.
    for mode in ("AM", "USB", "LSB", "CW"):
        assert f'data-mode="{mode}"' in mode or f'data-mode="{mode}"' in body
    lowered = body.lower()
    for term in _FORBIDDEN:
        assert term not in lowered, term
    # No invented location pill (Card 5 does ship a real Add station control).
    assert "FM05nc" not in body


def test_health_json_unchanged(app_client):
    client, _app = app_client
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"]


def test_static_assets_served(app_client):
    client, _app = app_client
    favicon = client.get("/static/favicon.svg")
    assert favicon.status_code == 200
    assert "image/svg+xml" in favicon.headers["content-type"]
    css = client.get("/static/css/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    themes = client.get("/static/css/themes.css")
    assert themes.status_code == 200
    assert "text/css" in themes.headers["content-type"]
    for name in (
        "app", "state", "radio", "audio", "stations", "manage",
        "station_form", "sources", "receiver", "theme", "scan",
    ):
        js = client.get(f"/static/js/{name}.js")
        assert js.status_code == 200, name
        assert "javascript" in js.headers["content-type"]
        # Management modules must never inject data as HTML.
        assert "innerHTML" not in js.text
        assert "insertAdjacentHTML" not in js.text
    # No external assets: the page references only local static paths.
    page = client.get("/").text
    assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in page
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
    # Directory is grouped station -> state-classified channels, not cards.
    assert "function sectionGroups(state)" in stations_js
    assert "channels: station.channels" in stations_js
    for state in ("on_air", "up_next", "watch"):
        assert state in stations_js
    assert ".frequency_hz - b.frequency_hz" in stations_js
    assert 'localeCompare(b.station.name' in stations_js
    assert "tpl-directory-station" in stations_js
    assert "tpl-frequency-row" in stations_js
    css = client.get("/static/css/app.css").text
    # Overflow hardening for user/source-derived text.
    assert "overflow-wrap: anywhere" in css
    assert "min-width: 0" in css
    assert ".toast" not in css
    # Broadcast-logbook direction: opaque sticky chrome and flat controls.
    assert "position: sticky" in css
    assert ".app-chrome" in css
    assert ".directory-section" in css
    assert ".onair-station .frequency-table thead" in css
    assert "gradient" not in css.lower()
    assert "box-shadow" not in css.lower()
    assert "border-radius: 999" not in css
    assert "@media (max-width: 767px)" in css
    assert "@media (max-width: 1023px)" in css
    assert '"volume volume volume"' in css
    assert ".volume-row { display: none" not in css
    assert ".signal-meter" in css
    assert ".receiver-strip" in css
    themes_css = client.get("/static/css/themes.css").text
    assert 'html[data-theme="blue-dial"]' in themes_css
    assert 'html[data-theme="archive"]' in themes_css
    assert "gradient" not in themes_css.lower()
    assert "box-shadow" not in themes_css.lower()
    app_js = client.get("/static/js/app.js").text
    # One initial matchMedia decision for the manual-tuning disclosure.
    assert "manual-details" in app_js
    assert "matchMedia" in app_js
    manage_js = client.get("/static/js/manage.js").text
    # Confirmation uses one permanent OK listener with a replaceable action;
    # no per-open add/remove listener dance that can accumulate handlers.
    assert manage_js.count('$("confirm-ok").addEventListener') == 1
    assert "removeEventListener" not in manage_js
    assert "let confirmAction" in manage_js
    assert manage_js.count("confirmAction = null") >= 2  # consumed + close/Escape
    assert 'addEventListener("close"' in manage_js
    # confirmDelete only replaces the action; it registers no listeners.
    confirm_fn = manage_js.split("function confirmDelete", 1)[1].split(
        "\n}", 1
    )[0]
    assert "addEventListener" not in confirm_fn
    # Mutations surface failures to the live region and guard double submits.
    assert 'status(' in manage_js
    assert "button.disabled = true" in manage_js
    assert "finally" in manage_js
    # Desktop master-detail and mobile disclosures share the same station
    # data; source-backed stations expose the explicit duplicate merge flow.
    assert "renderDesktopDetail" in manage_js
    assert "renderMobileList" in manage_js
    assert "Merge duplicate" in manage_js
    assert '/merge`' in manage_js
    assert "duplicate_id: mergeSelected.id" in manage_js
    for count in (
        "channels_moved",
        "channels_consolidated",
        "schedules_moved",
        "schedules_deduplicated",
        "tags_added",
        "notes_merged",
    ):
        assert count in manage_js
    assert "textContent" in manage_js
    assert "new URL(candidate)" in manage_js
    assert 'link.rel = "noopener noreferrer"' in manage_js
    assert "innerHTML" not in manage_js
    # One-second radio SSE frames update row state without rebuilding the
    # master-detail/mobile DOM and collapsing disclosures or moving focus.
    assert "subscribe(updateWorkspaceRadioState)" in manage_js
    assert "subscribe(() =>" not in manage_js
    assert "renderWorkspace();" not in manage_js.split(
        "function updateWorkspaceRadioState", 1
    )[1].split("\n}", 1)[0]
    assert "subscribe(onStoreUpdate)" in stations_js
    theme_js = client.get("/static/js/theme.js").text
    assert "swler.theme" in theme_js
    assert "swler.appearance" in theme_js
    assert "prefers-color-scheme: light" in theme_js
    assert 'addEventListener("storage"' in theme_js
    receiver_js = client.get("/static/js/receiver.js").text
    assert 'fetch("/api/receiver"' in receiver_js
    assert "swler.filter." in receiver_js
    assert "setTimeout" in receiver_js and "150" in receiver_js
    assert "STRENGTH" not in receiver_js
    assert "capabilities?.controls" in receiver_js
    assert "navigator.clipboard.writeText" in receiver_js
    assert "Copy compatibility report" in client.get("/").text
    assert "profile_label" in radio_js
    form_js = client.get("/static/js/station_form.js").text
    assert "save.disabled = true" in form_js
    assert "finally" in form_js
    assert "station-source-note" in form_js
    assert "schedule-count" in form_js
    audio_js = client.get("/static/js/audio.js").text
    # Immediate loading state, standard Stop glyph, and browser media events
    # distinguish playback from encoder/server availability.
    assert 'playbackPhase = "loading"' in audio_js
    assert '"Loading stream…"' in audio_js
    assert '"Buffering…"' in audio_js
    assert '"Listening"' in audio_js
    assert '"Tuning…"' in audio_js
    assert 'icon.textContent = desiredListening ? "■" : "▶"' in audio_js
    assert '!desiredListening && playbackPhase === "stopped"' in audio_js
    for event_name in ("playing", "waiting", "stalled"):
        assert f'"{event_name}"' in audio_js
    scan_js = client.get("/static/js/scan.js").text
    assert 'request("/api/scan/start"' in scan_js
    assert 'fetch("/api/scan/control"' not in scan_js  # shared request helper
    assert 'request("/api/scan/control"' in scan_js
    assert "ensureListening();" in scan_js
    assert "replace_active" in scan_js
    assert "phase_ends_at" in scan_js
    assert "no_listeners" in scan_js
    assert "Round-robin" not in scan_js  # text lives in semantic HTML
    assert "roundRobinDraft" in scan_js
    assert 'method: "DELETE"' in scan_js
    assert "draggable = true" in scan_js
    for key in (
        "swler.scan.dwell",
        "swler.scan.loop",
        "swler.scan.include_watch",
    ):
        assert key in scan_js
    state_js = client.get("/static/js/state.js").text
    assert 'source.addEventListener("scan"' in state_js
    assert "incoming.run_id < store.scan.run_id" in state_js
    assert "fetchScanSets" in state_js
