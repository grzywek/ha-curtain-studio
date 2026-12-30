"""Darkness between the lights: when the lamps of the room play during a song, and when only the curtain does (docs/adr/034).

The owner on 2026-12-29, after the first evening with a strip: the best moments are those in which a few LEDs on the curtain are left and the room is
dark. The designed light had few of them. In party, one strip gave ten times the light of the curtain, through most of the song.

So this module goes over the light that was designed for normal and party. The setting Darkness says how much of a song the lamps stay dark.

- **The song in stretches** (`stretches`). Its parts are the unit: a verse, a refrain. The strongest ones open the room, the others belong to the curtain.
  Parts that sound the same are treated the same. How strong a part is, says the light that the design gives the lamps and the curtain in it. That
  follows the loudness of the music closely. A file that does not name the parts is cut by its bars instead (`_by_bars`).
- **Opening and closing:** light leaves the curtain and fills the strips, and goes back to it at the end. In normal it takes two beats, and a bar back.
- **Party:** right before the room opens, everything goes dark for two beats, also the curtain, and then the light comes within a beat. The beat is
  brightness: one side of the room marks it, the other breathes (`party.roles`).
- **A dark stretch is not dead** (`party.glowing`): the strips have the colours of the curtain's edge, weak and slow.
- **A light that plays as designed** (the file's `as_designed`) gets none of this. Darkness is its contrast: at 50 it is as designed, above that dim light
  gets darker and bright light stays.
- **Party above the middle** (docs/adr/040): from Darkness 50 on, all of this stays as it is at 50, and `struck.py` takes away the light that stands.

At Darkness 0, the lamps' light stays as it was designed. Calm is never changed here.

A song has millions of values, and Home Assistant has no numpy. So whole stretches of bytes go through tables (`bytes.translate`), which takes a few
hundredths of a second for a song. Still, it belongs in an executor. `frontend/room_dark.js` does the same for the room preview, and
`tests/fixtures/darkness.json` holds both to the same result.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from .choreography import FPS, PICTURE_BYTES
from . import party as party_light, struck
from .lamps import fuller
from .lights_file import CALM, PARTY, SPOT, ModeLight

DEFAULT = {"normal": 60, "party": 70}  # the setting Darkness, from 0 to 100
MOST_DARK = 0.85  # of the song, at Darkness 100
GLOW = 0.3  # of the lamps' light is left in the dark stretches at a Darkness close to 0,
BLACK = {"normal": 0.9, "party": 0.7}  # and nothing from here on: in party, even 3 % of all lamps are more light than the curtain has
LEAST_S = 6.0  # a stretch, or the room would open and close all the time
LONGEST_DARK_S, LEAVES_S = 45.0, 12.0  # a longer dark stretch opens at its strongest bar, but not so close to its ends
AROUND_S = 40.0  # a bar is also compared with those so close to it: the first refrain opens the room, although the last one is louder
WINDOW_S = 2.0  # stands for a bar where nobody knows the beats
LONGEST_BAR_S = 6.0
WAKES = 4  # bars that an opening in a long dark stretch has at least
BEFORE_BEATS, BEFORE_S = 2, 1.2  # everything is dark for so long before the room opens in party
CONTRAST = 0.6  # how much the setting changes a light that plays as designed: at 100, dim light gets darker by this, at 0 brighter
BEFORE_LEFT = 0.1  # of the curtain's light is left then
FADE_S = 0.15  # how fast it goes there

PULSE_STEPS = 64

_SQUARE = bytes((value * value + 127) // 255 for value in range(256))
_PULSE = [bytes((value * step + PULSE_STEPS // 2) // PULSE_STEPS for value in range(256)) for step in range(PULSE_STEPS + 1)]


class Stretch(NamedTuple):
    """A part of a song, in seconds of its file."""

    start: float
    end: float
    open: bool  # the lamps play


class Song(NamedTuple):
    """What the darkness depends on besides the light."""

    pictures: bytes  # the curtain's, as they were designed for the mode, FPS a second
    beats: Sequence[float]
    bars: Sequence[float]  # the first beats of the bars
    duration: float
    parts: Sequence[tuple[float, str]] = ()  # when each part of the song begins, and a letter that parts which sound the same share
    runs: Mapping[str, party_light.Run] = {}  # how the strips lie to the curtain
    as_designed: bool = False  # the designer made the beat and the darkness, so nothing is added (docs/adr/039)
    there: tuple[str, ...] = ()  # the lamps that the room has: how much light is too much, depends on all of them together. Empty: all of the file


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


def stretches(mode: ModeLight, song: Song, darkness: int) -> list[Stretch]:
    """Cut a song into parts with the lamps and without them. `darkness`: 0 to 100."""
    if len(song.parts) > 1:
        return _by_parts(mode, song, darkness)
    return _by_bars(mode, song, darkness)


def _joined(edges: Sequence[float], opens: Sequence[bool]) -> list[Stretch]:
    found: list[Stretch] = []
    for start, end, on in zip(edges, edges[1:], opens, strict=False):
        if found and found[-1].open == on:
            found[-1] = found[-1]._replace(end=end)
        else:
            found.append(Stretch(start, end, on))
    return found


def _light(mode: ModeLight, song: Song, edges: list[float]) -> list[float]:
    """How much light there is in each piece of the song, from 0 to 1: the place of the lamps' light and of the curtain's among the others."""
    lamps = _per_bar(bytes(mode.moments).translate(_SQUARE), mode.everything.size, mode.fps, edges)
    curtain = _per_bar(song.pictures, PICTURE_BYTES, FPS, edges)
    return [0.6 * a + 0.4 * b for a, b in zip(_places(lamps), _places(curtain), strict=True)]


def _by_parts(mode: ModeLight, song: Song, darkness: int) -> list[Stretch]:
    starts = [0.0, *(start for start, _letter in song.parts[1:])]
    edges, letters = [*starts, song.duration], [letter for _start, letter in song.parts]
    long, light = [b - a for a, b in zip(edges, edges[1:], strict=False)], _light(mode, song, edges)
    seconds = {letter: sum(s for s, each in zip(long, letters, strict=True) if each == letter) for letter in dict.fromkeys(letters)}
    strength = {letter: sum(v * s for v, s, each in zip(light, long, letters, strict=True) if each == letter) / max(seconds[letter], 1e-6) for letter in seconds}
    dark, closed = MOST_DARK * darkness / 100 * song.duration, set()
    for letter in sorted(seconds, key=strength.__getitem__):
        if dark < seconds[letter] / 2 or len(closed) == len(seconds) - 1:
            break
        dark -= seconds[letter]
        closed.add(letter)
    return _joined(edges, [letter not in closed for letter in letters])


def _by_bars(mode: ModeLight, song: Song, darkness: int) -> list[Stretch]:
    edges = _edges(song.bars, song.duration)
    mixed = _middle(_light(mode, song, edges))
    near = [(bisect.bisect_left(edges, start - AROUND_S), bisect.bisect_right(edges, start + AROUND_S)) for start in edges[:-1]]
    strength = [_place(value, mixed) + _place(value, mixed[a:b]) for value, (a, b) in zip(mixed, near, strict=True)]
    long = [b - a for a, b in zip(edges, edges[1:], strict=False)]
    dark, limit = MOST_DARK * darkness / 100 * song.duration, 0.0
    for place, seconds in sorted(zip(strength, long, strict=True)):
        if dark < seconds / 2:
            break
        dark, limit = dark - seconds, place
    opens = _settled([place > limit for place in strength], edges)
    if darkness < 100:
        opens = _woken(opens, strength, edges)
    return _joined(edges, opens)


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
        while first > start and last < end and (edges[last] - edges[first] < LEAST_S or last - first < WAKES):
            if strength[first - 1] > strength[last]:
                first -= 1
            else:
                last += 1
        opens[first:last] = [True] * (last - first)
        todo += [(start, first), (last, end)]
    return opens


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
    """How long everything is dark before the room opens in party."""
    return min(BEFORE_S, BEFORE_BEATS * _beat(beats, parts[n].start), (parts[n - 1].end - parts[n - 1].start) / 2)


def _pieces(parts: Sequence[Stretch], song: Song) -> list[tuple[float, float, str, bool]]:
    """The parts of the song with the letter of each and whether the room is open. Where nobody named them, each stretch is one."""
    if len(song.parts) < 2:
        return [(part.start, part.end, str(n), part.open) for n, part in enumerate(parts)]
    edges = [0.0, *(start for start, _letter in song.parts[1:]), song.duration]
    return [
        (start, end, letter, any(part.open and part.start <= (start + end) / 2 < part.end for part in parts))
        for start, end, (_start, letter) in zip(edges, edges[1:], song.parts, strict=False)
    ]


def _roles(mode: ModeLight, parts: Sequence[Stretch], song: Song, darkness: int) -> list[party_light.Role]:
    size, pieces = mode.everything.size, _pieces(parts, song)
    data = bytes(mode.moments).translate(_SQUARE)
    lamps = [sum(data[n * size : (n + 1) * size]) for n in range(mode.count)]
    curtain = [sum(song.pictures[at : at + PICTURE_BYTES]) for at in range(0, len(song.pictures), PICTURE_BYTES)]
    edges = [pieces[0][0], *(end for _start, end, _letter, _open in pieces)]
    light = _light(mode, song, edges)
    strongest = max(zip(light, pieces, strict=True), key=lambda one: one[0])[1][2]
    return party_light.roles(pieces, curtain, FPS, lamps, mode.fps, party_light.Beats(song.beats, song.bars), darkness / 100, strongest)


def lamps(mode: ModeLight, parts: Sequence[Stretch], song: Song, darkness: int) -> ModeLight:
    """The mode with the end of the picture in the dark stretches (`party.glowing`), and in party with the beat as brightness. For an executor."""
    share, party, size = darkness / 100, mode.id == PARTY, mode.everything.size
    left = GLOW * max(0.0, 1 - share / BLACK[mode.id]) ** 2
    data, out, beats, glows = bytes(mode.moments), [], party_light.Beats(song.beats, song.bars), {}
    roles = _roles(mode, parts, song, darkness) if party else []

    def at(t: float) -> int:
        return min(mode.count, max(0, _whole(t * mode.fps)))

    def dark(first: int, last: int) -> bytes:
        """What is left of the design."""
        return _dimmed(data[first * size : last * size], left)

    def closed(first: int, last: int) -> bytes:
        return party_light.glowing(mode, first, last, share, song.runs, glows, song.pictures, dark(first, last)) if last > first else b""

    def opened(first: int, last: int) -> bytes:
        if not party:
            return data[first * size : last * size]
        pieces = []
        for role in roles:
            a, b = max(first, at(role.start)), min(last, at(role.end))
            if b > a:
                pieces.append(party_light.beaten(mode, a, b, beats, role.lamps))
        return b"".join(pieces)

    def between(first: int, steps: int, *, up: bool) -> None:
        """The way from a dark room to an open one, or back."""
        if steps <= 0:
            return
        low, high = closed(first, first + steps), opened(first, first + steps)
        for n in range(steps):
            way = (n + 1) / (steps + 1)
            moment = bytearray(high[n * size : (n + 1) * size])
            under = low[n * size : (n + 1) * size]
            for light in mode.lights:
                back = song.runs.get(light.id, party_light.Run()).back
                for cell in range(light.cells):
                    place = light.at + 3 * cell
                    if light.kind == SPOT:
                        gate = (way if up else 1 - way) ** 2
                    else:
                        gate = party_light.spread((cell + 0.5) / light.cells, way if up else 1 - way, back)
                    root = math.sqrt(gate)
                    for c in range(3):
                        moment[place + c] = max(int(moment[place + c] * root + 0.5), under[place + c])
            out.append(bytes(moment))

    for n, part in enumerate(parts):
        first, last = at(part.start), at(part.end)
        beat = _beat(song.beats, part.start)
        if part.open:
            steps = min(last - first, _whole((1 if party else 2) * beat * mode.fps)) if n else 0
            between(first, steps, up=True)
            out.append(opened(first + steps, last))
            continue
        steps = min(last - first, _whole(min(2.5, 4 * beat) * mode.fps)) if n else 0
        between(first, steps, up=False)
        first += steps
        black = max(first, last - _whole(_before(parts, n + 1, song.beats) * mode.fps)) if party and n + 1 < len(parts) else last
        out.append(closed(first, black))
        out.append(bytes((last - black) * size))
    return mode.lit(memoryview(b"".join(out)))


def curtain(pictures: bytes, parts: Sequence[Stretch], beats: Sequence[float], darkness: int) -> bytes:
    """The curtain's pictures for party: almost dark right before the room opens. For an executor."""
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


