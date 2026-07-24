from contextlib import closing

import pytest

from swler.catalog.db import initialize_database
from swler.config import Settings


@pytest.fixture
def conn(tmp_path):
    database = initialize_database(Settings(db_path=str(tmp_path / "swler.db")))
    with closing(database.connect()) as connection:
        yield connection
