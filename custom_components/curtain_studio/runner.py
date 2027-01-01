"""Show runner: plays a show on its fixtures, in time with a media player.

One ShowRunner per running show, one lane worker per fixture (plan, *Runner*):

- The media clock (clock.py) gives the song position. Every fixture sees it
  shifted by the player's offset (speaker delay: later) and its own offset
  (reaction time: earlier).
- A curtain worker runs inside one CurtainEngine job for the whole show. It looks
  ahead to the next cue (LOOKAHEAD_S at most), estimates its upload from the
  engine's measured uploads and the pixels that change, and starts the upload so
  the picture lands on its moment. The current look's own frames, brightness steps
  and accents go out only while they fit before that upload. A cue that lands
  late is reported with the reason.
- A light worker sends light.turn_on/turn_off at the planned moments, keeping its
  command budget and the strobe cap (budget.py).
- Lights are snapshot with scene.create when the show starts and restored when
  it ends, stops, or the song changes.

On a curtain by wire, looks fade into each other (docs/adr/015): START_FADE_S when a show starts (DARK_FADE_S if the curtain was dark), LOOK_FADE_S from one look
to the next, starting exactly on the cue. The scene of the same song goes on without a fade when its beats arrive. When a song
is over, its scene moves on for up to BETWEEN_S, until the next show takes the curtain.

The beat light (a setting) is one LED that is on for BEAT_LIGHT_S from the first beat of each bar. By wire, the picture that
switches it leaves exactly in time: a scene's next picture waits for that moment and carries it. On Bluetooth, it is
switched only if on and off both fit before the next picture.

Curtain brightness: a single D0 packet changes the brightness of a shown picture
only once the owner has confirmed it in Settings → Brightness test (hardware check
3). Until then, a curtain lane's brightness is taken at each cue and rides on that
cue's upload; scenes, music and colour change brightness with their own command.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import math
from collections import Counter, deque
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import uuid4

import voluptuous as vol
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .budget import (
    NATIVE_LOOKS,
    NATIVE_S,
    PACKET_S,
    PULSE_RETURN_S,
    FixtureProfile,
    Hit,
    check_show,
    curtain_hits,
    fit_units,
    light_plan,
    margin,
)
from . import moods
from .ahead import SURE_S, Ahead
from .choreography import FPS, PICTURE_BYTES
from .clock import GLIDE_LIMIT, REAL_TIME, MediaClock, SongClock, TimeSource, Track, in_music_assistant, player_state
from .color import frame_light
from .const import DOMAIN
from .fixtures import CurtainFixture, LightFixture, LightSnapshot
from .ground import FRAME_S
from .lights_file import SIGNAL_LIGHTING
from .place import Measured, shift
from .prelude import select_style
from .showmodel import KIND_LIGHT, SIGNAL_SHOWS, ShowStore, downbeats, fixture_kind, level_at, show_end, track_matches
from .sources import Show, library
from .wire import PICTURE_S, NotByWire, curtain_lights
from .wired_player import START_FADE_S

if TYPE_CHECKING:
    from .lighting import Lighting
    from .live_drawing import Drawing
    from .sync_watch import SyncWatch

_LOGGER = logging.getLogger(__name__)

LOOKAHEAD_S = 4.0  # how far ahead a lane prepares its next cue
LATE_CURTAIN_S = 0.05
LATE_LIGHT_S = 0.10
STALE_ACCENT_S = 0.08  # an accent this late is skipped: a late flash is worse than none
END_TAIL_S = 2.0
LIGHT_TEST = "light_test"  # the trigger of a show that tests the lights (light_test.py)
LIVE_ASKED_S = 1.0  # a drawing for a new song is asked for within this time
WAIT_FOR_TRACK_S = 30.0
MAX_REPORTS = 100
EPS = 1e-3
PULSE_FALL_S = 0.2
LOOK_FADE_S = 0.65  # the owner approved it on the curtain (2026-12-25)
DARK_FADE_S = 0.15  # a song's pictures that begin on a dark curtain: with START_FADE_S, its first beats could hardly be seen (the owner, 2027-01-01)
BETWEEN_S = 10.0  # a scene moves on that long after its song
FOLLOWS = ("prelude", "choreography")  # looks whose pictures are for one moment of the song
MOVES_ON = (*FOLLOWS, "ground")  # looks made for a song, which do so
SAME_PLACE_S = 5.0  # a scene that is shown again this near to where it was goes on
READY_S = 0.005
BEAT_LIGHT_S = 2 / 15  # two pictures by wire: another length would hold up the picture after it
BEAT_LATE_S = 0.07  # a cue right after the beat carries its light, up to a picture late; later than this it is left out

MODE_S = 0.6  # another lighting mode shows after this time: the board has the pictures until then already (ahead.SOON_S)

WATCHED_S = 0.1  # while the board plays by itself, somebody who has the page open sees so often what it shows
AHEAD_AGAIN_S = 5.0  # after the board could not take over; twice as long each time

ACTIVE = ("playing", "paused")
NO_FIXTURE_LEFT = "no fixture is left in the show"


def native_look(hass: HomeAssistant, look: dict[str, Any]) -> dict[str, Any] | None:
    """The native action a curtain look stands for (scene, music, colour, off), or None for pictures."""
    if look.get("type") in NATIVE_LOOKS:
        return look
    if look.get("type") == "item":
        inner = library(hass).item(look["id"])["action"]
        if inner.get("type") in NATIVE_LOOKS:
            return inner
    return None


def brightness_steps(keyframes: list[dict[str, Any]], interval: float) -> list[float]:
    """When a curtain sends brightness packets: at each keyframe, and in steps through each fade."""
    times: list[float] = []
    for k in keyframes:
        if k["fade"] <= 0:
            times.append(k["t"])
            continue
        count = max(1, int(k["fade"] / interval))
        times += [k["t"] + k["fade"] * i / count for i in range(1, count + 1)]
    return sorted(set(round(t, 6) for t in times))


class Packet(NamedTuple):
    t: float
    kind: str  # "level", "peak", "return"
    hit: Hit | None


class Command(NamedTuple):
    t: float
    order: int
    kind: str  # "cue", "level", "peak", "return"
    ref: Any


# =============================================================================== runner
class ShowRunner:
    """One show on its fixtures, following one media player, or the clock an app pushes (`clock`).

    With a pushed clock, `player` is the app's name for itself, not an entity, and the show does not end
    with the song: the app's session decides when it is over (backdrop.py)."""

    def __init__(
        self,
        hass: HomeAssistant,
        manager: ShowManager,
        show: dict[str, Any],
        player: str,
        lanes: list[tuple[dict[str, Any], CurtainFixture | LightFixture]],
        *,
        store: ShowStore,
        time_source: TimeSource,
        trigger: str = "service",
        clock: SongClock | None = None,
        palette: list[str] | None = None,
    ) -> None:
        self.hass = hass
        self.manager = manager
        self.show = show
        self.player = player
        self.time = time_source
        self.trigger = trigger  # "service" (play_show), "auto" (auto shows), "calibration", "backdrop" or LIGHT_TEST
        self.id = uuid4().hex[:10]
        self.pushed = clock is not None
        self.clock: SongClock = clock or MediaClock(hass, player, time_source)
        self.store = store
        self.speaker_delay = store.player_offset(player)
        self.live_delay = store.live_delay(player)
        self.usual_delay = store.usual_delay(player)
        # When the first second of this song of a live source was heard, if the sound says it (capture.py), and the song's analysis if that is
        # what it was compared with.
        self.sound_began, self.measured = manager.began.get(player, (None, None))
        self.state = "preparing"  # preparing, waiting, playing, paused, stopping, ended
        self.mode = "follow"
        self.reason: str | None = None
        self.late: list[dict[str, Any]] = []
        self.late_count = 0
        self.errors: list[str] = []
        self.counts = {"frames_skipped": 0, "accents_skipped": 0, "fixtures_left": 0}
        self.workers: list[CurtainWorker | LightWorker] = [
            CurtainWorker(self, lane, fx) if isinstance(fx, CurtainFixture) else LightWorker(self, lane, fx)
            for lane, fx in lanes
        ]
        lights = [fx.entity_id for _lane, fx in lanes if isinstance(fx, LightFixture)]
        self.snapshot = LightSnapshot(hass, f"curtain_studio_show_{self.id}", lights)
        self.end_t = show_end(show)
        self.beat_light = bool(store.settings().get("beat_light"))
        self.downbeats: list[float] = downbeats(show["analysis"], 0.0, max(self.end_t, show["analysis"].get("duration") or 0.0) + 1.0)
        # Beats found while the song plays (listening.py), for a show that does not know the song's own: when each is heard (monotonic
        # seconds) and whether it starts a bar, and the same in song time for the scenes.
        self.knows_beats = bool(self.downbeats)
        self._beats: tuple[list[float], list[float]] | None = None  # the bars, and the beats that were made from them
        self._shift: float | None = None  # how much later this show's bars are than those of the analysis, once `began` has worked it out
        self._heard_at: list[tuple[float, bool]] = []
        self.heard: tuple[list[float], list[float]] | None = None
        self.listening = ""  # what the program that finds them says, if there is one
        # Pictures that are drawn while the song plays, for the scene's place (live_drawing.py). Saved shows keep what their owner chose.
        self.takes_scene = trigger == "auto" and (show.get("origin") or {}).get("kind") in ("fallback", "rules")
        self.live: Drawing | None = None
        self.live_due = 0.0  # until then (monotonic seconds), one is expected that nobody has asked for yet
        self.no_beats = ""  # why the show does not know the song's beats, when somebody has looked for them (autoshow.py)
        self.jumps = 0  # how often the player's position has jumped in this song
        self.last_jump = 0.0  # and how far the last time: ahead or back, in seconds
        # The colours of the song's scene, once they are known (autoshow.py). They replace those in its look.
        self.palette = palette
        self.replaced = False  # another show of the same song takes over
        self.free_since: float | None = None  # the song has not started or was closed, and its scene moves on by itself
        self._paused_at: float | None = None
        self._unsub_clock: Any = None
        self._unsub_settings: Any = None
        self._unsub_light: Any = None
        self._wake = asyncio.Event()
        self._following = asyncio.Event()
        self._ended = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self._stop_task: asyncio.Task | None = None

    # ------------------------------------------------------------------ time
    @property
    def began(self) -> float | None:
        """When position 0 of this show was heard. It is not the analysis's if the show was made from another recording of the song."""
        if self.sound_began is None or self.measured is None or not self.knows_beats:
            return self.sound_began
        if self._shift is None:
            self._shift = shift(self.downbeats, self.measured)
        return self.sound_began - self._shift

    @property
    def player_offset(self) -> float:
        """How much later than the reported position the song is heard."""
        track = self.clock.track
        if self.trigger == LIGHT_TEST:
            return self.speaker_delay if self.sound_began is None else self.sound_began - self.clock.zero
        if track is None or not track.source:  # what the owner has set for the queue counts only until the sound says it
            return self.speaker_delay if self.began is None else self.began - self.clock.zero
        if self.began is not None:  # what the owner has set stays the same distance from what is usual
            return self.began - self.clock.zero + (0.0 if self.live_delay is None else self.live_delay - self.usual_delay)
        return self.speaker_delay if self.live_delay is None else self.live_delay

    def lane_time(self, offset: float) -> float:
        """The song time a fixture with this offset acts on now."""
        return self.clock.position() - self.player_offset + offset

    def deadline(self, t: float, offset: float) -> float:
        """Monotonic time when a fixture with this offset reaches song time t."""
        return self.clock.mono_at(t + self.player_offset - offset)

    @callback
    def set_player_offset(self, seconds: float, *, live: bool = False) -> None:
        """A new speaker delay, or a new one for the songs of live sources, while the show plays: every lane re-plans its next step."""
        if live:
            self.live_delay = seconds
        else:
            self.speaker_delay = seconds
        self._plan_again()
        self.note("delay", f"The delay was set to {seconds:.2f} s.")

    @callback
    def song_began(self, heard: float | None, measured: Measured | None = None) -> None:
        """The sound says when the song began, which is not the usual time after somebody skipped to it or paused it."""
        self.sound_began, self.measured, self._shift = heard, measured, None
        self._plan_again()
        if heard is not None:
            self.note("found", f"The sound showed the position in the song. You hear it {self.player_offset:.2f} s later than the player reports.")

    @callback
    def note(self, kind: str, text: str, level: str | None = None) -> None:
        """For the diary on the page Sync."""
        if self.trigger != "calibration":
            self.manager.note(self.player, kind, text, level)

    def _plan_again(self) -> None:
        self._place_heard()
        for worker in self.workers:
            worker.wake.set()
        self._wake.set()

    @callback
    def _settings_changed(self) -> None:
        on = bool(self.store.settings().get("beat_light"))
        if on != self.beat_light:
            self.beat_light = on
            for worker in self.workers:
                worker.wake.set()

    @callback
    def set_bars(self, bars: list[float]) -> None:
        """The song's beats became known after the show started, or better ones than the show had: the beat light follows them."""
        self.downbeats, self._shift = sorted(bars), None
        self.knows_beats, self.heard = bool(bars), None
        self.no_beats = ""
        for worker in self.workers:
            worker.wake.set()

    @callback
    def hear(self, beats: list[tuple[float, bool]]) -> None:
        """What was just heard and what comes next, in monotonic seconds. The delay of the speaker plays no part: these beats are timed by the
        sound itself, so they are turned into the song time that the curtain will show at that moment."""
        if self.knows_beats or self.done:
            return
        self._heard_at = beats
        if beats:
            self._place_heard()
        else:
            self.heard, self.downbeats = ([], []), []
        for worker in self.workers:
            worker.wake.set()

    @callback
    def _place_heard(self) -> None:
        """Again whenever the clock or the delay is set anew. While the song is paused, the beats stay where they are in it."""
        if self.knows_beats or not self._heard_at or not self.clock.playing:
            return
        times = [(self.clock.position(at) - self.player_offset, bar) for at, bar in self._heard_at]
        self.heard = ([t for t, _ in times], [t for t, bar in times if bar])
        self.downbeats = self.heard[1]

    @property
    def light_setting(self) -> moods.Setting:
        """The lighting mode of the home with its settings (docs/adr/033, 034). The calibration always looks the same."""
        lighting = self.manager.lighting
        if self.trigger == LIGHT_TEST:
            return moods.Setting(moods.PARTY, 50)  # as it was made, at full brightness, whatever is set
        return moods.Setting() if lighting is None or self.trigger == "calibration" else lighting.setting

    @property
    def beats(self) -> list[float]:
        """Every beat in song seconds: those that were just heard, else four to each bar, or as many as the show says."""
        if self.heard is not None:
            return self.heard[0]
        bars, count = self.downbeats, int(self.show["analysis"].get("beats_per_bar") or 4)
        if self._beats is None or self._beats[0] is not bars:
            self._beats = bars, [a + (b - a) * k / count for a, b in zip(bars, bars[1:], strict=False) for k in range(count)] + bars[-1:]
        return self._beats[1]

    @callback
    def _light_changed(self) -> None:
        for worker in self.workers:
            worker.wake.set()

    @property
    def takes_live(self) -> bool:
        """Whether a scene of an auto show is on a curtain by wire, which a drawing can replace."""
        return self.takes_scene and any(isinstance(w, CurtainWorker) and w.by_wire and w.look_type() == "prelude" for w in self.workers)

    def live_picture(self, t: float) -> bytes | None:
        """The picture that was drawn for song time t, if one was; an empty one while the first is still to come. It is timed by the sound, like
        the beats above."""
        if not self.takes_scene or not self.clock.playing:
            return None
        if self.live is None:
            return b"" if self.time.now() < self.live_due else None
        moment = self.clock.mono_at(t + self.player_offset)
        return b"" if self.live.awaited(self.time.now(), moment) else self.live.at(moment)

    @property
    def beat_note(self) -> str | None:
        """Why the beat light stays dark although it is switched on, for the page."""
        if not self.beat_light or self.trigger == "calibration":
            return None
        if not self.downbeats and self.listening:
            return f"The beat light will start when the listener finds the strong beat. {'' if self.heard and self.heard[0] else self.listening}".rstrip()
        if not self.downbeats:
            why = self.no_beats or ("the singing app hasn't sent any." if self.pushed else "this show has none of its own.")
            return f"The beat light stays off because this song's beats aren't known: {why}"
        dark = [w.fixture.name for w in self.workers if isinstance(w, CurtainWorker) and not w.by_wire and w.look_type() in MOVES_ON]
        if dark:
            return f"The beat light stays off on {', '.join(dark)} because the picture moves. Over Bluetooth, it needs a still one."
        return None

    @callback
    def move_on(self, on: bool = True) -> None:
        """The song was closed: its scene goes on for up to BETWEEN_S without it. False: it is still there, paused."""
        self.free_since = self.time.now() if on else None
        for worker in self.workers:
            worker.wake.set()

    @property
    def following(self) -> bool:
        return self.state in ACTIVE

    @property
    def done(self) -> bool:
        return self.state in ("stopping", "ended")

    # ----------------------------------------------------------------- start
    async def start(self, mode: str) -> None:
        """Snapshot the lights, start every lane, then start or follow the song."""
        self.mode = mode
        await self.snapshot.take()  # nothing has changed yet if this fails
        try:
            self.clock.start()
            self._unsub_clock = self.clock.add_listener(self._clock_changed)
            self._unsub_settings = async_dispatcher_connect(self.hass, SIGNAL_SHOWS, self._settings_changed)
            self._unsub_light = async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self._light_changed)
            for worker in self.workers:
                await worker.start()
            if not self.pushed:
                self._tasks.append(self._background(self._conduct(), "conductor"))
            if mode == "wait":
                # The app has the song open and has not started it: the opening look goes up meanwhile.
                self.state = "waiting"
                self.move_on()
            elif mode == "play":
                self.state = "waiting"
                self._tasks.append(self._background(self._wait_for_track(), "wait for song"))
                await self._start_song()
            else:
                self._begin_following()
        except Exception as err:
            await self.stop(f"could not start: {err}")
            raise

    async def _start_song(self) -> None:
        uri = self.show["song"]["uris"][0]
        await self.hass.services.async_call(
            "music_assistant",
            "play_media",
            {"entity_id": self.player, "media_id": uri, "media_type": "track", "enqueue": "play"},
            blocking=True,
        )
        # The player may have switched before the call returned.
        self._clock_changed("resume")

    async def _wait_for_track(self) -> None:
        if not await self.time.wait([self._following], WAIT_FOR_TRACK_S):
            song = self.show["song"]["title"] or self.show["name"]
            self._request_stop(f"{self.player} did not start {song} within {WAIT_FOR_TRACK_S:.0f} s")

    def _background(self, coro: Any, what: str) -> asyncio.Task:
        return self.hass.async_create_background_task(coro, name=f"curtain_studio show {self.id} {what}")

    @callback
    def _begin_following(self) -> None:
        self.state = "playing" if self.clock.playing else "paused"
        self.free_since = None
        if not self.clock.playing:
            self._paused_at = self.clock.position()
        self._following.set()
        for worker in self.workers:
            worker.poke("start")
        self._wake.set()
        if self.manager.lighting is not None:
            self.manager.lighting.begin(self)

    # ----------------------------------------------------------------- clock
    @callback
    def _clock_changed(self, kind: str) -> None:
        if self.done:
            return
        if self.state in ("preparing", "waiting"):
            if self.state == "waiting" and self.clock.active and track_matches(self.show, self.clock.track):
                self._begin_following()
            return
        if kind == "track":
            self._request_stop("the song changed", between_songs=True)
            return
        if kind == "gone":
            self._request_stop("the player stopped", between_songs=True)
            return
        if kind == "pause":
            self.state = "paused"
            self._paused_at = self.clock.position()
            self.note("pause", "The music was paused.")
        elif kind == "resume":
            self.state = "playing"
            self.free_since = None
            moved = self._paused_at is None or abs(self.clock.position() - self._paused_at) >= GLIDE_LIMIT
            self._paused_at = None
            self._heard_at = []  # they were timed by the sound before the pause
            self.sound_began = self.measured = None
            kind = "seek" if moved else "resume"
            self.note("resume", "The music is playing again.")
        else:
            self._place_heard()
            if kind == "seek":
                self.jumps, self.last_jump = self.jumps + 1, self.clock.jumped
                self.note("jump", f"The player's position jumped {'ahead' if self.last_jump > 0 else 'back'} by {abs(self.last_jump):.2f} s.", "warn")
        for worker in self.workers:
            worker.poke(kind)
        self._wake.set()
        if self.manager.lighting is not None:
            self.manager.lighting.poke(self, kind)

    async def _conduct(self) -> None:
        """End the show when the song (or the last thing in the show) is over."""
        while not self.done:
            if self.state == "playing":
                track: Track | None = self.clock.track
                end = max(self.end_t, track.duration or 0.0) if track else self.end_t
                left = end + END_TAIL_S - (self.clock.position() - self.player_offset)
                if left <= 0:
                    self._request_stop("the show ended", between_songs=True)
                    return
                await self.time.wait([self._wake], left)
            else:
                await self.time.wait([self._wake], None)
            self._wake.clear()

    # ------------------------------------------------------------------ stop
    @callback
    def _request_stop(self, reason: str, *, between_songs: bool = False) -> None:
        if self._stop_task is None and not self.done:
            self._stop_task = self.hass.async_create_task(self.stop(reason, between_songs=between_songs))

    @property
    def stops(self) -> bool:
        """Whether the show is on its way to its end."""
        return self._stop_task is not None

    async def stop(self, reason: str, *, between_songs: bool = False) -> None:
        """Stop every lane and put the lights back. Safe to call more than once.

        `between_songs`: the song is over and another may follow, so a scene moves on for a while."""
        if self.done:
            await self._ended.wait()
            return
        self.state = "stopping"
        self.reason = reason
        if self._unsub_clock:
            self._unsub_clock()
        if self._unsub_settings:
            self._unsub_settings()
        if self._unsub_light:
            self._unsub_light()
        self.clock.stop()
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current and not task.done():
                task.cancel()
        for worker in self.workers:
            try:
                await worker.stop()
                if between_songs and isinstance(worker, CurtainWorker) and self.trigger != LIGHT_TEST:  # the test's pictures go with it
                    await worker.move_on()
            except Exception as err:  # noqa: BLE001 - every lane must get its turn to stop
                self.errors.append(f"{worker.fixture.name}: could not stop: {err}")
                _LOGGER.warning("Curtain Studio show %s: %s did not stop: %s", self.show["name"], worker.fixture.name, err)
        if self.manager.lighting is not None:
            try:
                await self.manager.lighting.end(self, between_songs=between_songs or self.replaced)
            except Exception as err:  # noqa: BLE001 - the show's own lights must still get back
                self.errors.append(f"the lamps of the room: could not stop: {err}")
                _LOGGER.exception("Curtain Studio show %s: the lamps of the room did not stop", self.show["name"])
        try:
            await self.snapshot.restore()
        except Exception as err:  # noqa: BLE001 - reported below and in the status
            self.errors.append(f"lights not restored: {err}")
            _LOGGER.warning("Curtain Studio show %s: lights not restored: %s", self.show["name"], err)
        self.state = "ended"
        self._ended.set()
        _LOGGER.info(
            "Curtain Studio show %s ended (%s): %d late cues%s", self.show["name"], reason, self.late_count,
            f", worst {max(e['late_s'] for e in self.late):.2f} s" if self.late else "",
        )
        self.manager.ended(self)

    # --------------------------------------------------------------- reports
    def report_late(self, worker: LaneWorker, index: int, t: float, late: float, needed: float | None) -> None:
        cues = worker.lane["cues"]
        gap = t - cues[index - 1]["t"] if index > 0 else None
        reason = f"needs {needed:.1f} s, the gap is {gap:.1f} s" if needed and gap is not None and needed > gap else None
        message = f"{worker.fixture.name}: cue at {t:.1f} s landed {late:.2f} s late" + (f": {reason}" if reason else "")
        self.late_count += 1
        self.late.append(
            {
                "lane": worker.lane["id"],
                "fixture": worker.fixture.id,
                "cue": index,
                "t": t,
                "late_s": round(late, 3),
                "needed_s": round(needed, 3) if needed is not None else None,
                "gap_s": round(gap, 3) if gap is not None else None,
                "message": message,
            }
        )
        del self.late[:-MAX_REPORTS]
        _LOGGER.info("Curtain Studio show %s: %s", self.show["name"], message)
        self.note("late", message + ".", "warn")

    def fixture_error(self, worker: LaneWorker, err: BaseException) -> None:
        message = f"{worker.fixture.name}: {err}"
        self.errors.append(message)
        del self.errors[:-MAX_REPORTS]
        _LOGGER.warning("Curtain Studio show %s: %s", self.show["name"], message)
        self.note("error", message, "bad")

    def worker_left(self, worker: LaneWorker, why: str) -> None:
        """A lane ended before the show (its curtain was taken over, or failed)."""
        if self.done:
            return
        self.counts["fixtures_left"] += 1
        self.errors.append(f"{worker.fixture.name} left the show: {why}")
        self.note("left", self.errors[-1], "warn")
        if self.state == "paused":
            self.manager.left_in_pause(self, worker)
        if all(w.finished for w in self.workers):
            self._request_stop(NO_FIXTURE_LEFT)

    def card(self, position: float | None) -> dict[str, Any]:
        """What the page's show card needs: the song, the part of it now, the beat source, the next cue."""
        song = self.show.get("song") or {}
        analysis = self.show.get("analysis") or {}
        section = None
        next_cue = None
        if position is not None:
            for s in analysis.get("sections") or []:
                if s["start"] <= position < s["end"]:
                    section = s.get("level") or None
            ahead = [c["t"] for lane in self.show["lanes"] for c in lane["cues"] if c["t"] > position + EPS]
            next_cue = round(min(ahead) - position, 1) if ahead else None
        return {
            "song": " – ".join(x for x in (song.get("artist"), song.get("title")) if x) or self.show["name"],
            "section": section,
            "beat_source": analysis.get("beat_source"),
            "next_cue_in": next_cue,
            "lights": [w.fixture.id for w in self.workers if isinstance(w, LightWorker)],
        }

    def snapshot_status(self) -> dict[str, Any]:
        origin = self.show.get("origin") or {}
        position = round(self.clock.position() - self.player_offset, 3) if self.following else None
        return {
            **self.card(position),
            "id": self.id,
            "show": self.show["id"],
            "name": self.show["name"],
            "origin": origin.get("kind", "manual"),
            "label": origin.get("label", ""),
            "notes": list(origin.get("notes", []))[:20],
            "trigger": self.trigger,
            "media_player": self.player,
            "offset_ms": round(self.player_offset * 1000),
            "mode": self.mode,
            "state": self.state,
            "reason": self.reason,
            "position": position,
            "fixtures": [w.fixture.id for w in self.workers],
            "late": list(self.late[-20:]),
            "late_count": self.late_count,
            "errors": list(self.errors[-20:]),
            "counts": dict(self.counts),
            "beat_note": self.beat_note,
        }


