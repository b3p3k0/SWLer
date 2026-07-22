import asyncio

import pytest

from swler.radio.client import (
    RigConnectionError,
    RigctldClient,
    RigProtocolError,
    RigReportError,
    RigTimeoutError,
)

pytestmark = pytest.mark.anyio


def _client(fake, **kwargs):
    kwargs.setdefault("connect_timeout", 1.0)
    kwargs.setdefault("command_timeout", 0.3)
    return RigctldClient(fake.host, fake.port, **kwargs)


async def test_round_trips(fake):
    client = _client(fake)
    await client.connect()
    await client.set_mode("AM", 6000)
    await client.set_freq(9_930_000)
    assert await client.get_freq() == 9_930_000
    assert await client.get_mode() == ("AM", 6000)
    await client.close()
    assert fake.received == ["+M AM 6000", "+F 9930000", "+f", "+m"]


async def test_rprt_error_maps_to_report_error(fake):
    fake.behaviors["f"] = "rprt_error"
    fake.rprt_code = -9
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigReportError) as excinfo:
        await client.get_freq()
    assert excinfo.value.code == -9


async def test_malformed_label_raises_protocol_error(fake):
    fake.behaviors["f"] = "malformed"
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigProtocolError):
        await client.get_freq()


async def test_hang_raises_timeout(fake):
    fake.behaviors["f"] = "hang"
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigTimeoutError):
        await client.get_freq()


async def test_oversize_line_raises_protocol_error(fake):
    fake.behaviors["f"] = "oversize"
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigProtocolError):
        await client.get_freq()


async def test_eof_midreply_raises_connection_error(fake):
    fake.behaviors["f"] = "close_midreply"
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigConnectionError):
        await client.get_freq()


async def test_unknown_command_rejected_before_write(fake):
    client = _client(fake)
    await client.connect()
    with pytest.raises(ValueError, match="allowlist"):
        await client._request("t", (), ())  # get_ptt char — must never encode
    assert fake.received == []
    await client.close()


async def test_client_side_validation_sends_nothing(fake):
    client = _client(fake)
    await client.connect()
    with pytest.raises(ValueError):
        await client.set_freq(99_999)  # below range
    with pytest.raises(ValueError):
        await client.set_mode("FM", 6000)  # unsupported mode
    with pytest.raises(ValueError):
        await client.set_mode("AM", 2400)  # non-approved passband
    assert fake.received == []
    await client.close()


async def test_non_ascii_reply_raises_protocol_error(fake):
    fake.behaviors["f"] = "nonascii"
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigProtocolError, match="ASCII"):
        await client.get_freq()
    assert client.connected is False  # discarded, not leaked as UnicodeDecodeError


async def test_corrupted_set_echo_rejected(fake):
    fake.behaviors["F"] = "wrong_echo"  # replies "set_freq: 0" to any +F
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigProtocolError, match="echo"):
        await client.set_freq(9_930_000)
    assert client.connected is False


@pytest.mark.parametrize(
    "behavior",
    [
        "rprt_error",
        "hang",
        "malformed",
        "oversize",
        "close_midreply",
        "nonascii",
        "wrong_echo",
    ],
)
async def test_failed_request_discards_connection(fake, behavior):
    fake.behaviors["f"] = behavior
    client = _client(fake)
    await client.connect()
    connections_before = fake.connections
    with pytest.raises(Exception):
        await client.get_freq()
    assert client.connected is False  # discarded, never reused
    fake.behaviors.clear()
    await client.connect()
    assert fake.connections == connections_before + 1
    assert await client.get_freq() == fake.freq  # next request is clean
    await client.close()


async def test_late_reply_after_timeout_cannot_poison_next_request(fake):
    fake.behaviors["f"] = "late_reply"
    fake.late_delay = 0.5
    client = _client(fake, command_timeout=0.1)
    await client.connect()
    with pytest.raises(RigTimeoutError):
        await client.get_freq()
    fake.behaviors.clear()
    await client.connect()
    await asyncio.sleep(0.5)  # late reply lands on the discarded socket
    assert await client.get_mode() == (fake.mode, fake.passband)
    await client.close()


async def test_cancellation_discards_connection(fake):
    fake.behaviors["f"] = "hang"
    client = _client(fake, command_timeout=5.0)
    await client.connect()
    task = asyncio.ensure_future(client.get_freq())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client.connected is False
    fake.behaviors.clear()
    await client.connect()
    assert await client.get_freq() == fake.freq
    await client.close()
