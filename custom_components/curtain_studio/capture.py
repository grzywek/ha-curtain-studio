"""Song captures: the relay's audio, beats and palette for a whole song (docs/plans/custom-shows-2026-12-13.md, *Pipeline*).

While an auto-show player plays a song through Music Assistant, a RelaySession (milkdrop.py) stays connected to
the MilkDrop Visualizer relay for that player. A SongCapture records the song from its first frame to its end:

- Relay timestamps become Curtain Studio's monotonic time through the session's clock sync, and song positions
  through a MediaClock on the player, as ``ma.relay_song_beats`` does. The first sample's position is ``start_s``.
- The sample rate comes from the frame timestamps: every waveform frame holds 1024 samples. It must be one of
  ALLOWED_RATES within 1 %; otherwise the capture is dropped with the measured rate.
- A capture counts only when it starts within START_LIMIT_S of the song's start and reaches within END_LIMIT_S of
  its end. A pause continues it: frames that arrive while the clock is paused wait for the resume, and the first
  frame after it decides where the audio goes on (audio the relay sent ahead but nobody heard is cut). A seek, or
  a jump of more than GAP_LIMIT_S between the audio and the song position, drops it with the reason. A shorter
  hole in the relay's frames while the song played on is filled with silence, so every later sample keeps its
  song position.
- Nothing is recorded unless a worker called within the last 7 days (WorkerQueue.recording). A song that already
  has a dossier, waits for the worker, or used its attempts is not captured (WorkerQueue.blocked).

A song from a live source (the Spotify app) comes from the listener after its end, if the player has one (`recording.py`, docs/adr/024).

A complete capture becomes a WorkerQueue job with the song and the lyrics from Music Assistant (``ma.fetch_song``),
the relay's beats as song positions, the palette, and the album cover, which a designer of choreographies sees. Time is read only through the TimeSource.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .choreography import same_recording
from .clock import REAL_TIME, RESUMED_S, MediaClock, TimeSource, Track
from .cover import CoverMissing, player_cover
from .dossier import dossier_key
from .ma import MusicAssistantMissing, fetch_song, parse_uri
from .milkdrop import FATAL, WAVE_SAMPLES, RelayBeat, RelaySession
from .place import LEARNS, LEAST_LEARNED, SHORT_S, Keeper, Measured
from .recording import (
    CHANGES,
    LEAST_QUIET_S,
    LOOKS_S,
    SEARCH_S,
    SHIFT_LIMIT_S,
    WIDTH,
    Edge,
    LiveSong,
    Sound,
    Stretch,
    break_off,
    delay_from,
    silences,
    song_from,
    went_on,
)
from .worker_api import NO_WORKER, WorkerQueue

_LOGGER = logging.getLogger(__name__)

LIVE_NOT_RECORDED = (
    "Music Assistant doesn't pass on the sound of songs from the Spotify app, so you need a listener to record them. "
    "Set one up under “Follow songs you play for the first time”, or start this song in Music Assistant."
)
LENGTH_S = 1.0  # a live source names a song this much before it gives its length (0.25 s, seen on 2026-12-28)
AFTER_S = 1.0  # past the end of a song, before the listener is asked for it

ALLOWED_RATES = (22050, 24000, 32000, 44100, 48000, 88200, 96000)
RATE_TOLERANCE = 0.01
RATE_FRAMES = 32  # frames measured before the rate is known (about 0.7 s at 44.1 kHz)
START_LIMIT_S = 2.0
# A piece of sound from before the song was heard can fit a later bar that sounds like its first ones. Then the song would have begun before it was reported,
# and a speaker only ever plays later. On 2026-12-31, two songs with even beginnings were 7.5 s and 3.6 s ahead for some seconds because of that.
EARLIEST_S = 0.5
# After a pause, the report itself comes late. A song that is chosen during one may also begin without its first second (2027-01-01).
EARLIEST_RESUMED_S = RESUMED_S + EARLIEST_S
NO_PLACE_S = 15.0  # the listener fails for so long to say where in the song it is, before the diary mentions it
END_LIMIT_S = 2.0
GAP_LIMIT_S = 1.0
HOLE_MIN_S = 0.005  # a frame later than this counts as a hole in the relay's frames
MAX_SONG_S = 900  # 15 minutes: at 96 kHz the audio is 86 MB in memory
PREROLL_S = 5.0  # frames kept from before a song is reported, for its first seconds
MAX_FAILED = 200  # songs whose failed recording is remembered
MAX_HELD = 2000  # frames kept while the clock is paused or the clocks are not synced yet
SILENCE = 0x80
PALETTE_FIELDS = ("primary", "accent", "on_dark", "background_light", "on_light", "background_dark")

LINES = {
    "idle": "Not recording.",
    "recording": "Recording the song for the worker…",
    "queued": "Recorded; waiting for the worker.",
    "dropped": "This play was not recorded.",
    "skipped": "This song is not recorded.",
}


# ------------------------------------------------------------------- the rate
def measure_rate(stamps_us: list[int]) -> float | None:
    """Samples per second from consecutive frame timestamps (µs), ignoring pauses and holes."""
    diffs = [b - a for a, b in zip(stamps_us, stamps_us[1:], strict=False) if b > a]
    if not diffs:
        return None
    median = statistics.median(diffs)
    steady = [d for d in diffs if abs(d - median) <= 0.2 * median]
    return WAVE_SAMPLES * len(steady) * 1_000_000 / sum(steady)


def snap_rate(measured: float | None) -> int | None:
    """The allowed rate within RATE_TOLERANCE of `measured`, or None."""
    if not measured:
        return None
    best = min(ALLOWED_RATES, key=lambda r: abs(r - measured))
    return best if abs(best - measured) <= RATE_TOLERANCE * best else None


def rate_reason(measured: float | None) -> str:
    if not measured:
        return "The relay's frames carry no usable timestamps, so the sample rate is unknown."
    rates = ", ".join(str(r) for r in ALLOWED_RATES)
    return f"The relay's frames come at {measured:.0f} Hz, which is not a sample rate Curtain Studio accepts ({rates} Hz, within 1 %)."


def palette_from(payload: Any) -> dict[str, Any]:
    """The relay's album-art palette in the dossier's form: lower-case hex colours, most important first."""
    colours: list[str] = []
    for name in PALETTE_FIELDS:
        rgb = payload.get(name) if isinstance(payload, dict) else None
        if not isinstance(rgb, list | tuple) or len(rgb) != 3 or not all(isinstance(v, int | float) for v in rgb):
            continue
        colour = "#" + "".join(f"{max(0, min(255, int(v))):02x}" for v in rgb)
        if colour not in colours:
            colours.append(colour)
    return {"colours": colours[:12], "source": "relay" if colours else "none"}


# --------------------------------------------------------------- one song
@dataclass
class CaptureResult:
    samples: bytes
    sample_rate: int
    start_s: float
    relay_beats: list[dict[str, Any]]
    holes: int
    filled_s: float
    trimmed_s: float


@dataclass
class SongCapture:
    """The audio and beats of one song on one player, placed on the song's timeline."""

    clock: Any  # MediaClock: position(t) and playing
    duration: float | None
    name: str | None = None
    audio: bytearray = field(default_factory=bytearray)
    rate: int | None = None
    start_s: float | None = None
    dropped: str | None = None
    ended: bool = False
    info: dict[str, Any] | None = None
    info_error: str | None = None
    info_task: asyncio.Task | None = None
    cover: bytes | None = None
    skipped: str | None = None
    reported: bool = False
    track: Track | None = None
    holes: int = 0
    filled_s: float = 0.0
    trimmed_s: float = 0.0
    _stamps: list[int] = field(default_factory=list)
    _pending: list[tuple[float, int, bytes]] = field(default_factory=list)  # placed once the rate is known
    _held: list[tuple[float, int, bytes]] = field(default_factory=list)  # while the clock is paused
    _held_beats: list[tuple[float, bool]] = field(default_factory=list)
    _prev: tuple[float, int] | None = None
    _resumed: bool = False
    _beats: dict[int, tuple[float, bool]] = field(default_factory=dict)

    def drop(self, reason: str) -> None:
        if self.dropped is None:
            self.dropped = reason
            self.audio = bytearray()
            self._pending.clear()
            self._held.clear()

    # ---------------------------------------------------------------- input
    def add_wave(self, local_t: float, server_us: int, samples: bytes) -> None:
        if self.dropped or self.ended:
            return
        if not self.clock.playing:
            self._held = [*self._held[-(MAX_HELD - 1):], (local_t, server_us, samples)]
            return
        self._wave(local_t, server_us, samples)

    def add_beat(self, local_t: float, downbeat: bool) -> None:
        if self.dropped:
            return
        if not self.clock.playing:
            self._held_beats = [*self._held_beats[-(MAX_HELD - 1):], (local_t, downbeat)]
            return
        pos = self.clock.position(local_t)
        if pos < 0 or (self.duration is not None and pos > self.duration):
            return
        key = round(pos * 20)  # a beat sent again (after a resume) replaces the one within 50 ms
        for near in (key - 1, key, key + 1):
            self._beats.pop(near, None)
        self._beats[key] = (pos, downbeat)

    def resumed(self) -> None:
        """The clock plays again: place what waited, starting where the player resumed."""
        self._resumed = True
        held, self._held = self._held, []
        for frame in held:
            self._wave(*frame)
        beats, self._held_beats = self._held_beats, []
        for beat in beats:
            self.add_beat(*beat)

    # ------------------------------------------------------------ placement
    def _wave(self, local_t: float, server_us: int, samples: bytes) -> None:
        if self.dropped or self.ended:
            return
        pos = self.clock.position(local_t)
        frame_s = WAVE_SAMPLES / (self.rate or 44100)
        if pos + frame_s <= 0.5 / (self.rate or 44100):
            return  # the song before (half a sample of tolerance for float rounding)
        if self.duration is not None and pos >= self.duration:
            self.ended = True  # past the end: the next song, still on this song's clock
            return
        if self.start_s is None:
            self.start_s = max(0.0, pos)
            if self.start_s > START_LIMIT_S:
                self.drop(f"The capture started {self.start_s:.1f} s into the song; it must start within the first {START_LIMIT_S:g} s.")
                return
        self._stamps.append(server_us)
        if self.rate is None:
            self._pending.append((pos, server_us, samples))
            if len(self._pending) >= RATE_FRAMES:
                self._settle_rate()
            return
        self._place(pos, server_us, samples)

    def _settle_rate(self) -> None:
        measured = measure_rate(self._stamps)
        rate = snap_rate(measured)
        if rate is None:
            self.drop(rate_reason(measured))
            return
        self.rate = rate
        pending, self._pending = self._pending, []
        for frame in pending:
            self._place(*frame)

    def _fill(self, seconds: float) -> None:
        if seconds > GAP_LIMIT_S:
            self.drop(f"The relay's audio has a gap of {seconds:.1f} s at {self.start_s + len(self.audio) / self.rate:.1f} s.")
            return
        self.audio += bytes([SILENCE]) * round(seconds * self.rate)
        self.holes += 1
        self.filled_s += seconds

    def _place(self, pos: float, server_us: int, samples: bytes) -> None:
        if self.dropped:
            return
        rate = self.rate
        frame_s = WAVE_SAMPLES / rate
        if not self.audio and self._prev is None and pos < self.start_s:
            skip = round((self.start_s - pos) * rate)  # the song's first frame starts a moment before 0
            samples, pos = samples[skip:], self.start_s
        expected = self.start_s + len(self.audio) / rate
        if self._resumed:
            self._resumed = False
            if pos < expected - frame_s / 2:
                keep = max(0, round((pos - self.start_s) * rate))
                self.trimmed_s += (len(self.audio) - keep) / rate
                del self.audio[keep:]
            elif pos > expected + frame_s / 2:
                self._fill(pos - expected)
        elif self._prev is not None:
            prev_pos, prev_us = self._prev
            missing = (server_us - prev_us) / 1_000_000 - frame_s
            if missing > HOLE_MIN_S and pos - prev_pos > frame_s + missing / 2:
                self._fill(missing)  # the song played on while frames were lost
        if self.dropped:
            return
        expected = self.start_s + len(self.audio) / rate
        error = pos - expected
        if error > GAP_LIMIT_S:
            self.drop(f"The song jumped ahead by {error:.1f} s at {expected:.1f} s: a seek, or a gap in the relay's audio.")
            return
        if error < -GAP_LIMIT_S:
            self.drop(f"The song jumped back by {-error:.1f} s at {expected:.1f} s: a seek.")
            return
        self.audio += samples
        self._prev = (pos, server_us)
        if len(self.audio) > (MAX_SONG_S + 10) * rate:
            self.drop(f"The song is longer than {MAX_SONG_S // 60} minutes, the most Curtain Studio captures.")

    # ---------------------------------------------------------------- end
    def finish(self) -> CaptureResult | None:
        """The capture, when it is complete; otherwise None and `dropped` says why."""
        if self.dropped:
            return None
        if self.start_s is None:
            self.drop("No audio arrived from the MilkDrop Visualizer relay during the song.")
            return None
        if self.rate is None:
            self._settle_rate()
            if self.dropped:
                return None
        final = snap_rate(measure_rate(self._stamps))
        if final != self.rate:
            self.drop(f"The relay's sample rate changed during the song ({self.rate} Hz, then {rate_reason(measure_rate(self._stamps))}).")
            return None
        if not self.duration:
            self.drop("Neither Home Assistant nor Music Assistant gives the song's duration, so its end cannot be checked.")
            return None
        end = self.start_s + len(self.audio) / self.rate
        if end < self.duration - END_LIMIT_S:
            self.drop(f"The capture ends {end:.1f} s into the song, which lasts {self.duration:.0f} s; it must reach within {END_LIMIT_S:g} s of the end.")
            return None
        del self.audio[max(0, round((self.duration - self.start_s) * self.rate)):]
        beats = [{"t": round(pos, 4), "downbeat": down} for pos, down in sorted(self._beats.values())]
        return CaptureResult(bytes(self.audio), self.rate, self.start_s, beats, self.holes, round(self.filled_s, 3), round(self.trimmed_s, 3))


