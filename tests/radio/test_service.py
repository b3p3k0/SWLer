import asyncio
import json

import pytest

from swler.config import Settings
from swler.radio.client import RigReportError
from swler.radio.service import (
    RadioService,
    RadioUnavailableError,
    ReceiverUnsupportedError,
    TuneDisposition,
    TuneResult,
    signal_label,
)

pytestmark = pytest.mark.anyio


def _service(fake, **kwargs):
    profile = kwargs.pop("radio_profile", "ic7300")
    settings = Settings(
        rigctld_host=fake.host,
        rigctld_port=fake.port,
        radio_profile=profile,
    )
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


async def test_generic_profile_uses_backend_default_passband(fake):
    service = _service(fake, radio_profile="generic")
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    outcome = await service.tune(9_930_000, "AM", passband_hz=3000)
    assert isinstance(outcome, TuneResult)
    assert outcome.verified is True
    assert outcome.requested["passband_hz"] == 0
    assert "+M AM 0" in fake.received
    assert service.state.capabilities is not None
    assert service.state.capabilities.profile == "generic"
    assert service.state.capabilities.controls["passband_hz"].write is False
    await service.stop()


async def test_generic_profile_skips_backend_specific_controls(fake):
    service = _service(fake, radio_profile="generic")
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    await asyncio.sleep(0.08)
    assert "+l PREAMP" not in fake.received
    assert "+l ATT" not in fake.received
    assert "+u OVF_STATUS" not in fake.received
    with pytest.raises(ReceiverUnsupportedError, match="preamp is not writable"):
        await service.set_receiver("preamp", "p1")
    assert "+L PREAMP 1" not in fake.received
    await service.stop()


async def test_capability_limited_backend_stays_connected(fake):
    fake.get_levels = {"STRENGTH"}
    fake.set_levels = set()
    fake.get_functions = set()
    fake.set_functions = set()
    service = _service(fake, radio_profile="generic")
    service.start()
    await _wait_for(lambda: service.state.connected)
    support = service.state.capabilities
    assert support is not None
    assert support.compatibility == "compatible"
    assert support.signal_meter is True
    assert support.controls["rf_gain"].read is False
    assert service.state.rf_gain is None
    assert service.state.signal.strength_db == fake.strength_db
    await service.stop()


async def test_vfo_mode_is_reported_as_incompatible(fake):
    fake.vfo_mode = True
    service = _service(fake, radio_profile="generic")
    service.start()
    await _wait_for(
        lambda: (
            service.state.capabilities is not None
            and service.state.capabilities.compatibility == "incompatible"
        )
    )
    assert service.state.connected is False
    assert "without -o" in (service.state.error or "")
    await service.stop()


async def test_unadvertised_mode_is_rejected_without_tune_commands(fake):
    fake.modes = {"AM"}
    service = _service(fake, radio_profile="generic")
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    with pytest.raises(ValueError, match="not advertised"):
        await service.tune(7_000_000, "USB")
    assert not any(line.startswith(("+M", "+F")) for line in fake.received)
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
    assert results[1] == TuneDisposition(2, "superseded")
    assert results[2] == TuneDisposition(3, "superseded")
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
    assert await second == TuneDisposition(2, "shutdown")  # no pending hang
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


async def test_initial_poll_populates_receiver_and_signal(fake):
    fake.rf_gain = 0.6
    fake.squelch = 0.2
    fake.agc = 2
    fake.preamp = 1
    fake.attenuator_db = 20
    fake.functions.update({"NR": True, "NB": True, "ANF": False})
    fake.strength_db = 12
    fake.overflow = True
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    state = service.state
    assert state.receiver().as_dict() == {
        "passband_hz": 2400,
        "rf_gain": 0.6,
        "squelch": 0.2,
        "agc": "fast",
        "preamp": "p1",
        "attenuator_db": 20,
        "noise_reduction": True,
        "noise_blanker": True,
        "auto_notch": False,
    }
    assert state.signal.as_dict() == {
        "strength_db": 12,
        "label": "S9+12 dB",
        "overflow": True,
    }
    await service.stop()


async def test_receiver_and_meter_events_have_exact_additive_payloads(fake):
    service = _service(
        fake,
        poll_interval=0.5,
        meter_interval=0.02,
        receiver_poll_interval=0.5,
    )
    queue = service.events.subscribe()
    service.start()
    await _wait_for(lambda: service.state.connected)
    initial_events = []
    while not queue.empty():
        event, payload = queue.get_nowait()
        initial_events.append((event, json.loads(payload)))
    receiver_payloads = [
        payload for event, payload in initial_events if event == "receiver"
    ]
    meter_payloads = [
        payload for event, payload in initial_events if event == "meter"
    ]
    assert receiver_payloads[-1] == service.state.receiver().as_dict()
    assert meter_payloads[-1] == service.state.signal.as_dict()

    fake.received.clear()
    fake.strength_db = 18
    fake.overflow = True
    await _wait_for(lambda: service.state.signal.strength_db == 18)
    assert "+l STRENGTH" in fake.received
    assert "+u OVF_STATUS" in fake.received
    assert not any(
        line in {"+l RF", "+l SQL", "+l AGC", "+l PREAMP", "+l ATT"}
        for line in fake.received
    )

    receiver = await service.set_receiver("noise_reduction", True)
    seen_receiver = None
    seen_meter = None
    while not queue.empty():
        event, payload = queue.get_nowait()
        if event == "receiver":
            seen_receiver = json.loads(payload)
        elif event == "meter":
            seen_meter = json.loads(payload)
    assert seen_receiver == receiver.as_dict()
    assert seen_meter == {
        "strength_db": 18,
        "label": "S9+18 dB",
        "overflow": True,
    }
    service.events.unsubscribe(queue)
    await service.stop()


