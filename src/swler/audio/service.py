"""Supervised FFmpeg capture with bounded near-live fan-out.

One encoder process captures the configured PipeWire/Pulse source and encodes
24 kHz mono MP3 at 48 kbps (~6000 bytes/second). Chunks of ``chunk_size`` bytes
(default 1024 ≈ 171 ms of audio) fan out to per-listener queues of
``queue_chunks`` (default 8 ≈ 1.4 s worst-case server lag); a stalled listener
loses its oldest chunks, never the pump.

Lifecycle rules:
- The encoder starts on the first listener and stops 10 s after the last.
- Ordinary encoder failure while listeners remain never ends their streams:
  the service publishes ``error`` → ``starting`` → ``running``, respawns with
  backoff, and resumes chunks into the same queues. Only client disconnect,
  idle stop, or app shutdown removes streams — and **only app shutdown sends
  the ``None`` sentinel**.
- The state lock guards decisions and the registry only; process termination
  and supervisor completion are always awaited outside the lock. The
  supervisor owns the process. Its exit is **atomic retirement**: the decision
  to stop and the clearing of ``_supervisor`` happen in one locked block that
  re-checks demand, so a listener accepted at any handoff either revives the
  retiring supervisor or observes ``None`` and starts a replacement — there is
  no stranded window. Demand and shutdown changes set a wake signal; the
  supervisor re-checks demand at its loop top and immediately after every
  spawn, reaping a just-spawned child nobody needs.
- Spawning uses ``asyncio.create_subprocess_exec`` with an argv list only —
  never a shell; the source name is always exactly one argv element.
"""

from __future__ import annotations

import asyncio
from asyncio.subprocess import DEVNULL, PIPE, Process
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace

from swler.catalog.db import utcnow_iso
from swler.config import Settings
from swler.radio.events import EventBroadcaster

_STDERR_RING_BYTES = 4096
_STDERR_READ = 1024


class AudioUnavailableError(Exception):
    """Audio is unconfigured or the service is shutting down."""


class ListenerLimitError(Exception):
    """The maximum number of concurrent listeners is reached."""


@dataclass(frozen=True, slots=True)
class AudioState:
    state: str = "stopped"  # unconfigured|stopped|starting|running|error
    listeners: int = 0
    max_listeners: int = 5
    source: str | None = None
    error: str | None = None
    started_at: str | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class Listener:
    id: int
    queue: asyncio.Queue[bytes | None]


