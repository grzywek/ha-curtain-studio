"""What the lamps do in party while the room is open: flashes, lights that slide along the strips, and spots that blink with the beat (docs/adr/034).

The owner on 2026-12-30: party needs less light and more movement, "flashes, shifts, slides and other animations of the LEDs", and the ceiling lamps may
blink with the music. The colours are not to be reduced: every colour here is the one that was designed for that lamp at that moment.

`play` goes over one phrase of a lights file:

- **Flashes.** What lights up is there at once and fades within about a beat, although the design leaves it on. So what the design moves keeps its shape
  and gets sharper, and what it only lets shine goes away.
- **Slides.** A strip that would lose most of its light that way stood still. It gets a movement instead, through which its designed colours show: one of
  SLIDES, another one every four bars, twice as fast before the phrase ends, and neighbouring strips run against each other. On the first beat of a bar,
  the whole strip flashes.
- **Blinks.** The spots take turns, one on each beat, and all of them flash on the first beat of a bar. So each of them needs only a few commands, which
  is all that a lamp behind Zigbee can take.

Everything is a function of the song's time. The values are the bytes of a lights file: the root of the light. `frontend/room_dark.js` does the same.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence

from .lights_file import SPOT, Light, ModeLight

FADES = 1.0  # beats until light that stays on is gone
KEEPS = (6, 30)  # moments that this takes at least and at most
MOVES = 0.29  # a strip that keeps less of its light than this stood still
STRONGER = 1.2  # what is left after the fading
TAIL = 0.5  # of a strip is lit by a light that slides along it
PATCHES, LIT = 3, 0.4  # of the lights that chase each other, and how much of the way between two is lit
BLOCKS = (0, 2, 1, 3)  # in which order the quarters of a strip jump
SPARKS = 4  # one cell in so many sparkles
FLASH = 0.6  # of a beat: how long a strip takes to go out after the first beat of a bar
BLINK = 0.5  # the same for a spot
SOFT = 0.8  # of its light: a spot that flashes between the first beats of the bars
STEPS = 16  # of brightness
CHANGES, HURRIES = 16, 4  # beats with one movement, and the last ones of a phrase, which are twice as fast
SLIDES = ("run", "jump", "burst", "chase", "fill", "sparks")
SMALL = 0.16  # half as wide as the small light of `quiet`, as a share of the strip
FAINT = 24  # a colour with less light than this is dark
QUIET_BEAT_S, QUIET_BAR_S = 0.5, 2.0  # where nobody knows the beats


def _whole(value: float) -> int:
    """The nearest whole number, as JavaScript rounds it."""
    return math.floor(value + 0.5)


_DIMMED = [bytes(_whole(value * step / STEPS) for value in range(256)) for step in range(STEPS + 1)]


# ------------------------------------------------------------------ flashes
def _faded(moments: Sequence[bytes], beat: int, share: float) -> list[bytes]:
    """Each moment without `share` of the mean light of the `beat` moments up to it. A cell gets darker as a whole, so its colour stays.

    Large integers with 16 bits for each cell do a whole moment at once."""
    cells = len(moments[0]) // 3
    ones = int.from_bytes(b"\1\0" * cells, "little")
    part = int(256 * share / beat)  # the sum of the brightest values times this fits in 16 bits
    guard, low, out, wide, total = ones << 8, ones * 255, [], [], 0
    for n, moment in enumerate(moments):
        tops = bytes(map(max, moment[0::3], moment[1::3], moment[2::3]))
        spread = bytearray(2 * cells)
        spread[::2] = tops
        wide.append(int.from_bytes(spread, "little"))
        total += wide[n] - (wide[n - beat] if n >= beat else 0)
        rest = (wide[n] | guard) - (((total * part) >> 8) & low)  # the guard bit of a cell is gone if more was taken than there was
        rest &= ((rest >> 8) & ones) * 255
        kept = rest.to_bytes(2 * cells, "little")[::2]
        gains = [min(STEPS, _whole(STEPS * STRONGER * left / top)) if left else 0 for left, top in zip(kept, tops, strict=True)]
        lit = bytearray(len(moment))
        for c in range(3):
            lit[c::3] = bytes([_DIMMED[gain][value] for gain, value in zip(gains, moment[c::3], strict=True)])
        out.append(bytes(lit))
    return out


# ------------------------------------------------------------------ slides
def _gain(slide: str, cell: int, cells: int, way: float, beat: int, back: bool) -> float:
    """How much of its light a cell of a strip gives, 0 to 1. `way`: how far the beat has gone. `back`: the strip runs against its neighbour."""
    x = (cell + 0.5) / cells  # 0 at the strip's first end, 1 at its last
    if slide == "sparks":
        step = beat * 2 + int(way * 2)
        return 1 - way * 2 % 1 if (cell * 7 + step * 5 + cell * step) % SPARKS == 0 else 0.0
    if slide == "jump":
        step = beat * 2 + int(way * 2)
        return 1 - way * 2 % 1 if int(x * 4) == BLOCKS[(step + (2 if back else 0)) % 4] else 0.0
    if slide == "chase":
        behind = ((x if back else 1 - x) * PATCHES + beat + way) % 1
        return 1 - behind / LIT if behind < LIT else 0.0
    if slide == "burst":
        x = abs(2 * x - 1)
    if (beat % 2 == 1) != back:
        x = 1 - x
    if slide == "fill":  # it fills up in half a beat, and goes out in the other half
        return min(1.0, 2 - 2 * way) if x < way * 2 else 0.0
    behind = way * (1 + TAIL) - x
    return 1 - behind / TAIL if 0 <= behind < TAIL else 0.0


def _slid(moments: Sequence[bytes], light: Light, times: Sequence[tuple[int, float]], strong: set[int], number: int, back: bool) -> list[bytes]:
    """A strip's own colours, seen through a movement. `times`: the beat of each moment, and how far it has gone."""
    begin, end, out = times[0][0], times[-1][0], []
    for moment, (beat, way) in zip(moments, times, strict=True):
        slide = SLIDES[(number * 2 + (beat - begin) // CHANGES) % len(SLIDES)]
        flash = max(0.0, 1 - way / FLASH) if beat in strong else 0.0
        if beat > end - HURRIES:
            beat, way = beat * 2 + int(way * 2), way * 2 % 1
        lit = bytearray(light.size)
        for cell in range(light.cells):
            step = _whole(STEPS * max(flash, _gain(slide, cell, light.cells, way, beat, back)))
            if step:
                lit[3 * cell : 3 * cell + 3] = moment[light.at + 3 * cell : light.at + 3 * cell + 3].translate(_DIMMED[step])
        out.append(bytes(lit))
    return out


# ------------------------------------------------------------------ blinks
def _blinks(moments: Sequence[bytes], light: Light, times: Sequence[tuple[int, float]], strong: set[int], turn: int, spots: int) -> list[bytes]:
    """A spot that takes its turn with the others. Its colour is the brightest one that the design has for it in that beat."""
    out, colour, last = [], (0, 0, 0), None
    beats: dict[int, list[bytes]] = {}
    for moment, (beat, _way) in zip(moments, times, strict=True):
        beats.setdefault(beat, []).append(moment[light.at : light.at + 3])
    for beat, way in times:
        if beat != last:
            last = beat
            colour = max(beats[beat], key=max)
            top = max(colour)
            full = (255 if beat in strong else _whole(255 * SOFT)) if top >= 24 and (beat in strong or beat % spots == turn) else 0
            colour = tuple(_whole(value * full / top) for value in colour) if full else (0, 0, 0)
        left = max(0.0, 1 - way / BLINK)
        out.append(bytes(_whole(value * left) for value in colour))
    return out


# ------------------------------------------------------------------ a phrase
def play(mode: ModeLight, first: int, last: int, beats: Sequence[float], bars: Sequence[float], share: float, number: int) -> bytes:
    """The moments `first` to `last` of a mode as they are in party. `share`: the setting Darkness, 0 to 1. `number`: which phrase of the song it is."""
    size = mode.everything.size
    moments = [bytes(mode.moments[n * size : (n + 1) * size]) for n in range(first, last)]
    if not moments:
        return b""
    times, strong = [], set()
    starts = {round(bar, 3) for bar in bars}
    for n in range(first, last):
        t = n / mode.fps + 1e-6
        k = bisect.bisect_right(beats, t) - 1
        gap = beats[k + 1] - beats[k] if 0 <= k < len(beats) - 1 else 0.5
        since = t - beats[k] if k >= 0 else t
        # Where nobody knows the beats, there is one every half second.
        times.append((k, since / gap) if since < gap else (k + 1000 + int(since / gap), since / gap % 1))
        if k >= 0 and since < gap and round(beats[k], 3) in starts:
            strong.add(k)
    gap = beats[min(len(beats) - 1, max(1, times[0][0] + 1))] - beats[min(len(beats) - 1, max(1, times[0][0] + 1)) - 1] if len(beats) > 1 else 0.5
    kept = _faded(moments, min(KEEPS[1], max(KEEPS[0], _whole(FADES * gap * mode.fps))), min(1.0, 1.3 * share))
    spots = [light for light in mode.lights if light.kind == SPOT]
    strips = [light for light in mode.lights if light.kind != SPOT]
    done: list[list[bytes]] = []
    for light in mode.lights:
        own = [moment[light.at : light.at + light.size] for moment in kept]
        if light.kind == SPOT:
            if len(beats) > 1:
                own = _blinks(moments, light, times, strong, spots.index(light), len(spots))
        else:
            before = sum(sum(moment[light.at : light.at + light.size]) for moment in moments)
            if sum(map(sum, own)) < MOVES * before:
                own = _slid(moments, light, times, strong, number, strips.index(light) % 2 == 1)
        done.append(own)
    return b"".join(b"".join(parts) for parts in zip(*done, strict=True))


# ------------------------------------------------------------------ between the phrases
def small(x: float, way: float, back: bool, cells: int) -> float:
    """How bright the small light of a quiet stretch is at place `x` of a strip, 0 to 1. `way`: how far it has gone from one end to the other."""
    wide = max(SMALL, 1 / cells)
    return max(0.0, 1 - abs((1 - x if back else x) - way * (1 + 2 * wide) + wide) / wide)


def small_share(dark: float) -> float:
    """The most light of the small light, as a share of the lamp's in this mode. `dark`: the setting Darkness, 0 to 1."""
    return 0.5 - 0.3 * dark


def _steps(marks: Sequence[float], usual: float, first: int, last: int, fps: float) -> list[tuple[int, float]]:
    """The moments `first` to `last` cut at the marks: the number of each step, and for each of its moments how far it has gone."""
    out = []
    for n in range(first, last):
        t = n / fps + 1e-6
        k = bisect.bisect_right(marks, t) - 1
        gap = marks[k + 1] - marks[k] if 0 <= k < len(marks) - 1 else usual
        since = t - marks[k] if k >= 0 else t
        out.append((k, since / gap) if since < gap else (k + 1000 + int(since / gap), since / gap % 1))
    return out


def _runs(steps: Sequence[tuple[int, float]]) -> list[tuple[int, int]]:
    starts = [n for n in range(len(steps)) if not n or steps[n][0] != steps[n - 1][0]]
    return list(zip(starts, [*starts[1:], len(steps)], strict=True))


def _clearest(picture: bytes) -> tuple[int, int, int]:
    """The clearest colour of a picture of the curtain."""
    leds = list(zip(picture[0::3], picture[1::3], picture[2::3], strict=True))
    return max(leds, key=lambda led: (max(led) - min(led), max(led)))


def quiet(
    mode: ModeLight, first: int, last: int, beats: Sequence[float], bars: Sequence[float], share: float, shown: bytes, often: float, left: bytes, party: bool
) -> bytes:
    """The moments `first` to `last` of a stretch that belongs to the curtain: one small light at a time runs along the strips, on the beats in party and
    once a bar in normal, and one spot glows in each bar.

    The owner on 2026-12-30: with a high Darkness, the strips were dark for 43 seconds and seemed to have died. So the room stays dark, and still lives.
    `shown`: the curtain's pictures, `often` a second. They give the colour where the design has none. `left`: what is left of the designed light."""
    size, out = mode.everything.size, bytearray(left)
    long, short = _steps(bars, QUIET_BAR_S, first, last, mode.fps), _steps(beats, QUIET_BEAT_S, first, last, mode.fps)
    full, picture_bytes = 255 * math.sqrt(small_share(share)), 1200
    count, seen = len(shown) // picture_bytes, {}
    turns = {SPOT: 0, "strip": 0}
    spots = sum(light.kind == SPOT for light in mode.lights)

    def colour(light: Light, start: int, end: int) -> tuple[float, ...]:
        cells = []
        for n in (first + start, first + (start + end) // 2):
            data = bytes(mode.moments[n * size + light.at : n * size + light.at + light.size])
            cells += zip(data[0::3], data[1::3], data[2::3], strict=True)
        best = max(cells, key=max)
        if (top := max(best)) >= FAINT:
            return tuple(value * full / top for value in best)
        at = min(count - 1, _whole((first + start) / mode.fps * often))
        if at not in seen:
            seen[at] = _clearest(shown[at * picture_bytes : (at + 1) * picture_bytes])
        top = max(seen[at])
        return tuple(full * math.sqrt(value / top) for value in seen[at]) if top >= FAINT else ()

    for light in mode.lights:
        spot = light.kind == SPOT
        turn = turns[SPOT if spot else "strip"]
        turns[SPOT if spot else "strip"] += 1
        steps = long if spot or not party else short
        for start, end in _runs(steps):
            number = steps[start][0]
            if number % spots != turn if spot else number % 2 != turn % 2:
                continue
            if not (tone := colour(light, start, end)):
                continue
            back = number // 2 % 2 == 1
            for n in range(start, end):
                way = steps[n][1]
                for cell in range(light.cells):
                    gain = 1 - way if spot else small((cell + 0.5) / light.cells, way, back, light.cells)
                    if gain > 0:
                        at = n * size + light.at + 3 * cell
                        for c in range(3):
                            out[at + c] = max(out[at + c], _whole(tone[c] * gain))
    return bytes(out)


__all__ = ["SLIDES", "play", "quiet", "small", "small_share"]
