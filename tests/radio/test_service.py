import asyncio

import pytest

from swler.config import Settings
from swler.radio.client import RigReportError
from swler.radio.service import RadioService, RadioUnavailableError, TuneResult

pytestmark = pytest.mark.anyio


def _service(fake, **kwargs):
    settings = Settings(rigctld_host=fake.host, rigctld_port=fake.port)
    kwargs.setdefault("poll_interval", 0.03)
    kwargs.setdefault("backoff_start", 0.03)
    kwargs.setdefault("backoff_cap", 0.1)
    kwargs.setdefault("connect_timeout", 1.0)
    kwargs.setdefault("command_timeout", 0.3)
    return RadioService(settings, **kwargs)


async def _wait_for(predicate, timeout=2.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_tune_sequence_order_and_readback(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    outcome = await service.tune(9_930_000, "AM")
    assert isinstance(outcome, TuneResult)
    assert outcome.verified is True
    assert outcome.readback == {
        "frequency_hz": 9_930_000,
        "mode": "AM",
        "passband_hz": 6000,
    }
    tune_commands = [c for c in fake.received if c.startswith(("+M", "+F"))]
    assert tune_commands == ["+M AM 6000", "+F 9930000"]
    # The full sequence ran contiguously: find the +M and check the next three.
    start = fake.received.index("+M AM 6000")
    assert fake.received[start : start + 4] == ["+M AM 6000", "+F 9930000", "+f", "+m"]
    await service.stop()


async def test_validation_failure_sends_no_commands(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    with pytest.raises(ValueError):
        await service.tune(99, "AM")
    with pytest.raises(ValueError):
        await service.tune(9_930_000, "FM")
    with pytest.raises(ValueError):
        await service.tune(9_930_000, "AM", passband_hz=2400)
    assert not any(c.startswith(("+M", "+F")) for c in fake.received)
    await service.stop()


async def test_readback_mismatch_reported(fake):
    fake.freq_skew = 70  # rig reports a skewed frequency
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    outcome = await service.tune(9_930_000, "AM")
    assert isinstance(outcome, TuneResult)
    assert outcome.verified is False
    assert outcome.readback["frequency_hz"] == 9_930_070
    await service.stop()


async def test_latest_accepted_concurrency(fake):
    fake.behaviors["m"] = "late_reply"  # slow every sequence's final read-back
    fake.late_delay = 0.15
    service = _service(fake, command_timeout=1.0)
    service.start()
    await _wait_for(lambda: service.state.connected, timeout=5.0)
    fake.received.clear()
    async with asyncio.timeout(10.0):
        first = asyncio.ensure_future(service.tune(5_000_000, "AM"))
        await asyncio.sleep(0.05)  # first is now executing its slow sequence
        middle_one = asyncio.ensure_future(service.tune(6_000_000, "AM"))
        await asyncio.sleep(0.01)
        middle_two = asyncio.ensure_future(service.tune(7_000_000, "AM"))
        await asyncio.sleep(0.01)
        final = asyncio.ensure_future(service.tune(9_930_000, "AM"))
        results = await asyncio.gather(first, middle_one, middle_two, final)
    # First and final execute; every middle is superseded.
    assert isinstance(results[0], TuneResult)
    assert results[0].readback["frequency_hz"] == 5_000_000
    assert results[1] == "superseded"
    assert results[2] == "superseded"
    assert isinstance(results[3], TuneResult)
    assert results[3].readback["frequency_hz"] == 9_930_000
    assert results[3].verified is True
    assert service.state.frequency_hz == 9_930_000
    # Exactly two four-command sequences ran, each contiguous.
    set_indices = [i for i, line in enumerate(fake.received) if line.startswith("+M")]
    assert len(set_indices) == 2
    for i in set_indices:
        assert fake.received[i + 1].startswith("+F ")
        assert fake.received[i + 2] == "+f"
        assert fake.received[i + 3] == "+m"
    await service.stop()


async def test_read_failures_backoff_without_busy_loop(fake):
    fake.behaviors["f"] = "rprt_error"
    service = _service(fake, poll_interval=0.02, backoff_start=0.03, backoff_cap=0.12)
    service.start()
    async with asyncio.timeout(5.0):
        await asyncio.sleep(0.7)
    attempts = sum(1 for line in fake.received if line == "+f")
    # A busy loop (connect OK, read fails, no sleep) would rack up hundreds of
    # attempts in 0.7 s; backoff 0.03→0.06→0.12(cap) allows only a handful.
    assert attempts <= 12
    assert service._current_backoff == pytest.approx(0.12)  # grew to the cap
    fake.behaviors.clear()
    await _wait_for(lambda: service.state.connected)
    # Reset happens only after a complete successful read pair.
    assert service._current_backoff == pytest.approx(0.03)
    await service.stop()


async def test_unexpected_worker_exception_reaches_caller_and_recovers(
    fake, monkeypatch
):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)

    async def boom(_request):
        raise RuntimeError("injected worker bug")

    monkeypatch.setattr(service, "_run_sequence", boom)
    async with asyncio.timeout(5.0):  # a hung caller would trip this
        with pytest.raises(RuntimeError, match="injected worker bug"):
            await service.tune(9_930_000, "AM")
    monkeypatch.undo()
    async with asyncio.timeout(5.0):
        outcome = await service.tune(9_930_000, "AM")  # service still works
    assert isinstance(outcome, TuneResult)
    await service.stop()


async def test_rig_error_during_sequence_raises(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.behaviors["F"] = "rprt_error"
    fake.rprt_code = -9
    with pytest.raises(RigReportError):
        await service.tune(9_930_000, "AM")
    await service.stop()


async def test_tune_while_disconnected_raises_unavailable(fake):
    service = _service(fake)
    # not started, never connected
    with pytest.raises(RadioUnavailableError):
        await service.tune(9_930_000, "AM")
    await service.stop()


async def test_caller_cancel_pending_does_not_hang(fake):
    fake.behaviors["m"] = "late_reply"  # slow the executing sequence
    fake.late_delay = 0.2
    service = _service(fake, command_timeout=1.0)
    service.start()
    await _wait_for(lambda: service.state.connected)
    first = asyncio.ensure_future(service.tune(5_000_000, "AM"))
    await asyncio.sleep(0.05)  # first is executing (slow +m read-back)
    second = asyncio.ensure_future(service.tune(6_000_000, "AM"))
    await asyncio.sleep(0.02)
    second.cancel()  # cancel while pending
    with pytest.raises(asyncio.CancelledError):
        await second
    outcome = await first  # first still completes normally
    assert isinstance(outcome, TuneResult)
    await service.stop()


async def test_shutdown_resolves_pending(fake):
    fake.behaviors["m"] = "late_reply"
    fake.late_delay = 0.2
    service = _service(fake, command_timeout=1.0)
    service.start()
    await _wait_for(lambda: service.state.connected)
    first = asyncio.ensure_future(service.tune(5_000_000, "AM"))
    await asyncio.sleep(0.05)
    second = asyncio.ensure_future(service.tune(6_000_000, "AM"))
    await asyncio.sleep(0.02)
    await service.stop()
    assert await second == "shutdown"  # pending resolved, no hang
    assert isinstance(await first, TuneResult)  # executing finished


async def test_poll_updates_state_and_reconnects(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    assert service.state.frequency_hz == fake.freq
    assert service.state.mode == fake.mode
    # Kill the fake: service must notice and mark disconnected.
    await fake.stop()
    await _wait_for(lambda: not service.state.connected)
    assert service.state.error is not None
    # Restart on the same port: service must reconnect via backoff.
    await fake.start_on_same_port()
    await _wait_for(lambda: service.state.connected)
    await service.stop()
