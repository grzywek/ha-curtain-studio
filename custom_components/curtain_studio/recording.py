"""Songs from a live source such as the Spotify app, recorded through the listener for the analysis worker (docs/adr/024).

Music Assistant passes on the sound of a live source to nobody but the speakers. The listener (listening.py) is one of them and keeps what
it heard. When a song was heard from its start to its end, `capture.PlayerCapture` takes its sound from there.

Where does the song begin in that sound? The source reports position 0, and the song is heard some time later: the delay of docs/adr/022.
Most songs have a moment of complete silence between them, and the change from one to the next is somewhere in it. `delay_from` finds the
delay that fits the silences of the last songs. The recording starts there, and the shows use the same delay unless the owner has set one.
So the owner has nothing to tap for songs of a live source. The very first recordings wait until enough songs have shown the delay.
"""

from __future__ import annotations

import asyncio
from array import array
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .clock import Track

START_LIMIT_S = 5.0  # how much of a song's start may be missing: the listener's speaker joins a moment after the music starts
END_LIMIT_S = 2.0
SHIFT_LIMIT_S = 1.0  # a report that moves the song further is a seek
SETTLE_S = 3.0  # right after the change of songs, a report may still correct the position
SEARCH_S = 4.0  # a song is heard at most this long after its position 0 was reported
QUIET = 3  # of 32768: complete silence, with room for dither
LEAST_QUIET_S = 0.02
SILENT = 3  # the same for whole seconds
MOST_SILENT = 0.2  # of a song
CHANGES = 8  # changes of songs remembered
LEAST_CHANGES = 3  # that must agree on the delay
LATE_REPORT_S = 0.03  # reports come a little early or late
NEAR_S = 0.15
MOST_WAITING = 3  # recordings that wait for the delay, in memory
WIDTH = 2  # bytes per sample

Edge = tuple[float, float]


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


@dataclass
class LiveSong:
    """A song of a live source, from its start to its end."""

    clock: Any  # MediaClock
    track: Track
    name: str
    started: float  # monotonic, as everything here
    duration: float | None = None
    zero: float = 0.0  # when the source reported position 0
    ended: float | None = None
    change: float | None = None  # when the source reported position 0 of the next song
    dropped: str | None = None
    skipped: str | None = None
    reported: bool = False
    info: dict[str, Any] | None = None
    info_error: str | None = None
    info_task: asyncio.Task | None = field(default=None, repr=False)
    cover: bytes | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.duration = self.track.duration
        self.zero = self.clock.zero
        if self.started - self.zero > START_LIMIT_S:
            self.drop("The song was already playing.")

    def drop(self, reason: str) -> None:
        self.dropped = self.dropped or reason

    def _over(self, now: float) -> bool:
        """Whether the song has played to its end by now."""
        return bool(self.duration) and now - self.zero >= self.duration - END_LIMIT_S

    def happened(self, kind: str, now: float) -> bool:
        """The clock changed (clock.SongClock). True: this song is over, one way or another."""
        if self.ended is not None:
            return True
        if kind in ("track", "gone") or (kind == "pause" and self._over(now)):
            return self.end(now)
        if kind == "pause":
            self.drop("The song was paused.")
        elif kind in ("seek", "glide", "resume"):
            moved = self.clock.zero - self.zero
            if abs(moved) > SHIFT_LIMIT_S and now - self.started > SETTLE_S:
                if self._over(now) and moved > 0:
                    return self.end(now)  # the same song starts again
                self.drop("Someone skipped within the song.")
            self.zero = self.clock.zero
        return False

    def end(self, now: float) -> bool:
        if self.ended is None:
            self.ended = now
            if not self.duration:
                self.drop("The Spotify app gives no length for this song, so its end can't be checked.")
            elif not self._over(now):
                self.drop(f"The song ended {self.duration - (now - self.zero):.0f} s early.")
        return True


def song_from(song: LiveSong, samples: bytes, rate: int, first_at: float, delay: float) -> tuple[bytes, float]:
    """The song's own sound, and how many seconds of its start are missing. Raises ValueError with the reason when too much is missing."""
    start = song.zero + delay
    for a, b in silences(samples, rate, first_at, song.zero, song.zero + SEARCH_S):
        if a - NEAR_S <= start <= b + NEAR_S:
            start = min(max(start, a), b)  # the reports come a little early or late
            break
    have = first_at + len(samples) / WIDTH / rate
    missing = max(0.0, first_at - start)
    if missing > START_LIMIT_S:
        raise ValueError(f"The listener missed the first {missing:.0f} s of the song.")
    if have < start + song.duration - END_LIMIT_S:
        raise ValueError(f"The listener heard only {max(0.0, have - start):.0f} s of this {song.duration:.0f} s song.")
    a = max(0, round((start - first_at) * rate))
    b = min(len(samples) // WIDTH, round((start + song.duration - first_at) * rate))
    own = samples[a * WIDTH : b * WIDTH]
    if (share := silent_share(own, rate)) > MOST_SILENT:
        raise ValueError(f"{share:.0%} of the song was silent. The Spotify app sends silence at volume 0.")
    return own, missing
