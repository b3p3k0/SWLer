"""Station management endpoints: create, edit, delete/hide, restore."""

import sqlite3
from contextlib import closing

import pytest

from swler.catalog.models import DAILY_MASK
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)

_CHANNEL = {"frequency_hz": 9_930_000, "mode": "AM"}


def _create(client, **overrides):
    body = {"name": "My Station", "channels": [dict(_CHANNEL)]}
    body.update(overrides)
    return client.post("/api/stations", json=body)


def _catalog_fingerprint(app) -> dict[str, list[tuple[object, ...]]]:
    tables = ("stations", "channels", "schedules", "tags", "station_tags")
    with closing(app.state.db.connect()) as conn:
        return {
            table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table}")]
            for table in tables
        }


def _seed_source_station(app):
    """A source-backed station with a source channel + schedule (no download)."""
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        schedules = ScheduleRepository(conn)
        tags = TagRepository(conn)
        station = stations.create(
            "Radio X", "eibi", source_key="rx", country="X"
        )
        channel = channels.add(station.id, 9_500_000, "AM", source_key="rx-1")
        schedule = schedules.add(
            channel.id, DAILY_MASK, 0, 600, source_key="rx-s"
        )
        eibi_tag = tags.get_or_create("International")
        tags.add_association(station.id, eibi_tag.id, "eibi")
    return station.id, channel.id, schedule.id


# -- create ----------------------------------------------------------------


