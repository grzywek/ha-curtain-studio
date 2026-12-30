"""Darkness between the lights: when the lamps of the room play during a song, and when only the curtain does (docs/adr/034).

The owner on 2026-12-29, after the first evening with a strip: the best moments are those in which a few LEDs on the curtain are left and the room is
dark. The designed light had few of them. In party, one strip gave ten times the light of the curtain, through most of the song.

So this module goes over the light that was designed for normal and party. The setting Darkness says how much of a song the lamps stay dark.

- **The song in stretches** (`stretches`). Each bar has a strength: how much light the design gives the lamps and the curtain in it. That follows the
  loudness of the music closely. The strongest bars open the room, the others belong to the curtain. No stretch is shorter than LEAST_S, and no dark one
  much longer than LONGEST_DARK_S.
- **A dark stretch is not dead** (`party.quiet`): one small light at a time runs through it, once a bar in normal and on the beats in party.
- **Normal:** the lamps come up within a beat, and go down within a bar.
- **Party:** an open stretch is cut into phrases of about PHRASE bars. Before each of them, everything goes dark for two beats, also the curtain, and on the
  first beat the lamps are there at once. In between, they flash, slide and blink, and nothing shines for long (`party.py`).

  The curtain pulses on every beat (`pulsed`), at any Darkness.

At Darkness 0, the lamps' light stays as it was designed. Calm is never changed here.

A song has millions of values, and Home Assistant has no numpy. So whole stretches of bytes go through tables (`bytes.translate`), which takes a few
hundredths of a second for a song. Still, it belongs in an executor. `frontend/room_dark.js` does the same for the room preview, and
`tests/fixtures/darkness.json` holds both to the same result.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from typing import NamedTuple

from .choreography import FPS, PICTURE_BYTES
from . import party as party_light
from .lights_file import CALM, PARTY, ModeLight
from .moods import FALL_S, LEAST_GAP_S, LOW, LOWEST

DEFAULT = {"normal": 60, "party": 70}  # the setting Darkness, from 0 to 100
MOST_DARK = 0.85  # of the song, at Darkness 100
GLOW = 0.3  # of the lamps' light is left in the dark stretches at a Darkness close to 0,
BLACK = {"normal": 0.9, "party": 0.7}  # and nothing from here on: in party, even 3 % of all lamps are more light than the curtain has
LEAST_S = 6.0  # a stretch, or the room would open and close all the time
LONGEST_DARK_S, LEAVES_S = 45.0, 12.0  # a longer dark stretch opens at its strongest bar, but not so close to its ends
AROUND_S = 40.0  # a bar is also compared with those so close to it: the first refrain opens the room, although the last one is louder
WINDOW_S = 2.0  # stands for a bar where nobody knows the beats
LONGEST_BAR_S = 6.0
PHRASE = 8  # bars, in party
BEFORE_BEATS, BEFORE_S = 2, 1.2  # everything is dark for so long before each phrase in party
BEFORE_LEFT = 0.1  # of the curtain's light is left then
FADE_S = 0.15  # how fast it goes there

WEAKER = 0.7  # of its light the curtain gives in party on the beats that do not begin a bar
SLOW_BEAT_S = 1.2  # longer than any beat: here the beats stop for a while
PULSE_STEPS = 64

_SQUARE = bytes((value * value + 127) // 255 for value in range(256))
_PULSE = [bytes((value * step + PULSE_STEPS // 2) // PULSE_STEPS for value in range(256)) for step in range(PULSE_STEPS + 1)]


class Stretch(NamedTuple):
    """A part of a song, in seconds of its file."""

    start: float
    end: float
    open: bool  # the lamps play


def _whole(value: float) -> int:
    """The nearest whole number, as JavaScript rounds it."""
    return math.floor(value + 0.5)


# ------------------------------------------------------------------ when
def _edges(bars: Sequence[float], duration: float) -> list[float]:
    """Where the song is cut into bars. Where nobody knows them, in a free introduction for example, it is cut into pieces of WINDOW_S."""
    known = [0.0, *(bar for bar in bars if 0.05 < bar < duration - 0.05), duration]
    out = []
    for start, end in zip(known, known[1:], strict=False):
        pieces = max(1, _whole((end - start) / WINDOW_S)) if end - start > LONGEST_BAR_S else 1
        out += [start + (end - start) * n / pieces for n in range(pieces)]
    return [*out, duration]


def _per_bar(data: bytes | memoryview, size: int, often: float, edges: list[float]) -> list[float]:
    """The mean of the bytes in each bar. `size`: bytes at one moment, of which there are `often` a second."""
    count, out = len(data) // size, []
    for start, end in zip(edges, edges[1:], strict=False):
        first = min(_whole(start * often), count - 1)
        last = max(first + 1, min(_whole(end * often), count))
        out.append(sum(data[first * size : last * size]) / ((last - first) * size))
    return out


def _middle(values: list[float]) -> list[float]:
    """The median of each five neighbours: a single loud bar does not count, and the edges of the parts stay where they are."""
    last = len(values) - 1
    return [sorted(values[min(max(n + k, 0), last)] for k in range(-2, 3))[2] for n in range(len(values))]


def _place(value: float, others: list[float]) -> float:
    """Where a value is among others, from 0 to 1."""
    order = sorted(others)
    return (bisect.bisect_left(order, value) + bisect.bisect_right(order, value)) / 2 / len(order)


def _places(values: list[float]) -> list[float]:
    return [_place(value, values) for value in values]


def stretches(mode: ModeLight, pictures: bytes, bars: Sequence[float], duration: float, darkness: int) -> list[Stretch]:
    """Cut a song into parts with the lamps and without them. `darkness`: 0 to 100."""
    edges = _edges(bars, duration)
    lamps = _per_bar(bytes(mode.moments).translate(_SQUARE), mode.everything.size, mode.fps, edges)
    curtain = _per_bar(pictures, PICTURE_BYTES, FPS, edges)
    mixed = _middle([0.6 * a + 0.4 * b for a, b in zip(_places(lamps), _places(curtain), strict=True)])
    near = [(bisect.bisect_left(edges, start - AROUND_S), bisect.bisect_right(edges, start + AROUND_S)) for start in edges[:-1]]
    strength = [_place(value, mixed) + _place(value, mixed[a:b]) for value, (a, b) in zip(mixed, near, strict=True)]
    long = [b - a for a, b in zip(edges, edges[1:], strict=False)]
    dark, limit = MOST_DARK * darkness / 100 * duration, 0.0
    for place, seconds in sorted(zip(strength, long, strict=True)):
        if dark < seconds / 2:
            break
        dark, limit = dark - seconds, place
    opens = _settled([place > limit for place in strength], edges)
    if darkness < 100:
        opens = _woken(opens, strength, edges)
    found: list[Stretch] = []
    for start, end, on in zip(edges, edges[1:], opens, strict=False):
        if found and found[-1].open == on:
            found[-1] = found[-1]._replace(end=end)
        else:
            found.append(Stretch(start, end, on))
    return found


def _runs(opens: list[bool]) -> list[tuple[int, int]]:
    """The first bar of each stretch, and the one after its last."""
    starts = [n for n in range(len(opens)) if not n or opens[n] != opens[n - 1]]
    return list(zip(starts, [*starts[1:], len(opens)], strict=True))


def _settled(opens: list[bool], edges: list[float]) -> list[bool]:
    """Without stretches that are too short: the shortest one goes to its neighbours, until all are long enough."""
    opens = list(opens)
    while len(runs := _runs(opens)) > 1:
        first, last = min(runs, key=lambda run: edges[run[1]] - edges[run[0]])
        if edges[last] - edges[first] >= LEAST_S:
            break
        opens[first:last] = [not opens[first]] * (last - first)
    return opens


def _woken(opens: list[bool], strength: list[float], edges: list[float]) -> list[bool]:
    """With an opening in the middle of each dark stretch that is too long: somebody who dances would think that the lamps are broken."""
    opens, todo = list(opens), [run for run in _runs(opens) if not opens[run[0]]]
    while todo:
        start, end = todo.pop()
        inside = [n for n in range(start, end) if edges[n] >= edges[start] + LEAVES_S and edges[n + 1] <= edges[end] - LEAVES_S]
        if edges[end] - edges[start] <= LONGEST_DARK_S or not inside:
            continue
        first = max(inside, key=lambda n: strength[n])
        last = first + 1
        while first > start and last < end and (edges[last] - edges[first] < LEAST_S or last - first < PHRASE // 2):
            if strength[first - 1] > strength[last]:
                first -= 1
            else:
                last += 1
        opens[first:last] = [True] * (last - first)
        todo += [(start, first), (last, end)]
    return opens


def phrases(parts: Sequence[Stretch], bars: Sequence[float]) -> list[Stretch]:
    """The same with the open stretches cut into phrases of about PHRASE bars, for party."""
    out = []
    for part in parts:
        inside = [bar for bar in bars if part.start + 0.05 < bar < part.end - 0.05] if part.open else []
        count = max(1, _whole((len(inside) + 1) / PHRASE))
        cuts = [part.start, *(inside[n * PHRASE - 1] for n in range(1, count)), part.end]
        out += [Stretch(a, b, part.open) for a, b in zip(cuts, cuts[1:], strict=False)]
    return out


# ------------------------------------------------------------------ the light
def _dimmed(data: bytes, share: float) -> bytes:
    """`share` of the light. A byte of a lights file is the root of its light."""
    root = math.sqrt(share)
    return data if share >= 1 else data.translate(bytes(int(value * root + 0.5) for value in range(256)))


def _beat(beats: Sequence[float], t: float) -> float:
    """How long the beat before second `t` lasted."""
    n = bisect.bisect_left(beats, t - 0.05)
    return min(1.0, max(0.25, beats[n] - beats[n - 1])) if 0 < n < len(beats) else 0.5


def _before(parts: Sequence[Stretch], n: int, beats: Sequence[float]) -> float:
    """How long everything is dark before a phrase in party."""
    return min(BEFORE_S, BEFORE_BEATS * _beat(beats, parts[n].start), (parts[n - 1].end - parts[n - 1].start) / 2)


def lamps(mode: ModeLight, parts: Sequence[Stretch], pictures: bytes, beats: Sequence[float], bars: Sequence[float], darkness: int) -> ModeLight:
    """The mode with only a small light in the dark stretches (`party.quiet`). `parts`: for party, from `phrases`. `pictures`: the curtain's. For an
    executor."""
    share, party, size = darkness / 100, mode.id == PARTY, mode.everything.size
    left = GLOW * max(0.0, 1 - share / BLACK[mode.id]) ** 2
    data, out, phrase = bytes(mode.moments), [], 0

    def at(t: float) -> int:
        return min(mode.count, max(0, _whole(t * mode.fps)))

    def put(first: int, last: int, gate: float) -> None:
        if last > first:
            out.append(_dimmed(data[first * size : last * size], gate))

    def pass_over(first: int, steps: int, *, up: bool) -> None:
        for k in range(steps):
            way = (k + 1) / (steps + 1)
            put(first + k, first + k + 1, left + (1 - left) * (way if up else 1 - way) ** 2)

    for n, part in enumerate(parts):
        first, last = at(part.start), at(part.end)
        if not part.open:
            if n and not party:  # in party, the light has faded with the last beat
                steps = min(last - first, _whole(min(2.5, 4 * _beat(beats, part.start)) * mode.fps))
                pass_over(first, steps, up=False)
                first += steps
            black = last
            if party and n + 1 < len(parts) and parts[n + 1].open:
                black = max(first, last - _whole(_before(parts, n + 1, beats) * mode.fps))
            if black > first:
                glow = _dimmed(data[first * size : black * size], left)
                out.append(party_light.quiet(mode, first, black, beats, bars, share, pictures, FPS, glow, party))
            put(black, last, left)
        elif party:
            dark = max(first, last - _whole(_before(parts, n + 1, beats) * mode.fps)) if n + 1 < len(parts) and parts[n + 1].open else last
            out.append(party_light.play(mode, first, dark, beats, bars, share, phrase))
            put(dark, last, left)
            phrase += 1
        else:
            if n:
                steps = min(last - first, _whole(_beat(beats, part.start) * mode.fps))
                pass_over(first, steps, up=True)
                first += steps
            put(first, last, 1.0)
    return mode.lit(memoryview(b"".join(out)))


def curtain(pictures: bytes, parts: Sequence[Stretch], beats: Sequence[float], darkness: int) -> bytes:
    """The curtain's pictures for party: almost dark right before each phrase. `parts`: from `phrases`. For an executor."""
    left = 1 - (1 - BEFORE_LEFT) * min(1.0, darkness / 50)
    count, out, done = len(pictures) // PICTURE_BYTES, [], 0
    fade = max(1, _whole(FADE_S * FPS))
    for n, part in enumerate(parts):
        if not n or not part.open:
            continue
        last = min(count, _whole(part.start * FPS))
        first = max(done, last - max(1, _whole(_before(parts, n, beats) * FPS)))
        out.append(pictures[done * PICTURE_BYTES : first * PICTURE_BYTES])
        for k in range(last - first):
            gate = 1 - (1 - left) * min(1.0, (k + 1) / fade)
            table = bytes(int(value * gate + 0.5) for value in range(256))
            out.append(pictures[(first + k) * PICTURE_BYTES : (first + k + 1) * PICTURE_BYTES].translate(table))
        done = max(done, last)
    out.append(pictures[done * PICTURE_BYTES :])
    return b"".join(out)


