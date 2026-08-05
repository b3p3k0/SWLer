"""Bundled content upgrades: breadth, preservation, attribution, and rollback."""

import re
from contextlib import closing

import pytest

from swler.catalog.db import initialize_database
from swler.catalog.repositories import (
    ChannelRepository,
    ScheduleRepository,
    StationRepository,
    TagRepository,
)
from swler.catalog.resources import read_json
from swler.catalog.seed import apply_seed
from swler.config import Settings

EXPECTED_STATIONS = 59
EXPECTED_CHANNELS = 357
PRIYOM_STATIONS = 12
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
PRIYOM_CHANNELS = 77


@pytest.fixture
def db(tmp_path):
    return initialize_database(Settings(db_path=str(tmp_path / "swler.db")))


def _counts(conn):
    return (
        conn.execute("SELECT COUNT(*) FROM stations").fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0],
    )


def _station(conn, source, source_key):
    row = conn.execute(
        "SELECT * FROM stations WHERE source = ? AND source_key = ?",
        (source, source_key),
    ).fetchone()
    assert row is not None
    return row


def test_seed_populates_broad_analog_catalog(db):
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        assert _counts(conn) == (EXPECTED_STATIONS, EXPECTED_CHANNELS)
        assert conn.execute(
            "SELECT value FROM app_meta WHERE key = 'content_version'"
        ).fetchone()[0] == "4"
        assert conn.execute(
            "SELECT value FROM app_meta WHERE key = 'seed_version'"
        ).fetchone()[0] == "1"
        assert conn.execute(
            "SELECT COUNT(*) FROM channels WHERE mode NOT IN ('AM', 'USB', 'LSB', 'CW')"
        ).fetchone()[0] == 0
        wtww = conn.execute(
            "SELECT c.frequency_hz FROM channels c "
            "JOIN stations s ON s.id = c.station_id "
            "WHERE s.source_key = 'wtww' AND c.frequency_hz = 9930000"
        ).fetchone()
        assert wtww is not None


def test_seed_is_idempotent(db):
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        first = _counts(conn)
        notes = conn.execute(
            "SELECT notes FROM stations WHERE source = 'eibi' AND source_key = 'e06'"
        ).fetchone()[0]
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is False
        assert _counts(conn) == first
        assert conn.execute(
            "SELECT notes FROM stations WHERE source = 'eibi' AND source_key = 'e06'"
        ).fetchone()[0] == notes


def test_content_upgrade_adds_missing_rows_and_preserves_user_state(db):
    """A deployed v1 catalog converges without rewriting any user-owned state."""
    with closing(db.connect()) as conn:
        apply_seed(conn)
        conn.execute("DELETE FROM app_meta WHERE key = 'content_version'")
        conn.execute(
            "DELETE FROM stations WHERE source = 'eibi' AND source_key = 's06'"
        )
        e06 = _station(conn, "eibi", "e06")
        e11 = _station(conn, "eibi", "e11")
        conn.execute(
            "UPDATE stations SET name = 'My E06', country = 'My country', "
            "source_url = 'https://local.invalid/e06', detached = 1, hidden = 1, "
            "notes = '' WHERE id = ?",
            (e06["id"],),
        )
        conn.execute(
            "UPDATE stations SET notes = 'Keep my E11 note' WHERE id = ?",
            (e11["id"],),
        )
        e06_channel = conn.execute(
            "SELECT * FROM channels WHERE station_id = ? ORDER BY id LIMIT 1",
            (e06["id"],),
        ).fetchone()
        conn.execute(
            "UPDATE channels SET label = 'My channel label', hidden = 1 WHERE id = ?",
            (e06_channel["id"],),
        )
        conn.execute(
            "DELETE FROM channels WHERE station_id = ? AND source_key = '15615000:USB'",
            (e06["id"],),
        )
        custom_tag = TagRepository(conn).get_or_create("My upgrade tag")
        TagRepository(conn).add_association(e06["id"], custom_tag.id, "user")

        custom = StationRepository(conn).create(
            "My Station", "user", notes="My custom notes"
        )
        custom_channel = ChannelRepository(conn).add(
            custom.id, 12_345_000, "USB", label="My custom channel"
        )
        ScheduleRepository(conn).add(custom_channel.id, 1, 60, 70)
        conn.execute("UPDATE stations SET hidden = 1 WHERE id = ?", (custom.id,))
        custom_before = conn.execute(
            "SELECT * FROM stations WHERE id = ?", (custom.id,)
        ).fetchone()
        channel_before = conn.execute(
            "SELECT * FROM channels WHERE id = ?", (custom_channel.id,)
        ).fetchone()

        assert apply_seed(conn) is True

        upgraded_e06 = _station(conn, "eibi", "e06")
        assert upgraded_e06["name"] == "My E06"
        assert upgraded_e06["country"] == "My country"
        assert upgraded_e06["source_url"] == "https://local.invalid/e06"
        assert (upgraded_e06["detached"], upgraded_e06["hidden"]) == (1, 1)
        assert upgraded_e06["notes"] == ""
        assert _station(conn, "eibi", "e11")["notes"] == "Keep my E11 note"
        assert _station(conn, "eibi", "s06") is not None

        preserved_channel = conn.execute(
            "SELECT label, hidden FROM channels WHERE id = ?", (e06_channel["id"],)
        ).fetchone()
        assert tuple(preserved_channel) == ("My channel label", 1)
        assert conn.execute(
            "SELECT COUNT(*) FROM channels "
            "WHERE station_id = ? AND source_key = '15615000:USB'",
            (e06["id"],),
        ).fetchone()[0] == 0
        assert TagRepository(conn).user_tag_names(e06["id"]) == ["My upgrade tag"]
        assert conn.execute(
            "SELECT * FROM stations WHERE id = ?", (custom.id,)
        ).fetchone() == custom_before
        assert conn.execute(
            "SELECT * FROM channels WHERE id = ?", (custom_channel.id,)
        ).fetchone() == channel_before
        assert conn.execute(
            "SELECT COUNT(*) FROM schedules WHERE channel_id = ?",
            (custom_channel.id,),
        ).fetchone()[0] == 1