def test_create_happy_path(app_client):
    client, _app = app_client
    response = _create(
        client,
        name="WWV",
        country="  USA  ",
        notes="verbatim  notes",
        tags=["Time signals"],
        channels=[
            {
                "frequency_hz": 10_000_000,
                "mode": "AM",
                "label": "  ",
                "schedules": [{"days_mask": 127, "start_min": 0, "end_min": 1440}],
            }
        ],
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["name"] == "WWV"
    assert body["country"] == "USA"  # trimmed
    assert body["notes"] == "verbatim  notes"  # stored verbatim
    assert body["source"] == "user"
    assert body["tags"] == ["Time signals"]
    assert body["user_tags"] == ["Time signals"]
    assert body["source_tags"] == []
    channel = body["channels"][0]
    assert channel["frequency_hz"] == 10_000_000
    assert channel["label"] is None  # whitespace normalized to null
    assert channel["user_added"] is True
    assert channel["on_air"] is True
    assert channel["schedules"][0]["id"] is not None
    assert channel["schedules"][0]["user_added"] is True


def test_create_rejections(app_client):
    client, _app = app_client
    assert _create(client, name="   ").status_code == 422  # blank name
    assert _create(client, channels=[]).status_code == 422  # no channels
    assert _create(client, tags=["Bogus"]).status_code == 422  # unknown tag
    assert _create(client, channels=[{"frequency_hz": 50, "mode": "AM"}]).status_code == 422
    assert _create(client, channels=[{"frequency_hz": 9_930_000, "mode": "FM"}]).status_code == 422
    # strict types
    assert _create(client, channels=[{"frequency_hz": "9930000", "mode": "AM"}]).status_code == 422
    assert _create(client, notes=None).status_code == 422
    assert client.post(
        "/api/stations",
        json={"name": "X", "channels": [dict(_CHANNEL)], "bogus": 1},
    ).status_code == 422


def test_create_schedule_validation(app_client):
    client, _app = app_client

    def sched(**kw):
        base = {"days_mask": 127, "start_min": 0, "end_min": 600}
        base.update(kw)
        return _create(client, channels=[{**_CHANNEL, "schedules": [base]}])

    assert sched(start_min=600, end_min=600).status_code == 422  # equal
    assert sched(days_mask=0).status_code == 422
    assert sched(end_min=1441).status_code == 422
    assert sched(valid_from="not-a-date").status_code == 422
    assert sched(valid_from="2026-07-31", valid_to="2026-07-01").status_code == 422
    assert sched(days_mask=127, start_min=0, end_min=1440).status_code == 201  # all-day
    # cross-midnight allowed
    assert sched(start_min=1380, end_min=60).status_code == 201


def test_create_user_schedule_explicit_null_fields_422(app_client):
    """RA reproduction: null timing fields must be 422, never a 500."""
    client, _app = app_client
    for field in ("days_mask", "start_min", "end_min"):
        schedule = {"days_mask": 127, "start_min": 0, "end_min": 600, field: None}
        response = _create(
            client, channels=[{**_CHANNEL, "schedules": [schedule]}]
        )
        assert response.status_code == 422, field
        assert "required" in response.json()["detail"]
    # Nothing was created by any of the rejected payloads.
    assert client.get("/api/stations?hidden=include").json() == {"stations": []}


def test_patch_user_schedule_explicit_null_fields_422_and_rollback(app_client):
    client, _app = app_client
    created = _create(
        client,
        channels=[
            {
                **_CHANNEL,
                "schedules": [{"days_mask": 127, "start_min": 0, "end_min": 600}],
            }
        ],
    ).json()
    sid = created["id"]
    cid = created["channels"][0]["id"]
    schid = created["channels"][0]["schedules"][0]["id"]
    before = client.get("/api/stations?hidden=include").json()
    for field in ("days_mask", "start_min", "end_min"):
        schedule = {
            "id": schid,
            "days_mask": 127,
            "start_min": 0,
            "end_min": 600,
            field: None,
        }
        response = client.patch(
            f"/api/stations/{sid}",
            json={
                "name": "Should Not Apply",
                "channels": [{"id": cid, **_CHANNEL, "schedules": [schedule]}],
            },
        )
        assert response.status_code == 422, field
    # Every rejected PATCH rolled back completely.
    assert client.get("/api/stations?hidden=include").json() == before


def test_create_in_payload_duplicate(app_client):
    client, _app = app_client
    response = _create(
        client,
        channels=[dict(_CHANNEL), dict(_CHANNEL)],
    )
    assert response.status_code == 422


# -- patch -----------------------------------------------------------------


def test_patch_user_fields_no_detach(app_client):
    client, _app = app_client
    sid = _create(client).json()["id"]
    body = client.patch(
        f"/api/stations/{sid}",
        json={"notes": "hi", "tags": ["Music"], "hidden": True},
    ).json()
    assert body["notes"] == "hi"
    assert body["user_tags"] == ["Music"]
    assert body["hidden"] is True
    assert body["detached"] is False  # custom station, no detach concept


def test_patch_source_name_and_country_detach(app_client):
    client, app = app_client
    sid, _cid, _schid = _seed_source_station(app)
    assert client.patch(f"/api/stations/{sid}", json={"name": "New"}).json()["detached"] is True
    # reset via repo and test country
    with closing(app.state.db.connect()) as conn:
        conn.execute("UPDATE stations SET detached = 0 WHERE id = ?", (sid,))
    assert client.patch(f"/api/stations/{sid}", json={"country": "Z"}).json()["detached"] is True


def test_patch_notes_and_tags_do_not_detach_source(app_client):
    client, app = app_client
    sid, _cid, _schid = _seed_source_station(app)
    body = client.patch(
        f"/api/stations/{sid}", json={"notes": "n", "hidden": True}
    ).json()
    assert body["detached"] is False
    # source tag preserved, user tags added
    body = client.patch(f"/api/stations/{sid}", json={"tags": ["Music"]}).json()
    assert body["detached"] is False
    assert "International" in body["source_tags"]  # source association intact
    assert body["user_tags"] == ["Music"]
    assert set(body["tags"]) == {"International", "Music"}


def test_patch_source_channel_freq_detaches_unchanged_does_not(app_client):
    client, app = app_client
    sid, cid, _schid = _seed_source_station(app)
    # Resubmit the SAME freq/mode: no change, no detach.
    same = client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"id": cid, "frequency_hz": 9_500_000, "mode": "AM"}]},
    ).json()
    assert same["detached"] is False
    # Change the frequency: detaches.
    changed = client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"id": cid, "frequency_hz": 9_600_000, "mode": "AM"}]},
    ).json()
    assert changed["detached"] is True