# ======================================================================== lane workers
class Leaving(NamedTuple):
    """The scene a new one fades from, which moves until it is gone."""

    source: AsyncIterator[Show]
    level: int
    until: float


class LaneWorker:
    """What every lane worker shares: its lane, its fixture, waking and sleeping on song time."""

    def __init__(self, runner: ShowRunner, lane: dict[str, Any], fixture: CurtainFixture | LightFixture) -> None:
        self.runner = runner
        self.lane = lane
        self.fixture = fixture
        self.cue_times = [c["t"] for c in lane["cues"]]
        self.wake = asyncio.Event()
        self.resync: str | None = None
        self.finished = False

    def poke(self, kind: str) -> None:
        if kind in ("start", "seek"):
            self.resync = "seek" if kind == "seek" or self.resync == "seek" else "start"
        self.wake.set()

    def now(self) -> float:
        return self.runner.lane_time(self.fixture.offset)

    def active_cue(self, pos: float) -> int | None:
        i = bisect.bisect_right(self.cue_times, pos + EPS) - 1
        return i if i >= 0 else None

    def stop_events(self) -> list[asyncio.Event]:
        return []

    async def sleep_until(self, t: float | None, extra: list[asyncio.Event] | None = None) -> None:
        """Sleep until song time t (None: until poked), or until poked, stopped or `extra` is set."""
        timeout = None
        if t is not None and self.runner.clock.playing and self.runner.following:
            timeout = self.runner.deadline(t, self.fixture.offset) - self.runner.time.now()
        await self.runner.time.wait([self.wake, *self.stop_events(), *(extra or [])], timeout)
        self.wake.clear()

    async def start(self) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError


