"""How the lamps follow the beat in party, and what is left of them while the room is dark (docs/adr/036).

The owner on 2026-12-30: "at times it feels as if the movements and colours of the strips changed at random, like a machine". The rules before this did:
they replaced standing light with movements that changed every 16 beats, whatever the song did. In six songs, the same refrain then looked different each
time, and up to 40 % of the flashes missed the beat. So nothing is invented here any more. There are two rules:

- **One pulse for everything** (`beaten`). What the design moves stays as it is. What it lets stand is brightest on each beat and falls until the next
  one, exactly as the curtain does (`darkness.pulsed`).
- **One gesture from the curtain** (`wave`). On each beat, light leaves the curtain and runs along every strip, away from it, until the next beat. A strip
  that the design lets stand for the whole song shows its own colours that way. While the room is dark, a short and weak wave is all that the strips do,
  in the colours that their side of the curtain has in this part of the song.

Everything is a function of the song's time. The values are the bytes of a lights file: the root of the light. `frontend/room_dark.js` does the same.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from .choreography import FPS, PICTURE_BYTES
from .lights_file import SPOT, Light, ModeLight

KEEPS = (6, 30)  # moments that a beat takes at least and at most
STANDS = 0.29  # a strip that keeps less of its light than this when standing light is taken away stands still
FALL_S = 0.35  # how fast the light falls after a beat
WEAKER = 0.7  # of its light is there on the beats that do not begin a bar
SLOW_BEAT_S = 1.2  # longer than any beat: here the beats stop for a while
LEAST_GAP_S = 0.34  # at most three pulses a second (WCAG 2.3.1)
LEAD = 0.1  # of its way a wave has behind it on the beat
TAIL, SMALL_TAIL = 0.8, 0.35  # of a strip is lit by a wave, and by one while the room is dark
WIDE = 7  # columns of the curtain that a strip continues
FAINT = 24  # a colour with less light than this is dark
UNKNOWN_BEAT_S = 1.0  # where nobody knows the beats
LOOKS = 24  # pictures of a part of the song that say which colours it has
SECOND = 0.15  # of a part's colour has its second one at least
STEPS = 16  # of brightness


class Run(NamedTuple):
    """How a strip lies to the curtain."""

    back: bool = False  # its last cell is the nearer end
    side: float = 0.5  # which part of the curtain it continues, from 0 at its left edge to 1


def run_of(way: Sequence[float], side: Sequence[float]) -> Run:
    """From a lamp's settings: how far its first and last cell are from the curtain, and beside which part of it."""
    back = way[1] < way[0] - 0.1
    return Run(back, side[1 if back else 0])


def _whole(value: float) -> int:
    """The nearest whole number, as JavaScript rounds it."""
    return math.floor(value + 0.5)


_DIMMED = [bytes(_whole(value * step / STEPS) for value in range(256)) for step in range(STEPS + 1)]


# ------------------------------------------------------------------ the beat
def pulse_beats(beats: Sequence[float]) -> list[float]:
    """The beats that pulse: in a fast song, every second one."""
    return [beat for n, beat in enumerate(beats) if not (n % 2 and beat - beats[n - 1] < LEAST_GAP_S)]


def level(since: float, gap: float, strong: bool, low: float) -> float:
    """How much of its light standing light has `since` seconds after a beat, in light. `gap`: until the next beat. `low`: how far it falls."""
    share = low + ((1.0 if strong else WEAKER) - low) * max(0.0, 1 - since / FALL_S)
    if gap > SLOW_BEAT_S:  # nobody knows a beat for a while: the light comes back
        share = max(share, low + (1 - low) * min(1.0, max(0.0, since - FALL_S)))
    return share


class Beats:
    """Where the moments of a song are between its beats."""

    def __init__(self, beats: Sequence[float], bars: Sequence[float]) -> None:
        self.marks = pulse_beats(beats)
        self.strong = {_whole(bar * 1000) for bar in bars}

    def at(self, t: float) -> tuple[int, float, float]:
        """The number of the last beat, the seconds since then and until the next one from there. Where nobody knows the beats, there is one a second."""
        k = bisect.bisect_right(self.marks, t) - 1
        if k < 0:
            return -1 - int((self.marks[0] - t) / UNKNOWN_BEAT_S) if self.marks else int(t / UNKNOWN_BEAT_S), t % UNKNOWN_BEAT_S, UNKNOWN_BEAT_S
        since, gap = t - self.marks[k], self.marks[k + 1] - self.marks[k] if k + 1 < len(self.marks) else UNKNOWN_BEAT_S
        if since >= gap or gap > SLOW_BEAT_S and since >= UNKNOWN_BEAT_S:
            return k + 100_000 + int(since / UNKNOWN_BEAT_S), since % UNKNOWN_BEAT_S, UNKNOWN_BEAT_S
        return k, since, min(gap, UNKNOWN_BEAT_S) if gap > SLOW_BEAT_S else gap

    def starts_bar(self, k: int) -> bool:
        return not self.strong or not 0 <= k < len(self.marks) or _whole(self.marks[k] * 1000) in self.strong

    def usual(self, t: float) -> float:
        """How long a beat is around second `t`."""
        k = min(max(bisect.bisect_right(self.marks, t), 1), len(self.marks) - 1)
        return min(1.0, max(0.25, self.marks[k] - self.marks[k - 1])) if len(self.marks) > 1 else 0.5


