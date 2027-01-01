"""Auto shows: when a song starts on a media player, a show starts with it (plan, *Playback and automation*).

The optional opening scenes start before analysis. The draft keeps the same scene on each
curtain and adds the available beats. Light lanes follow their usual draft. With the setting
*Scene colours*, the scene takes some of its colours from the album cover (docs/adr/015). The scene
does not wait for the cover: it changes its colours when they are known.

Per media player, in the show settings (`auto`, showmodel.normalize_auto_settings). When
the player starts a song:

1. A show that already follows this song on the player (started with play_show) stays.
2. A saved show whose song matches plays, on the auto-show fixtures if some are given.
   A song without one that has a choreography gets that on the curtains by wire, in place of the scene: its own
   (docs/adr/016), a universal one or what the owner chose for it (docs/adr/017, `Choreographies.find`). It then goes
   on like a scene: the steps below only add the lights in the room. The song's own choreography starts at once when it
   arrives while the song plays, and so does what the owner chooses. A universal one that arrives replaces only a scene.
3. Otherwise, when drafts are on and Music Assistant has analysed the song, a rule-based
   draft (draft.py) is made for the auto-show fixtures and plays. It is not saved; the
   panel can save a draft.
4. On a song's first play Music Assistant analyses it live, and its API has no analysis yet.
   The fallback look shows while Curtain Studio waits for the MilkDrop Visualizer relay's
   beats (about 5-10 s into the song). When they come, a live-beats draft built from the
   beats alone plays from the current position. The next play gets the full draft.
5. Otherwise the fallback look shows on the curtains while the song plays, or nothing.

The beat light (docs/adr/015) needs the song's beats, also in a show that has no other use for them. A choreography's own
come from its file, else from the song's analysis by the worker. If a show knows none, Music Assistant's analysis is
asked (`_find_beats`), only while the light is switched on, and the show goes on meanwhile.

While a song plays, `capture` (capture.py) records it for the analysis worker (docs/plans/custom-shows-2026-12-13.md).

Each player's status is one short line, with one action when the owner can do something
(for example turn the MilkDrop Visualizer plugin on), and the details behind it.

The show follows the song and ends when the song ends, another song starts or the player
stops (runner.py, docs/adr/005): its lights go back, its curtains keep the last look, and
the schedule takes them over again. Pausing pauses the show. Settings changed while a song
plays apply from the next song.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .analysis import AnalysisError, apply_exact_beats
from .choreography import OWN as OWN_CHOREOGRAPHY, SIGNAL_CHOREOGRAPHY, Choreographies, ChoreographyError, what
from .clock import PLAYING, Track, ahead, in_music_assistant, player_state
from .const import DOMAIN
from .cover import COVER_LABEL, CoverMissing, cover_colours, cover_show, player_cover
from .draft import FALLBACK_LABEL, LIVE_LABEL, RULES_LABEL, fallback_show, make_draft, make_live_draft
from .live_drawing import live_on
from .ma import MusicAssistantMissing, PlayingTrack, analyse_with_beats, analysis_for, fetch_playing, fetch_song, relay_song_beats
from .milkdrop import RelayBeats, collect_beats
from .place import speed
from .prelude import select_style
from .runner import LaneWorker, ShowManager, ShowRunner
from .scene_colors import OWN
from .showmodel import KIND_CURTAIN, MAX_SONG_S, SIGNAL_SHOWS, ShowStore, downbeats, normalize_show, track_matches

_LOGGER = logging.getLogger(__name__)

STARTED = ("playing",)
ACTIVE = ("playing", "paused", "buffering")
NO_LIGHT = "Light with music is off, so songs get no lights. To change this, switch on “Light with music” in Home Assistant."
LIVE_NAME_S = 1.5  # how long a live source may take to name its song (0.3 s for Spotify Connect, seen on 2026-12-27)
LIVE_WAIT_S = 45.0  # how long a first play waits for the relay's beats

LINES = {
    "idle": "Waiting for a song.",
    "preparing": "Preparing a show…",
    "show": "Playing a saved show.",
    "draft": "Playing a rule-based draft.",
    "waiting_beats": "Waiting for beats (first play)…",
    "live": "Playing a show from live beats.",
    "fallback": "Showing the fallback look.",
    "cover": "Showing the album's colours.",
    "nothing": "No show for this song.",
    "choreography": "Playing the song's own choreography.",
    "led": "Another speaker runs these lights.",
    "error": "Could not start a show.",
}
CHOREOGRAPHY_LABEL = "Own choreography"
UNIVERSAL_LABEL = "Universal choreography"
ACTION_PLUGIN = "Turn on the MilkDrop Visualizer plugin in Music Assistant (Settings → Plugins) for exact beats."
ACTION_PLUGIN_FIRST_PLAY = "Turn on the MilkDrop Visualizer plugin in Music Assistant (Settings → Plugins) so a song gets a show on its first play."
NO_BEATS_YET = "No beats arrived during this first play. The song will get a show from its next play."
NOT_ANALYSING = "Music Assistant is not analysing songs."
PLAYED_NOT_ANALYSED = "Music Assistant has not analysed this song, even though it played to the end."
LIVE_NOT_ANALYSED = "Music Assistant hasn't analysed this song, so its beats are unknown."
ACTION_PLAY_FROM_MA = "To get the beats, start this song once in Music Assistant instead of the Spotify app and let it play to the end."
ACTION_CAPTURE = "While the song plays, use Capture Music Assistant data (under Advanced), then send the file to help find the cause."
ACTIONS = {
    "not_set_up": "Add the Music Assistant integration to Home Assistant.",
    "not_ma_player": "Pick the speaker's Music Assistant entity above.",
    "no_smart_fades": "Turn on Smart Fades in Music Assistant (Settings → Providers → Smart Fades) so songs get analysed.",
}
PLAYED_THROUGH_MARGIN_S = 10.0  # a song that stopped this close to its end counts as played to the end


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

    def __init__(
        self,
        hass: HomeAssistant,
        store: ShowStore,
        manager: ShowManager,
        relay: Callable[..., Awaitable[RelayBeats]] = collect_beats,
        capture: Any = None,
        choreographies: Choreographies | None = None,
        plays: Any = None,
    ) -> None:
        self.hass = hass
        self.choreographies = choreographies
        self._shown: dict[str, str] = {}  # players whose song plays a choreography: its id
        self.plays = plays  # plays.Plays: counts what the players play (docs/adr/018)
        self.capture = capture  # capture.CaptureManager: records each song for the analysis worker
        self.store = store
        self.manager = manager
        self.relay = relay
        self.status: dict[str, dict[str, Any]] = {}
        self._players: tuple[str, ...] = ()
        self._on = True  # light with music (docs/adr/045). While it is off, songs are followed and recorded as before, but get no lights
        self._keys: dict[str, str | None] = {}
        self._lost: set[str] = set()  # players whose lights went to the television while they were paused (tv.py)
        self._dark: dict[str, CurtainEngine] = {}  # by player: a curtain that somebody switched off while the music was paused
        self._speakers: set[str] = set()  # in the groups that are followed
        self._unsub_speakers: CALLBACK_TYPE | None = None
        manager.left_in_pause = self._left_in_pause
        self._tracks: dict[str, Track] = {}  # the same song with its length, which may be corrected
        self._tasks: dict[str, asyncio.Task] = {}
        # Per player, while its song's scene plays: the task that reads the cover, the colours it found, or why there are none.
        self._cover_tasks: dict[str, asyncio.Task] = {}
        self._palettes: dict[str, list[str]] = {}
        self._palette_notes: dict[str, str] = {}
        # Per player: when its song's bars start, for the beat light, and the task that asks Music Assistant for them.
        self._bars: dict[str, list[float]] = {}
        self._beat_tasks: dict[str, asyncio.Task] = {}
        self._tap_bars: dict[str, tuple[str, asyncio.Task]] = {}  # the song whose bars the owner taps to, and the search for them
        self._unsub_state: CALLBACK_TYPE | None = None
        self._unsub_signal: CALLBACK_TYPE | None = None
        self._unsub_arrived: CALLBACK_TYPE | None = None
        self._played_through: dict[str, str] = {}  # song key → when Curtain Studio saw it play to the end

    # ----------------------------------------------------------------- set-up
    @callback
    def start(self) -> None:
        self._unsub_signal = async_dispatcher_connect(self.hass, SIGNAL_SHOWS, self.refresh)
        self._unsub_arrived = async_dispatcher_connect(self.hass, SIGNAL_CHOREOGRAPHY, self._choreography_changed)
        self.refresh()

    @callback
    def refresh(self) -> None:
        """Follow the players whose auto shows are on (after every settings save)."""
        self._beat_light_changed()
        if self.store.light_with_music != self._on:
            self._on = self.store.light_with_music
            for player in self._players:
                self._switched(player)
        players = tuple(sorted(p for p, cfg in self.store.auto_settings().items() if cfg["enabled"]))
        if players == self._players:
            self._let_go()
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
        if self.capture is not None:
            self.capture.follow(players)
        if self.plays is not None:
            self.plays.follow(players)
        if players:
            self._unsub_state = async_track_state_change_event(self.hass, list(players), self._state_event)
        self._follow_speakers()
        for player in sorted(new):
            self._set(player, "idle", None)
            # A song that already plays gets its show now (Home Assistant restarted, or auto shows just turned on).
            self._consider(player, player_state(self.hass, player))
        self._let_go()

    @property
    def on(self) -> bool:
        """Whether songs get lights (light with music)."""
        return self._on

    @callback
    def _switched(self, player: str) -> None:
        """Light with music was switched on or off while this player may play a song."""
        begun = self._tasks.get(player)
        key, state = self._keys.get(player), player_state(self.hass, player)
        self._cancel(player)
        if key is not None and state is not None and (track := Track.from_state(state)) is not None and song_key(track) == key:
            self._tasks[player] = self.hass.async_create_background_task(
                self._run(player, track, key, again=True), name=f"curtain_studio light with music {player}"
            )
        if not self._on:
            self.hass.async_create_background_task(self._without_lights(player, begun), name=f"curtain_studio no lights {player}")

    async def _without_lights(self, player: str, begun: asyncio.Task | None) -> None:
        if begun is not None and not begun.done():
            await asyncio.wait({begun})  # it was cancelled, but a show that was just starting still starts
        for runner in self.manager.running_on(player):
            if runner.trigger == "auto" and not self._on:
                await runner.stop("light with music is off")

    async def shutdown(self) -> None:
        for unsub in (self._unsub_state, self._unsub_signal, self._unsub_arrived, self._unsub_speakers):
            if unsub is not None:
                unsub()
        self._unsub_state = self._unsub_signal = self._unsub_arrived = self._unsub_speakers = None
        self._speakers = set()
        if self.capture is not None:
            await self.capture.shutdown()
        tasks = [*self._tasks.values(), *self._cover_tasks.values(), *self._beat_tasks.values(), *(task for _key, task in self._tap_bars.values())]
        for _key, task in self._tap_bars.values():
            task.cancel()
        for player in list(self._tasks):
            self._cancel(player)
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass

    def snapshot(self) -> dict[str, dict[str, Any]]:
        out = {p: dict(s) for p, s in self.status.items()}
        for player, note in self._palette_notes.items():
            if player in out:
                out[player]["details"] = [*out[player]["details"], note]
        for player, status in out.items():
            if (live := live_on(self.manager.running_on(player))) is not None:
                status["line"] = f"Playing the universal choreography “{live.name}”, drawn while you listen."
        return out

    # ---------------------------------------------------------------- events
    @callback
    def _state_event(self, event: Event[EventStateChangedData]) -> None:
        self._note_played_through(event.data["old_state"], event.data["new_state"])
        self._follow_speakers()
        self._consider(event.data["entity_id"], ahead(self.hass, event.data["new_state"]) or event.data["new_state"])
        self._let_go()

    @callback
    def _follow_speakers(self) -> None:
        """A speaker says up to 2 s before its group that a song plays (clock.ahead)."""
        speakers = {m for p in self._players if (state := self.hass.states.get(p)) is not None for m in state.attributes.get("group_members") or []}
        speakers -= set(self._players)
        if speakers == self._speakers:
            return
        self._speakers = speakers
        if self._unsub_speakers is not None:
            self._unsub_speakers()
            self._unsub_speakers = None
        if speakers:
            self._unsub_speakers = async_track_state_change_event(self.hass, sorted(speakers), self._speaker_event)

    @callback
    def _speaker_event(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if (old.state if old is not None else None) == (new.state if new is not None else None):
            return
        for player in self._players:
            state = self.hass.states.get(player)
            if state is None or event.data["entity_id"] not in (state.attributes.get("group_members") or []):
                continue
            if new is not None and new.state == PLAYING or state.state not in ACTIVE:  # else the group is the one to say that the song is over
                self._consider(player, ahead(self.hass, state) or state)
        self._let_go()

    @callback
    def _note_played_through(self, old: State | None, new: State | None) -> None:
        """Remember a song that played to (nearly) its end, to tell a later play why there is still no analysis.

        The player reports its position rarely while it plays, so the last report plus the time since then
        is where the song was when it ended or the next one started."""
        if old is None or old.state != "playing":
            return
        track = Track.from_state(old)
        key = song_key(track)
        if track is None or track.source:
            return  # Music Assistant does not analyse the songs of a live source, so there is nothing to wonder about
        if not key or (new is not None and new.state in ACTIVE and song_key(Track.from_state(new)) == key):
            return
        a = old.attributes
        position, duration, updated = a.get("media_position"), a.get("media_duration"), a.get("media_position_updated_at")
        if isinstance(updated, str):
            updated = dt_util.parse_datetime(updated)
        if position is None or not duration or updated is None:
            return
        now = self.manager.time.utcnow()
        reached = float(position) + (now - updated).total_seconds()
        if reached >= float(duration) - PLAYED_THROUGH_MARGIN_S:
            self._played_through[key] = now.isoformat()

    def _plays_here(self, state: State | None) -> bool:
        """Whether a song plays on one of Music Assistant's players. The same speaker has a second player where another integration knows it too
        (LinkPlay, Cast). Its shows would take the curtain from the first one, without the delay and the beats that are set there."""
        return state is not None and state.state in ACTIVE and in_music_assistant(state)

    def _leader(self, player: str) -> str:
        """Who runs the lights while this player plays: itself, or another player that has the same lights and plays the same music, because one is
        a group and the other is in it. The one with a listener comes first, then a speaker before a group."""
        settings, listeners = self.store.auto_settings(), self.store.listeners()

        def lights(one: str) -> set[str]:
            return {fx.id for fx in self.manager.resolve_fixtures((settings.get(one) or {}).get("fixtures"))[0]}

        def together(one: str) -> set[str]:
            state = player_state(self.hass, one)
            return {one, *(state.attributes.get("group_members") or [])} if state is not None and self._plays_here(state) else set()

        mine, group = lights(player), together(player)
        same = [p for p in self._players if p != player and group & together(p) and mine & lights(p)]

        def rank(one: str) -> tuple[bool, bool, str]:
            state = self.hass.states.get(one)
            return one not in listeners, state is not None and state.attributes.get("mass_player_type") == "group", one

        return min([player, *same], key=rank)

    @callback
    def _give_way(self, player: str, leader: str) -> None:
        """The leader's shows take the lights. This player starts none until it plays on its own again."""
        state = player_state(self.hass, leader)
        line = f"{state.name if state is not None else leader} runs these lights. Both play the same music."
        if (self.status.get(player) or {}).get("line") == line:
            return
        if self.capture is not None:
            self.capture.player_idle(player)
        begun = self._tasks.get(player)
        self._keys[player] = None
        self._cancel(player)
        self._set(player, "led", None, line=line)
        if (begun is not None and not begun.done()) or self.manager.running_on(player):
            self.hass.async_create_background_task(self._hand_over(player, leader, begun, line), name=f"curtain_studio gives way {player}")

    @callback
    def _let_go(self) -> None:
        """Who gave way gets its lights back once its leader stopped, left the group or has its auto shows off. Its own next report could be minutes away."""
        for player in self._players:
            if self.status[player]["state"] == "led" and self._leader(player) == player:
                self._consider(player, player_state(self.hass, player))

    async def _hand_over(self, player: str, leader: str, begun: asyncio.Task | None, line: str) -> None:
        """End the shows of a player that gives way. Before the two were in one group, its show may have taken the lights from the leader's."""
        if begun is not None and not begun.done():
            await asyncio.wait({begun})  # it was cancelled, but a show that was just starting still starts
        if self._leader(player) == player:
            return  # it plays on its own again
        self._set(player, "led", None, line=line)
        for runner in self.manager.running_on(player):
            if runner.trigger == "auto":
                await runner.stop("another speaker of the group runs the lights")
        task = self._tasks.get(leader)
        if self._keys.get(leader) and not self.manager.running_on(leader) and (task is None or task.done()):
            self._keys[leader] = None
            self._consider(leader, player_state(self.hass, leader))

    @callback
    def look_again(self) -> None:
        """The light test is over: songs get their lights again."""
        for player in self._players:
            self._consider(player, player_state(self.hass, player))

    @callback
    def lost_lights(self, player: str) -> None:
        """The television took the lights while this player was paused. Its song gets them back when it plays on."""
        self._lost.add(player)

    @callback
    def _left_in_pause(self, runner: ShowRunner, worker: LaneWorker) -> None:
        if runner.trigger == "auto" and worker.fixture.kind == KIND_CURTAIN:
            self._dark[runner.player] = worker.fixture.engine

    def _is_dark(self, player: str) -> bool:
        """Whether somebody switched the curtain off during the pause that is over now. He wanted a dark room for the silence, and the song gets it back. If
        he put something else on it, it stays his."""
        engine = self._dark.pop(player, None)
        return engine is not None and not engine.running and engine.link.state.get("power") is False

    @callback
    def _consider(self, player: str, state: State | None) -> None:
        if self.manager.testing is not None:
            state = None  # nobody else gets the lights while they are tested
        if state is None or not self._plays_here(state):
            if self.capture is not None:
                self.capture.player_idle(player)
            if self._keys.get(player) is not None or (self.status.get(player) or {}).get("state") == "led":
                self._keys[player] = None
                self._cancel(player)
                self._set(player, "idle", None)
            return
        if (leader := self._leader(player)) != player:
            self._give_way(player, leader)
            return
        for other in self._players:
            if other != player and self._plays_here(player_state(self.hass, other)) and self._leader(other) == player:
                self._give_way(other, player)
        if state.state not in STARTED:
            return  # paused or buffering: a running show pauses with the player
        track = Track.from_state(state)
        key = song_key(track)
        if not key:
            return
        if key == self._keys.get(player):
            self._heard_length(player, track, key)
            if self.capture is not None:
                self.capture.goes_on(player, track)
            if (player in self._lost and not self.manager.running_on(player)) or self._is_dark(player):
                self._lost.discard(player)
                self._cancel(player)
                self._tasks[player] = self.hass.async_create_background_task(
                    self._run(player, track, key, again=True), name=f"curtain_studio lights back {player}"
                )
            return
        self._lost.discard(player)
        self._dark.pop(player, None)
        self._keys[player], self._tracks[player] = key, track
        self._cancel(player)
        if self.capture is not None:
            self.capture.song_started(player, track)
        if self.choreographies is not None and track is not None:
            self.hass.async_create_task(self.choreographies.has_played(track), f"curtain_studio song played {player}")
        self._tasks[player] = self.hass.async_create_background_task(
            self._run(player, track, key), name=f"curtain_studio auto show {player}"
        )

    @callback
    def _heard_length(self, player: str, track: Track, key: str) -> None:
        """A live source names the next song a moment before it gives its length. Until then, the length is that of the song before, and songs are
        told apart by it: on 2026-12-28, a song's own choreography was not found, and another picture played for the whole song."""
        before = self._tracks.get(player)
        if not track.source or before is None or track.duration == before.duration:
            return
        self._tracks[player] = track
        if self.choreographies is None or self.choreographies.same_songs(before, track):
            return
        self._cancel(player)
        self.hass.async_create_task(self.choreographies.has_played(track), f"curtain_studio song played {player}")
        self._tasks[player] = self.hass.async_create_background_task(
            self._run(player, track, key, again=True), name=f"curtain_studio song's length {player}"
        )

    @callback
    def _choreography_changed(self, key: str | None, change: str) -> None:
        """What can play with a song has changed (choreography.py says how). If it is the one that plays now, the curtain changes at the same
        place in the song."""
        if self.choreographies is None:
            return
        for player in self._players:
            state = player_state(self.hass, player)
            track = Track.from_state(state)
            if state is None or state.state not in ACTIVE or track is None:
                continue
            song = song_key(track)
            if song != self._keys.get(player) or not self.choreographies.changes(track, self._shown.get(player), key, change, self.by_wire(player)):
                continue
            if self._saved_show(track) is not None:
                continue  # it comes before a choreography
            self._cancel(player)
            self._tasks[player] = self.hass.async_create_background_task(
                self._run(player, track, song, again=True), name=f"curtain_studio choreography {player}"
            )

    def by_wire(self, player: str) -> bool:
        """Whether a curtain of a player's auto shows can play a choreography."""
        found = self.manager.resolve_fixtures((self.store.auto_settings().get(player) or {}).get("fixtures"))[0]
        return any(fx.kind == KIND_CURTAIN and fx.engine.capabilities["rgb"] for fx in found)

    def shows(self, player: str) -> str | None:
        """What a player's song plays now: OWN, a universal choreography's id, or None if it is no choreography."""
        return what(self._shown[player]) if player in self._shown else None

    @staticmethod
    def _label(choreography: str) -> str:
        return CHOREOGRAPHY_LABEL if what(choreography) == OWN_CHOREOGRAPHY else UNIVERSAL_LABEL

    @callback
    def _cancel(self, player: str) -> None:
        for task in (self._tasks.pop(player, None), self._cover_tasks.pop(player, None), self._beat_tasks.pop(player, None)):
            if task is not None and not task.done():
                task.cancel()
        self._palettes.pop(player, None)
        self._palette_notes.pop(player, None)
        self._shown.pop(player, None)
        self._bars.pop(player, None)

    def _still(self, player: str, key: str) -> bool:
        """Whether the player still plays the song this run is for."""
        state = player_state(self.hass, player)
        return self._keys.get(player) == key and state is not None and state.state in ACTIVE and song_key(Track.from_state(state)) == key

    @callback
    def _set(
        self,
        player: str,
        state: str,
        song: str | None,
        *,
        line: str | None = None,
        action: str | None = None,
        details: list[str] | None = None,
        **extra: Any,
    ) -> None:
        """One player's status: a short line, at most one action, and the details behind them."""
        if details is None:
            details = [extra["message"]] if extra.get("message") else []
        if player in self._shown and state not in ("idle", "preparing", "show", "error"):
            # What the drafts say is about the lights in the room.
            name = self.choreographies.name(self._shown[player])
            state, line, action = "choreography", f"Playing the universal choreography “{name}”." if name else None, None
            extra["label"] = self._label(self._shown[player])
        self.status[player] = {
            "state": state,
            "song": song,
            "line": line or LINES.get(state, state),
            "action": action,
            "details": [d for d in details if d][:12],
            "at": dt_util.utcnow().isoformat(),
            **extra,
        }

    # ------------------------------------------------------------------ work
    async def _run(self, player: str, track: Track, key: str, *, again: bool = False) -> None:
        cfg = self.store.auto_settings().get(player)
        if not cfg or not cfg["enabled"]:
            return
        song = track.describe()
        if not self._on:
            self._set(player, "off", song, line=NO_LIGHT)
            return
        self._set(player, "preparing", song)
        if track.source and not track.artist:  # it gives its own name first and the song's a moment later
            await self.manager.time.sleep(LIVE_NAME_S)
        try:
            await self._adopt(player, track, key)
            if not self._still(player, key):
                return
            await self._decide(player, track, key, cfg, song, again=again)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - shown in the panel and logged; the next song tries again
            self._set(player, "error", song, message=str(err), action=ACTIONS.get(getattr(err, "reason", "")))
            _LOGGER.warning("Curtain Studio auto show for %s on %s failed: %s", song, player, err, exc_info=not isinstance(err, ServiceValidationError))
        await self._find_beats(player, track, key)

    # -------------------------------------------------------- the beat light
    @callback
    def _beat_light_changed(self) -> None:
        """The owner may have switched the beat light on while a song plays: its show may not know the beats yet."""
        for player in self._players:
            key, track = self._keys.get(player), Track.from_state(player_state(self.hass, player))
            running, asked = self._tasks.get(player), self._beat_tasks.get(player)
            if key is None or track is None or any(task is not None and not task.done() for task in (running, asked)):
                continue  # a show that is being made looks for its beats itself
            if self._without_beats(player):
                self._beat_tasks[player] = self.hass.async_create_background_task(
                    self._find_beats(player, track, key), name=f"curtain_studio beats {player}"
                )

    def _without_beats(self, player: str) -> list[ShowRunner]:
        """The shows on a player whose beat light is on and has no beats to follow, except those for which there are none."""
        if not self.store.settings().get("beat_light"):
            return []
        return [r for r in self.manager.running_on(player) if r.trigger != "calibration" and not r.knows_beats and not r.no_beats]

    @callback
    def _give_beats(self, player: str) -> None:
        """The choreography's beats come before those of the show around it."""
        for runner in self.manager.running_on(player) if player in self._bars else ():
            if runner.trigger == "auto":
                runner.set_bars(self._bars[player])

    async def _find_beats(self, player: str, track: Track, key: str) -> None:
        """Beats for a show that has none, if the light needs them: from the worker's analysis, else from Music Assistant's."""
        if not self._without_beats(player):
            return
        bars, why = await self._read_bars(player, track)
        if not self._still(player, key):
            return
        for runner in self._without_beats(player):
            if bars:
                runner.set_bars(bars)
            else:
                runner.no_beats = why

    async def _read_bars(self, player: str, track: Track) -> tuple[list[float], str]:
        """When the bars of the song on a player start, or why nobody knows."""
        if self.choreographies is not None and (bars := await self.choreographies.analysed_bars(track)):
            return bars, ""
        try:
            playing = await fetch_playing(self.hass, player)
            analysis, _beats = await analyse_with_beats(self.hass, playing, time_source=self.manager.time, relay=self.relay)
            bars = downbeats(analysis, 0.0, (track.duration or MAX_SONG_S) + 1.0)
            return bars, "" if bars else "Music Assistant's analysis has no beats."
        except MusicAssistantMissing as err:
            return [], str(err)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - the show goes on without the beats; the page says why
            _LOGGER.warning("Curtain Studio could not find the beats of %s: %s", track.describe(), err, exc_info=True)
            return [], str(err)

    # --------------------------------------------------------- tapping along
    @callback
    def bars_to_tap(self, player: str) -> tuple[list[float], str, bool]:
        """The bars of the song that plays, for the owner's taps (ws_sync.py), whether or not the beat light is on: the bars, why there
        are none, and whether they are still being looked up. The first call for a song starts that."""
        track = Track.from_state(player_state(self.hass, player))
        key = song_key(track)
        if track is None or not key:
            return [], "", False
        for runner in self.manager.running_on(player):
            if runner.trigger != "calibration" and runner.knows_beats:
                return runner.downbeats, "", False
        asked = self._tap_bars.get(player)
        if asked is None or asked[0] != key:
            if asked is not None:
                asked[1].cancel()
            task = self.hass.async_create_background_task(self._read_bars(player, track), name=f"curtain_studio bars {player}")
            asked = self._tap_bars[player] = (key, task)
        task = asked[1]
        if not task.done():
            return [], "", True
        bars, why = task.result() if not task.cancelled() else ([], "")
        return bars, why, False

    def _saved_show(self, track: Track) -> dict[str, Any] | None:
        """The most recently changed saved show made for this song (shows without a song never count)."""
        found = [
            s for s in self.store.data["shows"]
            if (s["song"]["title"] or s["song"]["uris"] or s["song"]["match"])
            and (s.get("origin") or {}).get("kind") not in ("calibration", "fallback")
            and track_matches(s, track)
        ]
        return max(found, key=lambda s: s.get("updated") or "") if found else None

    async def _adopt(self, player: str, track: Track, key: str) -> None:
        """A choreography sent by hand has no URI. It takes on those of its song, which Music Assistant knows, when the song plays."""
        store = self.choreographies
        if store is None or track.source or not store.without_uris(track):  # a live source's URI comes from a search, so it is no proof
            return
        uris = store.analysed_uris(track)
        if not uris:
            try:
                uris = (await fetch_song(self.hass, player))["song"]["uris"]
            except MusicAssistantMissing as err:
                _LOGGER.info("Curtain Studio: the choreography of %s keeps waiting for its URI: %s", track.describe(), err)
                return
        if self._still(player, key):
            await store.adopt(track, uris)

    async def _choreography_look(self, player: str, track: Track) -> tuple[dict[str, Any] | None, str]:
        """The choreography that plays with the song as a look, and why another one cannot play although it should."""
        if self.choreographies is None:
            return None, ""
        self.choreographies.try_again(track)
        notes: list[str] = []
        while True:  # one that cannot be read is left out the next time
            choice = self.choreographies.find(track)
            if choice.why:
                name = "the song's own choreography" if choice.pick == OWN_CHOREOGRAPHY else self._universal_name(choice.pick)
                notes = [f"Your choice for this song, {name}, can't play: {choice.why}"]
            if choice.id is None:
                return None, " ".join(notes)
            if not self.by_wire(player):
                return None, "This song has a choreography, but no curtain here is connected by wire, so the scene plays."
            try:
                bars = await self.choreographies.bars(choice.id)
            except ChoreographyError as err:
                _LOGGER.warning("Curtain Studio cannot play the choreography of %s: %s", track.describe(), err)
                name = self.choreographies.name(choice.id)
                notes.append(f"{f'“{name}”' if name else "The song's own choreography"} can't play: {err}")
                continue
            self._shown[player] = choice.id
            look = {"type": "choreography", "id": choice.id}
            analysed = await self.choreographies.analysed_bars(track)
            if bars and analysed and bars != analysed and (rate := await self.hass.async_add_executor_job(speed, bars, analysed)) != 1.0:
                _LOGGER.info("Curtain Studio: the choreography of %s was made from a recording that runs %+.2f %% faster", track.describe(), 100 * (1 / rate - 1))
                look["rate"], bars = rate, [t / rate for t in bars]  # like everything in a show, they are in seconds of the song that plays
            if bars := bars or analysed:
                self._bars[player] = bars
            return look, " ".join(notes)

    def _universal_name(self, uid: str) -> str:
        piece = self.choreographies.universal.get(uid)
        return f"“{piece['name']}”" if piece else "a universal choreography"

    async def _decide(self, player: str, track: Track, key: str, cfg: dict[str, Any], song: str, *, again: bool = False) -> None:
        # `again`: the song's choreography has changed, so the show that this class started for the song gives way.
        # A show that this class started for the song before gives way too, although its title may fit this song: it ends with that song.
        following = [
            r for r in self.manager.running_on(player)
            if track_matches(r.show, track) and not (r.trigger == "auto" and (again or not track.same_song(r.clock.track) or r.stops))
        ]
        if following:
            runner = following[0]
            self._set(player, "show", song, line="A show is already playing for this song.", show=runner.show["name"],
                      label=(runner.show.get("origin") or {}).get("label", ""), message="A show is already playing for this song.")
            return
        fixtures = cfg["fixtures"] or None
        saved = self._saved_show(track)
        if saved is not None:
            await self.manager.play(saved["id"], player, fixtures=fixtures, start="follow", trigger="auto")
            self._set(player, "show", song, line=f"Playing your saved show “{saved['name']}”.", show=saved["name"],
                      label=(saved.get("origin") or {}).get("label", ""))
            return

        # Open the choreography or the selected scene before the first Music Assistant request.
        own, own_note = await self._choreography_look(player, track)
        if not self._still(player, key):
            return
        look = cfg["fallback"] or {}
        if own is not None or look.get("type") == "prelude":
            # A curtain on Bluetooth shows the scene also when the song has a choreography, in the same colours.
            style = select_style(look.get("style", "auto") if look.get("type") == "prelude" else "auto", song_of(track))
            if own is not None:
                cfg = {**cfg, "fallback": {**own, "style": style}}
                cover = await self._start_fallback(player, track, cfg, "The song has a choreography.", self._label(own["id"]))
                fixtures = self.manager.resolve_fixtures(cfg["fixtures"])[0]
                if all(fx.kind == KIND_CURTAIN and fx.engine.capabilities["rgb"] for fx in fixtures):
                    self._set(player, "choreography", song, details=[own_note], show=cover)  # nothing is left that beats or the cover's colours would change
                    return
            else:
                cfg = {**cfg, "fallback": {"type": "prelude", "style": style}}
                cover = await self._start_fallback(player, track, cfg, "Opening scene")
            cover_note = own_note
            strength = self.store.settings().get("scene_colours", OWN)
            if cover is not None and strength != OWN:
                self._cover_tasks[player] = self.hass.async_create_background_task(
                    self._colour_scene(player, key, style, strength), name=f"curtain_studio scene colours {player}"
                )
        else:
            cover, cover_note = await self._start_cover(player, track, key, cfg)
            cover_note = " ".join(filter(None, (own_note, cover_note)))
        if not self._still(player, key):
            return
        why, action = "Drafts are off for this player.", None
        if cfg["draft"]:
            try:
                playing = await fetch_playing(self.hass, player)
                if not self._still(player, key):
                    return
                if playing.energy is None or not playing.bpm:
                    await self._first_play(player, track, key, cfg, song, playing, cover, cover_note)
                else:
                    await self._draft(player, key, cfg, song, playing)
                return
            except MusicAssistantMissing as err:
                why, action = str(err), ACTIONS.get(err.reason)
                _LOGGER.info("Curtain Studio: no draft for %s on %s: %s", song, player, why)
        state, shown = await self._stand_in(player, track, cfg, why, cover)
        details = [why]
        if not shown and cfg["fallback"] is not None:
            details.append("The fallback look shows on curtains, and none of the auto-show fixtures is a curtain.")
        self._set(player, state, song, action=action, details=[*details, cover_note], message=" ".join(details), **shown)

    async def _colour_scene(self, player: str, key: str, style: str, strength: str) -> None:
        """Read the album cover and give its colours to the song's scene, in the show that runs now and those that follow it."""
        try:
            palette = await self.hass.async_add_executor_job(cover_colours, await player_cover(self.hass, player), style, strength)
        except CoverMissing as err:
            self._palette_notes[player] = str(err)
            return
        except Exception as err:  # noqa: BLE001 - whatever the player's integration raises; the scene keeps its own colours
            _LOGGER.warning("Curtain Studio could not read the album cover on %s: %s", player, err)
            self._palette_notes[player] = f"The album cover could not be read: {err}"
            return
        if not self._still(player, key):
            return
        self._palettes[player] = palette
        for runner in self.manager.running_on(player):
            runner.palette = palette

    async def _start_draft(self, show: dict[str, Any], player: str) -> None:
        """Start the song's draft. Its scene has the cover's colours, also if they arrive while the draft starts."""
        await self.manager.start(show, player, start="follow", trigger="auto", palette=self._palettes.get(player))
        for runner in self.manager.running_on(player):
            runner.palette = self._palettes.get(player)
        self._give_beats(player)

    async def _fixtures(self, cfg: dict[str, Any]) -> tuple[list[Any], list[str]]:
        found, missing = self.manager.resolve_fixtures(cfg["fixtures"])
        if not found:
            raise ServiceValidationError("None of the auto-show fixtures are available" + (f": {'; '.join(missing)}" if missing else ""))
        return found, missing

    async def _draft(self, player: str, key: str, cfg: dict[str, Any], song: str, playing: PlayingTrack) -> None:
        """The rule-based draft from Music Assistant's analysis, with the relay's beats when it has them."""
        analysis, beats = await analyse_with_beats(self.hass, playing, time_source=self.manager.time, relay=self.relay)
        found, missing = await self._fixtures(cfg)
        draft = await make_draft(self.hass, self.manager, playing.song(), analysis, found, opening=cfg["fallback"])
        if not self._still(player, key):
            return
        await self._start_draft(draft["show"], player)
        self._set(player, "draft", song, action=ACTION_PLUGIN if beats.get("status") == "not_enabled" else None,
                  details=[beats["message"], *missing, *draft["notes"]], show=draft["show"]["name"], label=RULES_LABEL,
                  notes=(missing + draft["notes"])[:10], bpm=analysis["bpm"], confidence=analysis["confidence"],
                  beats=beats["source"], beats_message=beats["message"])

    async def _first_play(self, player: str, track: Track, key: str, cfg: dict[str, Any], song: str, playing: PlayingTrack,
                          cover: str | None, cover_note: str) -> None:
        """No analysis in the API yet: show the album's colours or the fallback look, wait for the relay's beats, then a live-beats draft.

        Without Smart Fades nothing is analysed and the relay has no beats either, so there is nothing to wait
        for. A song Curtain Studio already saw play to the end without getting analysed is not a first play:
        its status says so and asks for a capture."""
        try:
            analysis_for(playing)
            why, reason = "", ""
        except MusicAssistantMissing as err:
            why, reason = str(err), err.reason
        state, shown = await self._stand_in(player, track, cfg, why, cover)
        if reason == "no_smart_fades":
            self._set(player, state, song, line=NOT_ANALYSING, action=ACTIONS["no_smart_fades"], details=[why, cover_note], message=why, **shown)
            return
        if playing.live:  # nothing to wait for: neither the analysis nor the relay hears a live source
            self._set(player, state, song, action=ACTION_PLAY_FROM_MA, details=[LIVE_NOT_ANALYSED, cover_note], message=LIVE_NOT_ANALYSED, **shown)
            return
        played = self._played_through.get(key)
        played_note = f"Curtain Studio saw this song play to the end at {played[:16].replace('T', ' ')} UTC." if played else ""
        self._set(player, "waiting_beats", song, line=None if not played else "Waiting for beats…", details=[why, played_note, cover_note], **shown)
        found = await self.relay(self.hass, player, time_source=self.manager.time, wait_s=LIVE_WAIT_S)
        if not self._still(player, key):
            return
        if found.status != "beats":
            if played:
                line, action = PLAYED_NOT_ANALYSED, ACTION_CAPTURE
            else:
                line = NO_BEATS_YET if found.status == "no_beats" else None
                action = ACTION_PLUGIN_FIRST_PLAY if found.status == "not_enabled" else None
            self._set(player, state, song, line=line, action=action, details=[found.message, why, played_note, cover_note], message=found.message,
                      beats_message=found.message, **shown)
            return
        # The full analysis may have landed while the relay was waited for.
        playing = await fetch_playing(self.hass, player)
        if playing.energy is not None and playing.bpm:
            await self._draft(player, key, cfg, song, playing)
            return
        base = {"source": "music_assistant", "duration": playing.duration, "beats_per_bar": 4}
        try:
            analysis = apply_exact_beats(base, None, relay_song_beats(self.hass, player, found, self.manager.time))
        except AnalysisError as err:
            message = f"The beats from the MilkDrop Visualizer relay cannot be used: {err}."
            self._set(player, state, song, details=[message, why], message=message, **shown)
            return
        found_fixtures, missing = await self._fixtures(cfg)
        draft = await make_live_draft(self.hass, self.manager, playing.song(), analysis, found_fixtures, found.colors, opening=cfg["fallback"])
        if not self._still(player, key):
            return
        await self._start_draft(draft["show"], player)
        self._set(player, "live", song, details=[found.message, *missing, *draft["notes"]], show=draft["show"]["name"],
                  label=LIVE_LABEL, notes=(missing + draft["notes"])[:10], bpm=analysis["bpm"], beats="milkdrop",
                  beats_message=found.message)

    async def _start_cover(self, player: str, track: Track, key: str, cfg: dict[str, Any]) -> tuple[str | None, str]:
        """Put the album's colours on the auto-show curtains: the show's name or None, and why there is none.

        Only when no fallback look is chosen. A cover that is missing never holds up the show that follows."""
        if cfg["fallback"] is not None or not cfg["cover"]:
            return None, ""
        curtains = [fx for fx in self.manager.resolve_fixtures(cfg["fixtures"])[0] if fx.kind == KIND_CURTAIN]
        if not curtains:
            return None, ""
        try:
            show = await cover_show(self.hass, player, song_of(track), curtains)
            if not self._still(player, key):
                return None, ""
            await self.manager.start(show, player, start="follow", trigger="auto")
        except CoverMissing as err:
            return None, str(err)
        except HomeAssistantError as err:
            _LOGGER.warning("Curtain Studio could not show the album's colours for %s: %s", track.describe(), err)
            return None, f"The album's colours could not be shown: {err}"
        return show["name"], ""

    async def _stand_in(self, player: str, track: Track, cfg: dict[str, Any], why: str, cover: str | None) -> tuple[str, dict[str, Any]]:
        """What the curtains show without a show for the song: its state, and the name and label for the status."""
        if (cfg["fallback"] or {}).get("type") in ("prelude", "choreography"):
            return ("fallback", {"show": cover, "label": FALLBACK_LABEL}) if cover else ("nothing", {})
        if cover is not None:
            return "cover", {"show": cover, "label": COVER_LABEL}
        name = await self._start_fallback(player, track, cfg, why)
        return ("fallback", {"show": name, "label": FALLBACK_LABEL}) if name else ("nothing", {})

    async def _start_fallback(self, player: str, track: Track, cfg: dict[str, Any], why: str, label: str = FALLBACK_LABEL) -> str | None:
        """Put the fallback look on the auto-show curtains while the song plays; its show's name, or None."""
        look = cfg["fallback"]
        if look is None:
            return None
        curtains = [fx for fx in self.manager.resolve_fixtures(cfg["fixtures"])[0] if fx.kind == KIND_CURTAIN]
        if not curtains:
            return None
        show = normalize_show(self.hass, fallback_show(song_of(track), look, curtains, why or "no show for this song", label=label))
        await self.manager.start(show, player, start="follow", trigger="auto")
        self._give_beats(player)
        if (ears := self.hass.data.get(DOMAIN, {}).get("live_beats")) is not None:
            ears.begin(player)
        return show["name"]