class Reel:
    """A choreography's pictures in the lighting mode of the moment. After a change of the mode, the first second is a mixture of both."""

    def __init__(self, look: dict[str, Any], pictures: bytes) -> None:
        self.look = look
        self.pictures = self.steady = pictures

    def change(self, pictures: bytes, at: float) -> None:
        """From picture `at` on, others."""
        self.pictures, self.steady = moods.changed(self.pictures, pictures, at), pictures

    def settle(self) -> None:
        """The song is somewhere else, where the old mode's pictures must not come back."""
        self.pictures = self.steady


class CurtainWorker(LaneWorker):
    """A curtain lane: runs inside one engine job for the whole show."""

    fixture: CurtainFixture

    def __init__(self, runner: ShowRunner, lane: dict[str, Any], fixture: CurtainFixture) -> None:
        super().__init__(runner, lane, fixture)
        self.engine = fixture.engine
        self.hass = runner.hass
        self.profile: FixtureProfile = fixture.profile()
        self.cues = lane["cues"]
        self.keyframes = lane["brightness"]
        self.default_level = self.engine.brightness
        hits = curtain_hits(lane, runner.show["analysis"], self.profile)["hits"]
        steps = brightness_steps(self.keyframes, self.profile.interval)
        kept, _dropped = fit_units(steps, [[h.t, h.t + max(PULSE_RETURN_S, self.profile.interval)] for h in hits], self.profile.interval)
        packets = [Packet(t, "level", None) for t in steps]
        for i in kept:
            h = hits[i]
            packets += [Packet(h.t, "peak", h), Packet(h.t + max(PULSE_RETURN_S, self.profile.interval), "return", h)]
        self.packets = sorted(packets, key=lambda p: (p.t, p.kind != "level"))
        self.packet_index = 0
        self.skipped_hits: set[Hit] = set()
        self.last_packet = -1e9  # song time of the last packet
        self.serial: int | None = None
        self.shown: int | None = None  # the cue on the curtain (or None before the first)
        self.from_dark = False  # the curtain was switched off when the show took it
        self.level = self.default_level  # the brightness on the curtain
        self.source: AsyncIterator[Show] | None = None
        self.next_due: float | None = None
        self.step_wake: asyncio.Event | None = None
        self.prepared: tuple[int, AsyncIterator[Show], Show] | None = None
        self.prepared_at = -1e9
        self.preloaded = False
        self._stop: asyncio.Event | None = None
        self.by_wire = self.engine.capabilities["rgb"]
        self.fade: float | None = None  # for the look's next picture
        self.leaving: Leaving | None = None
        self.draw_s = 0.0  # what drawing a picture takes
        self.aim: float | None = None  # the song time the next picture is for, if not now
        self.free: tuple[float, float] | None = None  # where the song was, and when, while a scene moves on without it
        self.drawn: tuple[float, float] | None = None  # the same for the last picture
        self.beat_light = False
        self.last_beat = -1e9
        self.lit_until: float | None = None
        # The lighting mode (docs/adr/033)
        self.light = moods.Setting()
        self.mood = moods.Mood()
        self.reel: Reel | None = None  # by wire: a choreography's pictures
        # A board that shows a choreography by its own clock (docs/adr/032)
        self.ahead: Ahead | None = None
        self.ahead_key: tuple[Any, ...] = ()  # what its pictures were drawn with
        self.ahead_lit: frozenset[int] | None = None  # the pictures with the beat light; None: no beat light
        self.ahead_lead = 0.0  # how long the board needs to send one to the curtain
        self.ahead_after = -1e9  # the next try
        self.ahead_wait = AHEAD_AGAIN_S
        self.ahead_missed = 0  # how many pictures the board had left out before
        self.ahead_told = (-1e9, 0, 0)  # when the sensors heard it the last time, how many pictures had been due on the board, and how many it had shown

    def stop_events(self) -> list[asyncio.Event]:
        return [self._stop] if self._stop is not None else []

    def look_type(self) -> str | None:
        """What kind of look is on the curtain now, or will be first."""
        return self.cues[self.shown or 0]["look"]["type"] if self.cues else None

    async def start(self) -> None:
        self.from_dark = self.engine.link.state.get("power") is False
        self.serial = await self.engine.start(
            f"show {self.runner.show['name']}", self.run, origin="show", item=self.runner.show["name"]
        )

    async def stop(self) -> None:
        if self.serial is not None and self.engine.job_serial == self.serial and self.engine.running:
            await self.engine.stop()

    async def run(self) -> None:
        """The engine job's work."""
        self._stop = self.engine.stopping
        self.engine.plays_on = lambda: self.runner.state == "playing" and self.runner.clock.playing
        why = "it ended"
        try:
            await self._loop()
            why = "another job took the curtain"
            if self.beat_light:
                await self._put_beat_light(None)
        except asyncio.CancelledError:
            why = "cancelled"
            raise
        except Exception as err:
            why = str(err)
            self.runner.fixture_error(self, err)
            raise
        finally:
            self.finished = True
            self._from_here()
            self.engine.plays_on = None
            self.engine.set_beat_light(None)  # also when the show was cut off
            if self.by_wire:
                self.engine.link.keep_free(None)
            await self._close_source()
            await self._drop_prepared()
            await self._drop_leaving()
            if not self.runner.done:
                self.runner.worker_left(self, why)

    # ----------------------------------------------------------------- loop
    def _ended(self) -> bool:
        return self.runner.done or (self._stop is not None and self._stop.is_set())

    async def _loop(self) -> None:
        while not self._ended():
            state = self.runner.state
            if self.ahead is not None and (state != "playing" or not self.runner.clock.playing):
                self._from_here("the song stands still")
            await self._follow_beat_setting()
            await self._follow_mode()
            if state in ("preparing", "waiting"):
                if state == "waiting" and not self.preloaded and self.cues:
                    # The song has not started: put the opening look up if it would be late otherwise.
                    self.preloaded = True
                    if self.cues[0]["t"] <= await self._lead(0):
                        await self._apply(0, planned=False)
                    continue
                await self._without_the_song()
                continue
            if state != "playing" or not self.runner.clock.playing:
                if self.lit_until is not None:
                    await self._put_beat_light(False)
                await self._without_the_song()
                continue
            if self.free is not None:
                self._back_to_the_song()
            pos = self.now()
            active = self.active_cue(pos)
            rested = self.engine.resting and self.shown is not None  # it switched itself off during a long pause
            if self.resync or rested:
                if self.ahead is not None and (rested or active != self.shown or self.ahead.off_by() > GLIDE_LIMIT):
                    self._from_here("the song is somewhere else")
                self.resync, self.engine.resting = None, False
                if self.reel is not None:
                    self.reel.settle()
                self.last_beat = -1e9
                if self.lit_until is not None:
                    self.lit_until = pos  # the bar it was lit for is somewhere else
                self.packet_index = bisect.bisect_left([p.t for p in self.packets], pos - EPS)
                if active != self.shown or rested:
                    if active is None:
                        await self._close_source()
                        self.shown = None
                    else:
                        await self._apply(active, planned=False)
                elif self.next_due is not None:
                    # The same look goes on. Its next picture was due at a moment of the song it may have jumped away from.
                    self.next_due = self.now()
                continue
            if active is not None and (self.shown is None or active > self.shown):
                # The cue's moment passed before its upload could start: put it up now, late.
                await self._apply(active, planned=True)
                continue
            await self._step(pos)

    async def _follow_mode(self) -> None:
        """Another lighting mode, or other settings for it: the pictures of a choreography change over within a second. Scenes do so by themselves
        (`_in_mode`)."""
        light, old = self.runner.light_setting, self.light
        if light == old:
            return
        self.light = light
        look = self.cues[self.shown]["look"] if self.shown is not None else None
        if self.by_wire and self.shown is not None:
            self.level = self._level(self.now())
        if self.reel is not None and self.reel.look is look:
            if light[:2] != old[:2]:
                pictures = await self._mode_pictures(look)
                self.reel.change(pictures, (self.now() + MODE_S + self.engine.ahead) * FPS * look.get("rate", 1))
        elif look is not None and self.by_wire and self.source is None and self.engine.showing == "picture":
            await self._apply(self.shown, planned=False)  # a still picture
        if self.next_due is not None and self.runner.state != "playing":
            self.next_due = self.now()

    async def _mode_pictures(self, look: dict[str, Any]) -> bytes:
        lighting = self.hass.data[DOMAIN].get("lighting")
        runs = lighting.runs() if lighting is not None else {}  # with strips in the room, the curtain does not mark the beat alone
        return await self.hass.data[DOMAIN]["choreographies"].lights.pictures(look["id"], self.light.mode, self.light.darkness, runs)

    def _in_mode(self, step: Show) -> Any:
        """The step's picture in the lighting mode. A choreography has pictures of its own for each."""
        if not self.by_wire or step.movement != "still" or self.look_type() == "choreography" or self.engine.showing == "off":
            return step.frame
        mode, at = self.light.mode, self.drawn[0] if self.drawn is not None else self.now()
        frame = step.frame if mode == moods.NORMAL and not self.mood.lasts else frame_light(step.frame)
        return self.mood.picture(frame, self.runner.time.now(), mode, self.runner.beats if mode == moods.PARTY else (), at, self.light.darkness)

    async def _without_the_song(self) -> None:
        """Sleep until the song starts or goes on. A scene that has no song yet, or no longer, moves on for BETWEEN_S.

        The colours of an album flow until their song starts, however long that takes: they grow out of the last song's,
        and standing still they would never get to their own. While a song is only paused, everything stands still."""
        look = None if self.source is None or self.shown is None else self.cues[self.shown]["look"]["type"]
        time, since = self.runner.time, self.runner.free_since
        waiting = self.runner.state in ("preparing", "waiting")
        moves = (look == "ground" and waiting) or (look in MOVES_ON and since is not None and time.now() < since + BETWEEN_S)
        if not moves:
            await self.sleep_until(None)
            return
        if self.free is None:
            self.free = (self._stopped_at(), time.now())
        due = time.now() + FRAME_S
        await self._next_frame(None)
        if self.by_wire and look in FOLLOWS:
            due = time.now() + self._until_drawing()
        await time.wait([self.wake, *self.stop_events()], due - time.now())
        self.wake.clear()

    def _stopped_at(self) -> float:
        """The song time a scene has got to: that of its last picture and what has gone by since, up to half a second."""
        if self.drawn is None:
            return self.now()
        at, drawn = self.drawn
        return at + min(self.runner.time.now() - drawn, 0.5)

    def _back_to_the_song(self) -> None:
        """The scene moved on without its song. It fades to where the song is."""
        gone, self.free = self._stopped_at(), None
        if self.by_wire and abs(gone - self.now()) > GLIDE_LIMIT and self.shown is not None and self.cues[self.shown]["look"]["type"] in FOLLOWS:
            self.fade = LOOK_FADE_S
        if self.next_due is not None:
            self.next_due = self.now()

    async def _step(self, pos: float) -> None:
        """Do the next due thing, or sleep until it is due."""
        if self.by_wire and await self._board_plays(pos):
            return
        nxt = 0 if self.shown is None else self.shown + 1
        start_at = horizon = None
        if nxt < len(self.cues):
            t_next = self.cues[nxt]["t"]
            if t_next - pos <= LOOKAHEAD_S:
                start_at = t_next - await self._lead(nxt)
            else:
                horizon = t_next - LOOKAHEAD_S  # wake up when it comes into view
        frame_due = self.next_due if self.source is not None else None  # when drawing starts
        packet = self._next_packet(pos)
        beat = self._next_beat(pos)
        beat_from = beat
        fresh = with_cue = False
        if beat is not None and self.by_wire:
            # Pictures leave PICTURE_S apart. So a cue or a scene's picture that is due around the beat carries the light.
            with_cue = start_at is not None and abs(beat - start_at) < PICTURE_S - EPS
            if not with_cue and frame_due is not None and self.cues[self.shown or 0]["look"]["type"] in FOLLOWS:
                # These pictures leave slot by slot, and the one nearest to the beat carries the light. Sent at exactly the beat, it would leave a gap
                # before it: the curtain stopped for a moment in every bar (2026-12-28).
                if frame_due <= pos + EPS and beat < pos + self.engine.sends_in() + PICTURE_S / 2:
                    self._mark_beat(beat)
                beat = beat_from = None
        if beat is not None and self.by_wire:
            fresh = not with_cue and frame_due is not None and frame_due < beat + PICTURE_S - EPS
            if fresh:
                beat_from = beat - self.ready_s
                if frame_due + self.ready_s > beat - PICTURE_S + EPS:
                    frame_due = None
        if self.by_wire:
            self.engine.link.keep_free(None if with_cue or beat is None else self.runner.deadline(beat, self.fixture.offset))
        if frame_due is not None and self.by_wire and start_at is not None and frame_due + self.ready_s > start_at - PICTURE_S + EPS:
            frame_due = None  # the next look is due by then
        if with_cue:
            beat_from = None
        candidates = [t for t in (start_at, beat_from, frame_due, packet.t if packet else None, horizon) if t is not None]
        if not candidates:
            await self.sleep_until(None, [self.step_wake] if self.step_wake else None)
            return
        when = min(candidates)
        if when > pos + EPS:
            await self.sleep_until(when, [self.step_wake] if self.step_wake else None)
            if self.step_wake is not None and self.step_wake.is_set():
                # The look wants to redraw now (a sensor or the minute changed).
                self.step_wake = None
                self.next_due = self.now()
            return
        if start_at is not None and start_at <= pos + EPS:
            if with_cue:
                self._mark_beat(beat)
            await self._apply(nxt, planned=True)
        elif beat is not None and beat_from is not None and beat_from <= pos + EPS:
            if self.by_wire:
                await self._beat_by_wire(beat, fresh)
            else:
                await self._beat_by_bluetooth(beat, [t for t in (start_at, frame_due, packet.t if packet else None) if t is not None])
        elif frame_due is not None and frame_due <= pos + EPS:
            await self._next_frame(start_at)
        elif packet is not None and packet.t <= pos + EPS:
            await self._send_packet(packet, pos, start_at)

    # ---------------------------------------------------------- the board plays by itself
    def _can_go_ahead(self) -> bool:
        """Whether everything that the curtain will show in the next seconds is known: a choreography, and nothing beside or over it."""
        look = self.cues[self.shown]["look"] if self.shown is not None else {}
        return (
            self.engine.board_plays and self.engine.link.cover is None and look.get("type") == "choreography" and self.reel is not None and self.source is not None and self.shown == len(self.cues) - 1
            and self.packet_index >= len(self.packets) and self.leaving is None and not (self.beat_light and self.runner.heard is not None)
        )

    def _ahead_now(self) -> tuple[Any, ...]:
        return self.engine.view, self.level, self.beat_light, self.runner.downbeats if self.beat_light else None, self.light

    async def _board_plays(self, pos: float) -> bool:
        """Hand the pictures over to the board when it has enough of them, and take them back when they are not right any more (docs/adr/032).

        True while the board shows them. Until then, they go on leaving one by one, so nobody sees the change."""
        ahead, now = self.ahead, self.runner.time.now()
        link = self.engine.link
        if ahead is None:
            if now >= self.ahead_after and self._can_go_ahead() and link.steady and link.player.can is not False:
                await self._offer(pos)
            return False
        if ahead.trouble is None and self._ahead_now() != self.ahead_key:
            self.ahead_key, self.ahead_lit = self._ahead_now(), self._lit()
            ahead.again()
        if not link.plays_itself:
            first = ahead.leaves_at(ahead.first)
            if ahead.trouble or not self._can_go_ahead() or not link.steady or now > first + SURE_S:
                self._from_here(ahead.trouble or "the board was not ready in time")
                return False
            if not ahead.sure or now < first - PICTURE_S / 2:
                return False
            link.hand_over()
            self.lit_until = None
            self.ahead_wait = AHEAD_AGAIN_S
            shown, missed = link.player.state.shown, link.player.state.missed
            self.ahead_told, self.ahead_missed = (now, shown + missed, shown), missed
        if ahead.trouble or not self._can_go_ahead() or now >= ahead.until:
            self._from_here(ahead.trouble or "the board has no more pictures")
            return False
        self._tell_what_the_board_shows(pos)
        await self.runner.time.wait([self.wake, *self.stop_events()], WATCHED_S if self.engine.watched else 0.5)
        self.wake.clear()
        return True

    async def _offer(self, pos: float) -> None:
        look = self.cues[self.shown]["look"]
        if self.reel is None or self.reel.look is not look:
            return
        pictures = self.reel.pictures
        self.ahead_key, self.ahead_lit, self.ahead_lead = self._ahead_now(), self._lit(), self.engine.ahead
        step, last = 1 / (FPS * look.get("rate", 1)), len(pictures) // PICTURE_BYTES
        first = max(0, math.ceil((pos + self.ahead_lead + SURE_S) / step))
        if last - first < 2 * SURE_S / step:
            self.ahead_after = float("inf")  # the song is almost over
            return
        self.ahead = Ahead(
            self.engine.link.player, self.engine.link.address_of_board, self._draw_ahead, self._zero_at, first=first, last=last, step=step,
            spawn=lambda work, name: self.hass.async_create_background_task(work, name),
        )
        self.ahead.start()

    def _zero_at(self) -> float:
        """When the choreography's first picture would have to leave the board."""
        t = self.now()
        return self.runner.deadline(t, self.fixture.offset) - t - self.ahead_lead

    def _draw_ahead(self, first: int, count: int) -> bytes:
        """In a thread."""
        def took(seconds: float) -> None:
            self.ahead_lead += (seconds - self.ahead_lead) * 0.2

        lit = self.ahead_lit
        return self.engine.packed(self.reel.pictures, first, count, self.level, lambda n: None if lit is None else n in lit, took)

    def _lit(self) -> frozenset[int] | None:
        """The pictures with the beat light on: BEAT_LIGHT_S from the one nearest to each beat."""
        if not self.beat_light:
            return None
        often = FPS * self.cues[self.shown]["look"].get("rate", 1)
        return frozenset(round(beat * often) + n for beat in self.runner.downbeats for n in range(max(1, round(BEAT_LIGHT_S * often))))

    def _tell_what_the_board_shows(self, pos: float) -> None:
        """For the page and the sensors, and for the pictures that come after."""
        ahead, state, now = self.ahead, self.engine.link.player.state, self.runner.time.now()
        number = min(max(0, ahead.number), ahead.last - 1)
        often = None
        if state is not None and now - self.ahead_told[0] >= 2 and (came := state.shown + state.missed - self.ahead_told[1]) > 0:
            # How many of the pictures that were due it has shown. Its messages do not come evenly, so with the time between two of them by our clock
            # the page said 13 a second and then 18, while the board showed every one (2026-12-29).
            often = (state.shown - self.ahead_told[2]) / came / ahead.step
            self.ahead_told = (now, state.shown + state.missed, state.shown)
        lit = None if self.ahead_lit is None else number in self.ahead_lit
        self.engine.shows(self.reel.pictures[number * PICTURE_BYTES : (number + 1) * PICTURE_BYTES], self.level, lit, often=often)
        self.drawn = (pos + self.ahead_lead, now)
        self._note_scene(self.cues[self.shown]["look"])

    def _from_here(self, why: str | None = None) -> None:
        """The pictures leave Home Assistant one by one again."""
        ahead, self.ahead = self.ahead, None
        if ahead is None:
            return
        ahead.stop()
        now = self.runner.time.now()
        if self.engine.link.plays_itself:
            self.engine.take_back()
            if why is not None:
                _LOGGER.debug("%s: the pictures come one by one again: %s", self.engine.name, why)
            self.ahead_after = now
        else:
            self.ahead_after, self.ahead_wait = now + self.ahead_wait, min(60.0, 2 * self.ahead_wait)
        if self.beat_light:
            self.engine.set_beat_light(False)
        self.next_due = self.now() if self.source is not None else None

    # ---------------------------------------------------------- the beat light
    def _next_beat(self, pos: float) -> float | None:
        """When the beat light's next change has to leave for the curtain, in song time."""
        if not self.beat_light:
            return None
        seconds = self.engine.beat_light_seconds()
        if seconds is None:
            return None
        if self.lit_until is not None:
            return self.lit_until - seconds
        beats = self.runner.downbeats
        i = bisect.bisect_left(beats, pos + seconds - BEAT_LATE_S)
        # A beat found while the song plays may come back a few hundredths later, when the clock is set again. It has had its light.
        while i < len(beats) and beats[i] <= self.last_beat + (0.2 if self.runner.heard else EPS):
            i += 1
        return beats[i] - seconds if i < len(beats) else None

    def _mark_beat(self, at: float) -> None:
        """The next picture switches the light: on at a bar's first beat, or off again. `at` is when it leaves."""
        on = self.lit_until is None
        if on:
            self.last_beat = at + (self.engine.beat_light_seconds() or 0.0)
            self.lit_until = self.last_beat + BEAT_LIGHT_S
        else:
            self.lit_until = None
        self.engine.set_beat_light(on)

    async def _beat_by_wire(self, at: float, fresh: bool) -> None:
        """Send a picture that switches the light at exactly this moment: the scene's next one, or the same again."""
        step = None
        if fresh:
            self.aim = at
            try:
                step = await self._pull()
            finally:
                self.aim = None
        if at > self.now() + EPS:
            await self.sleep_until(at)
            if self.resync or self.runner.state != "playing" or self._ended():
                return
        self._mark_beat(at)
        if step is None:
            await self.engine.show_beat_light()
        else:
            self.next_due = at
            await self._send_step(step)

    async def _beat_by_bluetooth(self, at: float, others: list[float]) -> None:
        """Switch the one LED on, if there is time to switch it off again before anything else is sent."""
        seconds = self.engine.beat_light_seconds() or 0.0
        if self.lit_until is None and self.now() + max(BEAT_LIGHT_S, seconds) + seconds > min(others, default=float("inf")):
            self.last_beat = at + seconds
            return
        self._mark_beat(at)
        await self.engine.show_beat_light()

    async def _put_beat_light(self, on: bool | None) -> None:
        """The light dark or on, or the picture without it (None), at once where one LED can change alone."""
        self.lit_until = None
        self.engine.set_beat_light(on)
        if self.ahead is not None and self.engine.link.plays_itself:
            return  # its next pictures are drawn again, with or without the light
        if self.shown is not None and self.engine.beat_light_seconds() is not None:
            await self.engine.show_beat_light()

    async def _follow_beat_setting(self) -> None:
        """The owner can switch the beat light during a show. A show that does not know its beats has none."""
        on = self.runner.beat_light and bool(self.runner.downbeats)
        if on != self.beat_light:
            self.beat_light = on
            await self._put_beat_light(False if on else None)

    def _drop_old_light(self) -> None:
        """A picture that comes after the light's time was up (the curtain was off, or late) does not show it."""
        if self.lit_until is not None and (not self.by_wire or self.now() > self.lit_until + BEAT_LATE_S):
            self.lit_until = None
            self.engine.set_beat_light(False)

    # --------------------------------------------------------------- looks
    def _level(self, t: float) -> int:
        share = self.light.share if self.by_wire else 1.0  # on Bluetooth, the modes change nothing
        return max(1, min(100, round(level_at(self.keyframes, t, self.default_level) * share)))

    async def _prepare(self, index: int, *, fresh: bool = False) -> tuple[AsyncIterator[Show], Show] | None:
        """The look of cue `index` as a source, with its first picture already drawn.

        A scene's picture is for one moment of the song, so an old one is drawn again: when it is shown (`fresh`), and on
        Bluetooth also for its estimate, which counts the LEDs that differ from the picture on show."""
        look = self.cues[index]["look"]
        if self.prepared is not None:
            old = look["type"] in FOLLOWS and self.runner.time.now() - self.prepared_at > PICTURE_S and (fresh or not self.by_wire)
            if self.prepared[0] == index and not old:
                return self.prepared[1], self.prepared[2]
            await self._drop_prepared()
        reel = None
        if look["type"] == "choreography" and self.by_wire:
            self.light = self.runner.light_setting
            reel = self.reel if self.reel is not None and self.reel.look is look else Reel(look, await self._mode_pictures(look))
            self.reel = reel
        # The engine's source: text drawn for the curtain's visible area, steps carrying their placement.
        source = self.engine.source(
            look, repeat=True, position=self._position,
            palette=(lambda: self.runner.palette or look.get("palette")) if look["type"] in FOLLOWS else None,
            beats=(lambda: self.runner.heard) if look["type"] in FOLLOWS else None,
            live=self.runner.live_picture if look["type"] == "prelude" else None,
            goes_on=self._goes_on(look), pictures=(lambda: reel.pictures) if reel is not None else None,
        )
        try:
            first = await source.__anext__()
        except StopAsyncIteration:
            await source.aclose()
            return None
        self.prepared = (index, source, first)
        self.prepared_at = self.runner.time.now()
        return source, first

    def _position(self) -> float:
        """The song time a scene's next picture is drawn for: when the curtain will have it, by wire."""
        now = self.runner.time.now()
        if self.free is not None:
            at = self.free[0] + now - self.free[1]
        else:
            at = self.aim if self.aim is not None else self.now() + max(self.draw_s, self.engine.sends_in())
        self.drawn = (at, now)
        return at + self.engine.ahead

    def _scene(self, look: dict[str, Any]) -> Any:
        """Which song's which scene a look is, or None if it is no song's scene."""
        track = self.runner.clock.track
        if look["type"] not in FOLLOWS or track is None:
            return None
        song = track.content_id or (track.title.casefold(), track.artist.casefold())
        if look["type"] == "choreography" and self.by_wire:
            return self.runner.player, song, ("choreography", look["id"])
        return self.runner.player, song, select_style(look.get("style", "auto"), self.runner.show["song"])

    def _goes_on(self, look: dict[str, Any]) -> bool:
        """Whether the curtain shows this very scene at about this moment of the song: its beats have arrived, for example."""
        shown, scene = self.engine.scene, self._scene(look)
        return (
            scene is not None and shown is not None and self.engine.showing == "picture" and shown[0] == scene
            and abs(shown[1] - self.now() * look.get("rate", 1)) < SAME_PLACE_S
        )

    def _fade(self, look: dict[str, Any]) -> float | None:
        """How long the change to this look takes by wire. None: it goes on where it is."""
        if not self.by_wire or self.runner.trigger == "calibration":
            return 0.0
        if self._goes_on(look):
            return None
        if self.shown is None:
            return DARK_FADE_S if self.from_dark and look.get("type") == "choreography" else START_FADE_S
        return LOOK_FADE_S

    async def _drop_leaving(self) -> None:
        leaving, self.leaving = self.leaving, None
        if leaving is not None:
            await leaving.source.aclose()

    async def _drop_prepared(self) -> None:
        if self.prepared is not None:
            _i, source, _first = self.prepared
            self.prepared = None
            await source.aclose()

    async def _close_source(self) -> None:
        source, self.source = self.source, None
        self.next_due = None
        self.step_wake = None
        if source is not None:
            await source.aclose()

    async def _lead(self, index: int) -> float:
        """Seconds before cue `index` its change has to start, to land on time."""
        look = self.cues[index]["look"]
        native = native_look(self.hass, look)
        level = self._level(self.cues[index]["t"])
        if native is not None:
            if self.by_wire and native["type"] == "color":
                return self.engine.estimate_fill(native, level)
            return NATIVE_S + margin(NATIVE_S)
        prepared = await self._prepare(index)
        if prepared is None:
            return 0.0
        first = prepared[1]
        seconds = self.engine.estimate_upload(
            first.frame, movement=first.movement, brightness=level, size=first.size, place=first.place
        )
        # A fade starts on the cue: sent earlier, the change would show before its moment.
        return seconds + self.draw_s if self._fade(look) else seconds + margin(seconds)

    async def _apply(self, index: int, *, planned: bool) -> None:
        """Put cue `index` on the curtain now. `planned`: on its schedule, so lateness counts."""
        cue = self.cues[index]
        needed = await self._lead(index) if planned else None
        level = self._level(cue["t"])
        native = native_look(self.hass, cue["look"])
        fade = self._fade(cue["look"])
        self.fade = None
        self._drop_old_light()
        await self._drop_leaving()
        old = self.cues[self.shown]["look"]["type"] if self.source is not None and self.shown is not None else None
        if fade and self.source is not None and old in FOLLOWS and cue["look"]["type"] in FOLLOWS:
            # Both scenes move while one fades into the other.
            self.leaving, self.source = Leaving(self.source, self.level, self.runner.time.now() + fade), None
        await self._close_source()
        if native is not None:
            await self._drop_prepared()
            try:
                await self.engine.show_native(native, level, fade=fade)
            except NotByWire as err:
                self.runner.fixture_error(self, err)  # the last picture stays, and the lane goes on with its next cue
        else:
            prepared = await self._prepare(index, fresh=True)
            self.prepared = None
            if prepared is not None:
                source, first = prepared
                await self.engine.send(
                    first.frame, movement=first.movement, speed=first.speed, brightness=level, size=first.size, place=first.place,
                    fade=fade, hold=first.hold, under=await self._old_picture(),
                )
                self._note_scene(cue["look"])
                self.source = source
                if first.hold is not None:
                    self.next_due = self._after(max(cue["t"], self.now()), cue["look"], first.hold)
                    self.step_wake = first.wake
                else:
                    await self._close_source()
        self.level = level
        self.shown = index
        late = self.now() - cue["t"]
        if planned and late > LATE_CURTAIN_S:
            self.runner.report_late(self, index, cue["t"], late, needed)

    def _after(self, due: float, look: dict[str, Any], hold: float) -> float:
        """When to draw the picture after the one that was due at `due` and has just left.

        By wire, a scene's pictures leave one slot after another, and drawing starts early enough for the next slot. Counted
        from `due`, a picture that once had to wait for its slot would make all that follow wait as well."""
        if self.by_wire and look.get("type") in FOLLOWS:
            return self.now() + self._until_drawing()
        return due + hold

    def _until_drawing(self) -> float:
        """Seconds until the scene's next picture has to be drawn, to be ready when the link takes it."""
        return max(0.0, self.engine.sends_in() - self.ready_s)

    @property
    def ready_s(self) -> float:
        """What it takes until a picture can leave: drawing it, and a little for everything around that."""
        return 1.3 * self.draw_s + READY_S

    async def _pull(self) -> Show | None:
        """The look's next picture; None when it has no more."""
        assert self.source is not None
        time = self.runner.time
        began = time.now()
        try:
            step = await self.source.__anext__()
        except StopAsyncIteration:
            await self._close_source()
            return None
        if self.by_wire:
            took = time.now() - began
            self.draw_s = self.draw_s * 0.8 + took * 0.2 if self.draw_s else took
        return step

    async def _old_picture(self) -> tuple[Show, int] | None:
        """The picture of the scene that fades out, for this moment."""
        if self.leaving is None:
            return None
        if self.runner.time.now() >= self.leaving.until:
            await self._drop_leaving()
            return None
        try:
            return await self.leaving.source.__anext__(), self.leaving.level
        except StopAsyncIteration:
            await self._drop_leaving()
            return None

    def _note_scene(self, look: dict[str, Any]) -> None:
        """Remember what the picture that was just sent is, for the show that follows this one."""
        if self.drawn is not None and (scene := self._scene(look)) is not None:
            self.engine.scene = (scene, self.drawn[0] * look.get("rate", 1))

    async def _next_frame(self, start_at: float | None) -> None:
        """The current look's next picture, if it fits before the next cue's upload."""
        step = await self._pull()
        if step is None:
            return
        if start_at is not None and self.by_wire:
            if self.now() + PICTURE_S > start_at + EPS:
                self.next_due = None  # drawing took too long; the look moves again while the next one fades in
                self.runner.counts["frames_skipped"] += 1
                return
        elif start_at is not None:
            seconds = self.engine.estimate_upload(
                step.frame, movement=step.movement, brightness=self.level, size=step.size, place=step.place
            )
            if self.now() + seconds + margin(seconds) > start_at:
                # No room before the next cue: the look keeps its last picture until then.
                self.runner.counts["frames_skipped"] += 1
                await self._close_source()
                return
        await self._send_step(step)

    async def _send_step(self, step: Show) -> None:
        due = self.next_due if self.next_due is not None else self.now()
        fade, self.fade = self.fade, None
        self._drop_old_light()
        await self.engine.send(
            self._in_mode(step), movement=step.movement, speed=step.speed, brightness=self.level, size=step.size, place=step.place,
            fade=fade, hold=step.hold, under=await self._old_picture(),
        )
        if self.shown is not None:
            self._note_scene(self.cues[self.shown]["look"])
        self.step_wake = step.wake
        if step.hold is not None:
            look = self.cues[self.shown]["look"] if self.shown is not None else {}
            self.next_due = max(self._after(due, look, step.hold), self.now())
        else:
            await self._close_source()

    # ------------------------------------------------------------ after the song
    async def move_on(self) -> None:
        """The show is over and the next song may follow: its scene goes on for up to BETWEEN_S, as a job of its own."""
        if self.serial is None or self.engine.job_serial != self.serial or self.shown is None:
            return  # somebody else has the curtain
        look = self.cues[self.shown]["look"]
        if look["type"] not in MOVES_ON or self.engine.showing != "picture":
            return
        time, at = self.runner.time, self._stopped_at()
        begun = time.now()

        async def work() -> None:
            source = self.engine.source(
                look, repeat=True, position=lambda: at + time.now() + self.engine.sends_in() - begun + self.engine.ahead,
                palette=(lambda: self.runner.palette or look.get("palette")) if look["type"] in FOLLOWS else None, goes_on=True,
            )
            stopping = self.engine.stopping
            try:
                async for step in source:
                    if stopping.is_set() or time.now() >= begun + BETWEEN_S:
                        return
                    hold = step.hold or 0.0
                    due = time.now() + hold
                    await self.engine.send(step.frame, brightness=self.level, size=step.size, place=step.place, hold=hold)
                    scene_by_wire = self.by_wire and look["type"] in FOLLOWS
                    if await time.wait([stopping], self._until_drawing() if scene_by_wire else due - time.now()):
                        return
            finally:
                await source.aclose()

        await self.engine.start("between songs", work, origin="show", item=self.runner.show["name"])

    # ------------------------------------------------------------- packets
    def _next_packet(self, pos: float) -> Packet | None:
        """The next brightness step or accent; stale accents and overtaken steps are skipped."""
        while self.packet_index < len(self.packets):
            p = self.packets[self.packet_index]
            if p.kind == "peak" and pos - p.t > STALE_ACCENT_S:
                self.skipped_hits.add(p.hit)
                self.runner.counts["accents_skipped"] += 1
            elif (p.kind == "return" and p.hit in self.skipped_hits) or (p.kind == "level" and self._overtaken(pos)):
                pass  # its accent was skipped, or the next brightness step is due already
            else:
                due = max(p.t, self.last_packet + self.profile.interval)
                return p._replace(t=due)
            self.packet_index += 1
        return None

    def _overtaken(self, pos: float) -> bool:
        """A brightness step is overtaken when the next one is already due too."""
        nxt = self.packet_index + 1
        while nxt < len(self.packets) and self.packets[nxt].kind != "level":
            nxt += 1
        return nxt < len(self.packets) and self.packets[nxt].t <= pos

    def _can_dim(self) -> str | None:
        """How brightness reaches the curtain right now: "packet", "native" or None (only with uploads)."""
        showing = self.engine.showing
        if showing == "picture":
            return "packet" if self.fixture.brightness_packet else None
        if showing in ("scene", "music", "color"):
            return "native"
        return None

    async def _send_packet(self, packet: Packet, pos: float, start_at: float | None) -> None:
        self.packet_index += 1
        how = self._can_dim()
        cost = PACKET_S if how == "packet" else NATIVE_S
        fits = start_at is None or pos + cost <= start_at
        if how is None or not fits:
            if packet.kind == "peak":
                self.skipped_hits.add(packet.hit)
                self.runner.counts["accents_skipped"] += 1
            return  # brightness steps ride on the next cue's upload instead
        if packet.kind == "peak":
            assert packet.hit is not None
            base = self._level(packet.t)
            level = base + packet.hit.intensity * (100 - base)
        else:
            level = self._level(packet.t)
        level = max(1, min(100, round(level)))
        # The budget is a minimum gap between the starts of commands (docs/adr/005), as for lights.
        # Counting from the end of the write made every packet at a full budget start one write later
        # than the last, so beat pulses drifted off the beat until one was skipped.
        self.last_packet = self.now()
        if how == "packet":
            await self.engine.brightness_packet(level, confirmed=True)
        else:
            await self.engine.native_brightness(level)
        self.level = level


