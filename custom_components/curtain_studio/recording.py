"""Songs from a live source such as the Spotify app, recorded through the listener for the analysis worker (docs/adr/024).

Music Assistant passes on the sound of a live source to nobody but the speakers. The listener (listening.py) is one of them and keeps what
it heard. When a song was heard from its start to its end, `capture.PlayerCapture` takes its sound from there.

Where does the song begin in that sound? The source reports position 0, and the song is heard some time later: the delay of docs/adr/022.
- After a song that played to its end, that delay is always the same. Without a crossfade, there is a moment of complete silence between the
  songs, and `delay_from` finds the delay that fits the silences of the last ones. With a crossfade there is none, and the usual delay holds.
- After a song that was skipped, the next one comes 1 to 3.5 s after the report. The old song breaks off there, which `break_off` finds.

Songs are recorded as people listen to them (owner, 2026-12-27):
- With a crossfade, the last seconds of a song have the next one in them. They fade out in the recording.
- A pause leaves a hole: the speaker throws away what it had not played yet. The sound after the pause is put where it belongs, and the hole
  stays silent.

The sound of a song that was analysed says itself where in the song it is (place.py). What is described here is for the others.
"""

from __future__ import annotations

import asyncio
from array import array
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .clock import LONGEST_FADE_S, Track
from .place import Keeper

START_LIMIT_S = 10.0  # how much of a song's start may be missing: the listener's speaker joins a moment after the music starts
END_LIMIT_S = LONGEST_FADE_S + 2.0  # how much of its end: a crossfade takes up to 12 s of it
HOLES_LIMIT_S = 10.0  # how much may be missing after its pauses
SHIFT_LIMIT_S = 1.0  # a report that moves the song further is a seek
AFTER_PAUSE_S = 1.5  # the same after a pause, which leaves the position less certain
SETTLE_S = 3.0  # right after the change of songs, a report may still correct the position
SEARCH_S = 5.0  # a song is heard at most this long after its position 0 was reported
USUAL_DELAY_S = 1.93  # how much later than reported a song of a live source is heard, until it is measured (docs/adr/024)
LINGERS_S = 0.3  # the speaker plays on for so long after a pause
AGAIN_S = 0.6  # after a pause, a song goes on this much before the position it was paused at
LOOKS_S = (2.5, 3.5, 4.5, SEARCH_S + 0.5)  # after the report of a new song: when to look for its start
QUIET = 3  # of 32768: complete silence, with room for dither
LEAST_QUIET_S = 0.02
SILENT = 3  # the same for whole seconds
MOST_SILENT = 0.2  # of a song
CHANGES = 8  # changes of songs remembered
LEAST_CHANGES = 3  # that must agree on the delay
LATE_REPORT_S = 0.03  # reports come a little early or late
NEAR_S = 0.15
BEFORE_S, LOUD = 0.1, 100  # a song that breaks off was at least this loud (of 32768) just before
ROUNDED_S = 2.0  # a length in whole seconds, and what a service calls the same recording
SOFT_S = 0.01  # edges of a hole fade for so long: a click would look like a drum to the analysis
WIDTH = 2  # bytes per sample

Edge = tuple[float, float]
Sound = tuple[bytes, int, float]  # samples, their rate and when the first one was heard


