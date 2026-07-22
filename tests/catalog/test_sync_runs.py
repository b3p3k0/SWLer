import sqlite3

import pytest

from swler.catalog.repositories import SyncRunRepository


def test_start_finish_and_read(conn):
    repo = SyncRunRepository(conn)
    run = repo.start("eibi", season="A26")
    assert run.status == "running"
    assert run.season == "A26"
    assert run.finished_at is None

    repo.finish(run.id, status="success", added=3, updated=2, skipped=1, message="ok")
    got = repo.get(run.id)
    assert got.status == "success"
    assert (got.added, got.updated, got.skipped) == (3, 2, 1)
    assert got.message == "ok"
    assert got.finished_at is not None


def test_invalid_source_rejected_by_constraint(conn):
    with pytest.raises(sqlite3.IntegrityError):
        SyncRunRepository(conn).start("user")