async def test_receiver_changes_use_typed_commands_and_full_readback(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    changes = [
        ("rf_gain", 0.5),
        ("squelch", 0.25),
        ("agc", "slow"),
        ("preamp", "p2"),
        ("attenuator_db", 20),
        ("noise_reduction", True),
        ("noise_blanker", True),
        ("auto_notch", True),
        ("passband_hz", 1800),
    ]
    for field_name, value in changes:
        receiver = await service.set_receiver(field_name, value)
        assert receiver.as_dict()[field_name] == value
    for command in (
        "+L RF 0.5",
        "+L SQL 0.25",
        "+L AGC 3",
        "+L PREAMP 2",
        "+L ATT 20",
        "+U NR 1",
        "+U NB 1",
        "+U ANF 1",
        "+M USB 1800",
    ):
        assert command in fake.received
    fake.assert_only_allowlisted_commands()
    await service.stop()


async def test_receiver_validation_and_current_mode_filter_reject_without_set(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    fake.received.clear()
    with pytest.raises(ValueError):
        await service.set_receiver("rf_gain", 1)
    with pytest.raises(ValueError):
        await service.set_receiver("noise_reduction", 1)
    with pytest.raises(ValueError, match="current mode USB"):
        await service.set_receiver("passband_hz", 6000)
    assert not any(line.startswith(("+L", "+U", "+M")) for line in fake.received)
    await service.stop()


async def test_receiver_change_is_serialized_after_complete_tune(fake):
    fake.behaviors["m"] = "late_reply"
    fake.late_delay = 0.1
    service = _service(fake, command_timeout=1.0)
    service.start()
    await _wait_for(lambda: service.state.connected, timeout=5.0)
    fake.received.clear()
    tune_task = asyncio.create_task(service.tune(9_930_000, "AM"))
    await asyncio.sleep(0.03)
    receiver_task = asyncio.create_task(service.set_receiver("rf_gain", 0.4))
    await asyncio.gather(tune_task, receiver_task)
    tune_start = fake.received.index("+M AM 6000")
    assert fake.received[tune_start : tune_start + 4] == [
        "+M AM 6000",
        "+F 9930000",
        "+f",
        "+m",
    ]
    assert fake.received.index("+L RF 0.4") > tune_start + 3
    await service.stop()


async def test_tuning_events_have_monotonic_generations_and_terminal_states(fake):
    fake.behaviors["m"] = "late_reply"
    fake.late_delay = 0.1
    service = _service(fake, command_timeout=1.0)
    service.start()
    await _wait_for(lambda: service.state.connected, timeout=5.0)
    queue = service.events.subscribe()
    first = asyncio.create_task(service.tune(5_000_000, "AM"))
    await asyncio.sleep(0.03)
    middle = asyncio.create_task(service.tune(6_000_000, "AM"))
    await asyncio.sleep(0.01)
    last = asyncio.create_task(service.tune(7_000_000, "AM"))
    outcomes = await asyncio.gather(first, middle, last)
    assert isinstance(outcomes[0], TuneResult)
    assert outcomes[1] == TuneDisposition(2, "superseded")
    assert isinstance(outcomes[2], TuneResult)
    tuning = []
    while not queue.empty():
        event, payload = queue.get_nowait()
        if event == "tuning":
            tuning.append(json.loads(payload))
    by_generation = {
        generation: [item["status"] for item in tuning if item["generation"] == generation]
        for generation in (1, 2, 3)
    }
    assert by_generation == {
        1: ["started", "completed"],
        2: ["started", "superseded"],
        3: ["started", "completed"],
    }
    assert all(
        set(item) == {
            "generation",
            "status",
            "frequency_hz",
            "mode",
            "passband_hz",
        }
        for item in tuning
    )
    service.events.unsubscribe(queue)
    await service.stop()


async def test_tuning_error_event_is_terminal_and_safe(fake):
    service = _service(fake)
    service.start()
    await _wait_for(lambda: service.state.connected)
    queue = service.events.subscribe()
    fake.behaviors["F"] = "rprt_error"
    fake.rprt_code = -9
    with pytest.raises(RigReportError):
        await service.tune(9_930_000, "AM")
    tuning = []
    while not queue.empty():
        event, payload = queue.get_nowait()
        if event == "tuning":
            tuning.append(json.loads(payload))
    assert [item["status"] for item in tuning] == ["started", "error"]
    assert tuning[-1]["generation"] == 1
    assert tuning[-1]["error"].startswith("rigctld reported -9")
    service.events.unsubscribe(queue)
    await service.stop()


@pytest.mark.parametrize(
    ("strength", "label"),
    [
        (None, "Unavailable"),
        (-60, "S0"),
        (-54, "S0"),
        (-48, "S1"),
        (-6, "S8"),
        (0, "S9"),
        (20, "S9+20 dB"),
    ],
)
async def test_signal_label(strength, label):
    assert signal_label(strength) == label