def pulsed(pictures: bytes, beats: Sequence[float], bars: Sequence[float], roles: Sequence[party_light.Role]) -> bytes:
    """The curtain's pictures for party: brightest on each beat, and darker right after it, as far as the role in that part of the song says.

    The owner on 2026-12-30, about a choreography in party: "no rhythm is visible on the curtain at all, it looks like a still picture". Its light changed
    by 8 % within a beat. A picture that gets dark by itself after a beat is not made darker. For an executor."""
    count, out, done = len(pictures) // PICTURE_BYTES, [], 0
    marks, strong, starts = party_light.pulse_beats(beats), {_whole(bar * 1000) for bar in bars}, [role.start for role in roles]
    for n, beat in enumerate(marks):
        low = roles[max(0, bisect.bisect_right(starts, beat + 0.05) - 1)].curtain
        gap = marks[n + 1] - beat if n + 1 < len(marks) else party_light.SLOW_BEAT_S + 1
        first, last = max(done, min(count, _whole(beat * FPS))), min(count, _whole((beat + gap) * FPS))
        if last <= first:
            continue
        out.append(pictures[done * PICTURE_BYTES : first * PICTURE_BYTES])
        light = [sum(pictures[k * PICTURE_BYTES : (k + 1) * PICTURE_BYTES]) for k in range(first, last)]
        most = max(light)
        for k in range(first, last):
            share = party_light.level(max(0.0, k / FPS - beat), gap, low >= 1 or not strong or _whole(beat * 1000) in strong, low)
            step = _whole(PULSE_STEPS * min(1.0, share * most / light[k - first])) if light[k - first] and low < 1 else PULSE_STEPS
            picture = pictures[k * PICTURE_BYTES : (k + 1) * PICTURE_BYTES]
            out.append(picture.translate(_PULSE[step]) if step < PULSE_STEPS else picture)
        done = last
    out.append(pictures[done * PICTURE_BYTES :])
    return b"".join(out)


