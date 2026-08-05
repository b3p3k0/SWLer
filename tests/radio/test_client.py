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


async def test_receive_capability_discovery_is_typed_and_filtered(fake):
    fake.modes.add("FM")
    fake.get_levels.add("RFPOWER_METER")
    fake.set_levels.add("RFPOWER")
    fake.get_functions.add("SEND_MORSE")
    fake.set_functions.add("TUNER")
    client = _client(fake)
    await client.connect()
    capabilities = await client.discover_capabilities()
    assert capabilities.as_dict() == {
        "modes": ["AM", "CW", "LSB", "USB"],
        "get_levels": ["AGC", "ATT", "PREAMP", "RF", "SQL", "STRENGTH"],
        "set_levels": ["AGC", "ATT", "PREAMP", "RF", "SQL"],
        "get_functions": ["ANF", "NB", "NR", "OVF_STATUS"],
        "set_functions": ["ANF", "NB", "NR"],
        "vfo_mode": False,
    }
    assert fake.received == [
        "\\chk_vfo",
        "+M ?",
        "+L ?",
        "+l ?",
        "+U ?",
        "+u ?",
    ]
    fake.assert_only_allowlisted_commands()
    await client.close()


async def test_vfo_mode_is_reported_without_changing_it(fake):
    fake.vfo_mode = True
    client = _client(fake)
    await client.connect()
    assert await client.check_vfo_mode() is True
    assert fake.received == ["\\chk_vfo"]
    await client.close()


async def test_vfo_mode_rejects_labeled_reply_and_discards_connection(fake):
    fake.vfo_reply = b"ChkVFO: 0\n"
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigProtocolError, match="invalid VFO-mode status"):
        await client.check_vfo_mode()
    assert client.connected is False


async def test_receive_control_round_trips_and_hamlib_mappings(fake):
    client = _client(fake)
    await client.connect()
    await client.set_rf_gain(0.5)
    await client.set_squelch(0.25)
    await client.set_agc("fast")
    await client.set_agc("medium")
    await client.set_agc("slow")
    await client.set_preamp("p2")
    await client.set_attenuator_db(20)
    await client.set_noise_reduction(True)
    await client.set_noise_blanker(True)
    await client.set_auto_notch(True)
    assert await client.get_rf_gain() == 0.5
    assert await client.get_squelch() == 0.25
    assert await client.get_agc() == "slow"
    assert await client.get_preamp() == "p2"
    assert await client.get_attenuator_db() == 20
    assert await client.get_noise_reduction() is True
    assert await client.get_noise_blanker() is True
    assert await client.get_auto_notch() is True
    assert await client.get_strength_db() == fake.strength_db
    assert await client.get_overflow() is False
    assert "+L AGC 2" in fake.received  # IC-7300 capability mapping: FAST
    assert "+L AGC 5" in fake.received  # MEDIUM
    assert "+L AGC 3" in fake.received  # SLOW
    fake.assert_only_allowlisted_commands()
    await client.close()


@pytest.mark.parametrize(
    ("mode", "passband"),
    [
        ("AM", 3000),
        ("AM", 9000),
        ("USB", 1800),
        ("LSB", 3000),
        ("CW", 250),
        ("CW", 1200),
    ],
)
async def test_filter_presets_are_allowlisted(fake, mode, passband):
    client = _client(fake)
    await client.connect()
    await client.set_mode(mode, passband)
    assert await client.get_mode() == (mode, passband)
    fake.assert_only_allowlisted_commands()
    await client.close()


async def test_rprt_error_maps_to_report_error(fake):
    fake.behaviors["f"] = "rprt_error"
    fake.rprt_code = -9
    client = _client(fake)
    await client.connect()
    with pytest.raises(RigReportError) as excinfo:
        await client.get_freq()
    assert excinfo.value.code == -9
    assert client.connected is True
    fake.behaviors.clear()
    assert await client.get_mode() == (fake.mode, fake.passband)
    await client.close()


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
        await client._request("t", ())  # get_ptt char — must never encode
    with pytest.raises(ValueError, match="allowlist"):
        await client._request("L", ("RFPOWER", "0.5"))
    with pytest.raises(ValueError, match="allowlist"):
        await client._request("U", ("SEND_MORSE", "1"))
    with pytest.raises(ValueError, match="allowlist"):
        await client._request("U", ("OVF_STATUS", "1"))  # read-only token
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
    with pytest.raises(ValueError):
        await client.set_rf_gain(1)  # strict float, not int
    with pytest.raises(ValueError):
        await client.set_squelch(1.1)
    with pytest.raises(ValueError):
        await client.set_agc("auto")
    with pytest.raises(ValueError):
        await client.set_preamp("p3")
    with pytest.raises(ValueError):
        await client.set_attenuator_db(10)
    with pytest.raises(ValueError):
        await client.set_noise_reduction(1)
    assert fake.received == []
    await client.close()


async def test_invalid_function_readback_is_protocol_error(fake):
    client = _client(fake)
    await client.connect()
    fake.overflow = 2
    with pytest.raises(RigProtocolError, match="must be 0 or 1"):
        await client.get_overflow()
    assert client.connected is False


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