def _less(moments: Sequence[bytes], beat: int, shares: Sequence[float]) -> list[bytes]:
    """Each moment without a share of the mean light of the `beat` moments up to it: light that stands gets darker by that share, light that has just
    come keeps all it has. A cell gets darker as a whole, so its colour stays.

    Large integers with 16 bits for each cell do a whole moment at once."""
    cells = len(moments[0]) // 3
    ones = int.from_bytes(b"\1\0" * cells, "little")
    guard, low, out, wide, total = ones << 8, ones * 255, [], [], 0
    for n, moment in enumerate(moments):
        tops = bytes(map(max, moment[0::3], moment[1::3], moment[2::3]))
        spread = bytearray(2 * cells)
        spread[::2] = tops
        wide.append(int.from_bytes(spread, "little"))
        total += wide[n] - (wide[n - beat] if n >= beat else 0)
        part = int(256 * shares[n] / beat)  # the sum of the brightest values times this fits in 16 bits
        if not part:
            out.append(moment)
            continue
        rest = (wide[n] | guard) - (((total * part) >> 8) & low)  # the guard bit of a cell is gone if more was taken than there was
        rest &= ((rest >> 8) & ones) * 255
        kept = rest.to_bytes(2 * cells, "little")[::2]
        gains = [_whole(STEPS * left / top) if left else 0 for left, top in zip(kept, tops, strict=True)]
        lit = bytearray(len(moment))
        for c in range(3):
            lit[c::3] = bytes([_DIMMED[gain][value] for gain, value in zip(gains, moment[c::3], strict=True)])
        out.append(bytes(lit))
    return out


def _moments(mode: ModeLight, first: int, last: int) -> list[bytes]:
    size = mode.everything.size
    return [bytes(mode.moments[n * size : (n + 1) * size]) for n in range(first, last)]


def _length(mode: ModeLight, seconds: float) -> int:
    return min(KEEPS[1], max(KEEPS[0], _whole(seconds * mode.fps)))


def standing(mode: ModeLight, open_: Sequence[tuple[int, int]], beats: Beats) -> frozenset[str]:
    """The strips that the design lets stand while the room is open: through the whole song, so that a strip never changes from one kind to the other."""
    before, left = {light.id: 0 for light in mode.lights}, {light.id: 0 for light in mode.lights}
    for first, last in open_:
        moments = _moments(mode, first, last)
        if not moments:
            continue
        for old, new in zip(moments, _less(moments, _length(mode, beats.usual(first / mode.fps)), [1.0] * len(moments)), strict=True):
            for light in mode.lights:
                before[light.id] += sum(old[light.at : light.at + light.size])
                left[light.id] += sum(new[light.at : light.at + light.size])
    return frozenset(light.id for light in mode.lights if light.kind != SPOT and left[light.id] < STANDS * before[light.id])


# ------------------------------------------------------------------ the wave from the curtain
def wave(x: float, way: float, tail: float) -> float:
    """How bright a wave is at place `x` of a strip, 0 to 1. 0 is its end at the curtain. `way`: how far the beat has gone. It shoots out with the beat,
    gets slower and leaves the strip with the end of the beat: a wave of even speed is brightest between two beats, and looks out of time. On the beat
    itself, a part of it is there already."""
    behind = (1 - (1 - LEAD - (1 - LEAD) * way) ** 3) * (1 + tail) - x
    return 1 - behind / tail if 0 <= behind < tail else 0.0


def small_share(dark: float) -> float:
    """The most light of a wave while the room is dark, as a share of the lamp's in this mode. `dark`: the setting Darkness, 0 to 1."""
    return 0.5 - 0.3 * dark


def _gains(light: Light, run: Run, way: float, tail: float) -> list[float]:
    places = [(cell + 0.5) / light.cells for cell in range(light.cells)]
    return [wave(1 - x if run.back else x, way, tail) for x in places]


Colour = tuple[float, float, float]


