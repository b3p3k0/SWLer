"""Typed receive-only client for rigctld's Extended Response Protocol.

The only path to the wire is ``_request``. Its allowlist validates both the
command character *and* the level/function token, so adding typed receiver
controls does not create a generic Hamlib escape hatch. Transport/framing
failures discard the connection; an exact, complete negative RPRT reply keeps
the stream aligned.
"""

from __future__ import annotations

import asyncio
from asyncio import StreamReader, StreamWriter
from dataclasses import dataclass

from swler.catalog.models import FREQ_MAX_HZ, FREQ_MIN_HZ, MODES

FILTER_PRESETS_HZ = {
    "AM": frozenset({3000, 6000, 9000}),
    "USB": frozenset({1800, 2400, 3000}),
    "LSB": frozenset({1800, 2400, 3000}),
    "CW": frozenset({250, 500, 1200}),
}
AGC_TO_HAMLIB = {"fast": 2, "medium": 5, "slow": 3}
HAMLIB_TO_AGC = {value: name for name, value in AGC_TO_HAMLIB.items()}
PREAMP_TO_HAMLIB = {"off": 0, "p1": 1, "p2": 2}
HAMLIB_TO_PREAMP = {value: name for name, value in PREAMP_TO_HAMLIB.items()}

ALLOWED_COMMANDS = frozenset({"F", "f", "M", "m", "L", "l", "U", "u"})

_ECHO = {
    "F": "set_freq:",
    "f": "get_freq:",
    "M": "set_mode:",
    "m": "get_mode:",
    "L": "set_level:",
    "l": "get_level:",
    "U": "set_func:",
    "u": "get_func:",
}
_SET_LEVELS = frozenset({"RF", "SQL", "AGC", "PREAMP", "ATT"})
_GET_LEVELS = _SET_LEVELS | {"STRENGTH"}
_SET_FUNCTIONS = frozenset({"NR", "NB", "ANF"})
_GET_FUNCTIONS = _SET_FUNCTIONS | {"OVF_STATUS"}
_CAPABILITY_QUERY_COMMANDS = frozenset({"M", "L", "l", "U", "u"})
_MAX_REPLY_LINES = 8
_LINE_LIMIT = 1024


@dataclass(frozen=True, slots=True)
class RigCapabilities:
    """Receive-only subset of capabilities advertised by rigctld."""

    modes: frozenset[str]
    get_levels: frozenset[str]
    set_levels: frozenset[str]
    get_functions: frozenset[str]
    set_functions: frozenset[str]
    vfo_mode: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "modes": sorted(self.modes),
            "get_levels": sorted(self.get_levels),
            "set_levels": sorted(self.set_levels),
            "get_functions": sorted(self.get_functions),
            "set_functions": sorted(self.set_functions),
            "vfo_mode": self.vfo_mode,
        }

