"""The curtain's pictures in the three lighting modes (docs/adr/033).

A lights file can bring pictures of its own for a mode. Where it has none, or a song has no lights file, this module makes them:

- **Calm**: the same colours in the same places, but every place takes about a second to change, and the whole picture gives CALM_SHARE of its light.
  Flashes and hard edges in time dissolve.
- **Normal**: the pictures as they are.
- **Party**: a choreography stays as it was designed. A song's scene, which has no beats of its own in its brightness, swells with every beat.

Whole songs are changed with large integers, 16 bits for each value of a picture: that takes microseconds for a picture, and Home Assistant has no numpy.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from typing import NamedTuple

from .choreography import FPS, PICTURE_BYTES
from .lights_file import CALM, NORMAL, PARTY, ModeLight, between

CALM_SHARE = 11 / 16  # `soften` multiplies by 11 and divides by 256 for its 16 pictures
CALM_S = 0.8  # how slowly a scene's places change in calm
CHANGE_S = 1.0  # from one mode's pictures to those of another
LOW, LOWEST = 0.5, 0.15  # a scene's light between two beats in party, at Darkness 0 and at 100
FALL_S = 0.35  # how fast it falls after a beat
LEAST_GAP_S = 0.34  # at most three swells a second (WCAG 2.3.1)

_WINDOW = 16  # pictures


class Setting(NamedTuple):
    """What a curtain needs to know of the mode that is on: the owner's settings for it, too (docs/adr/034)."""

    mode: str = NORMAL
    darkness: int = 0  # 0 to 100
    share: float = 1.0  # of the curtain's light


def _wide(picture: bytes) -> int:
    """A picture's bytes with room for calculations: 16 bits for each."""
    spread = bytearray(2 * len(picture))
    spread[::2] = picture
    return int.from_bytes(spread, "little")


def _narrow(value: int, size: int) -> bytes:
    """The upper byte of each of the 16 bits: the value divided by 256."""
    return value.to_bytes(2 * size, "little")[1::2]


def soften(pictures: bytes) -> bytes:
    """A choreography for calm: each picture is the mean of about a second around it, with CALM_SHARE of the light. For an executor."""
    count = len(pictures) // PICTURE_BYTES
    if not count:
        return b""
    wide = [_wide(pictures[n * PICTURE_BYTES : (n + 1) * PICTURE_BYTES]) for n in range(count)]
    half, last, out = _WINDOW // 2, count - 1, []
    total = sum(wide[min(max(n, 0), last)] for n in range(-half, half))
    for n in range(count):
        out.append(_narrow(total * 11, PICTURE_BYTES))
        total += wide[min(n + half, last)] - wide[max(n - half, 0)]
    return b"".join(out)


def mixed(a: bytes, b: bytes, share: float) -> bytes:
    """`share` of picture b, the rest of picture a."""
    part = min(256, max(0, round(256 * share)))
    return _narrow(_wide(a) * (256 - part) + _wide(b) * part, len(a)) if 0 < part < 256 else b if part else a


def own_pictures(mode: ModeLight, count: int) -> bytes:
    """A mode's own pictures for the curtain, as many as the choreography has: FPS a second. For an executor."""
    out = []
    for n in range(count):
        first, second, share = between(n / FPS, mode.curtain_fps, mode.picture_count)
        one, two = (mode.pictures[k * PICTURE_BYTES : (k + 1) * PICTURE_BYTES] for k in (first, second))
        out.append(mixed(bytes(one), bytes(two), share))
    return b"".join(out)


def changed(old: bytes, new: bytes, at: float) -> bytes:
    """The new pictures, which take over from the old ones within CHANGE_S from picture `at` on. Until then, the old ones stay."""
    count = min(len(old), len(new)) // PICTURE_BYTES
    first = min(max(0, int(at)), count)
    steps = min(round(CHANGE_S * FPS), count - first)
    way = [
        mixed(*(pictures[(first + k) * PICTURE_BYTES : (first + k + 1) * PICTURE_BYTES] for pictures in (old, new)), (k + 1) / (steps + 1)) for k in range(steps)
    ]
    return b"".join((old[: first * PICTURE_BYTES], *way, new[(first + steps) * PICTURE_BYTES :]))


class Mood:
    """The lighting mode for pictures that are drawn while the song plays: a song's scene, the colours of an album."""

    def __init__(self) -> None:
        self._slow: list[float] = []  # each value as it has become slowly
        self._calm = self._party = 0.0  # how much of each mode the picture has now
        self._at: float | None = None

    @property
    def lasts(self) -> bool:
        """Whether something of calm or party is still in the picture."""
        return bool(self._calm or self._party)

    def picture(self, frame: Sequence[int], now: float, mode: str, beats: Sequence[float] = (), at: float = 0.0, dark: float = 0.0) -> Sequence[int]:
        """The frame in this mode. `now`: monotonic seconds. `beats` and `at`: the song's beats, and where in the song the picture is for. `dark`: the
        setting Darkness, from 0 to 100."""
        gone = CHANGE_S if self._at is None else max(0.0, now - self._at)
        self._at = now
        self._calm = _towards(self._calm, mode == CALM, gone)
        self._party = _towards(self._party, mode == PARTY, gone)
        if not self._calm and not self._party:
            self._slow = []
            return frame
        if self._calm:
            if len(self._slow) != len(frame):
                self._slow = list(frame)
            take = min(1.0, gone / CALM_S)
            self._slow = [s + (v - s) * take for s, v in zip(self._slow, frame, strict=True)]
            if self._calm < 1:
                frame = [int(v + (s * CALM_SHARE - v) * self._calm) for s, v in zip(self._slow, frame, strict=True)]
            else:
                frame = [int(s * CALM_SHARE) for s in self._slow]
        if self._party and (swell := 1 - self._party * (1 - _swell(beats, at, LOW + (LOWEST - LOW) * dark / 100))) < 0.995:
            frame = [int(v * swell) for v in frame]
        return frame


def _towards(share: float, on: bool, gone: float) -> float:
    return min(1.0, share + gone / CHANGE_S) if on else max(0.0, share - gone / CHANGE_S)


def _swell(beats: Sequence[float], at: float, low: float = LOW) -> float:
    """How much of its light a scene gives in party: all of it on a beat, then less, down to `low`. All of it when no beats are known."""
    n = bisect.bisect_right(beats, at) - 1
    if n < 0:
        return 1.0
    if n and beats[n] - beats[n - 1] < LEAST_GAP_S and n % 2:
        n -= 1  # a fast song swells on every second beat
    since = at - beats[n]
    return 1.0 if since > 4 else low + (1 - low) * max(0.0, 1 - since / FALL_S)


__all__ = ["CALM", "NORMAL", "PARTY", "Mood", "Setting", "changed", "mixed", "own_pictures", "soften"]
