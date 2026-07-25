"""Radio service: state snapshot, serialized tuning, polling, reconnection.

One tune lock serializes complete tune sequences; the poller shares it and
skips a tick while a tune executes. Latest-accepted semantics: at most one
executing and one pending request — a new submit replaces the pending one
(the replaced caller resolves ``"superseded"``). Sequences run in a dedicated
worker task, so a caller cancelling its HTTP request never cancels an executing
sequence; the rig is always left in a consistent, read-back state.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from typing import TypeVar

from swler.catalog.db import utcnow_iso
from swler.catalog.models import FREQ_MAX_HZ, FREQ_MIN_HZ, MODES
from swler.config import Settings
from swler.radio.client import (
    FILTER_PRESETS_HZ,
    RigCapabilities,
    RigctldClient,
    RigError,
    RigReportError,
)
from swler.radio.events import EventBroadcaster
from swler.radio.profiles import (
    RadioProfile,
    RadioSupport,
    capability_token,
    get_profile,
    unavailable_support,
)

_T = TypeVar("_T")


class RadioUnavailableError(Exception):
    """The radio is not connected (or the service is shutting down)."""


class ReceiverUnsupportedError(Exception):
    """The selected profile/backend cannot safely change a receiver field."""


class RigCompatibilityError(RigError):
    """The daemon is reachable but its protocol mode is incompatible."""


@dataclass(frozen=True, slots=True)
class SignalState:
    strength_db: int | None = None
    label: str = "Unavailable"
    overflow: bool | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ReceiverState:
    passband_hz: int | None = None
    rf_gain: float | None = None
    squelch: float | None = None
    agc: str | None = None
    preamp: str | None = None
    attenuator_db: int | None = None
    noise_reduction: bool | None = None
    noise_blanker: bool | None = None
    auto_notch: bool | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RadioState:
    connected: bool = False
    frequency_hz: int | None = None
    mode: str | None = None
    passband_hz: int | None = None
    rf_gain: float | None = None
    squelch: float | None = None
    agc: str | None = None
    preamp: str | None = None
    attenuator_db: int | None = None
    noise_reduction: bool | None = None
    noise_blanker: bool | None = None
    auto_notch: bool | None = None
    signal: SignalState = field(default_factory=SignalState)
    capabilities: RadioSupport | None = None
    updated_at: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)

    def receiver(self) -> ReceiverState:
        return ReceiverState(
            passband_hz=self.passband_hz,
            rf_gain=self.rf_gain,
            squelch=self.squelch,
            agc=self.agc,
            preamp=self.preamp,
            attenuator_db=self.attenuator_db,
            noise_reduction=self.noise_reduction,
            noise_blanker=self.noise_blanker,
            auto_notch=self.auto_notch,
        )

    def _core_comparable(self) -> tuple[object, ...]:
        return (
            self.connected,
            self.frequency_hz,
            self.mode,
            self.passband_hz,
            self.capabilities,
            self.error,
        )


@dataclass(frozen=True, slots=True)
class TuneResult:
    generation: int
    requested: dict[str, object]
    readback: dict[str, object]
    verified: bool


@dataclass(frozen=True, slots=True)
class TuneDisposition:
    generation: int
    status: str


TuneOutcome = TuneResult | TuneDisposition


@dataclass(slots=True)
class _TuneRequest:
    generation: int
    frequency_hz: int
    mode: str
    passband_hz: int
    future: asyncio.Future[TuneResult | str]


class RadioService:
    def __init__(
        self,
        settings: Settings,
        *,
        poll_interval: float = 1.0,
        meter_interval: float = 0.5,
        receiver_poll_interval: float = 5.0,
        backoff_start: float = 1.0,
        backoff_cap: float = 30.0,
        connect_timeout: float = 3.0,
        command_timeout: float = 2.0,
        heartbeat_interval: float = 15.0,
        state_observer: Callable[[int | None, str | None], None] | None = None,
    ) -> None:
        self._client = RigctldClient(
            settings.rigctld_host,
            settings.rigctld_port,
            connect_timeout=connect_timeout,
            command_timeout=command_timeout,
        )
        self._profile: RadioProfile = get_profile(settings.radio_profile)
        self._raw_capabilities: RigCapabilities | None = None
        self._support = unavailable_support(settings.radio_profile)
        self.events = EventBroadcaster()
        self.heartbeat_interval = heartbeat_interval
        self._poll_interval = poll_interval
        self._meter_interval = meter_interval
        self._receiver_poll_interval = receiver_poll_interval
        self._backoff_start = backoff_start
        self._backoff_cap = backoff_cap
        self._tune_lock = asyncio.Lock()
        self._pending: _TuneRequest | None = None
        self._worker: asyncio.Task[None] | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._state = RadioState(capabilities=self._support)
        self._closing = False
        self._current_backoff = backoff_start  # observable for tests
        self._generation = 0
        self._state_observer = state_observer

    @property
    def state(self) -> RadioState:
        return self._state

    def set_state_observer(
        self, observer: Callable[[int | None, str | None], None] | None
    ) -> None:
        self._state_observer = observer

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        self._closing = True
        pending = self._pending
        self._pending = None
        if pending is not None and not pending.future.done():
            pending.future.set_result("shutdown")
            self._publish_tuning(pending, "error", error="service shutting down")
        if self._poll_task is not None:
            self._poll_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._poll_task
        if self._worker is not None and not self._worker.done():
            await self._worker  # lets an executing sequence finish
        await self._client.close()
        self.events.close()

    # -- tuning ------------------------------------------------------------

    async def tune(
        self, frequency_hz: int, mode: str, passband_hz: int | None = None
    ) -> TuneOutcome:
        passband = self._validate(frequency_hz, mode, passband_hz)
        if self._closing:
            return TuneDisposition(self._generation, "shutdown")
        if not self._client.connected or not self._state.connected:
            raise RadioUnavailableError("radio disconnected")
        self._generation += 1
        request = _TuneRequest(
            self._generation,
            frequency_hz,
            mode,
            passband,
            asyncio.get_running_loop().create_future(),
        )
        previous = self._pending
        self._pending = request
        if previous is not None and not previous.future.done():
            previous.future.set_result("superseded")
            self._publish_tuning(previous, "superseded")
        self._publish_tuning(request, "started")
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._drain())
        try:
            outcome = await request.future
            if isinstance(outcome, TuneResult):
                return outcome
            return TuneDisposition(request.generation, outcome)
        except asyncio.CancelledError:
            if self._pending is request:
                self._pending = None
                self._publish_tuning(request, "error", error="request cancelled")
            raise

    def _validate(
        self,
        frequency_hz: int, mode: str, passband_hz: int | None
    ) -> int:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if self._support.discovered and mode not in self._support.modes:
            available = ", ".join(self._support.modes) or "none"
            raise ValueError(
                f"mode {mode} is not advertised by this rig (available: {available})"
            )
        if not FREQ_MIN_HZ <= frequency_hz <= FREQ_MAX_HZ:
            raise ValueError(
                f"frequency_hz must be within {FREQ_MIN_HZ}..{FREQ_MAX_HZ}"
            )
        return self._profile.select_passband(mode, passband_hz)

    async def _drain(self) -> None:
        while True:
            request = self._pending
            if request is None:
                return
            self._pending = None
            if request.future.done():  # caller cancelled while pending
                continue
            try:
                async with self._tune_lock:
                    result = await self._run_sequence(request)
            except asyncio.CancelledError:
                if not request.future.done():
                    request.future.set_result("shutdown")
                raise
            except BaseException as exc:
                # Every executing future must resolve exactly once — even an
                # unexpected bug reaches the caller instead of hanging it, and
                # the worker loop survives to serve later requests.
                if not request.future.done():
                    request.future.set_exception(exc)
                self._publish_tuning(
                    request, "error", error=_safe_error(exc, "tuning failed")
                )
            else:
                if not request.future.done():
                    request.future.set_result(result)
                self._publish_tuning(request, "completed")

    async def _run_sequence(self, request: _TuneRequest) -> TuneResult:
        try:
            await self._client.set_mode(request.mode, request.passband_hz)
            await self._client.set_freq(request.frequency_hz)
            readback_freq = await self._client.get_freq()
            readback_mode, readback_pb = await self._client.get_mode()
        except RigError as exc:
            self._set_state(
                replace(
                    self._state,
                    connected=False,
                    frequency_hz=None,
                    mode=None,
                    passband_hz=None,
                    error=str(exc),
                    updated_at=utcnow_iso(),
                )
            )
            raise
        verified = (
            readback_freq == request.frequency_hz
            and readback_mode == request.mode
            and self._profile.passband_verified(request.passband_hz, readback_pb)
        )
        self._set_state(
            replace(
                self._state,
                connected=True,
                frequency_hz=readback_freq,
                mode=readback_mode,
                passband_hz=readback_pb,
                capabilities=self._support,
                updated_at=utcnow_iso(),
                error=None,
            )
        )
        result = TuneResult(
            generation=request.generation,
            requested=_requested_dict(request),
            readback={
                "frequency_hz": readback_freq,
                "mode": readback_mode,
                "passband_hz": readback_pb,
            },
            verified=verified,
        )
        return result

    # -- receiver controls -------------------------------------------------

    async def set_receiver(self, field_name: str, value: object) -> ReceiverState:
        self._validate_receiver_value(field_name, value)
        if self._closing or not self._client.connected or not self._state.connected:
            raise RadioUnavailableError("radio disconnected")
        support = self._support.controls[field_name]
        if not support.write:
            raise ReceiverUnsupportedError(
                f"{field_name} is not writable with {self._support.profile_label}"
            )
        try:
            async with self._tune_lock:
                mode, _passband = await self._client.get_mode()
                if field_name == "passband_hz":
                    assert type(value) is int
                    if value not in FILTER_PRESETS_HZ.get(mode, frozenset()):
                        choices = ", ".join(
                            str(item)
                            for item in sorted(FILTER_PRESETS_HZ.get(mode, frozenset()))
                        )
                        raise ValueError(
                            f"passband_hz for current mode {mode} must be one of {choices}"
                        )
                    try:
                        await self._client.set_mode(mode, value)
                    except RigReportError as exc:
                        if exc.code not in {-4, -11}:
                            raise
                        self._downgrade(field_name, write=True)
                        raise ReceiverUnsupportedError(
                            "passband selection was rejected by the rig backend"
                        ) from exc
                else:
                    try:
                        await self._set_receiver_field(field_name, value)
                    except RigReportError as exc:
                        if exc.code not in {-4, -11}:
                            raise
                        self._downgrade(field_name, write=True)
                        raise ReceiverUnsupportedError(
                            f"{field_name} was rejected by the rig backend"
                        ) from exc
                readback_mode, readback_passband = await self._client.get_mode()
                receiver = await self._read_receiver(readback_passband)
        except ReceiverUnsupportedError:
            raise
        except RigError as exc:
            self._set_state(
                replace(
                    self._state,
                    connected=False,
                    frequency_hz=None,
                    mode=None,
                    passband_hz=None,
                    error=str(exc),
                    updated_at=utcnow_iso(),
                )
            )
            raise
        self._set_state(
            replace(
                self._state,
                connected=True,
                mode=readback_mode,
                passband_hz=receiver.passband_hz,
                rf_gain=receiver.rf_gain,
                squelch=receiver.squelch,
                agc=receiver.agc,
                preamp=receiver.preamp,
                attenuator_db=receiver.attenuator_db,
                noise_reduction=receiver.noise_reduction,
                noise_blanker=receiver.noise_blanker,
                auto_notch=receiver.auto_notch,
                capabilities=self._support,
                updated_at=utcnow_iso(),
                error=None,
            )
        )
        return receiver

    @staticmethod
    def _validate_receiver_value(field_name: str, value: object) -> None:
        if field_name in {"rf_gain", "squelch"}:
            if type(value) is not float or not 0.0 <= value <= 1.0:
                raise ValueError(f"{field_name} must be a float within 0..1")
            return
        if field_name == "passband_hz":
            if type(value) is not int:
                raise ValueError("passband_hz must be an integer filter preset")
            return
        if field_name == "agc" and value in {"fast", "medium", "slow"}:
            return
        if field_name == "preamp" and value in {"off", "p1", "p2"}:
            return
        if field_name == "attenuator_db" and type(value) is int and value in {0, 20}:
            return
        if field_name in {"noise_reduction", "noise_blanker", "auto_notch"}:
            if type(value) is bool:
                return
        raise ValueError(f"invalid value for receiver field {field_name!r}")

    async def _set_receiver_field(self, field_name: str, value: object) -> None:
        if field_name == "rf_gain":
            assert type(value) is float
            await self._client.set_rf_gain(value)
        elif field_name == "squelch":
            assert type(value) is float
            await self._client.set_squelch(value)
        elif field_name == "agc":
            assert isinstance(value, str)
            await self._client.set_agc(value)
        elif field_name == "preamp":
            assert isinstance(value, str)
            await self._client.set_preamp(value)
        elif field_name == "attenuator_db":
            assert type(value) is int
            await self._client.set_attenuator_db(value)
        elif field_name == "noise_reduction":
            assert type(value) is bool
            await self._client.set_noise_reduction(value)
        elif field_name == "noise_blanker":
            assert type(value) is bool
            await self._client.set_noise_blanker(value)
        elif field_name == "auto_notch":
            assert type(value) is bool
            await self._client.set_auto_notch(value)
        else:  # validation guarantees this is unreachable
            raise ValueError(f"unknown receiver field {field_name!r}")

    async def _read_receiver(self, passband_hz: int) -> ReceiverState:
        return ReceiverState(
            passband_hz=passband_hz,
            rf_gain=await self._read_optional("rf_gain", self._client.get_rf_gain),
            squelch=await self._read_optional("squelch", self._client.get_squelch),
            agc=await self._read_optional("agc", self._client.get_agc),
            preamp=await self._read_optional("preamp", self._client.get_preamp),
            attenuator_db=await self._read_optional(
                "attenuator_db",
                self._client.get_attenuator_db,
            ),
            noise_reduction=await self._read_optional(
                "noise_reduction",
                self._client.get_noise_reduction,
            ),
            noise_blanker=await self._read_optional(
                "noise_blanker",
                self._client.get_noise_blanker,
            ),
            auto_notch=await self._read_optional(
                "auto_notch", self._client.get_auto_notch
            ),
        )

    async def _read_optional(
        self,
        field_name: str,
        getter: Callable[[], Awaitable[_T]],
    ) -> _T | None:
        if not self._support.controls[field_name].read:
            return None
        try:
            return await getter()
        except RigReportError as exc:
            if exc.code not in {-4, -11}:
                raise
            self._downgrade(field_name, read=True)
            return None

    async def _read_signal(self, previous: SignalState) -> SignalState:
        if not self._support.signal_meter:
            strength = None
        else:
            try:
                strength = await self._client.get_strength_db()
            except RigReportError as exc:
                if exc.code not in {-4, -11}:
                    raise
                self._downgrade_meter("STRENGTH")
                strength = None
        overflow = previous.overflow
        if not self._support.overflow:
            overflow = None
        else:
            try:
                overflow = await self._client.get_overflow()
            except RigReportError as exc:
                if exc.code not in {-4, -11}:
                    raise
                self._downgrade_meter("OVF_STATUS")
                overflow = None
        return SignalState(
            strength_db=strength,
            label=signal_label(strength),
            overflow=overflow,
        )

    def _downgrade(
        self, field_name: str, *, read: bool = False, write: bool = False
    ) -> None:
        capabilities = self._raw_capabilities
        if capabilities is None:
            return
        kind, token = capability_token(field_name)
        if kind == "level":
            get_levels = capabilities.get_levels - ({token} if read else set())
            set_levels = capabilities.set_levels - ({token} if read or write else set())
            capabilities = replace(
                capabilities, get_levels=get_levels, set_levels=set_levels
            )
        elif kind == "function":
            get_functions = capabilities.get_functions - ({token} if read else set())
            set_functions = capabilities.set_functions - (
                {token} if read or write else set()
            )
            capabilities = replace(
                capabilities,
                get_functions=get_functions,
                set_functions=set_functions,
            )
        self._replace_capabilities(capabilities)

    def _downgrade_meter(self, token: str) -> None:
        capabilities = self._raw_capabilities
        if capabilities is None:
            return
        if token == "STRENGTH":
            capabilities = replace(
                capabilities, get_levels=capabilities.get_levels - {token}
            )
        else:
            capabilities = replace(
                capabilities, get_functions=capabilities.get_functions - {token}
            )
        self._replace_capabilities(capabilities)

    def _replace_capabilities(self, capabilities: RigCapabilities) -> None:
        self._raw_capabilities = capabilities
        self._support = self._profile.support(capabilities)
        self._set_state(replace(self._state, capabilities=self._support))

    # -- polling / reconnect ----------------------------------------------

    async def _poll_loop(self) -> None:
        next_core = 0.0
        next_receiver = 0.0
        next_meter = 0.0
        while True:
            if not self._client.connected:
                try:
                    await self._client.connect()
                    capabilities = await self._client.discover_capabilities()
                    self._replace_capabilities(capabilities)
                    if capabilities.vfo_mode:
                        raise RigCompatibilityError(
                            "rigctld VFO mode is unsupported; restart it without -o"
                        )
                    if not capabilities.modes:
                        raise RigCompatibilityError(
                            "rigctld advertises none of SWLer's AM/USB/LSB/CW modes"
                        )
                except RigError as exc:
                    await self._client.close()
                    await self._poll_failure(exc)
                    continue
                next_core = next_receiver = next_meter = 0.0
            if self._tune_lock.locked():  # a tune publishes its own state
                await asyncio.sleep(self._meter_interval)
                continue
            now = asyncio.get_running_loop().time()
            core_due = now >= next_core
            receiver_due = now >= next_receiver
            meter_due = now >= next_meter
            if not (core_due or receiver_due or meter_due):
                await asyncio.sleep(
                    min(next_core, next_receiver, next_meter) - now
                )
                continue
            try:
                async with self._tune_lock:
                    state = self._state
                    frequency = state.frequency_hz
                    mode = state.mode
                    passband = state.passband_hz
                    receiver = state.receiver()
                    signal = state.signal
                    if core_due or receiver_due:
                        mode, passband = await self._client.get_mode()
                        receiver = replace(receiver, passband_hz=passband)
                    if core_due:
                        frequency = await self._client.get_freq()
                    if receiver_due:
                        assert passband is not None
                        receiver = await self._read_receiver(passband)
                    if meter_due:
                        signal = await self._read_signal(signal)
            except RigError as exc:
                await self._poll_failure(exc)
                continue
            completed_at = asyncio.get_running_loop().time()
            if core_due:
                next_core = completed_at + self._poll_interval
            if receiver_due:
                next_receiver = completed_at + self._receiver_poll_interval
            if meter_due:
                next_meter = completed_at + self._meter_interval
            self._current_backoff = self._backoff_start
            self._set_state(
                RadioState(
                    connected=True,
                    frequency_hz=frequency,
                    mode=mode,
                    passband_hz=receiver.passband_hz,
                    rf_gain=receiver.rf_gain,
                    squelch=receiver.squelch,
                    agc=receiver.agc,
                    preamp=receiver.preamp,
                    attenuator_db=receiver.attenuator_db,
                    noise_reduction=receiver.noise_reduction,
                    noise_blanker=receiver.noise_blanker,
                    auto_notch=receiver.auto_notch,
                    signal=signal,
                    capabilities=self._support,
                    updated_at=utcnow_iso(),
                )
            )

    async def _poll_failure(self, exc: RigError) -> None:
        """Exponential backoff after every connect *or* read failure."""
        self._set_state(
            replace(
                self._state,
                connected=False,
                frequency_hz=None,
                mode=None,
                passband_hz=None,
                error=str(exc),
                updated_at=utcnow_iso(),
            )
        )
        await asyncio.sleep(self._current_backoff)
        self._current_backoff = min(self._current_backoff * 2, self._backoff_cap)

    def _set_state(self, state: RadioState) -> None:
        previous = self._state
        core_changed = state._core_comparable() != previous._core_comparable()
        receiver_changed = state.receiver() != previous.receiver()
        signal_changed = state.signal != previous.signal
        self._state = state
        if core_changed:
            self.events.publish("status", state.as_dict())
            if self._state_observer is not None:
                self._state_observer(state.frequency_hz, state.mode)
        if receiver_changed:
            self.events.publish("receiver", state.receiver().as_dict())
        if signal_changed:
            self.events.publish("meter", state.signal.as_dict())

    def _publish_tuning(
        self, request: _TuneRequest, status: str, *, error: str | None = None
    ) -> None:
        payload: dict[str, object] = {
            "generation": request.generation,
            "status": status,
            "frequency_hz": request.frequency_hz,
            "mode": request.mode,
            "passband_hz": request.passband_hz,
        }
        if error is not None:
            payload["error"] = error
        self.events.publish("tuning", payload)


def _requested_dict(request: _TuneRequest) -> dict[str, object]:
    return {
        "frequency_hz": request.frequency_hz,
        "mode": request.mode,
        "passband_hz": request.passband_hz,
    }


def signal_label(strength_db: int | None) -> str:
    if strength_db is None:
        return "Unavailable"
    if strength_db > 0:
        return f"S9+{strength_db} dB"
    if strength_db == 0:
        return "S9"
    s_unit = max(0, min(8, (strength_db + 54) // 6))
    return f"S{s_unit}"


def _safe_error(exc: BaseException, fallback: str) -> str:
    if isinstance(exc, RigError):
        return str(exc)[:200]
    return fallback