def test_patch_channel_desired_state_add_update_delete(app_client):
    client, _app = app_client
    created = _create(
        client, channels=[{"frequency_hz": 5_000_000, "mode": "AM"}]
    ).json()
    sid = created["id"]
    keep_id = created["channels"][0]["id"]
    # Update the kept channel, add a new one; omit nothing yet.
    body = client.patch(
        f"/api/stations/{sid}",
        json={
            "channels": [
                {"id": keep_id, "frequency_hz": 5_000_000, "mode": "USB"},
                {"frequency_hz": 6_000_000, "mode": "AM"},
            ]
        },
    ).json()
    modes = {c["frequency_hz"]: c["mode"] for c in body["channels"]}
    assert modes == {5_000_000: "USB", 6_000_000: "AM"}
    # Now drop the first (user-added) → hard delete.
    body = client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"frequency_hz": 6_000_000, "mode": "AM"}]},
    ).json()
    assert [c["frequency_hz"] for c in body["channels"]] == [6_000_000]


def test_patch_source_channel_omitted_is_hidden(app_client):
    client, app = app_client
    sid, _cid, _schid = _seed_source_station(app)
    # Omit the source channel entirely: it must hide, not delete.
    body = client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"frequency_hz": 7_000_000, "mode": "AM"}]},
    ).json()
    freqs = {c["frequency_hz"]: c for c in body["channels"]}
    assert freqs[9_500_000]["hidden"] is True  # source channel retained + hidden
    assert freqs[7_000_000]["user_added"] is True


def test_patch_last_channel_removal_rejected_for_custom(app_client):
    client, _app = app_client
    sid = _create(client).json()["id"]
    assert client.patch(f"/api/stations/{sid}", json={"channels": []}).status_code == 422


def test_patch_conflict_with_hidden_source_channel(app_client):
    client, app = app_client
    sid, _cid, _schid = _seed_source_station(app)
    # Add a user channel at the source channel's (freq, mode) while omitting it.
    response = client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"frequency_hz": 9_500_000, "mode": "AM"}]},
    )
    assert response.status_code == 409


def test_patch_source_schedule_hide_only(app_client):
    client, app = app_client
    sid, cid, schid = _seed_source_station(app)
    # Hiding a source schedule is allowed.
    ok = client.patch(
        f"/api/stations/{sid}",
        json={
            "channels": [
                {
                    "id": cid,
                    "frequency_hz": 9_500_000,
                    "mode": "AM",
                    "schedules": [{"id": schid, "hidden": True}],
                }
            ]
        },
    )
    assert ok.status_code == 200
    assert ok.json()["channels"][0]["schedules"][0]["hidden"] is True
    # Editing its timing is not.
    bad = client.patch(
        f"/api/stations/{sid}",
        json={
            "channels": [
                {
                    "id": cid,
                    "frequency_hz": 9_500_000,
                    "mode": "AM",
                    "schedules": [{"id": schid, "days_mask": 1, "start_min": 0, "end_min": 60}],
                }
            ]
        },
    )
    assert bad.status_code == 422


def test_patch_user_schedule_update_is_id_stable(app_client):
    client, _app = app_client
    created = _create(
        client,
        channels=[
            {
                **_CHANNEL,
                "schedules": [{"days_mask": 127, "start_min": 0, "end_min": 600}],
            }
        ],
    ).json()
    sid = created["id"]
    cid = created["channels"][0]["id"]
    schid = created["channels"][0]["schedules"][0]["id"]
    body = client.patch(
        f"/api/stations/{sid}",
        json={
            "channels": [
                {
                    "id": cid,
                    **_CHANNEL,
                    "schedules": [
                        {"id": schid, "days_mask": 31, "start_min": 60, "end_min": 120}
                    ],
                }
            ]
        },
    ).json()
    schedule = body["channels"][0]["schedules"][0]
    assert schedule["id"] == schid  # id preserved on update
    assert schedule["days_mask"] == 31
    assert schedule["start_min"] == 60


