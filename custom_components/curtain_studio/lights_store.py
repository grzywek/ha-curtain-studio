"""The light of the room beside each choreography, and the curtain's pictures in each lighting mode (docs/adr/033, docs/lights-format.md).

The worker sends one lights file for a choreography. It lies beside the choreography's own file, and it goes when that goes. A choreography that was made
again needs new light: the header's `choreography` says for which version a file was made.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import darkness, moods
from .choreography import KEPT, LIGHTS, LIT, PICTURE_BYTES, SIGNAL_CHOREOGRAPHY, ChoreographyError, _write
from .lamps import fuller
from .lights_file import LightsError, LightsFile, ModeLight, read, with_modes
from .party import Run

if TYPE_CHECKING:
    from .choreography import Choreographies

_LOGGER = logging.getLogger(__name__)


class Lights:
    """The lights files of the choreographies in `store`. The facts of a file are in its choreography's facts, as `lights`."""

    def __init__(self, store: Choreographies) -> None:
        self.store = store
        self.hass = store.hass
        self._files: OrderedDict[str, LightsFile] = OrderedDict()
        self._pictures: OrderedDict[tuple[str, str], bytes] = OrderedDict()  # by the choreography's id and the mode
        self._dark: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()  # and by the darkness
        self._lamps: OrderedDict[tuple[Any, ...], ModeLight] = OrderedDict()  # the same for the light of the lamps

    def forget(self, choreography: str) -> None:
        """What is in memory belongs to a choreography that was replaced or deleted."""
        self._files.pop(choreography, None)
        for store in (self._pictures, self._dark, self._lamps):
            for kept in [k for k in store if k[0] == choreography]:
                del store[kept]

    @staticmethod
    def _keep(kept: OrderedDict, key: Any, value: Any) -> None:
        kept[key] = value
        kept.move_to_end(key)
        while len(kept) > KEPT:
            kept.popitem(last=False)

    # ---------------------------------------------------------------- for the worker
    def missing(self) -> list[dict[str, Any]]:
        """The choreographies without light for the room, or with that of an older version, the newest first: `id` and `made`. For a drawing of a universal
        one also how it was made, because its light needs the same program and as much of the cover's colours: `version` and `cover`."""
        found = []
        for key, entry in self.store.songs.items():
            for choreography, facts in ((key, entry["made"]), *((f"{key}:{u}", f) for u, f in entry["universal"].items())):
                if facts and not self._fits(facts):
                    drawn = {"version": facts["version"], "cover": facts.get("cover")} if choreography != key else {}
                    found.append((facts["stored"], {"id": choreography, "made": facts["made"], **drawn}))
        return [one for _stored, one in sorted(found, key=lambda one: one[0], reverse=True)]

    @staticmethod
    def _fits(facts: dict[str, Any]) -> bool:
        return (facts.get("lights") or {}).get("choreography") == facts["made"]

    async def take(self, choreography: str, data: bytes) -> None:
        """Keep the light for a choreography that is here. Raises ChoreographyError."""
        store = self.store
        choreography = store._home(choreography)  # noqa: SLF001
        path = store._path(choreography).with_suffix(LIGHTS)  # noqa: SLF001
        if store._facts(choreography) is None:  # noqa: SLF001
            raise ChoreographyError("This song has no such choreography.")
        try:
            file = await self.hass.async_add_executor_job(read, data)
        except LightsError as err:
            raise ChoreographyError(str(err)) from err
        async with store._files:  # noqa: SLF001
            if ":" not in choreography:  # the owner may have picked another one of this song's choreographies meanwhile
                choreography = store.version_of(choreography, file.header["choreography"]) or choreography
                path = store._path(choreography).with_suffix(LIGHTS)  # noqa: SLF001
            facts = store._facts(choreography)  # noqa: SLF001 - it may have been replaced while the file was read
            if facts is None or file.header["choreography"] != facts["made"]:
                raise ChoreographyError(
                    f"This light was made for the choreography of {file.header['choreography']}. The one here is from {facts['made'] if facts else 'nowhere'}."
                )
            await self.hass.async_add_executor_job(_write, path, data)
            facts["lights"] = {
                "stored": store.time.utcnow().isoformat(), "bytes": len(data), **{k: file.header[k] for k in ("made", "choreography", "designer")},
                "modes": list(file.modes),
            }
            self.forget(choreography)
            self._keep(self._files, choreography, file)
            await store._save()  # noqa: SLF001
        async_dispatcher_send(self.hass, SIGNAL_CHOREOGRAPHY, choreography.partition(":")[0], LIT)

    # ---------------------------------------------------------------- for the page
    def has(self, choreography: str) -> bool:
        """Whether there is light for this version of a choreography."""
        facts = self.store._facts(self.store._home(choreography))  # noqa: SLF001
        return facts is not None and self._fits(facts)

    async def file(self, choreography: str) -> bytes:
        """The lights file as the worker sent it, for the preview of the room. Raises ChoreographyError."""
        choreography = self.store._home(choreography)  # noqa: SLF001
        async with self.store._files:  # noqa: SLF001
            if not self.has(choreography):
                raise ChoreographyError("This choreography has no light for the room.")
            path = self.store._path(choreography).with_suffix(LIGHTS)  # noqa: SLF001
            try:
                return await self.hass.async_add_executor_job(path.read_bytes)
            except OSError as err:
                raise ChoreographyError(f"The light of this choreography cannot be read: {err.strerror or err}.") from err

    # ---------------------------------------------------------------- for a show
    async def of(self, choreography: str) -> LightsFile | None:
        """The light for a choreography. None: there is none, or it cannot be read. Then the worker is asked for it again."""
        store = self.store
        if (own := store.builtin.get(choreography)) is not None:
            return own.lights
        choreography = store._home(choreography)  # noqa: SLF001
        async with store._files:  # noqa: SLF001
            if (there := self._files.get(choreography)) is not None:
                self._files.move_to_end(choreography)
                return there
            facts = store._facts(choreography)  # noqa: SLF001
            if not facts or not self._fits(facts):
                return None
            path = store._path(choreography).with_suffix(LIGHTS)  # noqa: SLF001
            try:
                file = await self.hass.async_add_executor_job(lambda: read(path.read_bytes()))
            except (OSError, LightsError) as err:
                _LOGGER.warning("The light of the room for the choreography %s cannot be read, so the worker has to make it again: %s", choreography, err)
                del facts["lights"]
                await store._save()  # noqa: SLF001
                return None
            self._keep(self._files, choreography, file)
            return file

    async def shaped(
        self, choreography: str, mode: str, dark: int, calm: tuple[float, ...] = (), runs: Mapping[str, Run] = MappingProxyType({}), there: tuple[str, ...] = ()
    ) -> LightsFile | None:
        """The light for a choreography in one mode, as the owner has set that mode (docs/adr/034). The other modes are not in it, because each takes
        time to make. `calm`: for calm, what `lamps.fuller` takes. `runs`: how the strips lie to the curtain. `there`: the lamps that the
        room has. None: there is no light. Raises ChoreographyError."""
        file = await self.of(choreography)
        if file is None or (plays := file.modes.get(mode)) is None:
            return file and with_modes(file, {})
        if any(calm):
            plays = await self.hass.async_add_executor_job(fuller, plays, *calm)
        elif dark:
            key = (self.store._home(choreography), mode, dark, tuple(sorted(runs.items())), there)  # noqa: SLF001
            if (made := self._lamps.get(key)) is None:
                song = (await self._song(choreography, file, mode, runs))._replace(there=there)
                made = await self.hass.async_add_executor_job(darkness.shaped_lamps, plays, song, dark)
            self._keep(self._lamps, key, made)
            plays = made
        return with_modes(file, {mode: plays})

    async def _song(self, choreography: str, file: LightsFile, mode: str, runs: Mapping[str, Run] = MappingProxyType({})) -> darkness.Song:
        """What the darkness depends on besides the light."""
        return darkness.Song(*await self._timed(choreography, mode), file.duration, file.parts, runs, file.as_designed)

    async def _timed(self, choreography: str, mode: str) -> tuple[bytes, list[float], list[float]]:
        """The curtain's pictures as they were designed, the beats, and the first beats of the bars."""
        pictures, beats = await self._designed(choreography, mode), await self.store.beats(choreography)
        times = [float(beat) for beat in beats.get("times", ())]
        return pictures, times, [times[n] for n in beats.get("bars", ())]

    async def pictures(self, choreography: str, mode: str, dark: int = 0, runs: Mapping[str, Run] = MappingProxyType({})) -> bytes:
        """The curtain's pictures in a lighting mode, as many as the choreography has. In party, they pulse with the beats. `dark`: the owner's setting
        Darkness. Only a choreography with light for the room goes dark before the room opens. Raises
        ChoreographyError."""
        if mode != moods.PARTY:
            return await self._designed(choreography, mode)
        file = await self.of(choreography)
        key = (self.store._home(choreography), mode, dark, tuple(sorted(runs.items())))  # noqa: SLF001
        if (there := self._dark.get(key)) is None:
            if file is not None and mode in file.modes:
                there = await self.hass.async_add_executor_job(darkness.shaped_curtain, file.modes[mode], await self._song(choreography, file, mode, runs), dark)
            else:
                pictures, times, bars = await self._timed(choreography, mode)
                there = await self.hass.async_add_executor_job(darkness.evenly, pictures, times, bars, dark)
        self._keep(self._dark, key, there)
        return there

    async def _designed(self, choreography: str, mode: str) -> bytes:
        pictures = await self.store.pictures(choreography)
        if mode == moods.NORMAL:
            return pictures
        choreography = self.store._home(choreography)  # noqa: SLF001
        if (there := self._pictures.get((choreography, mode))) is not None:
            self._pictures.move_to_end((choreography, mode))
            return there
        file = await self.of(choreography)
        own = file.modes.get(mode) if file is not None else None
        if own is not None and own.picture_count:
            made = await self.hass.async_add_executor_job(moods.own_pictures, own, len(pictures) // PICTURE_BYTES)
        elif mode == moods.CALM:
            made = await self.hass.async_add_executor_job(moods.soften, pictures)
        else:
            return pictures
        self._keep(self._pictures, (choreography, mode), made)
        return made