class QueueSong:
    """A song of Music Assistant's queue while its place is followed by its sound: what `PlayerCapture._keep_place` needs of it."""

    def __init__(self, clock: MediaClock, now: float, delay: float) -> None:
        """`delay`: how much later than reported this player is heard, as its owner has set it. It is only the first guess."""
        self.clock, self.started, self.delay = clock, now, delay
        self.keeper = Keeper(now)
        self.stretches = [Stretch(clock.zero)]
        self.began: float | None = None
        self.resumed = False  # it went on after a pause

    @property
    def track(self) -> Track | None:
        return self.clock.track

    @property
    def reported_zero(self) -> float:
        return self.clock.zero

    @property
    def paused(self) -> bool:
        return not self.clock.playing

    @property
    def usual(self) -> float:
        return self.delay


# ------------------------------------------------------------- one player
class PlayerCapture:
    """One player's relay session and the song it is capturing; the session's sink."""

    def __init__(self, manager: CaptureManager, player: str) -> None:
        self.manager = manager
        self.hass = manager.hass
        self.player = player
        self.session: Any = None
        self.song: SongCapture | None = None
        self.live: LiveSong | None = None  # the song of a live source; then there is no `song`
        self._last_live: LiveSong | None = None  # the same after its end, until the next one
        self.queued: QueueSong | None = None  # the song of the queue whose place is followed by its sound
        self._unsub_queued: Callable[[], None] | None = None
        self._keeping: asyncio.Task | None = None  # follows the live song or the queue's by its sound
        self._moved = asyncio.Event()  # somebody has moved that song
        self.learned: deque[float] = deque(maxlen=LEARNS)  # how much later than reported the last analysed songs were heard
        self.changes: dict[float, list[Edge]] = {}  # by when a change of live songs was reported: the silences after it, in seconds after it
        self.palette: Any = None
        self._unsub: Callable[[], None] | None = None
        self._clock: MediaClock | None = None
        self._unsynced: deque[tuple[int, bytes]] = deque(maxlen=MAX_HELD)
        self._preroll: deque[tuple[float, int, bytes]] = deque()
        self._beats: deque[tuple[float, float, bool]] = deque(maxlen=MAX_HELD)  # (received, local, downbeat)
        self.status: dict[str, Any] = {}
        self._set("idle", None)

    # ------------------------------------------------------------- status
    @callback
    def _set(self, state: str, song: str | None, *, line: str | None = None, details: list[str] | None = None) -> None:
        self.status = {
            "state": state,
            "song": song,
            "line": line or LINES[state],
            "details": [d for d in details or [] if d][:8],
            "relay": getattr(self.session, "status", None),
            "at": dt_util.utcnow().isoformat(),
        }

    def _report_drop(self, song: SongCapture | LiveSong, name: str | None) -> None:
        if song.reported or not song.dropped:
            return
        song.reported = True
        if song.skipped:
            self._set("skipped", name, line=song.skipped)
        else:
            self._set("dropped", name, details=[song.dropped, "The song is recorded again the next time it plays."])
            self.manager.lost(song)
            _LOGGER.info("Curtain Studio: no capture of %s on %s: %s", name, self.player, song.dropped)

    # ---------------------------------------------------------------- sink
    @callback
    def relay_wave(self, server_us: int, samples: bytes) -> None:
        local = self.session.local(server_us) if self.session is not None else None
        if local is None:
            self._unsynced.append((server_us, samples))
            return
        while self._unsynced:
            us, data = self._unsynced.popleft()
            self._frame(self.session.local(us), us, data)
        self._frame(local, server_us, samples)

    def _frame(self, local: float, server_us: int, samples: bytes) -> None:
        self._preroll.append((local, server_us, samples))
        while self._preroll and self._preroll[0][0] < local - PREROLL_S:
            self._preroll.popleft()
        song = self.song
        if song is None:
            return
        song.add_wave(local, server_us, samples)
        self._report_drop(song, song.name)
        if song.ended:
            self.finish_song()

    @callback
    def relay_beat(self, beat: RelayBeat) -> None:
        local = self.session.local(beat.server_us) if self.session is not None else None
        if local is None:
            return
        self._beats.append((self.manager.time.now(), local, beat.downbeat))
        if self.song is not None:
            self.song.add_beat(local, beat.downbeat)

    @callback
    def relay_message(self, kind: str, payload: Any) -> None:
        if kind == "color":
            self.palette = payload

    @callback
    def relay_state(self, state: str, message: str) -> None:
        if state in FATAL and self.song is not None:
            self.song.drop(message)
            self._report_drop(self.song, self.song.name)
        elif self.status.get("state") in ("idle", "skipped") and state in FATAL:
            self._set(self.status["state"], self.status.get("song"), line=self.status["line"], details=[message])
        self.status["relay"] = state

    # --------------------------------------------------------------- songs
    @callback
    def song_started(self, track: Track) -> None:
        self.finish_song()
        name = track.describe()
        if track.source:
            self._live_started(track, name)
            return
        self._follow_queue()
        parsed = parse_uri(track.content_id)
        if parsed is None or parsed[1] != "track":
            self._set("skipped", name, line="Only Music Assistant tracks are recorded.")
            return
        if not self.manager.queue.recording():
            self._set("skipped", name, line=NO_WORKER)
            return
        if track.duration and track.duration > MAX_SONG_S:
            self._set("skipped", name, line=f"Songs longer than {MAX_SONG_S // 60} minutes are not recorded.")
            return
        if self.session is None or not self.session.running:
            self.session = self.manager.relay_factory(self.hass, self.player, self, time_source=self.manager.time)
            self.session.start()
        clock = MediaClock(self.hass, self.player, self.manager.time)
        clock.start()
        song = SongCapture(clock, track.duration, name, track=track)
        self._clock, self.song = clock, song
        self._unsub = clock.add_listener(lambda kind: self._clock_event(song, kind))
        self._set("recording", name)
        for local, us, data in list(self._preroll):
            song.add_wave(local, us, data)
        since = self.manager.time.now() - PREROLL_S
        for received, local, downbeat in list(self._beats):
            if received >= since:
                song.add_beat(local, downbeat)
        song.info_task = self.manager.spawn(self._fetch(song))
        self._report_drop(song, name)

    @callback
    def _follow_queue(self) -> None:
        """The place in a song of the queue comes from its sound too, if this player has a listener (docs/adr/031)."""
        self.manager.song_began(self.player, None)  # what the sound said belongs to the song before
        ears = self.manager.ears
        if ears is None or not ears.has(self.player):
            return
        clock = MediaClock(self.hass, self.player, self.manager.time)
        clock.start()
        song = self.queued = QueueSong(clock, self.manager.time.now(), self.manager.store.player_offset(self.player))
        self._unsub_queued = clock.add_listener(lambda kind: self._queue_event(song, kind))
        self._keeping = self.manager.spawn(self._keep_place(song))

    @callback
    def _queue_event(self, song: QueueSong, kind: str) -> None:
        if song is not self.queued:
            return
        if kind in ("track", "gone"):
            self._leave_queue()  # the next song is announced by `song_started`
        elif kind in ("resume", "seek"):  # what is heard from now on is another place
            now = self.manager.time.now()
            song.keeper.again(now)
            song.began = None
            if kind == "resume":
                song.resumed = True
                song.stretches.append(Stretch(now))
            self._moved.set()
            self.manager.song_began(self.player, None)

    @callback
    def _leave_queue(self) -> None:
        song, self.queued = self.queued, None
        if song is None:
            return
        if self._keeping is not None:
            self._keeping.cancel()
            self._keeping = None
        if self._unsub_queued is not None:
            self._unsub_queued()
            self._unsub_queued = None
        song.clock.stop()

    @callback
    def _live_started(self, track: Track, name: str) -> None:
        ears = self.manager.ears
        if ears is None or not ears.has(self.player):
            self._set("skipped", name, line=LIVE_NOT_RECORDED)
            return
        clock = MediaClock(self.hass, self.player, self.manager.time)
        clock.start()
        before, now = self._last_live, self.manager.time.now()
        after = before is not None and before.ended is not None and now - before.ended < SEARCH_S
        song = LiveSong(clock, track, name, now)
        after = after and not song.dropped  # else it is the same song, which goes on after a pause close to its end
        song.follows = after and before.whole
        song.old_length = before is not None and before.track.duration == track.duration
        if after:
            before.change = song.zero
        self._clock, self.live, self._last_live = clock, song, song
        self._unsub = clock.add_listener(lambda kind: self._live_event(song, kind))
        self.manager.song_began(self.player, None)
        if not song.follows:
            self.manager.spawn(self._find_start(song))
        self._keeping = self.manager.spawn(self._keep_place(song))
        # The lights follow the sound of every song, also of one that is not recorded.
        if not self.manager.queue.recording():
            song.skipped = NO_WORKER
        elif track.duration and track.duration > MAX_SONG_S:
            song.skipped = f"Songs longer than {MAX_SONG_S // 60} minutes are not recorded."
        if song.skipped:
            song.drop(song.skipped)
        else:
            self._set("recording", name)
            song.info_task = self.manager.spawn(self._fetch(song))
        self._report_drop(song, name)

    def _is_on(self, song: LiveSong | QueueSong, stretches: int) -> bool:
        return song in (self.live, self.queued) and not song.paused and len(song.stretches) == stretches

    async def _find_start(self, song: LiveSong) -> None:
        """Somebody chose this song. The one before breaks off when it is heard, and only the sound says when that is."""
        for wait in LOOKS_S:
            await self.manager.time.sleep(song.zero + wait - self.manager.time.now())
            if not self._is_on(song, 1):
                return
            try:
                samples, rate, first_at = await self.manager.ears.sound(self.player, song.zero, self.manager.time.now())
            except ValueError:
                continue  # it is asked again, and _take tells of a listener that has nothing
            cut = await self.hass.async_add_executor_job(break_off, samples, rate, first_at, song.zero, song.zero + SEARCH_S)
            if cut is not None:
                self._began(song, 1, cut)
                return

    async def _find_again(self, song: LiveSong) -> None:
        """The song goes on after a pause. The speaker's sound starts anew, a little before the place where the song was paused."""
        stretches = len(song.stretches)
        before = song.began if song.began is not None else song.zero + self.manager.store.usual_delay(self.player)
        for wait in LOOKS_S:
            if not self._is_on(song, stretches):
                return
            now = self.manager.time.now()
            try:
                sound = await self.manager.ears.sound(self.player, song.stretches[-1].since, now)
            except ValueError:
                sound = None
            if sound is not None and (began := went_on(song, stretches - 1, sound, before, now)) is not None:
                self._began(song, stretches, began)
                return
            await self.manager.time.sleep(wait / 2)

    def _began(self, song: LiveSong, stretches: int, heard: float) -> None:
        if self._is_on(song, stretches) and song.keeper.zero is None:  # the place that the song's own sound says is the better one
            song.began = heard
            self.manager.song_began(self.player, heard)

    async def _keep_place(self, song: LiveSong | QueueSong) -> None:
        """A song that was analysed is followed by its sound, from its first seconds to its end (place.py)."""
        ears, time, keeper = self.manager.ears, self.manager.time, song.keeper
        measured, unlike, silent_since, told = None, False, None, False
        while True:  # until finish_song ends it
            self._moved.clear()
            await time.wait([self._moved], keeper.wait(time.now()))
            if measured is None and ears.finds_places(self.player):
                measured = await self.manager.measured(song.clock.track)  # not song.track: its length may still be that of the song before
            now = time.now()
            if measured is None:
                if now - song.started > LOOKS_S[-1]:
                    if ears.finds_places(self.player) and self.manager.is_analysed(song.clock.track):
                        self.manager.no_place(self.player, "The measurements of this song are missing.")
                    return
                continue
            stretches, changed = len(song.stretches), keeper.changed
            since = max(now - keeper.piece(now), song.stretches[-1].since)
            if song.paused or now - since < SHORT_S - 0.01:
                continue
            queued = isinstance(song, QueueSong)
            usual = song.usual if queued else self.manager.store.usual_delay(self.player)
            zero = song.reported_zero + usual if keeper.zero is None else keeper.zero
            try:
                place = await ears.place(self.player, measured.bands, since, now, since - zero)
            except ValueError as err:
                _LOGGER.debug("Curtain Studio: %s", err)
                silent_since = silent_since or now
                if not told and now - silent_since > NO_PLACE_S:
                    told = True
                    self.manager.no_place(self.player, str(err))
                continue
            silent_since = None
            if not self._is_on(song, stretches) or keeper.changed != changed:
                continue  # somebody moved the song while the listener was looking
            earliest = song.reported_zero - (EARLIEST_RESUMED_S if song.resumed else EARLIEST_S) + (min(0.0, usual) if queued else 0.0)
            if place is not None and keeper.believes(place, earliest, now) and (heard := keeper.take(place)) is not None:
                if not queued:
                    self._learn(song, heard)
                song.began = heard
                self.manager.song_began(self.player, heard, measured)
            if unlike != keeper.unlike(time.now()):
                unlike = not unlike
                self.manager.song_unlike(self.player, unlike)

    def _learn(self, song: LiveSong, heard: float) -> None:
        """How much later than reported this player plays the songs that follow another one: the best guess for songs without an analysis, and
        for the first seconds of all others."""
        if not song.follows or song.learned:
            return
        song.learned = True
        self.learned.append(heard - song.zero)
        if len(self.learned) >= LEAST_LEARNED:
            self.manager.spawn(self.manager.store.keep_measured_delay(self.player, statistics.median(self.learned)))

    @callback
    def _live_event(self, song: LiveSong, kind: str) -> None:
        if song is not self.live:
            return
        paused, now = song.paused, song.clock.paused_at if kind == "pause" else self.manager.time.now()
        if kind == "resume" or (kind == "seek" and abs(song.clock.jumped) > SHIFT_LIMIT_S):
            song.keeper.again(now)
            self._moved.set()
            if kind == "seek":
                song.began = None
                self.manager.song_began(self.player, None)
        if song.happened(kind, now):
            track = song.clock.track
            self.finish_song()
            if kind not in ("track", "gone", "pause"):
                self._live_started(track, track.describe())  # the same song from its start again: nobody else tells of it
            return
        self._report_drop(song, song.name)
        if paused and not song.paused:
            self.manager.spawn(self._find_again(song))

    async def _take(self, song: LiveSong) -> None:
        """A song of a live source is over: its sound comes from the listener, and becomes a job."""
        if song.info_task is not None and not song.info_task.done():
            await asyncio.wait([song.info_task])
        if song.dropped:
            self._not_taken(song)
            return
        # The change to the next song is heard later than it is reported, and a silence there says how much later.
        await self.manager.time.sleep(max(0.0, song.ended + SEARCH_S + AFTER_S - self.manager.time.now()))
        sounds: list[Sound | None] = []
        why = ""
        for since, until in song.ranges():
            try:
                sounds.append(await self.manager.ears.sound(self.player, since, until))
            except ValueError as err:
                sounds.append(None)  # song_from decides whether the song can do without it
                why = str(err)
        await self._measure(song, [s for s in sounds if s is not None])
        try:
            own, rate, missing = await self.hass.async_add_executor_job(song_from, song, sounds, self.manager.store.usual_delay(self.player))
        except ValueError as err:
            song.drop(why or str(err))
            self._not_taken(song)
            return
        await self._queue(song, own, rate, missing, [], None, WIDTH)

    async def _measure(self, song: LiveSong, sounds: list[Sound]) -> None:
        """How much later than reported the songs are heard, from the silences where one of them ended and the next one began."""
        if len(self.learned) >= LEAST_LEARNED:
            return  # their own sound has said it
        for change, by_itself in ((song.zero, song.follows), (song.change, True)):
            for samples, rate, first_at in sounds if change is not None and by_itself else ():
                # Otherwise the listener came in later, and nobody knows what was before, or it is the sound of another time.
                if first_at < change + LEAST_QUIET_S and change + SEARCH_S <= first_at + len(samples) / WIDTH / rate + AFTER_S:
                    found = await self.hass.async_add_executor_job(silences, samples, rate, first_at, change, change + SEARCH_S)
                    self.changes[change] = [(a - change, b - change) for a, b in found]
        self.changes = {k: self.changes[k] for k in sorted(self.changes)[-CHANGES:]}
        if (delay := delay_from(self.changes.values())) is not None:
            await self.manager.store.keep_measured_delay(self.player, delay)

    def _not_taken(self, song: LiveSong) -> None:
        self.manager.lost(song)
        _LOGGER.info("Curtain Studio: no recording of %s on %s: %s", song.name, self.player, song.dropped)
        if self.live is None and self.song is None:
            song.reported = False
            self._report_drop(song, song.name)

    async def _fetch(self, song: SongCapture | LiveSong) -> None:
        if isinstance(song, LiveSong) and song.old_length:
            await self.manager.time.sleep(LENGTH_S)
        try:
            song.info = await fetch_song(self.hass, self.player, lookup_lyrics=True)
        except MusicAssistantMissing as err:
            song.info_error = str(err)
            song.drop(f"Music Assistant could not say which song plays: {err}")
            self._report_drop(song, song.name)
            return
        blocked = self.manager.queue.blocked(dossier_key(song.info["song"]["uris"]))
        if blocked:
            song.skipped = blocked
            song.drop(blocked)
            self._report_drop(song, song.name)
            return
        if not song.duration or isinstance(song, LiveSong):  # a live source counts only the time until the next song starts
            song.duration = song.info["song"]["duration"] or song.duration
        try:
            cover = await player_cover(self.hass, self.player)
        except CoverMissing as err:
            _LOGGER.info("Curtain Studio: no cover for %s: %s", song.name, err)
        except Exception as err:  # noqa: BLE001 - whatever the player's integration raises; the song is recorded without it
            _LOGGER.warning("Curtain Studio could not read the cover of %s: %s", song.name, err)
        else:
            if song in (self.song, self.live):  # otherwise it is the next song's
                song.cover = cover

    @callback
    def _clock_event(self, song: SongCapture, kind: str) -> None:
        if song is not self.song:
            return
        if kind == "resume":
            song.resumed()
            self._report_drop(song, song.name)
        elif kind in ("track", "gone"):
            self.finish_song()

    @callback
    def finish_song(self) -> None:
        self._leave_queue()
        song, self.song = self.song, None
        live, self.live = self.live, None
        if song is None and live is None:
            return
        if self._keeping is not None:
            self._keeping.cancel()
            self._keeping = None
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._clock is not None:
            self._clock.stop()
            self._clock = None
        if live is not None:
            live.end(self.manager.time.now())
            self.manager.spawn(self._take(live))
        if song is not None:
            self.manager.spawn(self._finalize(song))

    async def _finalize(self, song: SongCapture) -> None:
        name = song.name
        if song.info_task is not None and not song.info_task.done():
            await asyncio.wait([song.info_task])
        result = song.finish()
        current = self.song is None and self.live is None  # a newer song's status is not overwritten
        if result is None:
            if current:
                song.reported = False
                self._report_drop(song, name)
            return
        notes = []
        if result.holes:
            notes.append(f"{result.holes} short holes in the relay's audio ({result.filled_s:.2f} s) were filled with silence.")
        if result.trimmed_s:
            notes.append(f"{result.trimmed_s:.2f} s the relay sent before a pause was never heard and was cut.")
        await self._queue(song, result.samples, result.sample_rate, result.start_s, result.relay_beats, self.palette, 1, notes)

    async def _queue(self, song: SongCapture | LiveSong, samples: bytes, rate: int, start_s: float, beats: list[dict[str, Any]], palette: Any,
                     width: int, notes: list[str] | None = None) -> None:
        """A complete recording becomes the worker's job, unless the song needs none by now."""
        info = song.info
        blocked = self.manager.queue.blocked(dossier_key(info["song"]["uris"])) if info else song.info_error
        if blocked:
            if self.song is None and self.live is None:
                self._set("skipped", song.name, line=blocked)
            return
        job = await self.manager.queue.add_job(
            song={**info["song"], "duration": info["song"]["duration"] or song.duration},
            lyrics=info["lyrics"],
            samples=samples,
            sample_rate=rate,
            start_s=start_s,
            relay_beats=beats,
            palette=palette_from(palette),
            cover=song.cover,
            width=width,
        )
        self.manager.failed.pop(song.name, None)
        _LOGGER.info("Curtain Studio: captured %s on %s (%d Hz, %.1f s from %.2f s); job %s. %s", song.name, self.player,
                     rate, len(samples) / width / rate, start_s, job["job_id"], " ".join(notes or []))
        if self.song is None and self.live is None:
            self._set("queued", song.name, details=notes)

    async def stop(self) -> None:
        self.finish_song()
        session, self.session = self.session, None
        if session is not None:
            await session.stop()
        self._preroll.clear()
        self._unsynced.clear()
        self._beats.clear()