def test_patch_unknown_ids(app_client):
    client, _app = app_client
    sid = _create(client).json()["id"]
    assert client.patch("/api/stations/999999", json={"notes": "x"}).status_code == 404
    assert client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"id": 999999, "frequency_hz": 9_930_000, "mode": "AM"}]},
    ).status_code == 422


def test_full_form_patch_with_only_notes_change_does_not_detach(app_client):
    """RA reproduction: the form resubmits name/country/channels unchanged;
    only a real normalized change may detach."""
    client, app = app_client
    sid, cid, schid = _seed_source_station(app)
    body = client.patch(
        f"/api/stations/{sid}",
        json={
            "name": "Radio X",  # unchanged
            "country": "X",  # unchanged
            "notes": "only this changed",
            "tags": [],
            "hidden": False,
            "channels": [
                {
                    "id": cid,
                    "frequency_hz": 9_500_000,  # unchanged
                    "mode": "AM",  # unchanged
                    "label": None,  # unchanged
                    "hidden": False,
                    "schedules": [{"id": schid, "hidden": False}],
                }
            ],
        },
    ).json()
    assert body["detached"] is False
    assert body["notes"] == "only this changed"
    # Whitespace-only differences normalize to unchanged too.
    body = client.patch(
        f"/api/stations/{sid}", json={"name": "  Radio X  ", "country": " X "}
    ).json()
    assert body["detached"] is False


def test_real_name_or_country_change_still_detaches(app_client):
    client, app = app_client
    sid, _cid, _schid = _seed_source_station(app)
    assert client.patch(f"/api/stations/{sid}", json={"name": "Actually New"}).json()[
        "detached"
    ] is True
    with closing(app.state.db.connect()) as conn:
        conn.execute("UPDATE stations SET detached = 0 WHERE id = ?", (sid,))
    assert client.patch(f"/api/stations/{sid}", json={"country": "Changed"}).json()[
        "detached"
    ] is True


def test_patch_explicit_null_rejected_for_tags_channels_hidden(app_client):
    client, _app = app_client
    created = _create(client, country="USA").json()
    sid = created["id"]
    assert client.patch(f"/api/stations/{sid}", json={"tags": None}).status_code == 422
    assert client.patch(f"/api/stations/{sid}", json={"channels": None}).status_code == 422
    assert client.patch(f"/api/stations/{sid}", json={"hidden": None}).status_code == 422
    # country: null stays a valid explicit clear; omissions stay untouched.
    body = client.patch(f"/api/stations/{sid}", json={"country": None}).json()
    assert body["country"] is None
    assert body["name"] == created["name"]  # untouched by omission


def test_duplicate_ids_rejected_before_mutation(app_client):
    client, _app = app_client
    created = _create(
        client,
        channels=[
            {
                **_CHANNEL,
                "schedules": [{"days_mask": 127, "start_min": 0, "end_min": 600}],
            }
        ],
    ).json()
    sid = created["id"]
    cid = created["channels"][0]["id"]
    schid = created["channels"][0]["schedules"][0]["id"]
    before = client.get("/api/stations?hidden=include").json()

    duplicate_channels = client.patch(
        f"/api/stations/{sid}",
        json={
            "name": "Should Not Apply",
            "channels": [
                {"id": cid, "frequency_hz": 9_930_000, "mode": "AM"},
                {"id": cid, "frequency_hz": 5_000_000, "mode": "USB"},
            ],
        },
    )
    assert duplicate_channels.status_code == 422
    duplicate_schedules = client.patch(
        f"/api/stations/{sid}",
        json={
            "name": "Should Not Apply",
            "channels": [
                {
                    "id": cid,
                    "frequency_hz": 9_930_000,
                    "mode": "AM",
                    "schedules": [
                        {"id": schid, "days_mask": 127, "start_min": 0, "end_min": 600},
                        {"id": schid, "days_mask": 1, "start_min": 60, "end_min": 120},
                    ],
                }
            ],
        },
    )
    assert duplicate_schedules.status_code == 422
    # Nothing changed anywhere.
    assert client.get("/api/stations?hidden=include").json() == before


