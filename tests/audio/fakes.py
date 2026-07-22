"""Fake encoder subprocess scripts and service builder for audio tests."""

from __future__ import annotations

import sys

from swler.audio.service import AudioService
from swler.config import Settings
from swler.radio.events import EventBroadcaster

# Emits sequence-tagged 1024-byte chunks forever (4-byte counter + padding).
STEADY = """
import sys, time
i = 0
while True:
    sys.stdout.buffer.write(i.to_bytes(4, 'big') + b'x' * 1020)
    sys.stdout.buffer.flush()
    i += 1
    time.sleep(0.005)
"""

# Emits 20 tagged chunks quickly, then exits with an error.
BURST_EXIT = """
import sys
for i in range(20):
    sys.stdout.buffer.write(i.to_bytes(4, 'big') + b'x' * 1020)
sys.stdout.buffer.flush()
sys.exit(1)
"""

# 1 MiB of stderr without a single newline, then steady stdout.
STDERR_SPAM = """
import sys, time
sys.stderr.buffer.write(b'E' * (1024 * 1024))
sys.stderr.buffer.flush()
i = 0
while True:
    sys.stdout.buffer.write(i.to_bytes(4, 'big') + b'x' * 1020)
    sys.stdout.buffer.flush()
    i += 1
    time.sleep(0.005)
"""

# Ignores SIGTERM; must be killed by escalation.
IGNORE_TERM = """
import signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
while True:
    sys.stdout.buffer.write(b'y' * 1024)
    sys.stdout.buffer.flush()
    time.sleep(0.01)
"""

# Never writes stdout: triggers the first-byte timeout.
SILENT = """
import time
while True:
    time.sleep(1)
"""


def script_argv(script: str) -> list[str]:
    return [sys.executable, "-u", "-c", script]


def make_service(argv: list[str] | None, **kwargs) -> AudioService:
    settings = kwargs.pop("settings", None) or Settings(audio_source="fake-source")
    events = kwargs.pop("events", None) or EventBroadcaster()
    kwargs.setdefault("chunk_size", 1024)
    kwargs.setdefault("queue_chunks", 8)
    kwargs.setdefault("idle_stop", 0.15)
    kwargs.setdefault("first_byte_timeout", 1.0)
    kwargs.setdefault("first_chunk_timeout", 2.0)
    kwargs.setdefault("terminate_grace", 0.4)
    kwargs.setdefault("backoff_start", 0.05)
    kwargs.setdefault("backoff_cap", 0.2)
    return AudioService(settings, events, argv_override=argv, **kwargs)


async def wait_for(predicate, timeout=5.0):
    import asyncio

    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)