def pulsed(pictures: bytes, beats: Sequence[float], bars: Sequence[float], darkness: int) -> bytes:
    """The curtain's pictures for party: at their brightest on each beat, most of all on the first one of a bar, and darker right after it.

    The owner on 2026-12-30, about a choreography in party: "no rhythm is visible on the curtain at all, it looks like a still picture". Its light changed
    by 8 % within a beat. A picture that gets dark by itself after a beat is not made darker. For an executor."""
    count, low, out = len(pictures) // PICTURE_BYTES, LOW + (LOWEST - LOW) * darkness / 100, []
    marks = [beat for n, beat in enumerate(beats) if not (n % 2 and beat - beats[n - 1] < LEAST_GAP_S)]  # a fast song pulses on every second beat
    strong, done = {_whole(bar * 1000) for bar in bars}, 0
    for n, beat in enumerate(marks):
        gap = marks[n + 1] - beat if n + 1 < len(marks) else SLOW_BEAT_S + 1
        first, last = max(done, min(count, _whole(beat * FPS))), min(count, _whole((beat + gap) * FPS))
        if last <= first:
            continue
        out.append(pictures[done * PICTURE_BYTES : first * PICTURE_BYTES])
        top = 1.0 if not strong or _whole(beat * 1000) in strong else WEAKER
        light = [sum(pictures[k * PICTURE_BYTES : (k + 1) * PICTURE_BYTES]) for k in range(first, last)]
        most = max(light)
        for k in range(first, last):
            since = max(0.0, k / FPS - beat)
            share = low + (top - low) * max(0.0, 1 - since / FALL_S)
            if gap > SLOW_BEAT_S:  # nobody knows a beat for a while: the light comes back
                share = max(share, low + (1 - low) * min(1.0, max(0.0, since - FALL_S)))
            step = _whole(PULSE_STEPS * min(1.0, share * most / light[k - first])) if light[k - first] else PULSE_STEPS
            picture = pictures[k * PICTURE_BYTES : (k + 1) * PICTURE_BYTES]
            out.append(picture.translate(_PULSE[step]) if step < PULSE_STEPS else picture)
        done = last
    out.append(pictures[done * PICTURE_BYTES :])
    return b"".join(out)


def shaped_lamps(mode: ModeLight, pictures: bytes, beats: Sequence[float], bars: Sequence[float], duration: float, darkness: int) -> ModeLight:
    """A mode's light for the lamps with the setting Darkness. In party, this takes a few tenths of a second for a song. For an executor."""
    if mode.id == CALM or not darkness:
        return mode
    parts = stretches(mode, pictures, bars, duration, darkness)
    return lamps(mode, phrases(parts, bars) if mode.id == PARTY else parts, pictures, beats, bars, darkness)


def shaped_curtain(mode: ModeLight, pictures: bytes, beats: Sequence[float], bars: Sequence[float], duration: float, darkness: int) -> bytes:
    """A mode's pictures for the curtain with the setting Darkness, and in party with a pulse. Quick, because the curtain must not wait for the lamps.
    For an executor."""
    if mode.id != PARTY:
        return pictures
    if darkness:
        pictures = curtain(pictures, phrases(stretches(mode, pictures, bars, duration, darkness), bars), beats, darkness)
    return pulsed(pictures, beats, bars, darkness)
