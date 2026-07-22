"""Regression: FakeRig.stop() must not deadlock with live connections.

Python 3.12+ ``Server.wait_closed()`` waits for all connection handlers to
finish; handlers block in ``readline()`` until their connection closes. Closing
the server before the connections therefore deadlocked the suite. ``stop()``
must close live connections first.
"""

import asyncio

import pytest

from tests.radio.fake_rig import is_allowlisted

pytestmark = pytest.mark.anyio


def test_allowlist_grammar_exact():
    for good in (
        "+f",
        "+m",
        "+F 9930000",
        "+M AM 6000",
        "+M USB 2400",
        "+M LSB 2400",
        "+M CW 500",
    ):
        assert is_allowlisted(good), good
    for lookalike in (
        "+foobar",  # startswith "+f" but is not get_freq
        "+monkey",  # startswith "+m" but is not get_mode
        "+t",  # get_ptt
        "+F",  # missing argument
        "+F abc",  # non-decimal frequency
        "+F 1 2",  # extra argument
        "+F 993e4",  # scientific notation
        "+M FM 6000",  # unsupported mode
        "+M AM 2400",  # non-approved pairing
        "+M AM 9999",  # non-approved passband
        "+m extra",  # trailing garbage
        "f",  # missing extended prefix
        "+ f",  # space after prefix
    ):
        assert not is_allowlisted(lookalike), lookalike


async def test_stop_completes_with_active_connection(fake):
    reader, writer = await asyncio.open_connection(fake.host, fake.port)
    writer.write(b"+f\n")
    await writer.drain()
    await reader.readline()  # connection is live mid-conversation
    async with asyncio.timeout(2.0):  # would deadlock without the writer-first fix
        await fake.stop()
    writer.close()
