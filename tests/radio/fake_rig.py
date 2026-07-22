"""In-process fake rigctld speaking the exact Extended Response Protocol."""

from __future__ import annotations

import asyncio
import re

# Exact receive-only grammar: prefix matching is not enough ("+foobar" must not
# pass as "+f"). Mode/passband pairs must be the approved combinations.
_COMMAND_RE = re.compile(
    r"^(?:"
    r"\+f|"
    r"\+m|"
    r"\+F \d+|"
    r"\+M (?:AM 6000|USB 2400|LSB 2400|CW 500)"
    r")$"
)


def is_allowlisted(line: str) -> bool:
    return _COMMAND_RE.fullmatch(line) is not None


class FakeRig:
    """Stateful fake rigctld with injectable per-command misbehavior.

    ``behaviors`` maps a command char (``F f M m``) to one of:
    ``rprt_error`` | ``hang`` | ``malformed`` | ``oversize`` |
    ``close_midreply`` | ``late_reply`` | ``nonascii`` | ``wrong_echo``.
    """

    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = 0
        self.freq = 7_000_000
        self.mode = "USB"
        self.passband = 2400
        self.freq_skew = 0  # added to reported frequency (read-back mismatch)
        self.behaviors: dict[str, str] = {}
        self.rprt_code = -1
        self.late_delay = 0.5
        self.received: list[str] = []
        self.connections = 0
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.host, 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def start_on_same_port(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.host, self.port)

    async def stop(self) -> None:
        # Close live connections first: wait_closed() (3.12+) waits for all
        # connection handlers, which would deadlock while they block on reads.
        for writer in list(self._writers):
            writer.close()
        self._writers.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def assert_only_allowlisted_commands(self) -> None:
        for line in self.received:
            assert is_allowlisted(line), (
                f"non-allowlisted command reached the fake rig: {line!r}"
            )

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        self._writers.add(writer)
        try:
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                line = raw.decode().strip()
                if not line:
                    continue
                self.received.append(line)
                await self._respond(line, writer)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._writers.discard(writer)
            writer.close()

    async def _respond(self, line: str, writer: asyncio.StreamWriter) -> None:
        command = line[1] if line.startswith("+") and len(line) > 1 else ""
        behavior = self.behaviors.get(command)
        if behavior == "hang":
            return
        if behavior == "late_reply":
            await asyncio.sleep(self.late_delay)
            behavior = None
        if behavior == "close_midreply":
            writer.write(b"get_freq:\n")
            await writer.drain()
            writer.close()
            return
        if behavior == "rprt_error":
            writer.write(f"{self._echo(line)}\nRPRT {self.rprt_code}\n".encode())
            await writer.drain()
            return
        if behavior == "malformed":
            writer.write(b"get_freq:\nBogus: 42\nRPRT 0\n")
            await writer.drain()
            return
        if behavior == "nonascii":
            writer.write(b"get_freq:\nFrequency: 94\xff30000\nRPRT 0\n")
            await writer.drain()
            return
        if behavior == "wrong_echo":
            # Correct shape, wrong argument echo: must be rejected.
            writer.write(f"{self._echo(line)} 0\nRPRT 0\n".encode())
            await writer.drain()
            return
        if behavior == "oversize":
            writer.write(b"get_freq:\n" + b"X" * 5000 + b"\nRPRT 0\n")
            await writer.drain()
            return
        writer.write(self._normal_reply(line, command).encode())
        await writer.drain()

    def _normal_reply(self, line: str, command: str) -> str:
        if command == "F":
            self.freq = int(line.split()[1])
            return f"set_freq: {self.freq}\nRPRT 0\n"
        if command == "f":
            return f"get_freq:\nFrequency: {self.freq + self.freq_skew}\nRPRT 0\n"
        if command == "M":
            _, self.mode, passband = line.split()
            self.passband = int(passband)
            return f"set_mode: {self.mode} {self.passband}\nRPRT 0\n"
        if command == "m":
            return (
                f"get_mode:\nMode: {self.mode}\nPassband: {self.passband}\nRPRT 0\n"
            )
        return "RPRT -1\n"

    @staticmethod
    def _echo(line: str) -> str:
        names = {"F": "set_freq:", "f": "get_freq:", "M": "set_mode:", "m": "get_mode:"}
        return names.get(line[1] if len(line) > 1 else "", "unknown:")
