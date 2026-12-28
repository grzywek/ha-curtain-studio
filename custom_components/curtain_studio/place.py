"""Where a song from the Spotify app is, by its sound (docs/adr/031).

The app reports a position, and the speaker plays it later: 1.9 s after one song, 3.4 s after a skip, something else with every crossfade. For a
song that was analysed, the listener compares the last seconds of its sound with the song's measurements and says which place of the song they are:
``POST <address>/place?from=<seconds>&to=<seconds>&near=<seconds>`` on its clock, with the song's `bands.npy` as the body. The answer is JSON:

- ``heard_at``: when the first of that sound was heard, on its clock
- ``position``: which second of the song that was
- ``score``: how well it fits, from 0 to 1
- ``rival``: how well the best other place within 5 s fits

`Keeper` decides when to ask and which answers to believe. `capture.PlayerCapture` asks, and `ShowManager.song_began` moves the shows.
"""

from __future__ import annotations

import bisect
import io
import statistics
import zipfile
from dataclasses import dataclass
from typing import NamedTuple

BANDS = "bands.npy"
MAX_BANDS = 2_000_000  # bytes, as the listener takes them: a song of 15 minutes has 0.54 MB
SHORT_S, LONG_S = 3.0, 6.0  # of sound to ask for: little right after a change, more for a steady song
SURE, CLEAR = 0.9, 0.05  # the score a place needs, and how much better than the next one it has to be
SAME_S = 0.02  # places are found to within 18 ms
OFTEN_S, SELDOM_S = 0.5, 10.0  # how often to ask while the place is not known, and afterwards
SETTLED_S = 8.0  # this long after a change, the sound may still be that of the place before
UNLIKE_S = 45.0  # after this long without any place, the sound is not that of the recording
LEARNS = 8  # songs whose delay is remembered
LEAST_LEARNED = 3


class Place(NamedTuple):
    """A listener's answer, in our own monotonic seconds."""

    zero: float  # when the song's first second was heard, or would have been
    score: float
    rival: float

    @property
    def sure(self) -> bool:
        return self.score >= SURE and self.rival <= self.score - CLEAR


class Measured(NamedTuple):
    """What a place needs of a song's analysis."""

    bands: bytes  # bands.npy
    bars: list[float]  # when its bars start
    beat: float  # how long a beat lasts, 0 if nobody knows


@dataclass
class Keeper:
    """Keeps one song where it is heard. Times are monotonic seconds."""

    changed: float  # when the song started, or somebody moved it
    zero: float | None = None
    doubt: float | None = None  # another place that was heard once
    asked: int = 0
    unsure: bool = True  # no place since the last change

    def again(self, now: float) -> None:
        """Somebody moved the song, or it goes on after a pause: what was known is no longer true."""
        self.changed, self.zero, self.doubt, self.unsure = now, None, None, True

    def wait(self, now: float) -> float:
        return OFTEN_S if self.zero is None or self.doubt is not None or now - self.changed < SETTLED_S else SELDOM_S

    def piece(self, now: float) -> float:
        """How many seconds of sound to ask for. In quiet or even music three are not always enough, so every other question is for more."""
        self.asked += 1
        steady = self.zero is not None and self.doubt is None and now - self.changed >= SETTLED_S
        return LONG_S if steady or (self.asked % 2 == 0 and now - self.changed > SETTLED_S) else SHORT_S

    def take(self, place: Place) -> float | None:
        """An answer. Returns when the song's first second was heard, if that is news."""
        if not place.sure:
            return None
        self.unsure = False
        if self.zero is None:
            self.zero = place.zero
            return self.zero
        if abs(place.zero - self.zero) <= SAME_S:
            self.doubt = None
            return None
        if self.doubt is not None and abs(place.zero - self.doubt) <= SAME_S:
            self.zero, self.doubt = place.zero, None
            return self.zero
        self.doubt = place.zero  # one answer that says otherwise moves nothing
        return None

    def unlike(self, now: float) -> bool:
        """Whether the song sounds unlike its analysis, for so long that it must be another version."""
        return self.unsure and now - self.changed > UNLIKE_S


def bands_of(copy: bytes) -> bytes | None:
    """`bands.npy` out of the copy of a song's measurements (measurements.py). None: it is not there, or the copy is broken."""
    try:
        with zipfile.ZipFile(io.BytesIO(copy)) as file:
            with file.open(BANDS) as part:
                found = part.read(MAX_BANDS + 1)
    except (KeyError, OSError, EOFError, ValueError, NotImplementedError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile):
        return None
    return found if found.startswith(b"\x93NUMPY") and len(found) <= MAX_BANDS else None


def shift(own: list[float], measured: Measured) -> float:
    """How much later the bars of a show are than the same bars in the song's analysis, in seconds.

    A choreography may come from another recording of the song than its analysis, and count from another moment. Bars that are a whole number of
    beats away are the same recording with another beat called the first, so that is no shift. 0 also when the two do not fit each other."""
    bars = measured.bars
    if len(own) < 4 or len(bars) < 4:
        return 0.0
    off = []
    for t in own:
        k = bisect.bisect_left(bars, t)
        off.append(min((t - b for b in bars[max(0, k - 1) : k + 1]), key=abs))
    middle = statistics.median(off)
    if statistics.median(abs(x - middle) for x in off) > 2 * SAME_S:
        return 0.0
    if measured.beat > 0 and (beats := round(middle / measured.beat)) and abs(middle - beats * measured.beat) <= 2 * SAME_S:
        middle -= beats * measured.beat
    return middle if abs(middle) > SAME_S else 0.0
