"""Narrow read-only /api/stations projection for the Listen view."""

from contextlib import closing

from swler.catalog.models import DAILY_MASK
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)


def test_empty_catalog(app_client):
    client, _app = app_client
    response = client.get("/api/stations")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"stations": []}


def test_projection_visibility_tags_and_on_air(app_client):
    client, app = app_client
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        schedules = ScheduleRepository(conn)
        tags = TagRepository(conn)

        station = stations.create("CHU", "user", country="Canada")
        always_on = channels.add(station.id, 7_850_000, "AM")
        schedules.add(always_on.id, DAILY_MASK, 0, 1440)  # all day: on air
        never_on = channels.add(station.id, 3_330_000, "AM")
        # Window valid only in the distant past: schedules exist, none active.
        schedules.add(
            never_on.id, DAILY_MASK, 0, 1440, valid_from="2001-01-01",
            valid_to="2001-12-31",
        )
        channels.add(station.id, 14_670_000, "USB")  # no schedules: unknown
        hidden_channel = channels.add(station.id, 6_000_000, "AM")
        channels.set_hidden(hidden_channel.id, True)
        tag = tags.get_or_create("Time signals")
        tags.add_association(station.id, tag.id, "user")

        hidden_station = stations.create("Ghost", "user")
        channels.add(hidden_station.id, 5_000_000, "AM")
        stations.set_hidden(hidden_station.id, True)

    body = client.get("/api/stations").json()
    assert len(body["stations"]) == 1  # hidden station filtered
    got = body["stations"][0]
    assert got["name"] == "CHU"
    assert got["country"] == "Canada"
    assert got["tags"] == ["Time signals"]
    by_freq = {c["frequency_hz"]: c for c in got["channels"]}
    assert set(by_freq) == {7_850_000, 3_330_000, 14_670_000}  # hidden filtered
    assert by_freq[7_850_000]["on_air"] is True
    assert by_freq[3_330_000]["on_air"] is False
    assert by_freq[14_670_000]["on_air"] is None  # unknown, never implied on-air
    schedule = by_freq[7_850_000]["schedules"][0]
    assert schedule["start_min"] == 0
    assert schedule["end_min"] == 1440
    assert schedule["days_mask"] == 127


def test_card4_compatibility_subset(app_client):
    """The default projection keeps the exact keys/types Card 4's JS reads."""
    client, app = app_client
    with closing(app.state.db.connect()) as conn:
        station = StationRepository(conn).create("CHU", "user", country="Canada")
        ChannelRepository(conn).add(station.id, 7_850_000, "AM", label="Eng")
    got = client.get("/api/stations").json()["stations"][0]
    assert isinstance(got["name"], str)
    assert isinstance(got["country"], str)
    assert isinstance(got["tags"], list)
    channel = got["channels"][0]
    assert isinstance(channel["frequency_hz"], int)
    assert isinstance(channel["mode"], str)
    assert channel["label"] == "Eng"
    assert channel["on_air"] is None
    assert isinstance(channel["schedules"], list)


def _seed_filter_fixture(app):
    with closing(app.state.db.connect()) as conn:
        stations = StationRepository(conn)
        channels = ChannelRepository(conn)
        schedules = ScheduleRepository(conn)
        tags = TagRepository(conn)
        # On-air music station.
        a = stations.create("Alpha Radio", "user", country="Canada", notes="jazz set")
        ch_a = channels.add(a.id, 9_930_000, "AM", label="main")
        schedules.add(ch_a.id, DAILY_MASK, 0, 1440)
        tags.add_association(a.id, tags.get_or_create("Music").id, "user")
        # Off-air numbers station.
        b = stations.create("Beta", "user")
        ch_b = channels.add(b.id, 5_000_000, "USB")
        schedules.add(ch_b.id, DAILY_MASK, 0, 1440, valid_from="2001-01-01", valid_to="2001-12-31")
        tags.add_association(b.id, tags.get_or_create("Numbers").id, "user")
        # Unknown-schedule station, hidden.
        c = stations.create("Gamma", "user")
        channels.add(c.id, 15_000_000, "AM")
        stations.set_hidden(c.id, True)
    return a.id, b.id, c.id


def test_search_and_filters(app_client):
    client, app = app_client
    a_id, b_id, c_id = _seed_filter_fixture(app)

    def ids(query):
        return {s["id"] for s in client.get(f"/api/stations{query}").json()["stations"]}

    assert ids("?q=alpha") == {a_id}  # name
    assert ids("?q=canada") == {a_id}  # country
    assert ids("?q=jazz") == {a_id}  # notes
    assert ids("?q=main") == {a_id}  # channel label
    assert ids("?q=9.930") == {a_id}  # formatted MHz
    assert ids("?q=9930000") == {a_id}  # raw Hz
    assert ids("?tag=Numbers") == {b_id}
    assert client.get("/api/stations?tag=Bogus").status_code == 422
    assert ids("?on_air=yes") == {a_id}
    assert ids("?on_air=no") == {b_id}
    assert ids("?on_air=unknown") == set()  # Gamma is hidden by default
    assert ids("") == {a_id, b_id}  # default excludes hidden
    assert ids("?hidden=include") == {a_id, b_id, c_id}
    assert ids("?hidden=only") == {c_id}
    assert ids("?on_air=unknown&hidden=only") == {c_id}
    assert client.get("/api/stations?hidden=bogus").status_code == 422
