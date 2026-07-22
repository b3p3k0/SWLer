"""Typed async client for an external rigctld (Extended Response Protocol).

The only path to the wire is ``_request``, which accepts exactly the four
receive-only commands. Set methods validate their arguments before encoding,
even though the service validates first (defense in depth). Any failure of an
in-flight request — timeout, EOF, oversize or malformed reply, RPRT error, or
cancellation — discards the connection before the error propagates: framing is
never trusted after a failed exchange.
"""

from __future__ import annotations

import asyncio
from asyncio import StreamReader, StreamWriter

from swler.catalog.models import FREQ_MAX_HZ, FREQ_MIN_HZ, MODE_PASSBAND_HZ, MODES

ALLOWED_COMMANDS = frozenset({"F", "f", "M", "m"})

_ECHO = {"F": "set_freq:", "f": "get_freq:", "M": "set_mode:", "m": "get_mode:"}
_MAX_REPLY_LINES = 8
_LINE_LIMIT = 1024

# Human labels for common Hamlib RPRT error codes.
_RPRT_MESSAGES = {
    -1: "invalid parameter",
    -2: "invalid configuration",
    -5: "communication timed out",
    -6: "IO error",
    -8: "protocol error",
    -9: "command rejected by the rig",
}


class RigError(Exception):
    """Base error for rigctld communication."""


class RigConnectionError(RigError):
    """Connect failure, EOF, or reset."""


class RigTimeoutError(RigError):
    """No complete reply within the command timeout."""


class RigProtocolError(RigError):
    """Reply violated the expected extended-response framing."""


class RigReportError(RigError):
    """rigctld answered with a non-zero RPRT code."""

    def __init__(self, code: int) -> None:
        detail = _RPRT_MESSAGES.get(code, "rig error")
        super().__init__(f"rigctld reported {code}: {detail}")
        self.code = code


class RigctldClient:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        connect_timeout: float = 3.0,
        command_timeout: float = 2.0,
    ) -> None:
        self._host = host
        self._port = port
        self._connect_timeout = connect_timeout
        self._command_timeout = command_timeout
        self._reader: StreamReader | None = None
        self._writer: StreamWriter | None = None
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._writer is not None

    async def connect(self) -> None:
        if self._writer is not None:
            return
        try:
            async with asyncio.timeout(self._connect_timeout):
                self._reader, self._writer = await asyncio.open_connection(
                    self._host, self._port, limit=_LINE_LIMIT
                )
        except TimeoutError as exc:
            raise RigConnectionError(
                f"connect to {self._host}:{self._port} timed out"
            ) from exc
        except OSError as exc:
            raise RigConnectionError(
                f"cannot connect to {self._host}:{self._port}: {exc}"
            ) from exc

    def _discard(self) -> None:
        """Drop the connection without awaiting; safe under cancellation."""
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is not None:
            writer.close()

    async def close(self) -> None:
        writer = self._writer
        self._discard()
        if writer is not None:
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def get_freq(self) -> int:
        values = await self._request("f", (), ("Frequency",))
        return _as_int(values[0], "Frequency")

    async def set_freq(self, hz: int) -> None:
        if not FREQ_MIN_HZ <= hz <= FREQ_MAX_HZ:
            raise ValueError(
                f"frequency_hz must be within {FREQ_MIN_HZ}..{FREQ_MAX_HZ}"
            )
        await self._request("F", (str(hz),), ())

    async def get_mode(self) -> tuple[str, int]:
        values = await self._request("m", (), ("Mode", "Passband"))
        return values[0], _as_int(values[1], "Passband")

    async def set_mode(self, mode: str, passband_hz: int) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if passband_hz != MODE_PASSBAND_HZ[mode]:
            raise ValueError(
                f"passband for {mode} must be {MODE_PASSBAND_HZ[mode]}"
            )
        await self._request("M", (mode, str(passband_hz)), ())

    async def _request(
        self, command: str, args: tuple[str, ...], labels: tuple[str, ...]
    ) -> list[str]:
        if command not in ALLOWED_COMMANDS:
            raise ValueError(
                f"command {command!r} is not in the receive-only allowlist"
            )
        reader, writer = self._reader, self._writer
        if reader is None or writer is None:
            raise RigConnectionError("not connected to rigctld")
        async with self._lock:
            try:
                async with asyncio.timeout(self._command_timeout):
                    line = " ".join(("+" + command, *args))
                    writer.write((line + "\n").encode("ascii"))
                    await writer.drain()
                    return await self._read_reply(reader, command, args, labels)
            except BaseException as exc:
                # Framing is untrusted after any failure: discard before raising.
                self._discard()
                if isinstance(exc, RigError):
                    raise
                if isinstance(exc, TimeoutError):
                    raise RigTimeoutError(
                        f"rigctld reply timed out for command {command!r}"
                    ) from exc
                if isinstance(exc, ValueError):
                    # StreamReader.readline raises ValueError on oversize lines.
                    raise RigProtocolError("reply line exceeded size limit") from exc
                if isinstance(exc, OSError):
                    raise RigConnectionError(str(exc)) from exc
                raise  # CancelledError and anything unexpected, after discard

    async def _read_reply(
        self,
        reader: StreamReader,
        command: str,
        args: tuple[str, ...],
        labels: tuple[str, ...],
    ) -> list[str]:
        lines: list[str] = []
        while True:
            raw = await reader.readline()
            if not raw:
                raise RigConnectionError("connection closed mid-reply")
            try:
                decoded = raw.decode("ascii")
            except UnicodeDecodeError as exc:
                raise RigProtocolError("non-ASCII byte in reply") from exc
            lines.append(decoded.strip())
            if lines[-1].startswith("RPRT "):
                break
            if len(lines) >= _MAX_REPLY_LINES:
                raise RigProtocolError("reply exceeded maximum line count")
        return _parse_reply(command, args, labels, lines)


def _parse_reply(
    command: str,
    args: tuple[str, ...],
    labels: tuple[str, ...],
    lines: list[str],
) -> list[str]:
    rprt = lines[-1].removeprefix("RPRT ").strip()
    try:
        code = int(rprt)
    except ValueError as exc:
        raise RigProtocolError(f"malformed RPRT line: {lines[-1]!r}") from exc
    if code != 0:
        raise RigReportError(code)
    # The echo must match exactly, including set-command arguments, so a
    # corrupted or foreign echo can never be accepted.
    expected_echo = _ECHO[command] if not args else f"{_ECHO[command]} {' '.join(args)}"
    if lines[0] != expected_echo:
        raise RigProtocolError(f"unexpected echo line: {lines[0]!r}")
    value_lines = lines[1:-1]
    if len(value_lines) != len(labels):
        raise RigProtocolError(
            f"expected {len(labels)} value lines, got {len(value_lines)}"
        )
    values: list[str] = []
    for label, line in zip(labels, value_lines, strict=True):
        prefix = label + ": "
        if not line.startswith(prefix):
            raise RigProtocolError(f"expected {label!r} record, got {line!r}")
        values.append(line.removeprefix(prefix).strip())
    return values


def _as_int(value: str, label: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise RigProtocolError(f"{label} is not an integer: {value!r}") from exc
