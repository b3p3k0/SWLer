from contextlib import closing

from fastapi.testclient import TestClient

from swler.catalog.db import initialize_database
from swler.catalog.repositories import StationRepository
from swler.config import Settings
from swler.main import create_app


def test_initialize_creates_dir_and_file(tmp_path):
    path = tmp_path / "nested" / "swler.db"
    db = initialize_database(Settings(db_path=str(path)))
    assert path.exists()
    assert db.path == path


def test_restart_persistence(tmp_path):
    settings = Settings(db_path=str(tmp_path / "swler.db"))
    db = initialize_database(settings)
    with closing(db.connect()) as conn:
        StationRepository(conn).create("Persisted", "user")
    # Re-open from the same path, as a fresh process would.
    reopened = initialize_database(settings)
    with closing(reopened.connect()) as conn:
        names = [s.name for s in StationRepository(conn).list_all()]
    assert names == ["Persisted"]


def test_lifespan_initializes_db(tmp_path):
    settings = Settings(db_path=str(tmp_path / "swler.db"))
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert app.state.db.path == tmp_path / "swler.db"
