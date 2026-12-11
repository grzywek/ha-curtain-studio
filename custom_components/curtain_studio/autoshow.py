"""Auto shows: when a song starts on a media player, a show starts with it (plan, *Playback and automation*).

Per media player, in the show settings (`auto`, showmodel.normalize_auto_settings). When
the player starts a song:

1. A show that already follows this song on the player (started with play_show) stays.
2. A saved show whose song matches plays, on the auto-show fixtures if some are given.
3. Otherwise, when drafts are on and Music Assistant has analysed the song, a rule-based
   draft (draft.py) is made for the auto-show fixtures and plays. It is not saved; the
   panel can save a draft.
4. Otherwise the fallback look shows on the curtains while the song plays, or nothing.

The show follows the song and ends when the song ends, another song starts or the player
stops (runner.py, docs/adr/005): its lights go back, its curtains keep the last look, and
the schedule takes them over again. Pausing pauses the show. Settings changed while a song
plays apply from the next song.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .clock import Track
from .draft import FALLBACK_LABEL, RULES_LABEL, fallback_show, make_draft
from .ma import MusicAssistantMissing, analyse_with_beats, fetch_playing
from .runner import ShowManager
from .showmodel import KIND_CURTAIN, SIGNAL_SHOWS, ShowStore, normalize_show, track_matches

_LOGGER = logging.getLogger(__name__)

STARTED = ("playing",)
ACTIVE = ("playing", "paused", "buffering")


def song_key(track: Track | None) -> str:
    """What tells one song from the next on a player: its content id, else title and artist."""
    if track is None:
        return ""
    if track.content_id:
        return track.content_id
    return f"{track.title}|{track.artist}".casefold() if track.title else ""


def song_of(track: Track) -> dict[str, Any]:
    """A show's song block for the track a player reports."""
    return {
        "title": track.title[:200],
        "artist": track.artist[:200],
        "album": track.album[:200],
        "duration": track.duration,
        "uris": [track.content_id[:500]] if track.content_id else [],
        "match": [],
    }