# Human labels for common Hamlib RPRT error codes.
_RPRT_MESSAGES = {
    -1: "invalid parameter",
    -2: "invalid configuration",
    -4: "function not implemented",
    -5: "communication timed out",
    -6: "IO error",
    -8: "protocol error",
    -9: "command rejected by the rig",
    -11: "capability not available",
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
        values = await self._request("f", ())
        try:
            return _as_int(values[0], "Frequency")
        except RigProtocolError:
            self._discard()
            raise

    async def discover_capabilities(self) -> RigCapabilities:
        """Query only the receive operations SWLer can actually use."""
        vfo_mode = await self.check_vfo_mode()
        modes = await self._query_tokens("M")
        set_levels = await self._query_tokens("L")
        get_levels = await self._query_tokens("l")
        set_functions = await self._query_tokens("U")
        get_functions = await self._query_tokens("u")
        return RigCapabilities(
            modes=frozenset(modes) & frozenset(MODES),
            get_levels=frozenset(get_levels) & _GET_LEVELS,
            set_levels=frozenset(set_levels) & _SET_LEVELS,
            get_functions=frozenset(get_functions) & _GET_FUNCTIONS,
            set_functions=frozenset(set_functions) & _SET_FUNCTIONS,
            vfo_mode=vfo_mode,
        )

    async def check_vfo_mode(self) -> bool:
        """Read rigctld's framing mode using its bounded special query."""
        reader, writer = self._reader, self._writer
        if reader is None or writer is None:
            raise RigConnectionError("not connected to rigctld")
        async with self._lock:
            try:
                async with asyncio.timeout(self._command_timeout):
                    writer.write(b"\\chk_vfo\n")
                    await writer.drain()
                    raw = await reader.readline()
            except BaseException as exc:
                self._discard()
                if isinstance(exc, TimeoutError):
                    raise RigTimeoutError("rigctld VFO-mode query timed out") from exc
                if isinstance(exc, ValueError):
                    raise RigProtocolError("reply line exceeded size limit") from exc
                if isinstance(exc, OSError):
                    raise RigConnectionError(str(exc)) from exc
                raise
        if not raw:
            self._discard()
            raise RigConnectionError("connection closed during VFO-mode query")
        try:
            line = raw.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            self._discard()
            raise RigProtocolError("non-ASCII VFO-mode reply") from exc
        if line not in {"0", "1"}:
            self._discard()
            raise RigProtocolError(f"invalid VFO-mode status: {line!r}")
        return line == "1"

    async def _query_tokens(self, command: str) -> frozenset[str]:
        values = await self._request(command, ("?",))
        return frozenset(values[0].split())

    async def set_freq(self, hz: int) -> None:
        if not FREQ_MIN_HZ <= hz <= FREQ_MAX_HZ:
            raise ValueError(
                f"frequency_hz must be within {FREQ_MIN_HZ}..{FREQ_MAX_HZ}"
            )
        await self._request("F", (str(hz),))

    async def get_mode(self) -> tuple[str, int]:
        values = await self._request("m", ())
        try:
            return values[0], _as_int(values[1], "Passband")
        except RigProtocolError:
            self._discard()
            raise

    async def set_mode(self, mode: str, passband_hz: int) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        if passband_hz != 0 and passband_hz not in FILTER_PRESETS_HZ[mode]:
            raise ValueError(
                f"passband for {mode} must be 0 or one of "
                f"{', '.join(str(item) for item in sorted(FILTER_PRESETS_HZ[mode]))}"
            )
        await self._request("M", (mode, str(passband_hz)))

    async def get_rf_gain(self) -> float:
        return await self._get_float_level("RF")

    async def set_rf_gain(self, value: float) -> None:
        await self._set_fractional_level("RF", value)

    async def get_squelch(self) -> float:
        return await self._get_float_level("SQL")

    async def set_squelch(self, value: float) -> None:
        await self._set_fractional_level("SQL", value)

    async def get_agc(self) -> str | None:
        code = await self._get_int_level("AGC")
        return HAMLIB_TO_AGC.get(code)

    async def set_agc(self, value: str) -> None:
        try:
            code = AGC_TO_HAMLIB[value]
        except KeyError as exc:
            raise ValueError("agc must be fast, medium, or slow") from exc
        await self._request("L", ("AGC", str(code)))

    async def get_preamp(self) -> str | None:
        code = await self._get_int_level("PREAMP")
        return HAMLIB_TO_PREAMP.get(code)

    async def set_preamp(self, value: str) -> None:
        try:
            code = PREAMP_TO_HAMLIB[value]
        except KeyError as exc:
            raise ValueError("preamp must be off, p1, or p2") from exc
        await self._request("L", ("PREAMP", str(code)))

    async def get_attenuator_db(self) -> int | None:
        value = await self._get_int_level("ATT")
        return value if value in {0, 20} else None

    async def set_attenuator_db(self, value: int) -> None:
        if type(value) is not int or value not in {0, 20}:
            raise ValueError("attenuator_db must be 0 or 20")
        await self._request("L", ("ATT", str(value)))

    async def get_noise_reduction(self) -> bool:
        return await self._get_function("NR")

    async def set_noise_reduction(self, enabled: bool) -> None:
        await self._set_function("NR", enabled)

    async def get_noise_blanker(self) -> bool:
        return await self._get_function("NB")

    async def set_noise_blanker(self, enabled: bool) -> None:
        await self._set_function("NB", enabled)

    async def get_auto_notch(self) -> bool:
        return await self._get_function("ANF")

    async def set_auto_notch(self, enabled: bool) -> None:
        await self._set_function("ANF", enabled)

    async def get_strength_db(self) -> int:
        return await self._get_int_level("STRENGTH")

    async def get_overflow(self) -> bool:
        return await self._get_function("OVF_STATUS")

    async def _get_float_level(self, token: str) -> float:
        values = await self._request("l", (token,))
        try:
            return _as_float(values[0], token)
        except RigProtocolError:
            self._discard()
            raise

    async def _get_int_level(self, token: str) -> int:
        values = await self._request("l", (token,))
        try:
            return _as_int(values[0], token)
        except RigProtocolError:
            self._discard()
            raise

    async def _set_fractional_level(self, token: str, value: float) -> None:
        if type(value) is not float or not 0.0 <= value <= 1.0:
            raise ValueError(f"{token} must be a float within 0..1")
        await self._request("L", (token, _format_float(value)))

    async def _get_function(self, token: str) -> bool:
        values = await self._request("u", (token,))
        try:
            raw = _as_int(values[0], token)
            if raw not in {0, 1}:
                raise RigProtocolError(f"{token} status must be 0 or 1, got {raw}")
            return bool(raw)
        except RigProtocolError:
            self._discard()
            raise

    async def _set_function(self, token: str, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ValueError(f"{token} must be a boolean")
        await self._request("U", (token, str(int(enabled))))

    async def _request(
        self, command: str, args: tuple[str, ...]
    ) -> list[str]:
        labels = _validate_wire_request(command, args)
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
            except RigReportError:
                # A complete, well-framed RPRT error leaves the stream aligned.
                raise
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
        labels: tuple[str | None, ...],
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
    labels: tuple[str | None, ...],
    lines: list[str],
) -> list[str]:
    rprt = lines[-1].removeprefix("RPRT ").strip()
    try:
        code = int(rprt)
    except ValueError as exc:
        raise RigProtocolError(f"malformed RPRT line: {lines[-1]!r}") from exc
    # The echo must match exactly, including set-command arguments, so a
    # corrupted or foreign echo can never be accepted.
    expected_echo = _ECHO[command] if not args else f"{_ECHO[command]} {' '.join(args)}"
    if lines[0] != expected_echo:
        raise RigProtocolError(f"unexpected echo line: {lines[0]!r}")
    if code != 0:
        if len(lines) != 2:
            raise RigProtocolError("error reply contained unexpected value lines")
        raise RigReportError(code)
    value_lines = lines[1:-1]
    if command in _CAPABILITY_QUERY_COMMANDS and args == ("?",):
        # Hamlib 4.6.5 can emit an empty separator record in capability-list
        # replies (observed for get_level). An entirely empty advertised list
        # is still one valid empty value. Keep all ordinary replies strict.
        nonempty_lines = [line for line in value_lines if line]
        value_lines = nonempty_lines or [""]
    if len(value_lines) != len(labels):
        raise RigProtocolError(
            f"expected {len(labels)} value lines, got {len(value_lines)}"
        )
    values: list[str] = []
    for label, line in zip(labels, value_lines, strict=True):
        if label is None:
            values.append(line.strip())
            continue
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


def _as_float(value: str, label: str) -> float:
    try:
        result = float(value)
    except ValueError as exc:
        raise RigProtocolError(f"{label} is not a float: {value!r}") from exc
    if not 0.0 <= result <= 1.0:
        raise RigProtocolError(f"{label} is outside 0..1: {value!r}")
    return result


def _format_float(value: float) -> str:
    return format(value, ".6g")


def _validate_wire_request(
    command: str, args: tuple[str, ...]
) -> tuple[str | None, ...]:
    """Return reply labels only for an exact receive-only wire shape."""
    if command not in ALLOWED_COMMANDS:
        raise ValueError(f"command {command!r} is not in the receive-only allowlist")
    if command == "f" and not args:
        return ("Frequency",)
    if command == "m" and not args:
        return ("Mode", "Passband")
    if command == "F" and len(args) == 1:
        try:
            frequency = int(args[0])
        except ValueError:
            pass
        else:
            if str(frequency) == args[0] and FREQ_MIN_HZ <= frequency <= FREQ_MAX_HZ:
                return ()
    if command == "M" and len(args) == 2:
        mode, raw_passband = args
        try:
            passband = int(raw_passband)
        except ValueError:
            pass
        else:
            if (
                mode in FILTER_PRESETS_HZ
                and str(passband) == raw_passband
                and (passband == 0 or passband in FILTER_PRESETS_HZ[mode])
            ):
                return ()
    if command in _CAPABILITY_QUERY_COMMANDS and args == ("?",):
        return (None,)
    if command == "l" and len(args) == 1 and args[0] in _GET_LEVELS:
        return (None,)
    if command == "u" and len(args) == 1 and args[0] in _GET_FUNCTIONS:
        return (None,)
    if command == "L" and len(args) == 2 and args[0] in _SET_LEVELS:
        token, raw_value = args
        if _valid_level_set(token, raw_value):
            return ()
    if (
        command == "U"
        and len(args) == 2
        and args[0] in _SET_FUNCTIONS
        and args[1] in {"0", "1"}
    ):
        return ()
    raise ValueError(
        f"command {command!r} arguments are not in the receive-only allowlist"
    )


def _valid_level_set(token: str, raw_value: str) -> bool:
    if token in {"RF", "SQL"}:
        try:
            value = float(raw_value)
        except ValueError:
            return False
        return 0.0 <= value <= 1.0
    if token == "AGC":
        return raw_value in {str(value) for value in AGC_TO_HAMLIB.values()}
    if token == "PREAMP":
        return raw_value in {str(value) for value in PREAMP_TO_HAMLIB.values()}
    if token == "ATT":
        return raw_value in {"0", "20"}
    return False
