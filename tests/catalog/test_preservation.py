from swler.catalog.repositories import (
    ChannelRepository,
    StationRepository,
    TagRepository,
)


def test_source_update_preserves_user_state(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    tags = TagRepository(conn)

    station = stations.create(
        "Radio X", "eibi", source_key="rx", country="X", source_url="http://x"
    )
    channel = channels.add(station.id, 9_500_000, "AM", label="main", source_key="rx-1")

    stations.set_notes(station.id, "my notes")
    stations.set_hidden(station.id, True)
    channels.set_hidden(channel.id, True)
    music = tags.get_or_create("Music")
    tags.add_association(station.id, music.id, "user")

    # A refresh updates source-owned fields only.
    assert stations.update_source_fields(
        station.id, name="Radio X2", country="Y", source_url="http://y"
    ) is True
    channels.update_source_fields(
        channel.id, label="main2", frequency_hz=9_600_000, mode="USB", passband_hz=None
    )

    got_station = stations.get(station.id)
    got_channel = channels.get(channel.id)
    # Source-owned fields changed.
    assert got_station.name == "Radio X2"
    assert got_station.country == "Y"
    assert got_channel.frequency_hz == 9_600_000
    assert got_channel.label == "main2"
    # User-owned state preserved.
    assert got_station.notes == "my notes"
    assert got_station.hidden is True
    assert got_channel.hidden is True
    assert tags.tag_ids_for_station(station.id) == [music.id]


def test_detached_station_is_not_overwritten(conn):
    stations = StationRepository(conn)
    station = stations.create("Old", "eibi", source_key="k")
    stations.rename(station.id, "User Name")  # detaches
    assert stations.update_source_fields(
        station.id, name="Src Name", country="Z", source_url=None
    ) is False
    assert stations.get(station.id).name == "User Name"
