"""Copies of what the worker measured in each song (docs/adr/020).

Measurements stay on the computer that analysed the song. The other worker needs them to design or draw for it, so the worker sends a copy
here after an analysis, and one that lacks them fetches it (`worker_api.py`: ``PUT`` and ``GET songs/<key>``).

A copy is a ZIP file, and whoever fetches it checks what it holds. Curtain Studio takes only `bands.npy` out of it, how loud three bands of the
song are 50 times a second, to find the place in the song by its sound (place.py). The files are
``.cache/curtain_studio/measurements/<key>.zip`` in the configuration folder, so backups leave them out.

No copy is ever deleted. Until 2026-12-31, only the 150 songs that played last kept theirs. After a night with 100 new songs, 124 of 212 songs had
none, nobody found the place in them by their sound, and their lights were half a beat off.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from homeassistant.core import HomeAssistant

from .choreography import Choreographies
from .const import DOMAIN
from .place import bands_of

MAX_MEASUREMENTS_BYTES = 3_000_000  # most have 0.25 to 0.65 MB
ZIP_MAGIC = b"PK\x03\x04"


def key_ok(key: str) -> bool:
    """Whether a key from outside can become a file's name."""
    return re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_-]{0,63}", key) is not None


class Measurements:
    def __init__(self, hass: HomeAssistant, choreographies: Choreographies, *, directory: str | Path | None = None) -> None:
        self.hass = hass
        self.choreographies = choreographies
        self.dir = Path(directory or hass.config.path(".cache", DOMAIN, "measurements"))
        self._files = asyncio.Lock()

    def _path(self, key: str) -> Path:
        if not key_ok(key):
            raise ValueError("This is not the key of a song.")
        return self.dir / f"{key}.zip"

    async def get(self, key: str) -> bytes | None:
        """A song's copy, or None if there is none."""
        return await self.hass.async_add_executor_job(_read, self._path(key)) if key_ok(key) else None

    async def bands(self, key: str) -> bytes | None:
        """A song's `bands.npy`, or None if there is no copy or it lacks one."""
        copy = await self.get(key)
        return None if copy is None else await self.hass.async_add_executor_job(bands_of, copy)

    async def put(self, key: str, data: bytes) -> None:
        async with self._files:
            await self.hass.async_add_executor_job(_write, self._path(key), data)
        # They come some seconds after the analysis. A worker that asked in between has said that they are lost, and the owner should play the song again
        # (2026-12-30, the second song of a night).
        await self.choreographies.recorded(key)


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write(path: Path, data: bytes) -> None:
    """To a temporary file that is then renamed, so a half-written one never shows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix(".new")
    new.write_bytes(data)
    os.replace(new, path)