def alone(darkness: int) -> list[party_light.Role]:
    """For a choreography without light for the room: the curtain marks the beat from beginning to end."""
    low = party_light.MARKS - party_light.DEEPER * darkness / 100
    return [party_light.Role(0.0, math.inf, low, low)]


def evenly(pictures: bytes, beats: Sequence[float], bars: Sequence[float], darkness: int) -> bytes:
    """The curtain's pictures for party where only the curtain marks the beat. For an executor."""
    return struck.curtain(pulsed(pictures, beats, bars, alone(min(darkness, struck.FROM))), darkness)


def shaped_lamps(mode: ModeLight, song: Song, darkness: int) -> ModeLight:
    """A mode's light for the lamps with the setting Darkness. In party, this takes a few tenths of a second for a song. For an executor.

    Above the middle, party gets darker in another way than up to there: `struck`."""
    if mode.id == CALM:
        return mode
    party = mode.id == PARTY
    up_to = min(darkness, struck.FROM) if party else darkness
    if song.as_designed:
        way = -CONTRAST * (up_to - 50) / 50
        lit = fuller(mode, way, way, 0.0) if way else mode
    else:
        lit = lamps(mode, stretches(mode, song, up_to), song, up_to) if up_to else mode
    return struck.lamps(lit, darkness, song.there) if party else lit


def shaped_curtain(mode: ModeLight, song: Song, darkness: int) -> bytes:
    """A mode's pictures for the curtain with the setting Darkness, and in party with the beat as brightness. Quick, because the curtain must not wait for
    the lamps. For an executor."""
    if mode.id != PARTY:
        return song.pictures
    if song.as_designed:
        return struck.curtain(song.pictures, darkness)
    parts = stretches(mode, song, up_to := min(darkness, struck.FROM))
    pictures = curtain(song.pictures, parts, song.beats, up_to) if up_to else song.pictures
    if not song.runs:
        return evenly(pictures, song.beats, song.bars, darkness)
    return struck.curtain(pulsed(pictures, song.beats, song.bars, _roles(mode, parts, song, up_to)), darkness)