class AudioService:
    def __init__(
        self,
        settings: Settings,
        events: EventBroadcaster,
        *,
        chunk_size: int = 1024,
        queue_chunks: int = 8,
        max_listeners: int = 5,
        idle_stop: float = 10.0,
        first_byte_timeout: float = 5.0,
        first_chunk_timeout: float = 10.0,
        terminate_grace: float = 3.0,
        backoff_start: float = 1.0,
        backoff_cap: float = 10.0,
        argv_override: list[str] | None = None,
        listener_observer: Callable[[int], None] | None = None,
    ) -> None:
        self._source = settings.audio_source
        self._events = events
        self._chunk_size = chunk_size
        self._queue_chunks = queue_chunks
        self._max_listeners = max_listeners
        self._idle_stop = idle_stop
        self._first_byte_timeout = first_byte_timeout
        self.first_chunk_timeout = first_chunk_timeout
        self._terminate_grace = terminate_grace
        self._backoff_start = backoff_start
        self._backoff_cap = backoff_cap
        self._argv_override = argv_override
        self._listener_observer = listener_observer
        self._lock = asyncio.Lock()
        self._listeners: dict[int, Listener] = {}
        self._next_id = 0
        self._generation = 0
        self._supervisor: asyncio.Task[None] | None = None
        self._idle_timer: asyncio.Task[None] | None = None
        self._process: Process | None = None
        self._stderr_ring = bytearray()
        self._stop_requested = False
        self._closing = False
        self._wake = asyncio.Event()
        self._cleanup_tasks: set[asyncio.Task[None]] = set()
        initial = "stopped" if self._source is not None else "unconfigured"
        self._state = AudioState(
            state=initial, max_listeners=max_listeners, source=self._source
        )

    # -- public surface ----------------------------------------------------

    @property
    def state(self) -> AudioState:
        return self._state

    @property
    def configured(self) -> bool:
        return self._source is not None

    def failure_detail(self) -> str | None:
        return self._state.error

    async def register(self) -> Listener:
        if self._source is None:
            raise AudioUnavailableError("audio source not configured")
        async with self._lock:
            if self._closing:
                raise AudioUnavailableError("service shutting down")
            if len(self._listeners) >= self._max_listeners:
                raise ListenerLimitError("listener limit reached")
            listener = Listener(
                self._next_id,
                asyncio.Queue(maxsize=self._queue_chunks),
            )
            self._next_id += 1
            self._listeners[listener.id] = listener
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if self._supervisor is None or self._supervisor.done():
                # Atomic retirement guarantees: a live supervisor observed here
                # will re-check demand before exiting and therefore serve this
                # listener; a retired one is always None.
                self._generation += 1
                self._supervisor = asyncio.create_task(self._supervise())
            count = len(self._listeners)
            self._apply(listeners=count)
            self._notify_listener_count(count)
            if count == 1:
                # Wake only on the real zero→one demand transition. The
                # supervisor also waits on this signal during failure backoff
                # with listeners present, so a 1→2 registration must stay
                # silent — waking there would defeat the supervised backoff.
                # Zero→one is the only transition that changes the demand
                # answer for a supervisor idling with no listeners.
                self._wake.set()
            return listener

    async def unregister(self, listener: Listener) -> None:
        async with self._lock:
            self._listeners.pop(listener.id, None)
            count = len(self._listeners)
            self._apply(listeners=count)
            self._notify_listener_count(count)
            if count == 0 and not self._closing:
                self._wake.set()  # let a between-processes supervisor retire
                if (
                    self._supervisor is not None
                    and not self._supervisor.done()
                    and self._idle_timer is None
                ):
                    self._idle_timer = asyncio.create_task(
                        self._idle_countdown(self._generation)
                    )

    def unregister_soon(self, listener: Listener) -> None:
        """Deterministic cleanup that survives caller cancellation."""
        task = asyncio.create_task(self.unregister(listener))
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def stop(self) -> None:
        """App shutdown: the only path that sends listener sentinels."""
        async with self._lock:
            self._closing = True
            self._wake.set()
            idle = self._idle_timer
            self._idle_timer = None
            supervisor = self._supervisor
            process = self._process
            listeners = list(self._listeners.values())
            self._listeners.clear()
        if idle is not None:
            idle.cancel()
            with suppress(asyncio.CancelledError):
                await idle
        if process is not None:
            await self._terminate_process(process)  # outside the lock
        if supervisor is not None and not supervisor.done():
            # Safe even mid-spawn: the supervisor re-checks _closing right
            # after create_subprocess_exec returns and reaps its own child.
            await supervisor
        if self._cleanup_tasks:
            await asyncio.gather(*self._cleanup_tasks, return_exceptions=True)
        for listener in listeners:
            self._offer(listener.queue, None)
        started = "unconfigured" if self._source is None else "stopped"
        self._apply(state=started, listeners=0, started_at=None)
        self._notify_listener_count(0)

    # -- supervisor --------------------------------------------------------

    def _build_argv(self) -> list[str]:
        assert self._source is not None
        return [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "pulse",
            "-i",
            self._source,
            "-ac",
            "1",
            "-ar",
            "24000",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "48k",
            "-f",
            "mp3",
            "-",
        ]

    async def _supervise(self) -> None:
        backoff = self._backoff_start
        while True:
            # Demand gate — atomic with retirement. The decision to exit and
            # the clearing of the supervisor slot happen in one locked block,
            # together with the final state publish (sync, so no await is held
            # under the lock). A register() serialized before this block
            # revives the loop; one serialized after it sees None and starts a
            # replacement. No stranded window exists.
            idle: asyncio.Task[None] | None = None
            async with self._lock:
                if self._closing or not self._listeners:
                    self._supervisor = None  # atomic retirement
                    idle = self._idle_timer
                    self._idle_timer = None
                    final = "unconfigured" if self._source is None else "stopped"
                    self._apply(state=final, started_at=None)
                    retired = True
                else:
                    self._stop_requested = False
                    # Predicate-safe wake consumption: demand was just read
                    # under this lock, and every wake setter mutates state
                    # under the same lock, so clearing here cannot erase an
                    # unobserved register/unregister/stop. Without this, the
                    # register() that started the supervisor leaves a stale
                    # wake that lets the first failure skip its backoff.
                    self._wake.clear()
                    retired = False
            if retired:
                if idle is not None:
                    idle.cancel()
                    with suppress(asyncio.CancelledError):
                        await idle
                return

            argv = self._argv_override or self._build_argv()
            self._apply(state="starting", started_at=None)
            self._stderr_ring.clear()
            try:
                process = await asyncio.create_subprocess_exec(
                    *argv, stdin=DEVNULL, stdout=PIPE, stderr=PIPE
                )
            except OSError as exc:
                self._apply(
                    state="error",
                    error=f"failed to start encoder: {exc}",
                    started_at=None,
                )
                await self._wake_wait(backoff)
                backoff = min(backoff * 2, self._backoff_cap)
                continue  # the demand gate decides retirement

            # Post-spawn recheck: shutdown or the last listener may have left
            # while the spawn was in flight. A child nobody needs is reaped
            # here — it can never pump with zero demand.
            async with self._lock:
                abandon = self._closing or not self._listeners
                if not abandon:
                    self._process = process
            if abandon:
                await self._terminate_process(process)
                continue  # demand gate retires (or a raced listener revives)

            drainer = asyncio.create_task(self._drain_stderr(process))
            try:
                reason = await self._pump(process)
            finally:
                drainer.cancel()
                with suppress(asyncio.CancelledError):
                    await drainer
            await self._terminate_process(process)
            async with self._lock:
                self._process = None
                listeners = len(self._listeners)
                requested = self._stop_requested
                self._stop_requested = False
            if self._closing or listeners == 0:
                continue  # demand gate retires atomically
            if requested:
                backoff = self._backoff_start  # intentional stop raced a new
                continue  # listener: respawn immediately, no error state
            message = self._error_message(reason)
            self._apply(state="error", error=message, started_at=None)
            await self._wake_wait(backoff)
            backoff = min(backoff * 2, self._backoff_cap)

    async def _pump(self, process: Process) -> str:
        stdout = process.stdout
        assert stdout is not None
        try:
            async with asyncio.timeout(self._first_byte_timeout):
                chunk = await stdout.read(self._chunk_size)
        except TimeoutError:
            return "no-data"
        if not chunk:
            return "eof"
        self._apply(state="running", error=None, started_at=utcnow_iso())
        self._fan_out(chunk)
        while True:
            chunk = await stdout.read(self._chunk_size)
            if not chunk:
                return "eof"
            self._fan_out(chunk)

    def _fan_out(self, chunk: bytes) -> None:
        for listener in list(self._listeners.values()):
            self._offer(listener.queue, chunk)

    @staticmethod
    def _offer(queue: asyncio.Queue[bytes | None], item: bytes | None) -> None:
        while True:
            try:
                queue.put_nowait(item)
                return
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()  # drop the oldest chunk
                except asyncio.QueueEmpty:
                    return

    async def _drain_stderr(self, process: Process) -> None:
        stderr = process.stderr
        assert stderr is not None
        while True:
            # Fixed-size reads: a megabyte without newlines can never exceed
            # StreamReader limits or deadlock the pipe.
            data = await stderr.read(_STDERR_READ)
            if not data:
                return
            self._stderr_ring.extend(data)
            if len(self._stderr_ring) > _STDERR_RING_BYTES:
                del self._stderr_ring[: len(self._stderr_ring) - _STDERR_RING_BYTES]

    def _error_message(self, reason: str) -> str:
        excerpt = self._stderr_ring.decode("utf-8", errors="replace").strip()
        if excerpt:
            return excerpt[-500:]
        if reason == "no-data":
            return "encoder produced no data"
        return "encoder exited unexpectedly"

    async def _wake_wait(self, delay: float) -> None:
        """Wait up to ``delay``; cut short by demand/shutdown wake signals.

        Lost wakeups cannot strand the loop: the demand gate re-reads the real
        state right after this returns.
        """
        with suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), delay)
        self._wake.clear()

    async def _idle_countdown(self, generation: int) -> None:
        await asyncio.sleep(self._idle_stop)
        process: Process | None = None
        async with self._lock:
            stale = (
                self._generation != generation
                or self._listeners
                or self._closing
            )
            if stale:
                return
            self._idle_timer = None
            self._stop_requested = True
            process = self._process
        if process is not None:
            await self._terminate_process(process)  # outside the lock
        # The supervisor observes the exit, sees zero listeners, and stops —
        # or sees a listener that raced in and respawns immediately.

    async def _terminate_process(self, process: Process) -> None:
        if process.returncode is not None:
            return
        with suppress(ProcessLookupError):
            process.terminate()
        try:
            async with asyncio.timeout(self._terminate_grace):
                await process.wait()
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    # -- state -------------------------------------------------------------

    def _apply(self, **changes: object) -> None:
        new_state = replace(self._state, **changes)  # type: ignore[arg-type]
        if new_state != self._state:
            self._state = new_state
            self._events.publish("audio", new_state.as_dict())

    def _notify_listener_count(self, count: int) -> None:
        if self._listener_observer is not None:
            self._listener_observer(count)