def silences(samples: bytes, rate: int, first_at: float, since: float, until: float) -> list[Edge]:
    """The complete silences between two times, each with its start and end. `first_at` is the time of the first sample."""
    a = max(0, round((since - first_at) * rate))
    b = min(len(samples) // WIDTH, round((until - first_at) * rate))
    found, start = [], None
    for i, x in enumerate(array("h", samples[a * WIDTH : max(a, b) * WIDTH])):
        if -QUIET <= x <= QUIET:
            if start is None:
                start = i
        elif start is not None:
            found.append((start, i))
            start = None
    if start is not None:
        found.append((start, b - a))
    return [(first_at + (a + x) / rate, first_at + (a + y) / rate) for x, y in found if y - x >= LEAST_QUIET_S * rate]


def delay_from(changes: Iterable[list[Edge]]) -> float | None:
    """How much later than reported the songs are heard, from the silences around the last changes of songs (seconds after the reported one).
    None: too few of them agree. A song may start with silence of its own, so of the delays that fit equally many songs it takes the one at
    which a song begins: at least one of them starts at once."""
    changes = [c for c in changes if c]
    fits = {
        end: sum(any(a - LATE_REPORT_S <= end <= b + LATE_REPORT_S for a, b in one) for one in changes)
        for one in changes
        for _, end in one
    }
    if not fits or (most := max(fits.values())) < max(LEAST_CHANGES, len(changes) * 0.6):
        return None
    return min(d for d, n in fits.items() if n == most)


def silent_share(samples: bytes, rate: int) -> float:
    """The share of whole seconds with nothing in them."""
    sound = array("h", samples)
    seconds = [sound[i : i + rate] for i in range(0, len(sound) - rate + 1, rate)]
    return sum(max(s) <= SILENT and min(s) >= -SILENT for s in seconds) / len(seconds) if seconds else 1.0


def break_off(samples: bytes, rate: int, first_at: float, since: float, until: float) -> float | None:
    """When the song before was cut off for one that somebody chose: loud music, and from one sample to the next complete silence. The new
    song's file begins there. On 2026-12-27, it was so at both skips that were looked at, and nowhere else in 15 minutes of music."""
    for a, _ in silences(samples, rate, first_at, since, until):
        end = round((a - first_at) * rate)
        before = array("h", samples[max(0, end - round(BEFORE_S * rate)) * WIDTH : end * WIDTH])
        last = before[-max(1, round(LEAST_QUIET_S * rate)) :]
        if before and sum(map(abs, last)) / len(last) >= LOUD:
            return a
    return None


@dataclass
class Stretch:
    """A part of a song that played without a pause."""

    since: float
    until: float | None = None  # when it was paused
    at: float = 0.0  # the position it was paused at, as the source reports it


@dataclass
class LiveSong:
    """A song of a live source, from its start to its end."""

    clock: Any  # MediaClock
    track: Track
    name: str
    started: float  # monotonic, as everything here
    follows: bool = False  # it started because the one before was over, and not because somebody chose it
    duration: float | None = None  # the whole recording's, which a crossfade cuts short
    zero: float = 0.0  # when the source reported position 0
    ended: float | None = None
    whole: bool = False  # it played to its end
    change: float | None = None  # when the source reported position 0 of the next song
    learned: bool = False  # its delay counts already
    resumed: bool = False  # it went on after a pause, or began during one
    old_length: bool = False  # the length may still be that of the song before
    began: float | None = None  # when position 0 was heard, if the sound of the song that still plays says so
    dropped: str | None = None
    skipped: str | None = None
    reported: bool = False
    info: dict[str, Any] | None = None
    info_error: str | None = None
    info_task: asyncio.Task | None = field(default=None, repr=False)
    cover: bytes | None = field(default=None, repr=False)
    stretches: list[Stretch] = field(default_factory=list)
    keeper: Keeper = field(init=False, repr=False)  # where the sound says it is

    def __post_init__(self) -> None:
        self.keeper = Keeper(self.started)
        self.duration = self.track.duration
        self.zero = self._now_zero = self.clock.zero
        self._latest = self.zero  # after a pause: the latest that position 0 can be, as if the music had gone on only now
        self.stretches.append(Stretch(self.zero))
        if self.started - self.zero > START_LIMIT_S:
            self.drop("The song was already playing.")

    def drop(self, reason: str) -> None:
        self.dropped = self.dropped or reason

    @property
    def reported_zero(self) -> float:
        """When the song was at 0 according to the last report, as if it had played without its pauses and jumps. `zero` is when it really was."""
        return self._now_zero

    @property
    def paused(self) -> bool:
        return self.stretches[-1].until is not None

    def position(self, now: float) -> float:
        return self.stretches[-1].at if self.paused else now - self._now_zero

    def _over(self, now: float) -> bool:
        """Whether the song has played to its end by now. A crossfade ends it early."""
        return bool(self.duration) and self.position(now) >= self.duration - END_LIMIT_S

    def happened(self, kind: str, now: float) -> bool:
        """The clock changed (clock.SongClock). True: this song is over, one way or another."""
        if self.ended is not None:
            return True
        if kind not in ("track", "gone") and (track := self.clock.track) is not None and track.duration != self.track.duration:
            self.track = track  # the source gives the length of a song a moment after its name
            if self.info is None:
                self.duration = track.duration
        if kind in ("track", "gone") or (kind == "pause" and self._over(now)):
            return self.end(now)
        if kind == "pause":
            if not self.paused:
                self.stretches[-1].at, self.stretches[-1].until = now - self._now_zero, now
        elif kind in ("seek", "glide", "resume"):
            self.resumed |= kind == "resume"
            limit = SHIFT_LIMIT_S if len(self.stretches) == 1 else AFTER_PAUSE_S
            if self.paused:
                # Home Assistant tells of the end of a pause up to 3 s late, and gives the position from before it as if nothing had happened.
                self._latest, limit = self._now_zero + now - self.stretches[-1].until, AFTER_PAUSE_S
                self.stretches.append(Stretch(self.stretches[-1].until + LINGERS_S))
            moved = self.clock.zero - self._now_zero
            ahead = self.clock.zero - max(self._now_zero, self._latest)
            if (moved < -limit or ahead > limit) and now - self.started > SETTLE_S:
                if self._over(now) and moved > self.duration / 2:
                    return self.end(now)  # the same song starts again
                self.drop("Someone skipped within the song.")
            self._now_zero = self.clock.zero
            if len(self.stretches) == 1:
                self.zero = self.clock.zero
        return False

    def end(self, now: float) -> bool:
        if self.ended is None:
            self.ended, self.whole = now, self._over(now)
            if not self.duration:
                self.drop("The Spotify app gives no length for this song, so its end can't be checked.")
            elif not self.whole:
                self.drop(f"The song ended {self.duration - self.position(now):.0f} s early.")
        return True

    def ranges(self) -> list[tuple[float, float]]:
        """The times to ask the listener for, one for each stretch."""
        last = self.ended + SEARCH_S
        return [(s.since, last if s.until is None or s is self.stretches[-1] else s.until + LINGERS_S) for s in self.stretches]


def went_on(song: LiveSong, stretch: int, sound: Sound, before: float, now: float | None = None) -> float | None:
    """When position 0 would have been heard, from the sound of a stretch after a pause. `before`: the same for the stretch before it, which
    holds if the speaker played on without a break. `now`: the song still plays. None: its sound has not come yet."""
    samples, rate, first_at = sound
    if now is not None and (len(samples) < WIDTH * rate / 2 or first_at + len(samples) / WIDTH / rate < now - 0.5):
        return None
    if first_at <= song.stretches[stretch].since + LEAST_QUIET_S:
        return before
    return first_at - max(0.0, song.stretches[stretch - 1].at - AGAIN_S)


def begins(song: LiveSong, sound: Sound, delay: float) -> float:
    """When the song's position 0 was heard, or would have been."""
    samples, rate, first_at = sound
    start, until = song.zero + delay, song.zero + SEARCH_S
    if not song.follows and (cut := break_off(samples, rate, first_at, song.zero, until)) is not None:
        return cut
    for a, b in silences(samples, rate, first_at, song.zero, until):
        if a - NEAR_S <= start <= b + NEAR_S:
            return min(max(start, a), b)  # the reports come a little early or late
    return start


def _fade(sound: array, a: int, b: int, *, out: bool) -> None:
    for i in range(max(0, a), min(b, len(sound))):
        sound[i] = int(sound[i] * ((b - i) if out else (i - a)) / (b - a))


def song_from(song: LiveSong, sounds: list[Sound | None], delay: float) -> tuple[bytes, int, float]:
    """The song's own sound from its first second that was heard to its end, the rate, and how many seconds of its start are missing.
    `sounds`: what the listener has of each stretch. Raises ValueError with the reason when too much is missing."""
    rate = next((s[1] for s in sounds if s), 0)
    if not rate:
        raise ValueError("The listener has no sound of this song.")
    own = array("h", bytes(round(song.duration * rate) * WIDTH))
    zero = song.zero + delay
    begin, filled, holes = None, 0, 0.0  # samples of the song: the first one there is, and the one after the last
    for n, sound in enumerate(sounds):
        if sound is None:
            continue
        samples, its_rate, first_at = sound
        if its_rate != rate:
            raise ValueError("The listener changed its sample rate during the song.")
        zero = begins(song, sound, delay) if n == 0 else went_on(song, n, sound, zero)
        at = round((first_at - zero) * rate)
        a = max(filled, at)
        part = array("h", samples)[a - at : a - at + max(0, len(own) - a)]
        if not part:
            continue
        if begin is None:
            begin = a
        elif a > filled:
            holes += (a - filled) / rate
            _fade(own, filled - round(SOFT_S * rate), filled, out=True)
            _fade(part, 0, round(SOFT_S * rate), out=False)
        own[a : a + len(part)] = part
        filled = a + len(part)
    if begin is None or begin > START_LIMIT_S * rate:
        raise ValueError(f"The listener missed the first {(begin or 0) / rate:.0f} s of the song." if begin else "The listener has no sound of this song.")
    if holes > HOLES_LIMIT_S:
        raise ValueError(f"{holes:.0f} s of the song were lost when it was paused.")
    # From here on, the next song is heard too.
    over = min(song.duration, (song.ended if song.change is None else song.change) + delay - zero)
    if over < song.duration - END_LIMIT_S:
        raise ValueError(f"The song ended {song.duration - over:.0f} s early.")
    if filled / rate < over - ROUNDED_S:
        raise ValueError(f"The listener heard only {filled / rate:.0f} s of this {song.duration:.0f} s song.")
    if over < song.duration - ROUNDED_S:
        _fade(own, round(over * rate), len(own), out=True)
    whole = own[begin:].tobytes()
    if (share := silent_share(whole, rate)) > MOST_SILENT:
        raise ValueError(f"{share:.0%} of the song was silent. The Spotify app sends silence at volume 0.")
    return whole, rate, begin / rate
