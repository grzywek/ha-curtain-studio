"""A click track for the guided sync: a metronome whose beat times are known exactly.

120 beats a minute for three minutes, the first click of each bar higher and louder, as a mono WAV
(22.05 kHz, 16-bit). It is written once into Home Assistant's cache folder (not in backups) and served
without authentication at CLICK_URL, because Music Assistant fetches it like any stream URL: in 2.10.16 a
plain http(s) URL resolves to its builtin provider (``helpers/uri.py``), which plays it on the player.

The first click comes LEAD_S into the file, after silence: the owner taps as soon as it is heard, which gives
the speaker delay in whole beats (calibrate.py). The silence also covers players that clip the first moment of a
stream.
"""

from __future__ import annotations

import io
import math
import os
import wave
from array import array
from pathlib import Path

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN

BPM = 120
BEATS_PER_BAR = 4
SECONDS = 180  # long enough to set several devices one after another
RATE = 22050
LEAD_S = 3.0  # silence before the first click
CLICK_S = 0.04  # each click: a short decaying tone
DECAY_S = 0.008
ACCENT = (1760.0, 0.9)  # beat 1 of a bar: higher and louder
BEAT = (880.0, 0.45)
CLICK_URL = "/curtain_studio_click"
# The cached file is reused by name, so every setting that changes the sound is in the name.
FILE_NAME = f"click-{BPM}bpm-{SECONDS}s-lead{LEAD_S:g}s.wav"


def beat_times(bpm: float = BPM, seconds: float = SECONDS, lead: float = LEAD_S) -> list[float]:
    """When each click starts, in seconds into the file (the last ones leave room for the click itself)."""
    period = 60.0 / bpm
    count = int((seconds - lead - CLICK_S) / period) + 1
    return [round(lead + k * period, 6) for k in range(count)]


def render_wav(bpm: float = BPM, seconds: float = SECONDS, rate: int = RATE, lead: float = LEAD_S) -> bytes:
    """The click track as WAV bytes: silence, with a click at every beat_times() moment."""
    frames = array("h", bytes(2 * int(seconds * rate)))
    length = int(CLICK_S * rate)
    for k, start in enumerate(beat_times(bpm, seconds, lead)):
        freq, amp = ACCENT if k % BEATS_PER_BAR == 0 else BEAT
        first = round(start * rate)
        for i in range(length):
            t = i / rate
            frames[first + i] = int(32767 * amp * math.sin(2 * math.pi * freq * t) * math.exp(-t / DECAY_S))
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames.tobytes())
    return out.getvalue()


def click_dir(hass: HomeAssistant) -> str:
    # Same folder as `hass.config.cache_path(DOMAIN)`, which Home Assistant 2025.1 (our minimum) does not have yet.
    return hass.config.path(".cache", DOMAIN)


def _write_once(directory: str) -> Path:
    path = Path(directory) / FILE_NAME
    if not path.exists():
        os.makedirs(directory, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(render_wav())
        tmp.replace(path)
        for old in Path(directory).glob("click-*.wav"):  # click tracks of earlier versions
            if old.name != FILE_NAME:
                old.unlink()
    return path


async def ensure_click_track(hass: HomeAssistant) -> Path:
    return await hass.async_add_executor_job(_write_once, click_dir(hass))


def click_url(hass: HomeAssistant) -> str:
    """The click track's URL as Music Assistant can fetch it: Home Assistant's internal URL first."""
    try:
        base = get_url(hass, prefer_external=False, allow_cloud=False)
    except NoURLAvailableError as err:
        raise ValueError(
            "Home Assistant has no URL that Music Assistant can reach. Set one under Settings → System → Network."
        ) from err
    return f"{base}{CLICK_URL}/{FILE_NAME}"


class ClickTrackView(HomeAssistantView):
    """Serves the click track, and nothing else, without a login: Music Assistant has no Home Assistant token."""

    url = CLICK_URL + "/{name}"
    name = "curtain_studio:click_track"
    requires_auth = False

    async def get(self, request: web.Request, name: str) -> web.StreamResponse:
        if name != FILE_NAME:
            raise web.HTTPNotFound
        path = await ensure_click_track(request.app[KEY_HASS])
        return web.FileResponse(path, headers={"Content-Type": "audio/wav", "Cache-Control": "no-cache"})


def click_analysis() -> dict:
    """The show model's analysis block for the click track: exact beats, bars from the first click."""
    beats = beat_times()
    return {
        "source": None,
        "beat_source": "click",
        "bpm": float(BPM),
        "beats": beats,
        "phase": beats[0],
        "first_downbeat": beats[0],
        "beats_per_bar": BEATS_PER_BAR,
        "duration": float(SECONDS),
    }
