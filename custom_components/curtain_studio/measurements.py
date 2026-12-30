"""Copies of what the worker measured in each song (docs/adr/020).

Measurements stay on the computer that analysed the song. The other worker needs them to design or draw for it, so the worker sends a copy
here after an analysis, and one that lacks them fetches it (`worker_api.py`: ``PUT`` and ``GET songs/<key>``).

A copy is a ZIP file, and whoever fetches it checks what it holds. Curtain Studio takes only `bands.npy` out of it, how loud three bands of the
song are 50 times a second, to find the place in the song by its sound (place.py). The files are
``.cache/curtain_studio/measurements/<key>.zip`` in the configuration folder, so backups leave them out.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from homeassistant.core import HomeAssistant

from .choreography import Choreographies
from .const import DOMAIN
from .dossier import DossierStore
from .place import bands_of

_LOGGER = logging.getLogger(__name__)

MAX_MEASUREMENTS_BYTES = 3_000_000
KEPT_MEASUREMENTS = 150  # songs that keep their copy: those that played last; 0.25 to 0.65 MB each
ZIP_MAGIC = b"PK\x03\x04"


def key_ok(key: str) -> bool:
    """Whether a key from outside can become a file's name."""
    return re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_-]{0,63}", key) is not None


class Measurements:
    def __init__(self, hass: HomeAssistant, dossiers: DossierStore, choreographies: Choreographies, *, directory: str | Path | None = None) -> None:
        self.hass = hass
        self.dossiers = dossiers
        self.choreographies = choreographies  # knows which songs played last and which are asked for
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
            await self._prune()
        # They come some seconds after the analysis. A worker that asked in between has said that they are lost, and the owner should play the song again
        # (2026-12-30, the second song of a night).
        await self.choreographies.recorded(key)

    async def _prune(self) -> None:
        """Keep the copies of the songs that played last, and of those whose request is open: its design needs them.

        A copy whose song has no dossier stays. Dossiers are not deleted and a copy is only taken for a song that has one, so a dossier that is
        missing means that their list was lost (Home Assistant puts an unreadable one aside and goes on with an empty one)."""
        analysed = list(self.dossiers.index)
        keep = {*self.choreographies.by_last_play(analysed)[:KEPT_MEASUREMENTS], *self.choreographies.open_requests()}
        gone = {f"{key}.zip" for key in analysed if key not in keep}
        try:
            await self.hass.async_add_executor_job(_delete, self.dir, gone)
        except OSError as err:  # what was sent is stored all the same
            _LOGGER.warning("Curtain Studio could not delete old copies of songs' measurements: %s", err)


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


def _delete(directory: Path, names: set[str]) -> None:
    for path in list(directory.iterdir()):  # the whole list first: if it cannot be read to its end, nothing is deleted
        if path.name in names:
            path.unlink(missing_ok=True)
