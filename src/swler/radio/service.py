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
from contextlib import suppress
from dataclasses import asdict, dataclass

from swler.catalog.db import utcnow_iso
from swler.catalog.models import FREQ_MAX_HZ, FREQ_MIN_HZ, MODE_PASSBAND_HZ, MODES
from swler.config import Settings
from swler.radio.client import RigctldClient, RigError
from swler.radio.events import EventBroadcaster


class RadioUnavailableError(Exception):
    """The radio is not connected (or the service is shutting down)."""


@dataclass(frozen=True, slots=True)
class RadioState:
    connected: bool = False
    frequency_hz: int | None = None
    mode: str | None = None
    passband_hz: int | None = None
    updated_at: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)

    def _comparable(self) -> tuple[object, ...]:
        return (
            self.connected,
            self.frequency_hz,
            self.mode,
            self.passband_hz,
            self.error,
        )


@dataclass(frozen=True, slots=True)
class TuneResult:
    requested: dict[str, object]
    readback: dict[str, object]
    verified: bool


TuneOutcome = TuneResult | str  # or "superseded" / "shutdown"


@dataclass(slots=True)
class _TuneRequest:
    frequency_hz: int
    mode: str
    passband_hz: int
    future: asyncio.Future[TuneOutcome]


class RadioService:
    def __init__(
        self,
        settings: Settings,
        *,
        poll_interval: float = 1.0,
        backoff_start: float = 1.0,
        backoff_cap: float = 30.0,
        connect_timeout: float = 3.0,
        command_timeout: float = 2.0,
        heartbeat_interval: float = 15.0,
    ) -> None:
        self._client = RigctldClient(
            settings.rigctld_host,
            settings.rigctld_port,
            connect_timeout=connect_timeout,
            command_timeout=command_timeout,
        )
        self.events = EventBroadcaster()
        self.heartbeat_interval = heartbeat_interval
        self._poll_interval = poll_interval
        self._backoff_start = backoff_start
        self._backoff_cap = backoff_cap
        self._tune_lock = asyncio.Lock()
        self._pending: _TuneRequest | None = None
        self._worker: asyncio.Task[None] | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._state = RadioState()
        self._closing = False
        self._current_backoff = backoff_start  # observable for tests

    @property
    def state(self) -> RadioState:
        return self._state

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        self._closing = True
        pending = self._pending
        self._pending = None
        if pending is not None and not pending.future.done():
            pending.future.set_result("shutdown")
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
            return "shutdown"
        if not self._client.connected:
            raise RadioUnavailableError("radio disconnected")
        request = _TuneRequest(
            frequency_hz, mode, passband, asyncio.get_running_loop().create_future()
        )
        previous = self._pending
        self._pending = request
        if previous is not None and not previous.future.done():
            previous.future.set_result("superseded")
            self.events.publish(
                "tuning",
                {"status": "superseded", "requested": _requested_dict(previous)},
            )
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._drain())
        try:
            return await request.future
        except asyncio.CancelledError:
            if self._pending is request:
                self._pending = None
            raise

    @staticmethod
    def _validate(
        frequency_hz: int, mode: str, passband_hz: int | None
    ) -> int:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if not FREQ_MIN_HZ <= frequency_hz <= FREQ_MAX_HZ:
            raise ValueError(
                f"frequency_hz must be within {FREQ_MIN_HZ}..{FREQ_MAX_HZ}"
            )
        approved = MODE_PASSBAND_HZ[mode]
        if passband_hz is not None and passband_hz != approved:
            raise ValueError(f"passband_hz for {mode} must be {approved}")
        return approved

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
            else:
                if not request.future.done():
                    request.future.set_result(result)

    async def _run_sequence(self, request: _TuneRequest) -> TuneResult:
        try:
            await self._client.set_mode(request.mode, request.passband_hz)
            await self._client.set_freq(request.frequency_hz)
            readback_freq = await self._client.get_freq()
            readback_mode, readback_pb = await self._client.get_mode()
        except RigError as exc:
            self._set_state(
                RadioState(connected=False, error=str(exc), updated_at=utcnow_iso())
            )
            raise
        verified = (
            readback_freq == request.frequency_hz
            and readback_mode == request.mode
            and readback_pb == request.passband_hz
        )
        self._set_state(
            RadioState(
                connected=True,
                frequency_hz=readback_freq,
                mode=readback_mode,
                passband_hz=readback_pb,
                updated_at=utcnow_iso(),
            )
        )
        result = TuneResult(
            requested=_requested_dict(request),
            readback={
                "frequency_hz": readback_freq,
                "mode": readback_mode,
                "passband_hz": readback_pb,
            },
            verified=verified,
        )
        self.events.publish(
            "tuning",
            {
                "status": "tuned",
                "requested": result.requested,
                "readback": result.readback,
                "verified": result.verified,
            },
        )
        return result

    # -- polling / reconnect ----------------------------------------------

    async def _poll_loop(self) -> None:
        while True:
            if not self._client.connected:
                try:
                    await self._client.connect()
                except RigError as exc:
                    await self._poll_failure(exc)
                    continue
            if self._tune_lock.locked():  # a tune publishes its own state
                await asyncio.sleep(self._poll_interval)
                continue
            try:
                async with self._tune_lock:
                    frequency = await self._client.get_freq()
                    mode, passband = await self._client.get_mode()
            except RigError as exc:
                await self._poll_failure(exc)
                continue
            # Backoff resets only after a complete successful read pair.
            self._current_backoff = self._backoff_start
            self._set_state(
                RadioState(
                    connected=True,
                    frequency_hz=frequency,
                    mode=mode,
                    passband_hz=passband,
                    updated_at=utcnow_iso(),
                )
            )
            await asyncio.sleep(self._poll_interval)

    async def _poll_failure(self, exc: RigError) -> None:
        """Exponential backoff after every connect *or* read failure."""
        self._set_state(
            RadioState(connected=False, error=str(exc), updated_at=utcnow_iso())
        )
        await asyncio.sleep(self._current_backoff)
        self._current_backoff = min(self._current_backoff * 2, self._backoff_cap)

    def _set_state(self, state: RadioState) -> None:
        changed = state._comparable() != self._state._comparable()
        self._state = state
        if changed:
            self.events.publish("status", state.as_dict())


def _requested_dict(request: _TuneRequest) -> dict[str, object]:
    return {
        "frequency_hz": request.frequency_hz,
        "mode": request.mode,
        "passband_hz": request.passband_hz,
    }
