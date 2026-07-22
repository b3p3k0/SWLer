import pytest

from swler.catalog.repositories import ChannelRepository, StationRepository


def test_passband_defaults_by_mode(conn):
    station = StationRepository(conn).create("S", "user")
    channel = ChannelRepository(conn).add(station.id, 7_000_000, "CW")
    assert channel.passband_hz is None
    assert channel.effective_passband_hz == 500


def test_edit_source_channel_detaches_station(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM", source_key="c")
    channels.edit_frequency_mode(channel.id, 9_600_000, "USB")
    assert stations.get(station.id).detached is True
    updated = channels.get(channel.id)
    assert updated.frequency_hz == 9_600_000
    assert updated.mode == "USB"


def test_edit_user_channel_does_not_detach(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM")
    channels.edit_frequency_mode(channel.id, 9_600_000, "USB")
    assert stations.get(station.id).detached is False


def test_delete_user_channel_hard(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "user")
    channel = channels.add(station.id, 9_500_000, "AM")
    assert channels.delete(channel.id) is True
    assert channels.get(channel.id) is None


def test_delete_source_channel_hides(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM", source_key="c")
    assert channels.delete(channel.id) is False
    assert channels.get(channel.id).hidden is True


def test_update_source_fields_applies_and_preserves_hidden(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM", source_key="c")
    channels.set_hidden(channel.id, True)
    applied = channels.update_source_fields(
        channel.id, label="x", frequency_hz=9_600_000, mode="USB", passband_hz=3000
    )
    assert applied is True
    got = channels.get(channel.id)
    assert got.frequency_hz == 9_600_000
    assert got.label == "x"
    assert got.hidden is True


def test_update_source_fields_noop_when_station_detached(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM", source_key="c")
    stations.mark_detached(station.id)
    applied = channels.update_source_fields(
        channel.id, label="x", frequency_hz=9_600_000, mode="USB", passband_hz=None
    )
    assert applied is False
    got = channels.get(channel.id)
    assert got.frequency_hz == 9_500_000
    assert got.mode == "AM"


def test_update_source_fields_noop_for_user_added_channel(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM")  # user-added, no source_key
    applied = channels.update_source_fields(
        channel.id, label="x", frequency_hz=9_600_000, mode="USB", passband_hz=None
    )
    assert applied is False
    assert channels.get(channel.id).frequency_hz == 9_500_000


def test_edit_frequency_mode_atomic_rollback(conn, monkeypatch):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM", source_key="c")

    def boom(_station_id):
        raise RuntimeError("injected detach failure")

    monkeypatch.setattr(channels, "_detach_station", boom)
    with pytest.raises(RuntimeError, match="injected"):
        channels.edit_frequency_mode(channel.id, 9_600_000, "USB")
    got = channels.get(channel.id)
    # The channel update rolled back together with the failed detach.
    assert got.frequency_hz == 9_500_000
    assert got.mode == "AM"
    assert stations.get(station.id).detached is False


def test_set_label_detaches_source_channel(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM", source_key="c")
    channels.set_label(channel.id, "new label")
    assert channels.get(channel.id).label == "new label"
    assert stations.get(station.id).detached is True


def test_set_label_does_not_detach_user_channel(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "eibi", source_key="s")
    channel = channels.add(station.id, 9_500_000, "AM")  # user-added
    channels.set_label(channel.id, "x")
    assert stations.get(station.id).detached is False


def test_list_for_station_excludes_hidden(conn):
    stations = StationRepository(conn)
    channels = ChannelRepository(conn)
    station = stations.create("S", "user")
    visible = channels.add(station.id, 5_000_000, "AM")
    hidden = channels.add(station.id, 6_000_000, "AM")
    channels.set_hidden(hidden.id, True)
    assert [c.id for c in channels.list_for_station(station.id)] == [visible.id]
    assert len(channels.list_for_station(station.id, include_hidden=True)) == 2