class LightWorker(LaneWorker):
    """A light lane: light.turn_on/turn_off at the planned moments, within the light's limits."""

    fixture: LightFixture

    def __init__(self, runner: ShowRunner, lane: dict[str, Any], fixture: LightFixture) -> None:
        super().__init__(runner, lane, fixture)
        self.profile = fixture.profile()
        caps = self.profile.capabilities
        self.track = lane["brightness"] if "brightness" in caps else []
        plan = light_plan(lane, runner.show["analysis"], self.profile)
        fall = max(PULSE_RETURN_S, self.profile.interval)
        commands = [Command(c["t"], 0, "cue", i) for i, c in enumerate(lane["cues"])]
        commands += [Command(k["t"], 1, "level", k) for k in plan["keyframes"]]
        for h in plan["hits"]:
            commands += [Command(h.t, 2, "peak", h), Command(h.t + fall, 2, "return", h)]
        self.commands = sorted(commands, key=lambda c: (c.t, c.order))
        self.times = [c.t for c in self.commands]
        self.index = 0
        self.skipped_hits: set[Hit] = set()
        self.last_sent = -1e9  # monotonic
        self.answers: deque[float] = deque(maxlen=20)  # how long the last commands took
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        self.task = self.runner.hass.async_create_background_task(
            self.run(), name=f"curtain_studio show {self.runner.id} {self.fixture.id}"
        )

    async def stop(self) -> None:
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def run(self) -> None:
        try:
            await self._loop()
        except asyncio.CancelledError:
            raise
        except Exception as err:
            # Reported in the show's status and the log; the other lanes go on.
            self.runner.fixture_error(self, err)
            self.finished = True
            self.runner.worker_left(self, str(err))
        finally:
            self.finished = True

    def _look_at(self, t: float) -> dict[str, Any] | None:
        i = self.active_cue(t)
        return self.lane["cues"][i]["look"] if i is not None else None

    def _base(self, t: float) -> float:
        """The level the light rests at, at time t: 0 when its look is off."""
        look = self._look_at(t)
        if look is None or look["type"] == "off":
            return 0.0
        return level_at(self.track, t, look.get("brightness", 100.0))

    async def _loop(self) -> None:
        runner = self.runner
        while not runner.done:
            if runner.state != "playing" or not runner.clock.playing:
                await self.sleep_until(None)
                continue
            pos = self.now()
            if self.resync:
                self.resync = None
                self.index = bisect.bisect_right(self.times, pos + EPS)
                await self._send(*self._state_call(pos))
                continue
            if self.index >= len(self.commands):
                await self.sleep_until(None)
                continue
            cmd = self.commands[self.index]
            if cmd.t > pos + EPS:
                await self.sleep_until(cmd.t)
                continue
            self.index += 1
            await self._run_command(cmd, pos)

    def _state_call(self, pos: float) -> tuple[str | None, dict[str, Any] | None]:
        """What puts the light where the show is at `pos` (after a start or a seek)."""
        look = self._look_at(pos)
        if look is None:
            return None, None
        level = level_at(self.track, pos, look.get("brightness")) if self.track else None
        return self.fixture.look_call(look, level, transition=0)

    async def _run_command(self, cmd: Command, pos: float) -> None:
        late = pos - cmd.t
        if cmd.kind == "peak" and late > STALE_ACCENT_S:
            self.skipped_hits.add(cmd.ref)
            self.runner.counts["accents_skipped"] += 1
            return
        if cmd.kind == "return" and cmd.ref in self.skipped_hits:
            return
        if cmd.kind == "level":
            nxt = next((c for c in self.commands[self.index :] if c.kind == "level"), None)
            if nxt is not None and nxt.t <= pos:
                return  # overtaken by the next step
        wait = self.last_sent + self.profile.interval - self.runner.time.now()
        if wait > EPS:
            if cmd.kind == "peak":
                self.skipped_hits.add(cmd.ref)
                self.runner.counts["accents_skipped"] += 1
                return
            await self.runner.time.sleep(wait)
            if self.runner.done:
                return
        service, data = self._call(cmd)
        if service is None:
            return
        await self._send(service, data)
        if cmd.kind == "cue":
            late = self.now() - cmd.t
            if late > LATE_LIGHT_S:
                self.runner.report_late(self, cmd.ref, cmd.t, late, None)

    def _call(self, cmd: Command) -> tuple[str | None, dict[str, Any] | None]:
        fx = self.fixture
        if cmd.kind == "cue":
            look = self.lane["cues"][cmd.ref]["look"]
            level = level_at(self.track, cmd.t, look.get("brightness")) if self.track else None
            return fx.look_call(look, level)
        if cmd.kind == "level":
            look = self._look_at(cmd.t)
            if look is None or look["type"] == "off":
                return None, None  # a dark light stays dark
            return fx.level_call(cmd.ref["level"], cmd.ref["fade"])
        hit: Hit = cmd.ref
        base = self._base(hit.t)
        peak = 100.0 * max(hit.intensity, 0.1) if hit.kind == "flash" else base + hit.intensity * (100.0 - base)
        fall = 0.0 if hit.kind == "flash" else PULSE_FALL_S
        calls = fx.flash_calls(max(peak, base), self._base(cmd.t) if cmd.kind == "return" else base, fall)
        return calls[0] if cmd.kind == "peak" else calls[1]

    async def _send(self, service: str | None, data: dict[str, Any] | None) -> None:
        if service is None or data is None:
            return
        self.last_sent = self.runner.time.now()
        try:
            await self.fixture.call(service, data)
            self.answers.append(self.runner.time.now() - self.last_sent)
        except (HomeAssistantError, vol.Invalid) as err:
            # One refused command must not end the lane; it is reported in the show's status.
            self.runner.fixture_error(self, err)