def test_create_rejects_channel_ids(app_client):
    client, _app = app_client
    response = _create(
        client, channels=[{"id": 1, "frequency_hz": 9_930_000, "mode": "AM"}]
    )
    assert response.status_code == 422


def test_patch_atomic_rollback_on_later_failure(app_client):
    client, app = app_client
    sid, cid, schid = _seed_source_station(app)
    # Rename (would detach) plus an illegal source-schedule timing edit: the
    # whole request must roll back, leaving the name and detached flag intact.
    response = client.patch(
        f"/api/stations/{sid}",
        json={
            "name": "Renamed",
            "channels": [
                {
                    "id": cid,
                    "frequency_hz": 9_500_000,
                    "mode": "AM",
                    "schedules": [{"id": schid, "start_min": 5, "end_min": 6, "days_mask": 1}],
                }
            ],
        },
    )
    assert response.status_code == 422
    after = client.get("/api/stations?hidden=include").json()["stations"]
    station = next(s for s in after if s["id"] == sid)
    assert station["name"] == "Radio X"  # rename rolled back
    assert station["detached"] is False


# -- delete / restore ------------------------------------------------------


def test_delete_custom_hard(app_client):
    client, _app = app_client
    sid = _create(client).json()["id"]
    response = client.request("DELETE", f"/api/stations/{sid}", json={})
    assert response.status_code == 200
    assert response.json() == {"status": "deleted"}
    assert client.patch(f"/api/stations/{sid}", json={"notes": "x"}).status_code == 404


def test_delete_source_hides_and_restore(app_client):
    client, app = app_client
    sid, cid, schid = _seed_source_station(app)
    # hide a child first to prove restore leaves child flags alone
    client.patch(
        f"/api/stations/{sid}",
        json={"channels": [{"id": cid, "frequency_hz": 9_500_000, "mode": "AM", "hidden": True}]},
    )
    response = client.request("DELETE", f"/api/stations/{sid}", json={})
    assert response.json() == {"status": "hidden"}
    # idempotent
    assert client.request("DELETE", f"/api/stations/{sid}", json={}).json() == {"status": "hidden"}
    restored = client.request("POST", f"/api/stations/{sid}/restore", json={}).json()
    assert restored["hidden"] is False
    assert restored["channels"][0]["hidden"] is True  # child flag untouched


def test_delete_and_restore_unknown(app_client):
    client, _app = app_client
    assert client.request("DELETE", "/api/stations/999999", json={}).status_code == 404
    assert client.request("POST", "/api/stations/999999/restore", json={}).status_code == 404


# -- merge -----------------------------------------------------------------


