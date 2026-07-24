import asyncio
from dataclasses import dataclass

import pytest

from swler.radio.events import EventBroadcaster
from swler.radio.service import TuneDisposition, TuneResult
from swler.scan.queue import ScanChannel
from swler.scan.service import ScanActiveError, ScanService, ScanStateError

pytestmark = pytest.mark.anyio


@dataclass
class _SleepCall:
    seconds: float
    future: asyncio.Future[None]


class ControlledSleep:
    def __init__(self):
        self.calls: list[_SleepCall] = []

    async def __call__(self, seconds):
        future = asyncio.get_running_loop().create_future()
        self.calls.append(_SleepCall(seconds, future))
        await future

    async def release(self, seconds):
        await _wait_for(
            lambda: any(
                call.seconds == seconds and not call.future.done()
                for call in self.calls
            )
        )
        call = next(
            call
            for call in self.calls
            if call.seconds == seconds and not call.future.done()
        )
        call.future.set_result(None)
        await asyncio.sleep(0)


class FakeRadio:
    def __init__(self):
        self.calls = []
        self.gates: list[asyncio.Event] = []
        self.outcomes = []

    async def tune(self, frequency_hz, mode, passband_hz=None):
        self.calls.append((frequency_hz, mode, passband_hz))
        if self.gates:
            await self.gates.pop(0).wait()
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return _verified(len(self.calls), frequency_hz, mode, passband_hz)


def _verified(generation, frequency_hz, mode, passband_hz, *, verified=True):
    values = {
        "frequency_hz": frequency_hz,
        "mode": mode,
        "passband_hz": passband_hz,
    }
    return TuneResult(generation, values, values, verified)


def _channel(channel_id, station_id, frequency_hz, *, mode="AM"):
    return ScanChannel(
        channel_id=channel_id,
        station_id=station_id,
        station_name=f"Station {station_id}",
        frequency_hz=frequency_hz,
        mode=mode,
        passband_hz=6000 if mode == "AM" else 2400,
        label=None,
    )


async def _wait_for(predicate, timeout=1.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0)


def _service(radio=None, sleep=None, **kwargs):
    return ScanService(
        radio or FakeRadio(),
        EventBroadcaster(),
        settle_seconds=1.5,
        no_listener_grace=15,
        sleep=sleep or ControlledSleep(),
        **kwargs,
    )


async def _start(service, queue, **kwargs):
    kwargs.setdefault("source", {"type": "quick"})
    kwargs.setdefault("listener_count", 1)
    return await service.start(queue, **kwargs)


async def test_non_looping_run_tunes_settles_dwells_and_stops():
    radio = FakeRadio()
    sleep = ControlledSleep()
    service = _service(radio, sleep)
    queue = [_channel(1, 1, 5_000_000), _channel(2, 2, 6_000_000)]

    state = await _start(service, queue, loop=False)
    assert state.state == "starting"
    await _wait_for(lambda: service.state.state == "settling")
    assert radio.calls == [(5_000_000, "AM", 6000)]

    await sleep.release(1.5)
    await _wait_for(lambda: service.state.state == "dwelling")
    await sleep.release(15)
    await _wait_for(lambda: len(radio.calls) == 2)
    assert service.state.current.channel_id == 2
    await sleep.release(1.5)
    await _wait_for(lambda: service.state.state == "dwelling")
    await sleep.release(15)
    await _wait_for(lambda: service.state.state == "idle")

    assert service.state.current is None
    await service.close()


async def test_looping_run_wraps_and_rejects_unapproved_replacement():
    radio = FakeRadio()
    sleep = ControlledSleep()
    service = _service(radio, sleep)
    queue = [_channel(1, 1, 5_000_000), _channel(2, 2, 6_000_000)]
    await _start(service, queue)
    with pytest.raises(ScanActiveError):
        await _start(service, queue)

    for expected_calls in (1, 2):
        await _wait_for(lambda: len(radio.calls) == expected_calls)
        await sleep.release(1.5)
        await _wait_for(lambda: service.state.state == "dwelling")
        await sleep.release(15)
    await _wait_for(lambda: len(radio.calls) == 3)
    assert radio.calls[2][0] == 5_000_000
    await service.stop()


async def test_pause_resume_next_previous_and_stop_leave_radio_tuned():
    radio = FakeRadio()
    sleep = ControlledSleep()
    service = _service(radio, sleep)
    queue = [_channel(1, 1, 5_000_000), _channel(2, 2, 6_000_000)]
    await _start(service, queue)
    await _wait_for(lambda: service.state.state == "settling")

    state = await service.pause()
    assert (state.state, state.pause_reason) == ("paused", "user")
    assert len(radio.calls) == 1

    state = await service.next()
    assert state.current.channel_id == 2
    await _wait_for(lambda: service.state.state == "paused")
    assert radio.calls[-1][0] == 6_000_000

    state = await service.previous()
    assert state.current.channel_id == 1
    await _wait_for(lambda: service.state.state == "paused")
    assert radio.calls[-1][0] == 5_000_000

    await service.resume()
    await _wait_for(lambda: service.state.state == "settling")
    await service.stop()
    assert radio.calls[-1][0] == 5_000_000
    assert service.state.state == "idle"


