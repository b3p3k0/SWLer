"""First-run bundled seeding: idempotence, optional Priyom, counts."""

from contextlib import closing

import pytest

from swler.catalog.db import initialize_database
from swler.catalog.repositories import StationRepository
from swler.catalog.seed import apply_seed
from swler.config import Settings


@pytest.fixture
def db(tmp_path):
    return initialize_database(Settings(db_path=str(tmp_path / "swler.db")))


def _counts(conn):
    return (
        conn.execute("SELECT COUNT(*) FROM stations").fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0],
    )


def test_seed_populates_expected_counts(db):
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        stations, channels = _counts(conn)
    assert stations == 19  # 17 EiBi + 1 project + 1 Priyom
    assert channels == 47  # 41 EiBi + 3 project + 3 Priyom
    with closing(db.connect()) as conn:
        wtww = conn.execute(
            "SELECT c.frequency_hz FROM channels c JOIN stations s ON s.id = c.station_id "
            "WHERE s.source_key = 'wtww' AND c.frequency_hz = 9930000"
        ).fetchone()
        assert wtww is not None  # the HI acceptance signal is present


def test_seed_is_idempotent(db):
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        first = _counts(conn)
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is False  # marker present -> no-op
        assert _counts(conn) == first


def test_seed_on_existing_populated_db(db):
    """A pre-existing Card 5 custom station survives first-run seeding."""
    with closing(db.connect()) as conn:
        StationRepository(conn).create("My Station", "user")
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        custom = conn.execute(
            "SELECT COUNT(*) FROM stations WHERE source = 'user' AND source_key IS NULL"
        ).fetchone()[0]
        assert custom == 1  # the pre-existing custom station is untouched


def test_optional_priyom_absent_still_seeds(db, monkeypatch):
    import swler.catalog.resources as resources

    real = resources.optional_json

    def fake_optional(name):
        if name == "seed_priyom.json":
            return None  # simulate the CC BY-NC-SA file removed
        return real(name)

    monkeypatch.setattr("swler.catalog.seed.optional_json", fake_optional)
    with closing(db.connect()) as conn:
        assert apply_seed(conn) is True
        priyom = conn.execute(
            "SELECT COUNT(*) FROM stations WHERE source = 'priyom'"
        ).fetchone()[0]
        stations, channels = _counts(conn)
    assert priyom == 0  # no Priyom rows
    assert stations == 18  # 19 - 1 Priyom station
    assert channels == 44  # 47 - 3 Priyom channels