def test_merge_preserves_canonical_and_unions_custom_data(app_client):
    client, app = app_client
    canonical_id, canonical_channel_id, canonical_schedule_id = (
        _seed_source_station(app)
    )
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        tags = TagRepository(conn)
        stations.set_notes(canonical_id, "Canonical notes")
        stations.set_hidden(canonical_id, True)
        music = tags.get_or_create("Music")
        tags.add_association(canonical_id, music.id, "user")
        # A source season is importer metadata, not part of the user-visible
        # schedule identity used when consolidating an exact custom duplicate.
        conn.execute(
            "UPDATE schedules SET season_code = 'A26' WHERE id = ?",
            (canonical_schedule_id,),
        )

    duplicate = _create(
        client,
        name="Radio X duplicate",
        notes="Local reception note",
        tags=["Music", "Utilities"],
        channels=[
            {
                "frequency_hz": 9_500_000,
                "mode": "AM",
                "label": "duplicate label",
                "hidden": True,
                "schedules": [
                    {"days_mask": 127, "start_min": 0, "end_min": 600},
                    {"days_mask": 127, "start_min": 600, "end_min": 1200},
                ],
            },
            {
                "frequency_hz": 12_345_000,
                "mode": "USB",
                "label": "Custom service",
                "schedules": [
                    {"days_mask": 31, "start_min": 120, "end_min": 240}
                ],
            },
        ],
    ).json()

    response = client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": duplicate["id"]},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["counts"] == {
        "channels_moved": 1,
        "channels_consolidated": 1,
        "schedules_moved": 2,
        "schedules_deduplicated": 1,
        "tags_added": 1,
        "notes_merged": 1,
    }

    station = body["station"]
    assert station["id"] == canonical_id
    assert station["name"] == "Radio X"
    assert station["country"] == "X"
    assert station["source"] == "eibi"
    assert station["detached"] is False
    assert station["hidden"] is True
    assert station["notes"] == (
        "Canonical notes\n\n"
        "[From merged station: Radio X duplicate]\nLocal reception note"
    )
    assert station["user_tags"] == ["Music", "Utilities"]
    assert station["source_tags"] == ["International"]

    by_frequency = {
        channel["frequency_hz"]: channel for channel in station["channels"]
    }
    source_channel = by_frequency[9_500_000]
    assert source_channel["id"] == canonical_channel_id
    assert source_channel["label"] is None
    assert source_channel["hidden"] is False
    assert {item["id"] for item in source_channel["schedules"]} >= {
        canonical_schedule_id
    }
    assert [(item["start_min"], item["end_min"]) for item in source_channel["schedules"]] == [
        (0, 600),
        (600, 1200),
    ]
    moved_channel = by_frequency[12_345_000]
    assert moved_channel["label"] == "Custom service"
    assert moved_channel["user_added"] is True
    assert moved_channel["schedules"][0]["user_added"] is True
    assert all(
        item["id"] != duplicate["channels"][0]["schedules"][0]["id"]
        for item in source_channel["schedules"]
    )
    assert client.patch(
        f"/api/stations/{duplicate['id']}", json={"notes": "gone"}
    ).status_code == 404
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        assert stations.update_source_fields(
            canonical_id,
            name="Radio X refreshed",
            country="X",
            source_url="http://example.test/source",
        )
        assert channels.get(moved_channel["id"]) is not None


def test_merge_note_copy_and_distinct_note_behavior(app_client):
    client, app = app_client
    canonical_id, _channel_id, _schedule_id = _seed_source_station(app)
    first = _create(client, name="First", notes="Receiver note").json()
    copied = client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": first["id"]},
    ).json()
    assert copied["station"]["notes"] == "Receiver note"
    assert copied["counts"]["notes_merged"] == 1

    second = _create(client, name="Second", notes="  Receiver note  ").json()
    unchanged = client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": second["id"]},
    ).json()
    assert unchanged["station"]["notes"] == "Receiver note"
    assert unchanged["counts"]["notes_merged"] == 0


def test_merge_does_not_repeat_a_previously_appended_note(app_client):
    client, app = app_client
    canonical_id, _channel_id, _schedule_id = _seed_source_station(app)
    with closing(app.state.db.connect()) as conn:
        StationRepository(conn).set_notes(canonical_id, "Canonical note")

    first = _create(client, name="First duplicate", notes="Receiver note").json()
    appended = client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": first["id"]},
    ).json()
    assert appended["counts"]["notes_merged"] == 1

    second = _create(client, name="Second duplicate", notes=" Receiver note ").json()
    unchanged = client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": second["id"]},
    ).json()
    assert unchanged["counts"]["notes_merged"] == 0
    assert unchanged["station"]["notes"].count("Receiver note") == 1


