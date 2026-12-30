"""The sound of the light test: one long file for Music Assistant, made of a loop of 70 seconds (docs/adr/041).

`tools/light_test/render.py` made the loop from the score in `light_test_score.py`. It is an MP3 without any head, whose frames can follow themselves: the
file that is served is the loop, LOOPS times, without a gap. Nothing of that is written to disk: the answer is put together while it is sent.

Like the click track (clicktrack.py), it is served without a login, because Music Assistant has no Home Assistant token.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .clock import Track

LOOPS = 10  # almost 12 minutes. When it is over, the test starts it again
SOUNDS = Path(__file__).parent / "sounds"
PATH, BANDS_PATH = SOUNDS / "light-test.mp3", SOUNDS / "light-test.bands.npy"  # the second one is for place.py
SCORE_PATH = SOUNDS / "light-test.score"  # light_test_score.fingerprint of the score that the sound was made from
NAME = "curtain-studio-light-test"
URL = f"/{NAME}.mp3"
PIECE = 65536


def load() -> bytes:
    """The loop. For an executor."""
    return PATH.read_bytes()


def pieces(loop: bytes, first: int, last: int) -> Iterator[bytes]:
    """The bytes `first` to `last` (not with it) of the file."""
    while first < last:
        at = first % len(loop)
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
        size = len(loop) * LOOPS
        first, last, status = 0, size, 200
        headers = {"Content-Type": "audio/mpeg", "Accept-Ranges": "bytes", "Cache-Control": "no-cache"}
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
