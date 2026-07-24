"""One shared, observable audition loop over a finite catalog-channel queue."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from swler.radio.client import FILTER_PRESETS_HZ, RigError
from swler.radio.events import EventBroadcaster
from swler.radio.service import (
    RadioUnavailableError,
    TuneDisposition,
    TuneResult,
)
from swler.scan.queue import MAX_SCAN_CHANNELS, ScanChannel


class RadioTuner(Protocol):
    async def tune(
        self, frequency_hz: int, mode: str, passband_hz: int | None = None
    ) -> TuneResult | TuneDisposition: ...


class ScanStateError(RuntimeError):
    """The requested control is invalid for the current run state."""


class ScanActiveError(ScanStateError):
    """A run is already active and replacement was not authorized."""


@dataclass(frozen=True, slots=True)
class ScanState:
    state: str = "idle"
    run_id: int = 0
    source: dict[str, object] | None = None
    queue_length: int = 0
    index: int | None = None
    dwell_seconds: int = 15
    loop: bool = True
    current: ScanChannel | None = None
    next: ScanChannel | None = None
    phase_started_at: str | None = None
    phase_ends_at: str | None = None
    pause_reason: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        data = asdict(self)
        return data


@dataclass(slots=True)
class _Command:
    action: str
    reason: str | None
    future: asyncio.Future[ScanState]


Sleep = Callable[[float], Awaitable[None]]
UtcNow = Callable[[], datetime]


class ScanService:
    def __init__(
        self,
        radio: RadioTuner,
        events: EventBroadcaster,
        *,
        settle_seconds: float = 1.5,
        no_listener_grace: float = 15.0,
        sleep: Sleep = asyncio.sleep,
        utcnow: UtcNow | None = None,
    ) -> None:
        self._radio = radio
        self._events = events
        self._settle_seconds = settle_seconds
        self._no_listener_grace = no_listener_grace
        self._sleep = sleep
        self._utcnow = utcnow or (lambda: datetime.now(UTC))
        self._state = ScanState()
        self._run_id = 0
        self._queue: tuple[ScanChannel, ...] = ()
        self._commands: asyncio.Queue[_Command] | None = None
        self._task: asyncio.Task[None] | None = None
        self._control_lock = asyncio.Lock()
        self._no_listener_task: asyncio.Task[None] | None = None
        self._closing = False
        self._expected: tuple[int, str] | None = None

    @property
    def state(self) -> ScanState:
        return self._state

    @property
    def active(self) -> bool:
        return self._state.state != "idle"

    async def start(
        self,
        queue: Sequence[ScanChannel],
        *,
        source: Mapping[str, object],
        dwell_seconds: int = 15,
        loop: bool = True,
        passbands: Mapping[str, int] | None = None,
        replace_active: bool = False,
        listener_count: int = 0,
    ) -> ScanState:
        items = tuple(queue)
        self._validate_start(items, dwell_seconds, passbands)
        async with self._control_lock:
            if self.active and not replace_active:
                raise ScanActiveError("a scan is already active")
            if self.active:
                await self._stop_locked()
            if self._closing:
                raise ScanStateError("scan service is shutting down")
            selected = {
                mode: int(value) for mode, value in (passbands or {}).items()
            }
            items = tuple(
                replace(
                    item,
                    passband_hz=selected.get(item.mode, item.passband_hz),
                )
                for item in items
            )
            self._run_id += 1
            self._queue = items
            self._commands = asyncio.Queue()
            self._publish(
                ScanState(
                    state="starting",
                    run_id=self._run_id,
                    source=dict(source),
                    queue_length=len(items),
                    index=0,
                    dwell_seconds=dwell_seconds,
                    loop=loop,
                    current=items[0],
                    next=self._next_item(0, loop),
                    phase_started_at=self._iso_now(),
                )
            )
            self._task = asyncio.create_task(self._run(self._run_id))
            if listener_count == 0:
                self._start_no_listener_timer(self._run_id)
            return self._state

    async def pause(self, reason: str = "user") -> ScanState:
        if self._state.state == "paused":
            return self._state
        return await self._command("pause", reason)

    async def resume(self) -> ScanState:
        if self._state.state != "paused":
            raise ScanStateError("scan is not paused")
        return await self._command("resume")

    async def next(self) -> ScanState:
        return await self._command("next")

    async def previous(self) -> ScanState:
        return await self._command("previous")

    async def stop(self) -> ScanState:
        async with self._control_lock:
            if not self.active:
                return self._state
            return await self._stop_locked()

    async def close(self) -> None:
        self._closing = True
        await self.stop()
        self._cancel_no_listener_timer()

    def listener_count_changed(self, count: int) -> None:
        if count > 0:
            self._cancel_no_listener_timer()
        elif self.active and self._no_listener_task is None:
            self._start_no_listener_timer(self._state.run_id)

    def radio_state_changed(
        self, frequency_hz: int | None, mode: str | None
    ) -> None:
        if (
            self._expected is None
            or self._state.state not in {"settling", "dwelling", "paused"}
        ):
            return
        disconnected = frequency_hz is None or mode is None
        if not disconnected and (frequency_hz, mode) == self._expected:
            return
        reason = "radio_disconnected" if disconnected else "external_tune"
        if self._state.state == "paused":
            if self._state.pause_reason == "manual_tune" and not disconnected:
                return
            index = self._state.index
            if index is not None:
                self._publish_paused(index, reason, self._state.error)
            return
        asyncio.create_task(self._pause_if_run(self._state.run_id, reason))

    async def _run(self, run_id: int) -> None:
        index = 0
        need_tune = True
        paused = False
        hold_after_tune = False
        held_command: _Command | None = None
        try:
            while self._is_run(run_id):
                item = self._queue[index]
                if paused:
                    command = await self._get_command()
                    action = command.action
                    if action == "stop":
                        self._finish_command(command)
                        return
                    if action == "pause":
                        self._finish_command(command)
                        continue
                    if action == "resume":
                        paused = False
                        need_tune = self._state.pause_reason in {
                            "external_tune",
                            "manual_tune",
                            "radio_disconnected",
                            "radio_error",
                            "readback_mismatch",
                        }
                        if need_tune:
                            self._publish_target("starting", index)
                        else:
                            self._publish_phase(
                                "settling", index, self._settle_seconds
                            )
                        self._finish_command(command)
                    elif action in {"next", "previous"}:
                        index = self._step_index(index, action)
                        paused = False
                        hold_after_tune = True
                        held_command = command
                        need_tune = True
                        self._publish_target("starting", index)
                    else:
                        self._finish_command(command, error="scan is already paused")
                    continue

                if need_tune:
                    self._publish_target("tuning", index)
                    try:
                        outcome = await self._radio.tune(
                            item.frequency_hz, item.mode, item.passband_hz
                        )
                    except (RadioUnavailableError, RigError) as exc:
                        paused = True
                        self._publish_paused(index, "radio_error", str(exc))
                        self._finish_held_command(held_command)
                        held_command = None
                        continue
                    except Exception:
                        paused = True
                        self._publish_paused(index, "radio_error", "tuning failed")
                        self._finish_held_command(held_command)
                        held_command = None
                        continue
                    if isinstance(outcome, TuneDisposition):
                        paused = True
                        self._publish_paused(index, "external_tune", outcome.status)
                        self._finish_held_command(held_command)
                        held_command = None
                        continue
                    self._expected = (item.frequency_hz, item.mode)
                    if not outcome.verified:
                        paused = True
                        self._publish_paused(
                            index, "readback_mismatch", "radio read-back did not match"
                        )
                        self._finish_held_command(held_command)
                        held_command = None
                        continue
                    if hold_after_tune:
                        hold_after_tune = False
                        paused = True
                        need_tune = False
                        self._publish_paused(index, "user", None)
                        self._finish_held_command(held_command)
                        held_command = None
                        continue
                    pending_command = self._take_command()
                    if pending_command is not None:
                        result = self._handle_running_command(
                            pending_command, index
                        )
                        if result is None:
                            return
                        index, paused, need_tune = result
                        continue
                    need_tune = False

                self._publish_phase("settling", index, self._settle_seconds)
                phase_command = await self._wait_phase(self._settle_seconds)
                if phase_command is not None:
                    result = self._handle_running_command(phase_command, index)
                    if result is None:
                        return
                    index, paused, need_tune = result
                    continue

                self._publish_phase(
                    "dwelling", index, float(self._state.dwell_seconds)
                )
                dwell_command = await self._wait_phase(
                    float(self._state.dwell_seconds)
                )
                if dwell_command is not None:
                    result = self._handle_running_command(dwell_command, index)
                    if result is None:
                        return
                    index, paused, need_tune = result
                    continue

                if index + 1 >= len(self._queue):
                    if not self._state.loop:
                        return
                    index = 0
                else:
                    index += 1
                need_tune = True
        finally:
            if self._is_run(run_id):
                if held_command is not None:
                    self._finish_command(held_command, error="scan stopped")
                self._expected = None
                self._queue = ()
                self._fail_queued_commands("scan stopped")
                self._commands = None
                self._task = None
                self._cancel_no_listener_timer()
                self._publish(ScanState(state="idle", run_id=run_id))

    def _handle_running_command(
        self, command: _Command, index: int
    ) -> tuple[int, bool, bool] | None:
        if command.action == "stop":
            self._finish_command(command)
            return None
        if command.action == "pause":
            self._publish_paused(index, command.reason or "user", None)
            self._finish_command(command)
            return index, True, False
        if command.action in {"next", "previous"}:
            stepped = self._step_index(index, command.action)
            self._publish_target("starting", stepped)
            self._finish_command(command)
            return stepped, False, True
        self._finish_command(command, error="scan is not paused")
        return index, False, False

    async def _wait_phase(self, seconds: float) -> _Command | None:
        sleep_task = asyncio.create_task(self._sleep_for(seconds))
        command_task = asyncio.create_task(self._get_command())
        done, pending = await asyncio.wait(
            {sleep_task, command_task}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        for task in pending:
            with suppress(asyncio.CancelledError):
                await task
        if command_task in done:
            return command_task.result()
        return None

    async def _sleep_for(self, seconds: float) -> None:
        await self._sleep(seconds)

    async def _get_command(self) -> _Command:
        commands = self._commands
        if commands is None:
            raise ScanStateError("scan is not active")
        return await commands.get()

    def _take_command(self) -> _Command | None:
        commands = self._commands
        if commands is None:
            return None
        try:
            return commands.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def _command(self, action: str, reason: str | None = None) -> ScanState:
        if not self.active or self._commands is None:
            raise ScanStateError("scan is not active")
        future: asyncio.Future[ScanState] = (
            asyncio.get_running_loop().create_future()
        )
        await self._commands.put(_Command(action, reason, future))
        result = await future
        return result

    async def _stop_locked(self) -> ScanState:
        task = self._task
        if task is None or task.done():
            self._publish(ScanState(state="idle", run_id=self._state.run_id))
            return self._state
        try:
            await self._command("stop")
        finally:
            await task
        return self._state

    def _finish_command(
        self, command: _Command, *, error: str | None = None
    ) -> None:
        if command.future.done():
            return
        if error is None:
            command.future.set_result(self._state)
        else:
            command.future.set_exception(ScanStateError(error))

    def _finish_held_command(self, command: _Command | None) -> None:
        if command is not None:
            self._finish_command(command)

    def _fail_queued_commands(self, message: str) -> None:
        while (command := self._take_command()) is not None:
            self._finish_command(command, error=message)

    def _publish_target(self, state: str, index: int) -> None:
        self._publish(
            replace(
                self._state,
                state=state,
                index=index,
                current=self._queue[index],
                next=self._next_item(index, self._state.loop),
                phase_started_at=self._iso_now(),
                phase_ends_at=None,
                pause_reason=None,
                error=None,
            )
        )

    def _publish_phase(self, state: str, index: int, seconds: float) -> None:
        now = self._utcnow()
        self._publish(
            replace(
                self._state,
                state=state,
                index=index,
                current=self._queue[index],
                next=self._next_item(index, self._state.loop),
                phase_started_at=self._iso(now),
                phase_ends_at=self._iso(now + timedelta(seconds=seconds)),
                pause_reason=None,
                error=None,
            )
        )

    def _publish_paused(
        self, index: int, reason: str, error: str | None
    ) -> None:
        self._publish(
            replace(
                self._state,
                state="paused",
                index=index,
                current=self._queue[index],
                next=self._next_item(index, self._state.loop),
                phase_started_at=self._iso_now(),
                phase_ends_at=None,
                pause_reason=reason,
                error=error,
            )
        )

    def _next_item(self, index: int, loop: bool) -> ScanChannel | None:
        if not self._queue:
            return None
        if index + 1 < len(self._queue):
            return self._queue[index + 1]
        return self._queue[0] if loop else None

    def _step_index(self, index: int, action: str) -> int:
        if action == "next":
            if index + 1 < len(self._queue):
                return index + 1
            return 0 if self._state.loop else index
        if index > 0:
            return index - 1
        return len(self._queue) - 1 if self._state.loop else 0

    def _publish(self, state: ScanState) -> None:
        if state == self._state:
            return
        self._state = state
        self._events.publish("scan", state.as_dict())

    def _validate_start(
        self,
        queue: tuple[ScanChannel, ...],
        dwell_seconds: int,
        passbands: Mapping[str, int] | None,
    ) -> None:
        if not queue:
            raise ScanStateError("scan queue is empty")
        if len(queue) > MAX_SCAN_CHANNELS:
            raise ScanStateError(
                f"scan queue may contain at most {MAX_SCAN_CHANNELS} channels"
            )
        if isinstance(dwell_seconds, bool) or not 15 <= dwell_seconds <= 60:
            raise ValueError("dwell_seconds must be between 15 and 60")
        for mode, passband in (passbands or {}).items():
            if mode not in FILTER_PRESETS_HZ or passband not in FILTER_PRESETS_HZ[mode]:
                raise ValueError(f"invalid passband for {mode}")

    def _start_no_listener_timer(self, run_id: int) -> None:
        self._cancel_no_listener_timer()
        self._no_listener_task = asyncio.create_task(
            self._no_listener_countdown(run_id)
        )

    def _cancel_no_listener_timer(self) -> None:
        timer = self._no_listener_task
        self._no_listener_task = None
        if timer is not None and timer is not asyncio.current_task():
            timer.cancel()

    async def _no_listener_countdown(self, run_id: int) -> None:
        try:
            await self._sleep(self._no_listener_grace)
            await self._pause_if_run(run_id, "no_listeners")
        except asyncio.CancelledError:
            return
        finally:
            if self._no_listener_task is asyncio.current_task():
                self._no_listener_task = None

    async def _pause_if_run(self, run_id: int, reason: str) -> None:
        if self._is_run(run_id) and self._state.state != "paused":
            with suppress(ScanStateError):
                await self.pause(reason)

    def _is_run(self, run_id: int) -> bool:
        return self._state.run_id == run_id and self._state.state != "idle"

    def _iso_now(self) -> str:
        return self._iso(self._utcnow())

    @staticmethod
    def _iso(value: datetime) -> str:
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