def test_merge_rejects_missing_identity_and_ownership_errors(app_client):
    client, app = app_client
    canonical_id, _channel_id, _schedule_id = _seed_source_station(app)
    custom_a = _create(client, name="A").json()["id"]
    custom_b = _create(
        client,
        name="B",
        channels=[{"frequency_hz": 10_000_000, "mode": "AM"}],
    ).json()["id"]
    other_source_id, _channel_id, _schedule_id = _seed_source_station_named(
        app, "Radio Y", "ry"
    )

    assert client.post(
        "/api/stations/999999/merge", json={"duplicate_id": custom_a}
    ).status_code == 404
    assert client.post(
        f"/api/stations/{canonical_id}/merge", json={"duplicate_id": 999999}
    ).status_code == 404
    assert client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": canonical_id},
    ).status_code == 409
    assert client.post(
        f"/api/stations/{custom_a}/merge", json={"duplicate_id": custom_b}
    ).status_code == 409
    assert client.post(
        f"/api/stations/{canonical_id}/merge",
        json={"duplicate_id": other_source_id},
    ).status_code == 409


def _seed_source_station_named(app, name: str, source_key: str):
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        schedules = ScheduleRepository(conn)
        station = stations.create(name, "eibi", source_key=source_key)
        channel = channels.add(
            station.id, 11_000_000, "AM", source_key=f"{source_key}-channel"
        )
        schedule = schedules.add(
            channel.id,
            DAILY_MASK,
            0,
            600,
            source_key=f"{source_key}-schedule",
        )
    return station.id, channel.id, schedule.id


def test_merge_strict_body_and_same_origin_guard(app_client):
    client, app = app_client
    canonical_id, _channel_id, _schedule_id = _seed_source_station(app)
    duplicate_id = _create(client).json()["id"]
    url = f"/api/stations/{canonical_id}/merge"

    assert client.post(url, json={}).status_code == 422
    assert client.post(
        url, json={"duplicate_id": duplicate_id, "extra": True}
    ).status_code == 422
    assert client.post(url, json={"duplicate_id": str(duplicate_id)}).status_code == 422
    assert client.post(
        url,
        content=b'{"duplicate_id": 1}',
        headers={"content-type": "text/plain"},
    ).status_code == 415
    assert client.post(
        url,
        json={"duplicate_id": duplicate_id},
        headers={"origin": "http://evil.example"},
    ).status_code == 403


def test_merge_rolls_back_every_change_when_final_delete_fails(app_client):
    client, app = app_client
    canonical_id, _channel_id, _schedule_id = _seed_source_station(app)
    duplicate = _create(
        client,
        name="Rollback duplicate",
        notes="must roll back",
        tags=["Utilities"],
        channels=[
            {
                "frequency_hz": 12_345_000,
                "mode": "USB",
                "schedules": [
                    {"days_mask": 127, "start_min": 0, "end_min": 1440}
                ],
            }
        ],
    ).json()
    before = _catalog_fingerprint(app)
    with closing(app.state.db.connect()) as conn:
        conn.execute(
            "CREATE TRIGGER reject_test_station_delete "
            "BEFORE DELETE ON stations "
            f"WHEN OLD.id = {int(duplicate['id'])} "
            "BEGIN SELECT RAISE(ABORT, 'test delete failure'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="test delete failure"):
        client.post(
            f"/api/stations/{canonical_id}/merge",
            json={"duplicate_id": duplicate["id"]},
        )
    assert _catalog_fingerprint(app) == before


# -- guard -----------------------------------------------------------------


def test_mutations_require_json_and_same_origin(app_client):
    client, _app = app_client
    sid = _create(client).json()["id"]
    # non-JSON content type
    assert client.post(
        "/api/stations", content=b"{}", headers={"content-type": "text/plain"}
    ).status_code == 415
    assert client.request(
        "DELETE", f"/api/stations/{sid}", content=b"{}",
        headers={"content-type": "text/plain"},
    ).status_code == 415
    # cross-origin
    assert client.post(
        "/api/stations",
        json={"name": "X", "channels": [dict(_CHANNEL)]},
        headers={"origin": "http://evil.example"},
    ).status_code == 403
