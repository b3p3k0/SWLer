from contextlib import closing

import pytest

from swler.catalog.db import initialize_database
from swler.config import Settings


@pytest.fixture
def db(tmp_path):
    return initialize_database(Settings(db_path=str(tmp_path / "swler.db")))


@pytest.fixture
def conn(db):
    with closing(db.connect()) as connection:
        yield connection
