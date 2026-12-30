"""The sound of the light test: one long file for Music Assistant, made of a loop of 64 seconds (docs/adr/041).

`tools/light_test/render.py` calculated the loop from the score in `light_test_score.py`. It is packed with LZMA, which Python can unpack without help. The file
that is served repeats it LOOPS times. Nothing of that is written to disk: the answer is put together while it is sent.

Like the click track (clicktrack.py), it is served without a login, because Music Assistant has no Home Assistant token.
"""

from __future__ import annotations

import lzma
import re
import struct
from collections.abc import Iterator
from pathlib import Path

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .clock import Track

RATE = 32000
LOOPS = 10  # almost 11 minutes. When it is over, the test starts it again
SOUNDS = Path(__file__).parent / "sounds"
PATH, BANDS_PATH = SOUNDS / "light-test.pcm.xz", SOUNDS / "light-test.bands.npy"  # the second one is for place.py
FILTERS = [{"id": lzma.FILTER_DELTA, "dist": 2}, {"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME}]
NAME = "curtain-studio-light-test"
URL = f"/{NAME}.wav"
PIECE = 65536
HEAD = 44


def load() -> bytes:
    """The loop as 16-bit mono samples. For an executor."""
    return lzma.decompress(PATH.read_bytes())


def head(size: int) -> bytes:
    """The header of a WAV file with so many bytes of sound."""
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 1, RATE, 2 * RATE, 2, 16, b"data", size)


def pieces(loop: bytes, first: int, last: int) -> Iterator[bytes]:
    """The bytes `first` to `last` (not with it) of the file."""
    start = head(len(loop) * LOOPS)
    while first < last:
        if first < HEAD:
            piece = start[first:last]
        else:
            at = (first - HEAD) % len(loop)
            piece = loop[at : at + min(PIECE, last - first)]
        yield piece
        first += len(piece)


def is_test(track: Track | None) -> bool:
    """Whether a player plays the light test. Music Assistant may name it by its address or by its file."""
    return track is not None and NAME in f"{track.content_id} {track.title}"


def url(hass: HomeAssistant) -> str:
    """Its address as Music Assistant can fetch it: Home Assistant's internal address first. Raises ValueError."""
    try:
        return get_url(hass, prefer_external=False, allow_cloud=False) + URL
    except NoURLAvailableError as err:
        raise ValueError("Home Assistant has no URL that Music Assistant can reach. Set one under Settings → System → Network.") from err


class LightTestView(HomeAssistantView):
    """Serves this one file, and nothing else."""

    url = URL
    name = "curtain_studio:light_test"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        loop = await request.app[KEY_HASS].async_add_executor_job(load)
        size = HEAD + len(loop) * LOOPS
        first, last, status = 0, size, 200
        headers = {"Content-Type": "audio/wav", "Accept-Ranges": "bytes", "Cache-Control": "no-cache"}
        if found := re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers.get("Range", "")):
            first, last, status = int(found[1]), min(size, int(found[2]) + 1 if found[2] else size), 206
            if first >= last:
                raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{size}"})
            headers["Content-Range"] = f"bytes {first}-{last - 1}/{size}"
        answer = web.StreamResponse(status=status, headers=headers)
        answer.content_length = last - first
        await answer.prepare(request)
        if request.method != "HEAD":
            for piece in pieces(loop, first, last):
                await answer.write(piece)
        return answer