async def test_command_waits_for_inflight_tune_and_does_not_cancel_it():
    radio = FakeRadio()
    gate = asyncio.Event()
    radio.gates.append(gate)
    service = _service(radio)
    await _start(service, [_channel(1, 1, 5_000_000)])
    await _wait_for(lambda: len(radio.calls) == 1)

    stop_task = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    assert not stop_task.done()
    gate.set()
    await stop_task

    assert service.state.state == "idle"
    assert radio.calls == [(5_000_000, "AM", 6000)]


async def test_stop_queued_during_failed_tune_is_still_honored():
    radio = FakeRadio()
    gate = asyncio.Event()
    radio.gates.append(gate)
    radio.outcomes.append(RuntimeError("offline"))
    service = _service(radio)
    await _start(service, [_channel(1, 1, 5_000_000)])
    await _wait_for(lambda: len(radio.calls) == 1)

    stop_task = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    gate.set()
    await stop_task

    assert service.state.state == "idle"


async def test_explicit_replacement_waits_then_starts_new_run():
    radio = FakeRadio()
    gate = asyncio.Event()
    radio.gates.append(gate)
    service = _service(radio)
    await _start(service, [_channel(1, 1, 5_000_000)])
    await _wait_for(lambda: len(radio.calls) == 1)

    replacement = asyncio.create_task(
        _start(
            service,
            [_channel(2, 2, 6_000_000)],
            replace_active=True,
            source={"type": "set", "id": 7},
        )
    )
    await asyncio.sleep(0)
    assert not replacement.done()
    gate.set()
    state = await replacement
    assert state.run_id == 2
    await _wait_for(lambda: len(radio.calls) == 2)
    assert radio.calls[-1][0] == 6_000_000
    await service.stop()


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (RuntimeError("offline"), "radio_error"),
        (
            TuneDisposition(generation=1, status="superseded"),
            "external_tune",
        ),
        (_verified(1, 5_000_010, "AM", 6000, verified=False), "readback_mismatch"),
    ],
)
async def test_tune_failures_pause_honestly(outcome, reason):
    radio = FakeRadio()
    radio.outcomes.append(outcome)
    service = _service(radio)
    await _start(service, [_channel(1, 1, 5_000_000)])
    await _wait_for(lambda: service.state.state == "paused")
    assert service.state.pause_reason == reason
    assert service.state.error is not None
    await service.stop()


async def test_no_listener_grace_pauses_and_reconnect_cancels_countdown():
    radio = FakeRadio()
    sleep = ControlledSleep()
    service = _service(radio, sleep)
    queue = [_channel(1, 1, 5_000_000)]

    await service.start(queue, source={"type": "quick"}, listener_count=0)
    await _wait_for(lambda: service.state.state == "settling")
    service.listener_count_changed(1)
    assert all(
        call.future.cancelled() or call.seconds != 15
        for call in sleep.calls
    )

    service.listener_count_changed(0)
    await sleep.release(15)
    await _wait_for(lambda: service.state.state == "paused")
    assert service.state.pause_reason == "no_listeners"
    await service.stop()


async def test_external_radio_change_pauses_only_when_state_differs():
    radio = FakeRadio()
    service = _service(radio)
    await _start(service, [_channel(1, 1, 5_000_000)])
    await _wait_for(lambda: service.state.state == "settling")

    service.radio_state_changed(5_000_000, "AM")
    await asyncio.sleep(0)
    assert service.state.state == "settling"
    service.radio_state_changed(5_001_000, "AM")
    await _wait_for(lambda: service.state.state == "paused")
    assert service.state.pause_reason == "external_tune"
    calls = len(radio.calls)
    await service.resume()
    await _wait_for(lambda: len(radio.calls) == calls + 1)
    assert radio.calls[-1][0] == 5_000_000
    await service.stop()


async def test_disconnect_updates_an_existing_pause_and_resume_retunes():
    radio = FakeRadio()
    service = _service(radio)
    await _start(service, [_channel(1, 1, 5_000_000)])
    await _wait_for(lambda: service.state.state == "settling")
    await service.pause("no_listeners")

    service.radio_state_changed(None, None)
    assert service.state.pause_reason == "radio_disconnected"
    calls = len(radio.calls)
    await service.resume()
    await _wait_for(lambda: len(radio.calls) == calls + 1)
    await service.stop()


async def test_start_validation_and_inactive_controls():
    service = _service()
    channel = _channel(1, 1, 5_000_000)
    with pytest.raises(ScanStateError, match="empty"):
        await _start(service, [])
    for dwell in (14, 61, True):
        with pytest.raises(ValueError, match="between"):
            await _start(service, [channel], dwell_seconds=dwell)
    with pytest.raises(ValueError, match="invalid passband"):
        await _start(service, [channel], passbands={"AM": 2400})
    for operation in (service.pause, service.next, service.previous):
        with pytest.raises(ScanStateError, match="not active"):
            await operation()
    with pytest.raises(ScanStateError, match="not paused"):
        await service.resume()
