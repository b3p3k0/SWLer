"""Deterministic real-FFmpeg integration via lavfi sine (no audio hardware)."""

import asyncio
import shutil

import pytest

from tests.audio.fakes import make_service, wait_for

pytestmark = pytest.mark.anyio

LAVFI_ARGV = [
    "ffmpeg",
    "-hide_banner",
    "-nostdin",
    "-loglevel",
    "error",
    "-f",
    "lavfi",
    "-i",
    "sine=frequency=1000",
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


def _looks_like_mp3(chunk: bytes) -> bool:
    if chunk.startswith(b"ID3"):
        return True
    return len(chunk) >= 2 and chunk[0] == 0xFF and (chunk[1] & 0xE0) == 0xE0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
async def test_real_ffmpeg_lavfi_stream_and_idle_stop():
    service = make_service(LAVFI_ARGV, idle_stop=0.15, first_byte_timeout=5.0)
    async with asyncio.timeout(20.0):
        first_listener = await service.register()
        first_chunk = await first_listener.queue.get()
        assert first_chunk is not None
        assert _looks_like_mp3(first_chunk)
        assert service.state.state == "running"
        # A second listener joins mid-stream and receives data.
        second_listener = await service.register()
        assert await second_listener.queue.get()
        process = service._process
        await service.unregister(first_listener)
        await service.unregister(second_listener)
        await wait_for(lambda: service.state.state == "stopped", timeout=10.0)
        assert process is not None and process.returncode is not None
    await service.stop()