def test_content_upgrade_rolls_back_every_change_on_resource_failure(db, monkeypatch):
    import swler.catalog.seed as seed_module

    with closing(db.connect()) as conn:
        apply_seed(conn)
        conn.execute("DELETE FROM app_meta WHERE key = 'content_version'")
        conn.execute(
            "DELETE FROM stations WHERE source = 'eibi' AND source_key = 's06'"
        )
        e06 = _station(conn, "eibi", "e06")
        conn.execute("UPDATE stations SET notes = '' WHERE id = ?", (e06["id"],))
        before = _counts(conn)

        real_read = seed_module.read_json

        def fail_after_eibi(name):
            if name == "seed_hfu.json":
                raise RuntimeError("injected content failure")
            return real_read(name)

        monkeypatch.setattr(seed_module, "read_json", fail_after_eibi)
        with pytest.raises(RuntimeError, match="injected content failure"):
            apply_seed(conn)

        assert _counts(conn) == before
        assert _station(conn, "eibi", "e06")["notes"] == ""
        assert conn.execute(
            "SELECT COUNT(*) FROM stations WHERE source = 'eibi' AND source_key = 's06'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM app_meta WHERE key = 'content_version'"
        ).fetchone()[0] == 0


def test_optional_priyom_absent_still_seeds_required_content(db, monkeypatch):
    monkeypatch.setattr(
        "swler.catalog.seed.optional_json",
        lambda name: None if name == "seed_priyom.json" else read_json(name),
    )
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        assert conn.execute(
            "SELECT COUNT(*) FROM stations WHERE source = 'priyom'"
        ).fetchone()[0] == 0
        assert _counts(conn) == (
            EXPECTED_STATIONS - PRIYOM_STATIONS,
            EXPECTED_CHANNELS - PRIYOM_CHANNELS,
        )


def test_numbers_manifest_and_inactive_hm01_return_watch():
    eibi = read_json("seed_eibi.json")
    priyom = read_json("seed_priyom.json")
    eibi_by_key = {station["key"]: station for station in eibi["stations"]}
    priyom_by_key = {station["key"]: station for station in priyom["stations"]}

    assert {"e06", "e11", "s06", "s11a"} <= eibi_by_key.keys()
    assert {"e07", "m01", "m12", "m14", "v07", "v13", "v21", "v32"} <= (
        priyom_by_key.keys()
    )
    for key in ("e06", "e11", "s06", "s11a"):
        assert eibi_by_key[key]["verified"] == "2026-07-23"
        assert len(eibi_by_key[key]["channels"]) <= 64

    hm01 = priyom_by_key["hm01-return-watch"]
    expected_hz = {
        value * 1000
        for value in (
            9065,
            9155,
            9240,
            9330,
            10345,
            10715,
            10860,
            11435,
            11462,
            11530,
            11635,
            12180,
            13435,
            14375,
            16180,
            17480,
        )
    }
    assert "INACTIVE RETURN WATCH" in hm01["notes"]
    assert {channel["hz"] for channel in hm01["channels"]} == expected_hz
    assert all(channel["mode"] == "AM" for channel in hm01["channels"])
    assert all(channel["schedules"] == [] for channel in hm01["channels"])