# ------------------------------------------------------------------ manager
async def _nothing_measured(_track: Track | None) -> None:
    return None


class CaptureManager:
    """Captures for the auto-show players; autoshow.AutoShows tells it which players and when songs start."""

    def __init__(
        self,
        hass: HomeAssistant,
        queue: WorkerQueue,
        time_source: TimeSource = REAL_TIME,
        relay_factory: Callable[..., Any] = RelaySession,
        store: Any = None,
    ) -> None:
        self.hass = hass
        self.queue = queue
        self.time = time_source
        self.relay_factory = relay_factory
        self.store = store  # showmodel.ShowStore: the delays of the players
        self.ears: Any = None  # listening.LiveBeats: the players' listeners
        self.song_began: Callable[..., None] = lambda *_: None  # runner.ShowManager.song_began
        self.song_unlike: Callable[[str, bool], None] = lambda *_: None  # and song_unlike
        self.no_place: Callable[[str, str], None] = lambda *_: None  # and no_place
        self.measured: Callable[[Track | None], Awaitable[Measured | None]] = _nothing_measured  # the analysis of a song (__init__.py)
        self.is_analysed: Callable[[Track | None], bool] = lambda _track: False  # the same place: whether there is one, also without its measurements
        self.players: dict[str, PlayerCapture] = {}
        self.failed: dict[str, tuple[Track, str]] = {}  # the songs whose last recording failed, by name, and why
        self._tasks: set[asyncio.Task] = set()

    def lost(self, song: SongCapture | LiveSong) -> None:
        """The recording of a song failed. The list of songs says so: on 2026-12-30, three that had played from start to end only waited there "for you to
        play the song"."""
        if song.skipped or song.track is None:
            return
        self.failed.pop(song.name, None)
        self.failed[song.name] = song.track, song.dropped
        while len(self.failed) > MAX_FAILED:
            del self.failed[next(iter(self.failed))]

    def is_recording(self, song: dict[str, Any]) -> bool:
        """Whether a song is being recorded now."""
        now = [s for pc in self.players.values() if (s := pc.live or pc.song) is not None and not s.dropped and s.track is not None]
        return any(same_recording(song, s.track) for s in now)

    def why_not(self, song: dict[str, Any]) -> str | None:
        """Why the last recording of a song failed, or None if it did not."""
        return next((why for track, why in reversed(self.failed.values()) if same_recording(song, track)), None)

    def spawn(self, coro) -> asyncio.Task:
        task = self.hass.async_create_background_task(coro, name="curtain_studio capture")
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error("Curtain Studio: a song capture failed", exc_info=task.exception())

    async def drain(self) -> None:
        """Wait for the work in flight (finishing captures, stopping sessions)."""
        while self._tasks:
            await asyncio.wait(list(self._tasks))

    @callback
    def follow(self, players: tuple[str, ...] | list[str]) -> None:
        for gone in set(self.players) - set(players):
            self.spawn(self.players.pop(gone).stop())
        for player in players:
            self.players.setdefault(player, PlayerCapture(self, player))

    @callback
    def song_started(self, player: str, track: Track) -> None:
        self.players.setdefault(player, PlayerCapture(self, player)).song_started(track)

    @callback
    def goes_on(self, player: str, track: Track) -> None:
        """The song that was told of last still plays, or plays again. A pause in its last seconds has ended it here, and with that nobody followed its
        sound any more (2026-12-29)."""
        pc = self.players.get(player)
        if pc is not None and track.source and pc.live is None and self.ears is not None and self.ears.has(player):
            pc.song_started(track)

    @callback
    def player_idle(self, player: str) -> None:
        pc = self.players.get(player)
        if pc is not None:
            pc.finish_song()
            if pc.session is not None:
                session, pc.session = pc.session, None
                self.spawn(session.stop())

    async def shutdown(self) -> None:
        for pc in list(self.players.values()):
            await pc.stop()
        await self.drain()

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {p: dict(pc.status) for p, pc in self.players.items()}
