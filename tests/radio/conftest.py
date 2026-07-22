import pytest

from tests.radio.fake_rig import FakeRig


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def fake():
    rig = FakeRig()
    await rig.start()
    yield rig
    rig.assert_only_allowlisted_commands()
    await rig.stop()