def test_pirate_manifest_has_both_analog_modes_for_each_watch_frequency():
    data = read_json("seed_hfu.json")
    by_key = {station["key"]: station for station in data["stations"]}
    expected = {
        "pirate-watch": {
            6875,
            6880,
            6885,
            6900,
            6915,
            6920,
            6925,
            6930,
            6935,
            6940,
            6945,
            6950,
            6955,
            6960,
            6970,
            6975,
        },
        "pirate-watch-na-supplemental": {
            3375,
            4030,
            4060,
            4185,
            5100,
            5185,
            5200,
            15070,
        },
        "pirate-watch-eu-48m": {
            6180,
            6190,
            6195,
            6205,
            6210,
            6260,
            6262,
            6264,
            6270,
            6275,
            6280,
            6290,
            6293,
            6295,
            6300,
            6320,
            6325,
            6380,
            6400,
        },
        "pirate-watch-eu-supplemental": {
            3940,
            5140,
            5775,
            5790,
            5800,
            5810,
            5840,
            5870,
            5880,
            5940,
            5945,
            7640,
        },
    }
    assert by_key.keys() == expected.keys()
    for key, frequencies_khz in expected.items():
        pairs = {
            (channel["hz"], channel["mode"]) for channel in by_key[key]["channels"]
        }
        assert pairs == {
            (frequency_khz * 1000, mode)
            for frequency_khz in frequencies_khz
            for mode in ("AM", "USB")
        }
        assert all(channel["schedules"] == [] for channel in by_key[key]["channels"])


def test_bundled_resources_have_explicit_attribution_and_unique_rows():
    required_urls = {
        "seed_eibi.json": {"http://www.eibispace.de/dx/sked-a26.csv"},
        "seed_hfu.json": {
            "https://www.hfunderground.com/wiki/index.php/List_of_Pirate_Radio_Frequencies",
            "https://www.hfunderground.com/wiki/index.php/Where_Can_I_Find_Pirate_Activity",
        },
        "seed_priyom.json": {
            "https://priyom.org/number-stations/english/e07",
            "https://priyom.org/number-stations/morse/m01",
            "https://priyom.org/number-stations/morse/m12",
            "https://priyom.org/number-stations/morse/m12/fixed-frequency-network",
            "https://priyom.org/number-stations/morse/m14",
            "https://priyom.org/number-stations/other/v07",
            "https://priyom.org/number-stations/other/v13",
            "https://priyom.org/number-stations/other/v21",
            "https://priyom.org/number-stations/other/v32",
            "https://priyom.org/number-stations/digital/hm01",
            "https://priyom.org/military-stations/russia/the-buzzer",
            "https://priyom.org/military-stations/russia/the-pip",
            "https://priyom.org/military-stations/russia/the-squeaky-wheel",
        },
    }
    total_channels = 0
    for name, urls in required_urls.items():
        data = read_json(name)
        source_urls = data["meta"].get("source_urls")
        meta_urls = set(source_urls or [data["meta"]["source_url"]])
        assert urls <= meta_urls
        assert data["meta"]["license"]
        assert _ISO_DATE.fullmatch(data["meta"]["verified"])
        station_keys = [station["key"] for station in data["stations"]]
        assert len(station_keys) == len(set(station_keys))
        for station in data["stations"]:
            assert station["source_url"] in urls
            # Every entry names the concrete date it was checked against the
            # live source; the file-level marker is never older than any row.
            assert _ISO_DATE.fullmatch(station["verified"])
            assert station["verified"] <= data["meta"]["verified"]
            assert "http" in station["notes"]
            pairs = [
                (channel["hz"], channel["mode"]) for channel in station["channels"]
            ]
            assert len(pairs) == len(set(pairs))
            assert set(mode for _, mode in pairs) <= {"AM", "USB", "LSB", "CW"}
            total_channels += len(pairs)
    assert total_channels == EXPECTED_CHANNELS
    assert total_channels >= 100
