"""Skips the songs that Curtain Studio has heard already, so that a playlist plays only what is still missing (docs/adr/037).

A song has to play once from start to end before it can be analysed, in real time. The owner on 2026-12-30, with a playlist of which a part was ready:
"think of something so that I don't play the songs that we have already". He controls the music only from Spotify, and a player with Spotify Connect
passes "next" on to it. So while the setting is on, `Collector` presses "next" whenever a song begins that does not have to be heard any more.

It switches itself off when nothing is missing, that is, when a song comes round again without a new one in between, and after LONGEST_S. Otherwise it
would skip songs on another day, when he only wants to listen.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .choreography import MAX_SONG_S, same_recording
from .clock import TimeSource, Track

if TYPE_CHECKING:
    from .choreography import Choreographies

_LOGGER = logging.getLogger(__name__)

SETTLES_S = 2.5  # a live source gives a new song the length of the one before it for a moment, and with another length it is another song
SAME_S = 20.0  # a second player of a group reports the same song this much later at most
LONGEST_S = 12 * 3600.0
ALL_READY = "Every song that played is ready, so skipping is switched off."
TOO_LONG = "Skipping was on for 12 hours, so it is switched off."
REFUSED = "The player did not skip the song. Skip it in Spotify, or check in Home Assistant whether this player can play the next song."


class Collector:
    """Decides about each song that begins, for all players together: those of a group play the same one."""

    def __init__(self, hass: HomeAssistant, choreographies: Choreographies, time: TimeSource, switch_off: Callable[[str], Awaitable[None]]) -> None:
        self.hass, self.choreographies, self.time, self._switch_off = hass, choreographies, time, switch_off
        self.note = ""  # what it did last, for the panel
        self._streak: list[str] = []  # the songs skipped since the last one that was missing
        self._last: tuple[str, float] | None = None  # the song that it looked at last, and when
        self._since = time.now()

    def begin(self) -> None:
        self.note, self._streak, self._last, self._since = "", [], None, self.time.now()

    def is_ready(self, track: Track) -> bool:
        """Whether nobody has to play this song: it is analysed, recorded, being designed, or too long for a choreography."""
        store = self.choreographies
        if track.duration is not None and track.duration > MAX_SONG_S:
            return True
        if awaited := store.awaited(track):  # also when another release of it is ready: which of the two this is, its length does not say
            return all(store.is_recorded(key) for key in awaited)
        keys = [key for keys in store._matches(track) for key in keys]  # noqa: SLF001
        if any(store.dossiers.has(key) or (store.songs.get(key) or {}).get("made") for key in keys):
            return True
        jobs = store.recordings.data["jobs"] if store.recordings is not None else []
        return any(job["key"] in keys or same_recording(job["song"], track) for job in jobs)

    async def song_began(self, player: str, track: Track, now_plays: Callable[[], Track | None]) -> None:
        """A song began on a player. `now_plays`: what it plays at the moment."""
        name = track.describe()
        if self._last is not None and self._last[0] == name and self.time.now() - self._last[1] < SAME_S:
            return
        self._last = (name, self.time.now())
        await self.time.sleep(SETTLES_S)
        track = now_plays()
        if track is None or track.describe() != name:
            return  # somebody was quicker
        if self.time.now() - self._since > LONGEST_S:
            await self._switch_off(TOO_LONG)
            return
        if not self.is_ready(track):
            self._streak, self.note = [], f"{name} is new and plays to its end."
            return
        if name in self._streak:
            await self._switch_off(ALL_READY)
            return
        self._streak.append(name)
        try:
            await self.hass.services.async_call("media_player", "media_next_track", {"entity_id": player}, blocking=True)
        except HomeAssistantError as err:
            _LOGGER.warning("Curtain Studio could not skip %s on %s: %s", name, player, err)
            self.note = REFUSED
            return
        self.note = f"Skipped {name}, which is ready."