class AutoShows:
    """Watches the media players that have auto shows on and starts their shows."""

    def __init__(self, hass: HomeAssistant, store: ShowStore, manager: ShowManager) -> None:
        self.hass = hass
        self.store = store
        self.manager = manager
        self.status: dict[str, dict[str, Any]] = {}
        self._players: tuple[str, ...] = ()
        self._keys: dict[str, str | None] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._unsub_state: CALLBACK_TYPE | None = None
        self._unsub_signal: CALLBACK_TYPE | None = None

    # ----------------------------------------------------------------- set-up
    @callback
    def start(self) -> None:
        self._unsub_signal = async_dispatcher_connect(self.hass, SIGNAL_SHOWS, self.refresh)
        self.refresh()

    @callback
    def refresh(self) -> None:
        """Follow the players whose auto shows are on (after every settings save)."""
        players = tuple(sorted(p for p, cfg in self.store.auto_settings().items() if cfg["enabled"]))
        if players == self._players:
            return
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        for gone in set(self._players) - set(players):
            self._cancel(gone)
            self._keys.pop(gone, None)
            self.status.pop(gone, None)
        new = set(players) - set(self._players)
        self._players = players
        if players:
            self._unsub_state = async_track_state_change_event(self.hass, list(players), self._state_event)
        for player in sorted(new):
            self._set(player, "idle", None)
            # A song that already plays gets its show now (Home Assistant restarted, or auto shows just turned on).
            self._consider(player, self.hass.states.get(player))

    async def shutdown(self) -> None:
        for unsub in (self._unsub_state, self._unsub_signal):
            if unsub is not None:
                unsub()
        self._unsub_state = self._unsub_signal = None
        tasks = list(self._tasks.values())
        for player in list(self._tasks):
            self._cancel(player)
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {p: dict(s) for p, s in self.status.items()}

    # ---------------------------------------------------------------- events
    @callback
    def _state_event(self, event: Event[EventStateChangedData]) -> None:
        self._consider(event.data["entity_id"], event.data["new_state"])

    @callback
    def _consider(self, player: str, state: State | None) -> None:
        if state is None or state.state not in ACTIVE:
            if self._keys.get(player) is not None:
                self._keys[player] = None
                self._cancel(player)
                self._set(player, "idle", None)
            return
        if state.state not in STARTED:
            return  # paused or buffering: a running show pauses with the player
        track = Track.from_state(state)
        key = song_key(track)
        if not key or key == self._keys.get(player):
            return
        self._keys[player] = key
        self._cancel(player)
        self._tasks[player] = self.hass.async_create_background_task(
            self._run(player, track, key), name=f"curtain_studio auto show {player}"
        )

    @callback
    def _cancel(self, player: str) -> None:
        task = self._tasks.pop(player, None)
        if task is not None and not task.done():
            task.cancel()

    def _still(self, player: str, key: str) -> bool:
        """Whether the player still plays the song this run is for."""
        state = self.hass.states.get(player)
        return self._keys.get(player) == key and state is not None and state.state in ACTIVE and song_key(Track.from_state(state)) == key

    @callback
    def _set(self, player: str, state: str, song: str | None, **extra: Any) -> None:
        self.status[player] = {"state": state, "song": song, "at": dt_util.utcnow().isoformat(), **extra}

    # ------------------------------------------------------------------ work
    async def _run(self, player: str, track: Track, key: str) -> None:
        cfg = self.store.auto_settings().get(player)
        if not cfg or not cfg["enabled"]:
            return
        song = track.describe()
        self._set(player, "preparing", song)
        try:
            await self._decide(player, track, key, cfg, song)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - shown in the panel and logged; the next song tries again
            self._set(player, "error", song, message=str(err))
            _LOGGER.warning("Curtain Studio auto show for %s on %s failed: %s", song, player, err, exc_info=not isinstance(err, ServiceValidationError))

    def _saved_show(self, track: Track) -> dict[str, Any] | None:
        """The most recently changed saved show made for this song (shows without a song never count)."""
        found = [
            s for s in self.store.data["shows"]
            if (s["song"]["title"] or s["song"]["uris"] or s["song"]["match"])
            and (s.get("origin") or {}).get("kind") not in ("calibration", "fallback")
            and track_matches(s, track)
        ]
        return max(found, key=lambda s: s.get("updated") or "") if found else None

    async def _decide(self, player: str, track: Track, key: str, cfg: dict[str, Any], song: str) -> None:
        following = [r for r in self.manager.running_on(player) if track_matches(r.show, track)]
        if following:
            runner = following[0]
            self._set(player, "show", song, show=runner.show["name"], label=(runner.show.get("origin") or {}).get("label", ""),
                      message="A show is already following this song.")
            return
        fixtures = cfg["fixtures"] or None
        saved = self._saved_show(track)
        if saved is not None:
            await self.manager.play(saved["id"], player, fixtures=fixtures, start="follow", trigger="auto")
            self._set(player, "show", song, show=saved["name"], label=(saved.get("origin") or {}).get("label", ""))
            return

        why = "Drafts are off for this player."
        if cfg["draft"]:
            try:
                playing = await fetch_playing(self.hass, player)
                if not self._still(player, key):
                    return
                analysis, beats = await analyse_with_beats(self.hass, playing, time_source=self.manager.time)
                found, missing = self.manager.resolve_fixtures(cfg["fixtures"])
                if not found:
                    raise ServiceValidationError("None of the auto-show fixtures are available" + (f": {'; '.join(missing)}" if missing else ""))
                draft = await make_draft(self.hass, self.manager, playing.song(), analysis, found)
                if not self._still(player, key):
                    return
                await self.manager.start(draft["show"], player, start="follow", trigger="auto")
                self._set(player, "draft", song, show=draft["show"]["name"], label=RULES_LABEL,
                          notes=(missing + draft["notes"])[:10], bpm=analysis["bpm"], confidence=analysis["confidence"],
                          beats=beats["source"], beats_message=beats["message"])
                return
            except MusicAssistantMissing as err:
                why = str(err)
                _LOGGER.info("Curtain Studio: no draft for %s on %s: %s", song, player, why)

        look = cfg["fallback"]
        if look is not None:
            curtains = [fx for fx in self.manager.resolve_fixtures(cfg["fixtures"])[0] if fx.kind == KIND_CURTAIN]
            if curtains:
                show = normalize_show(self.hass, fallback_show(song_of(track), look, curtains, why))
                await self.manager.start(show, player, start="follow", trigger="auto")
                self._set(player, "fallback", song, show=show["name"], label=FALLBACK_LABEL, message=why)
                return
            why += " The fallback look shows on curtains, and none of the auto-show fixtures is a curtain."
        self._set(player, "nothing", song, message=why)