# =============================================================================== manager
class ShowManager:
    """Starts and stops shows; one show per media player, one show per fixture."""

    def __init__(self, hass: HomeAssistant, store: ShowStore, time_source: TimeSource = REAL_TIME) -> None:
        self.hass = hass
        self.left_in_pause: Callable[[ShowRunner, LaneWorker], None] = lambda *_: None  # autoshow.py: a curtain left a show whose song was paused
        self.expects_live: Callable[[str, Track], bool] = lambda *_: False  # listening.py: whether a player's new song is going to be drawn while it plays
        self.store = store
        self.time = time_source
        self.runners: dict[str, ShowRunner] = {}
        self.clicks: dict[str, Any] = {}  # media player → calibrate.ClickSession
        self.testing: str | None = None  # the media player that plays the light test (light_test.py). No other show starts meanwhile
        # media player → when the first second of its song was heard, if the sound says it, and the analysis that it was compared with
        self.began: dict[str, tuple[float, Measured | None]] = {}
        self.unlike: set[str] = set()  # media players whose song sounds unlike its analysis
        self.lighting: Lighting | None = None  # the lighting mode and the lamps of the room (docs/adr/033)
        self.watch: SyncWatch | None = None  # what the page Sync knows about the shows (docs/adr/030)

    def status(self) -> list[dict[str, Any]]:
        return [r.snapshot_status() for r in self.runners.values()]

    def ended(self, runner: ShowRunner) -> None:
        self.runners.pop(runner.id, None)

    @callback
    def note(self, player: str, kind: str, text: str, level: str | None = None) -> None:
        """Something happened that can put lights and music out of step."""
        if self.watch is not None:
            self.watch.note(player, kind, text, level)

    # ------------------------------------------------------------- fixtures
    def _fixtures(self, ref: str) -> list[CurtainFixture | LightFixture]:
        if fixture_kind(ref, self.hass) == KIND_LIGHT:
            if self.hass.states.get(ref) is None:
                raise ServiceValidationError(f"{ref} does not exist")
            if curtain := curtain_lights(self.hass).get(ref):
                raise ServiceValidationError(f"{ref} belongs to the curtain {curtain.title}. Use the curtain instead.")
            return [LightFixture(self.hass, ref, self.store.fixture_settings(ref))]
        from . import resolve_engines  # noqa: PLC0415

        return [
            CurtainFixture(
                engine,
                self.store.fixture_settings(engine.address),
                brightness_packet=self.store.brightness_packet(engine.address),
            )
            for engine in resolve_engines(self.hass, ref)
        ]

    def resolve_fixtures(self, refs: list[str] | None) -> tuple[list[CurtainFixture | LightFixture], list[str]]:
        """The fixtures a draft is made for, and the refs that could not be found. None given: every curtain."""
        out: dict[str, CurtainFixture | LightFixture] = {}
        missing: list[str] = []
        for ref in refs or ["all"]:
            try:
                for fx in self._fixtures(ref):
                    out.setdefault(fx.id, fx)
            except ServiceValidationError as err:
                missing.append(f"{ref}: {err}")
        return list(out.values()), missing

    def _wanted(self, fixtures: list[str] | None) -> set[str] | None:
        if not fixtures:
            return None
        wanted: set[str] = set()
        for ref in fixtures:
            wanted |= {fx.id for fx in self._fixtures(ref)}
        return wanted

    def lanes(
        self, show: dict[str, Any], fixtures: list[str] | None = None
    ) -> tuple[list[tuple[dict[str, Any], CurtainFixture | LightFixture]], list[str]]:
        """Each lane with each of its fixtures, and what could not be found."""
        wanted = self._wanted(fixtures)
        out: list[tuple[dict[str, Any], CurtainFixture | LightFixture]] = []
        missing: list[str] = []
        seen: dict[str, str] = {}
        for lane in show["lanes"]:
            for ref in lane["fixtures"]:
                try:
                    found = self._fixtures(ref)
                except ServiceValidationError as err:
                    missing.append(f"{lane['name']}: {err}")
                    continue
                for fx in found:
                    if wanted is not None and fx.id not in wanted:
                        continue
                    if fx.id in seen and seen[fx.id] != lane["id"]:
                        raise ServiceValidationError(f"{fx.name} is in two lanes of {show['name']}; one fixture, one lane")
                    if fx.id in seen:
                        continue
                    seen[fx.id] = lane["id"]
                    out.append((lane, fx))
        return out, missing

    async def check(self, show: dict[str, Any]) -> list[dict[str, Any]]:
        """The budget checker's issues for a show, with the fixtures as they are now."""
        lanes, missing = self.lanes(show)
        by_lane: dict[str, list[FixtureProfile]] = {lane["id"]: [] for lane in show["lanes"]}
        for lane, fx in lanes:
            by_lane[lane["id"]].append(fx.profile())
        issues = [{"lane": None, "fixture": None, "t": None, "kind": "missing", "message": m} for m in missing]
        return issues + await check_show(self.hass, show, by_lane)

    # ---------------------------------------------------------------- play
    async def play(
        self, show_ref: str, player: str, *, fixtures: list[str] | None = None, start: str = "auto", trigger: str = "service"
    ) -> dict[str, Any]:
        """Play a saved show (by id or name)."""
        try:
            show = self.store.show(show_ref)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        return await self.start(show, player, fixtures=fixtures, start=start, trigger=trigger)

    @callback
    def song_began(self, player: str, heard: float | None, measured: Measured | None = None) -> None:
        """When the first second of the song that plays was heard (monotonic seconds), and the analysis if its sound was compared with that. None: a
        new song, or nobody knows it any more."""
        self.unlike.discard(player)
        if heard is None:
            self.began.pop(player, None)
        else:
            self.began[player] = (heard, measured)
        for runner in self.running_on(player):
            runner.song_began(heard, measured)

    @callback
    def song_unlike(self, player: str, unlike: bool) -> None:
        """Whether the song that plays sounds unlike its analysis, so its place in the song cannot be found."""
        if unlike:
            self.unlike.add(player)
            self.note(player, "unlike", "The sound doesn't match the analysis of this song. It may be another version of it.", "warn")
        else:
            self.unlike.discard(player)

    @callback
    def no_place(self, player: str, why: str) -> None:
        """The listener fails to say where in the song it is, so the lights keep the usual delay."""
        self.note(player, "unlike", f"The sound didn't show the position in the song, so the lights use the usual delay. {why}", "warn")

    def running_on(self, player: str) -> list[ShowRunner]:
        return [r for r in self.runners.values() if r.player == player and not r.done]

    async def start(
        self,
        show: dict[str, Any],
        player: str,
        *,
        fixtures: list[str] | None = None,
        start: str = "auto",
        trigger: str = "service",
        palette: list[str] | None = None,
    ) -> dict[str, Any]:
        """Play a show, saved or not (a draft, a fallback, the calibration show). `show` is validated.

        `palette`: the colours for the song's scene in it, if they are known already (ShowRunner.palette)."""
        state = player_state(self.hass, player)
        if state is None:
            raise ServiceValidationError(f"{player} does not exist")
        lanes, missing = self.lanes(show, fixtures)
        if not lanes:
            raise ServiceValidationError(f"None of the fixtures of {show['name']} is available" + (f": {'; '.join(missing)}" if missing else ""))
        track = Track.from_state(state)
        plays_it = state.state in ACTIVE and track_matches(show, track)
        mode = start
        if mode == "auto":
            mode = "follow" if plays_it else "play"
        if mode == "follow":
            if not plays_it:
                what = track.describe() if track and state.state in ACTIVE else "nothing"
                raise ServiceValidationError(f"{player} plays {what}, not the song of {show['name']}")
            if state.attributes.get("media_position") is None:
                raise ServiceValidationError(f"{player} does not report its position, so a show cannot follow it")
        else:
            if not show["song"]["uris"]:
                raise ServiceValidationError(
                    f"{show['name']} has no Music Assistant URI to start; start the song yourself and use start: follow"
                )
            if not self.hass.services.has_service("music_assistant", "play_media"):
                raise ServiceValidationError("Music Assistant is not set up; start the song yourself and use start: follow")
        ids = {fx.id for _lane, fx in lanes}
        issues = await self.check(show)
        runner = await self._launch(show, player, lanes, mode, trigger, palette=palette)
        return {
            "run": runner.id,
            "show": show["id"],
            "name": show["name"],
            "media_player": player,
            "mode": mode,
            "fixtures": sorted(ids),
            "missing": missing,
            "issues": issues,
        }

    async def start_pushed(
        self, show: dict[str, Any], source: str, clock: SongClock, lanes: list[tuple[dict[str, Any], CurtainFixture | LightFixture]]
    ) -> ShowRunner:
        """Play a show that follows the clock an app pushes; `source` names the app (docs/adr/010)."""
        return await self._launch(show, source, lanes, "follow" if clock.playing else "wait", "backdrop", clock)

    async def _launch(
        self,
        show: dict[str, Any],
        player: str,
        lanes: list[tuple[dict[str, Any], CurtainFixture | LightFixture]],
        mode: str,
        trigger: str,
        clock: SongClock | None = None,
        palette: list[str] | None = None,
    ) -> ShowRunner:
        """End what runs on the same player or fixtures and start the show."""
        ids = {fx.id for _lane, fx in lanes}
        track = Track.from_state(self.hass.states.get(player))
        live = next((r.live for r in self.running_on(player) if r.live is not None and track is not None and r.live.song == track.describe()), None)
        for other in list(self.runners.values()):
            if other.player == player or ids & {w.fixture.id for w in other.workers}:
                other.replaced = other.player == player
                await other.stop(f"{show['name']} started")
        runner = ShowRunner(
            self.hass, self, show, player, lanes, store=self.store, time_source=self.time, trigger=trigger, clock=clock,
            palette=palette,
        )
        if live is None and track is not None and self.expects_live(player, track):
            runner.live_due = self.time.now() + LIVE_ASKED_S
        runner.live = live  # a draft takes the place of the scene that the song began with, and its pictures go on
        self.runners[runner.id] = runner
        try:
            await runner.start(mode)
        except HomeAssistantError:
            self.runners.pop(runner.id, None)
            raise
        except Exception as err:
            self.runners.pop(runner.id, None)
            raise HomeAssistantError(f"Could not start {show['name']}: {err}") from err
        runner.note("show", f"Started: {show['name']}.")
        return runner

    async def stop(self, *, player: str | None = None, show: str | None = None) -> int:
        show_id = None
        if show:
            # A running draft is not in the store: match running shows by id or name first.
            running = [r.show["id"] for r in self.runners.values() if show in (r.show["id"], r.show["name"])]
            if running:
                show_id = running[0]
            else:
                try:
                    show_id = self.store.show(show)["id"]
                except ValueError as err:
                    raise ServiceValidationError(str(err)) from err
        chosen = [
            r for r in list(self.runners.values())
            if (player is None or r.player == player) and (show_id is None or r.show["id"] == show_id)
        ]
        for runner in chosen:
            await runner.stop("stopped")
        return len(chosen)

    async def shutdown(self) -> None:
        for runner in list(self.runners.values()):
            await runner.stop("Home Assistant is stopping")
        for session in self.clicks.values():
            session.stop()
        self.clicks.clear()

    # ------------------------------------------------------------ calibration
    def candidates(self) -> dict[str, list[dict[str, str]]]:
        """The lights a show can drive (curtains' own lights left out, those of their boards too) and Music Assistant's players.

        Only players of the Music Assistant integration (they carry `mass_player_type`): auto shows read the
        song from Music Assistant, and the click track goes through it. The same speaker also shows up once per
        other integration (Cast, LinkPlay, Android TV) and as Music Assistant's dashboard display, so listing
        every media player gave one speaker up to four times under one name (owner, 2026-12-12)."""
        lights, players = [], []
        boards = curtain_lights(self.hass)
        for state in self.hass.states.async_all(["light", "media_player"]):
            entry = {"entity_id": state.entity_id, "name": state.name}
            if state.domain == "media_player":
                if in_music_assistant(state):
                    players.append(entry)
            elif state.entity_id not in boards and fixture_kind(state.entity_id, self.hass) == KIND_LIGHT:
                lights.append(entry)
        names = Counter(e["name"].casefold() for e in players)
        for e in players:
            if names[e["name"].casefold()] > 1:
                e["name"] = f"{e['name']} ({e['entity_id']})"
        by_name = lambda e: e["name"].casefold()  # noqa: E731
        return {"lights": sorted(lights, key=by_name), "players": sorted(players, key=by_name)}

    async def flash_test(self, entity_id: str, seconds: float = 5.0) -> dict[str, Any]:
        """Flash a light the way show accents would, so the owner sees whether it keeps up.

        Flashes come at its accent rate: half its command budget (a flash is two
        commands), never above its flash cap. The light goes back to how it was."""
        if fixture_kind(entity_id, self.hass) != KIND_LIGHT:
            raise ServiceValidationError(f"{entity_id} is not a Home Assistant light (curtains have their own tests)")
        if self.hass.states.get(entity_id) is None:
            raise ServiceValidationError(f"{entity_id} does not exist")
        for runner in self.runners.values():
            if entity_id in {w.fixture.id for w in runner.workers}:
                raise ServiceValidationError(f"{entity_id} is used by the running show {runner.show['name']}. Stop the show first.")
        fixture = LightFixture(self.hass, entity_id, self.store.fixture_settings(entity_id))
        if fixture.relay:
            raise ServiceValidationError(f"{fixture.name} is switched by a relay, so shows don't flash it")
        profile = fixture.profile()
        rate = min(profile.strobe_max_hz, profile.budget / 2)
        period = 1.0 / rate
        calls = fixture.flash_calls(100.0, 0.0, 0.0)
        snapshot = LightSnapshot(self.hass, f"curtain_studio_test_{uuid4().hex[:10]}", [entity_id])
        await snapshot.take()
        answers: list[float] = []
        errors: list[str] = []
        flashes = 0
        start = self.time.now()
        try:
            while start + flashes * period < start + seconds - 1e-9 and len(errors) < 3:
                for i, (service, data) in enumerate(calls):
                    await self.time.sleep(start + flashes * period + i * period / 2 - self.time.now())
                    began = self.time.now()
                    try:
                        await fixture.call(service, data)
                    except (HomeAssistantError, vol.Invalid) as err:
                        errors.append(str(err))
                        continue
                    answers.append(self.time.now() - began)
                flashes += 1
        finally:
            took = self.time.now() - start
            await snapshot.restore()
        return {
            "entity_id": entity_id,
            "name": fixture.name,
            "budget": profile.budget,
            "flashes": flashes,
            "flashes_per_s": round(rate, 2),
            "commands": len(answers),
            "planned_s": round(flashes * period, 2),
            "took_s": round(took, 2),
            "slowest_answer_s": round(max(answers), 3) if answers else None,
            "errors": errors,
        }

