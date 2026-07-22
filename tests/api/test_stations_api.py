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