def part_colours(pictures: bytes, start: float, end: float, side: float) -> tuple[Colour, Colour] | None:
    """The colour that one side of the curtain has most of in a part of the song, and the one that stands against it. In light, with 1 as the brightest
    value. None: the curtain is dark there."""
    count, first = len(pictures) // PICTURE_BYTES, _whole(side * (20 - WIDE))
    for columns in (range(first, first + WIDE), range(20)):
        weights, sums = [0] * 12, [[0, 0, 0] for _ in range(12)]
        for look in range(LOOKS):
            base = min(count - 1, max(0, _whole((start + (end - start) * (look + 0.5) / LOOKS) * FPS))) * PICTURE_BYTES
            for row in range(base, base + PICTURE_BYTES, 60):
                for column in columns:
                    led = pictures[row + 3 * column : row + 3 * column + 3]
                    top = max(led)
                    if top < FAINT:
                        continue
                    r, g, b = led
                    clear = top - min(led)
                    turn = 0.0 if not clear else ((g - b) / clear % 6 if top == r else (b - r) / clear + 2 if top == g else (r - g) / clear + 4)
                    hue, weight = _whole(turn * 2) % 12, 5 * clear + top
                    weights[hue] += weight
                    for c in range(3):
                        sums[hue][c] += weight * led[c]
        whole = sum(weights)
        if not whole:
            continue
        main = max(range(12), key=weights.__getitem__)
        away = [min((hue - main) % 12, (main - hue) % 12) if weights[hue] > SECOND * whole else 0 for hue in range(12)]
        other = max(range(12), key=lambda hue: weights[hue] * away[hue])
        one, two = (tuple(value / max(sums[hue]) for value in sums[hue]) for hue in (main, other if away[other] > 1 else main))
        return one, two
    return None


# ------------------------------------------------------------------ the two kinds of stretches
def play(mode: ModeLight, first: int, last: int, beats: Beats, share: float, runs: Mapping[str, Run], stands: frozenset[str]) -> bytes:
    """The moments `first` to `last` of a mode while the room is open. `share`: the setting Darkness, 0 to 1."""
    moments = _moments(mode, first, last)
    if not moments:
        return b""
    low, places = 0.5 * (1 - share), [beats.at(n / mode.fps + 1e-6) for n in range(first, last)]
    levels = [level(since, gap, beats.starts_bar(k), low) if beats.marks else 1.0 for k, since, gap in places]
    done = [bytearray(moment) for moment in _less(moments, _length(mode, beats.usual(first / mode.fps)), [1 - math.sqrt(value) for value in levels])]
    for light in mode.lights:
        if light.id not in stands or not beats.marks:
            continue
        run = runs.get(light.id, Run())
        for n, (k, since, gap) in enumerate(places):
            strong = 1.0 if beats.starts_bar(k) else math.sqrt(WEAKER)
            for cell, gain in enumerate(_gains(light, run, since / gap, TAIL)):
                at = light.at + 3 * cell
                done[n][at : at + 3] = moments[n][at : at + 3].translate(_DIMMED[_whole(STEPS * gain * strong)])
    return b"".join(done)


def quiet(
    mode: ModeLight, first: int, last: int, beats: Beats, share: float, runs: Mapping[str, Run], pictures: bytes, left: bytes, every: int,
    parts: Sequence[float],
) -> bytes:
    """The moments `first` to `last` while the room is dark: `left` is what remains of the designed light, and over it a short wave runs along the strips
    on every `every`th beat. It has the main colour of its side of the curtain in this part of the song, and on the first beat of a bar the second one.
    `parts`: where the parts begin, and the end of the song. A strip that stays dark looks as if it had stopped (2026-12-30: 43 seconds)."""
    out, size = bytearray(left), mode.everything.size
    full, seen = 255 * math.sqrt(small_share(share)), {}

    def tones(t: float, side: float) -> tuple[Colour, Colour] | None:
        """The two colours of the part that is on at second `t`, as bytes of a lights file."""
        n = min(max(0, bisect.bisect_right(parts, t) - 1), len(parts) - 2)
        if (n, side) not in seen:
            found = part_colours(pictures, parts[n], parts[n + 1], side)
            seen[n, side] = found and tuple(tuple(full * math.sqrt(value) for value in one) for one in found)
        return seen[n, side]

    for n in range(first, last):
        t = n / mode.fps + 1e-6
        k, since, gap = beats.at(t)
        way = (k % every + since / gap) / every
        for light in mode.lights:
            if light.kind == SPOT:
                continue
            run = runs.get(light.id, Run())
            if (pair := tones(t, run.side)) is None:
                continue
            tone = pair[1 if beats.marks and beats.starts_bar(k - k % every) else 0]
            for cell, gain in enumerate(_gains(light, run, way, SMALL_TAIL)):
                if gain > 0:
                    at = (n - first) * size + light.at + 3 * cell
                    for c in range(3):
                        out[at + c] = max(out[at + c], _whole(tone[c] * gain))
    return bytes(out)


__all__ = ["Beats", "Run", "level", "play", "pulse_beats", "quiet", "run_of", "small_share", "standing", "wave"]
