import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from swler.config import Settings
from swler.main import create_app
from tests.radio.fake_rig import FakeRig


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_rig():
    """FakeRig served from a dedicated thread's event loop.

    TestClient runs the app in its own loop and blocks the test thread, so the
    fake cannot share the test's loop.
    """
    rig = FakeRig()
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    asyncio.run_coroutine_threadsafe(rig.start(), loop).result(5)
    yield rig
    rig.assert_only_allowlisted_commands()
    asyncio.run_coroutine_threadsafe(rig.stop(), loop).result(5)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)


@pytest.fixture
def app_client(tmp_path, fake_rig):
    # seed_catalog=False keeps the generic fixture's catalog empty; seeding is
    # exercised on its own in tests/catalog/test_seed.py.
    settings = Settings(
        db_path=str(tmp_path / "swler.db"),
        rigctld_host=fake_rig.host,
        rigctld_port=fake_rig.port,
        seed_catalog=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app


@pytest.fixture
def offline_client(tmp_path):
    """App whose rigctld target has nothing listening (connection refused)."""
    settings = Settings(
        db_path=str(tmp_path / "swler.db"),
        rigctld_host="127.0.0.1",
        rigctld_port=1,  # reserved port, nothing listens; refused immediately
        seed_catalog=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app
