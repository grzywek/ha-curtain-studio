"""What the curtain and the lamps show in the countdown to the New Year (docs/adr/046). `left` is always the time to midnight in seconds; after midnight it is negative.

One picture carries the six hours: the curtain is a glass that fills with champagne. At first a few bubbles rise through a dark blue night, and the time stands still in
the middle of it. The level rises all evening, the bubbles get more and faster, and the colours get hotter. The figures grow with it:

- more than an hour: hours and minutes, calm;
- the last hour: minutes over seconds, as large as the curtain;
- the last minute: only the seconds, and each one hits;
- the last ten seconds: everything is black but the number, and the room is dark;
- midnight: a minute in which everything goes off at once, and then fireworks.

Everything is a function of `left`, so a picture can be drawn again, and the lamps' light can be made ahead for exactly the same fireworks. Light is linear. Pure Python: a picture
takes a few milliseconds.
"""

from __future__ import annotations

import colorsys
import math
import random
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Any, NamedTuple

from .lights_file import MODES, SPOT, STRIP, LightsFile

SIDE = 20
HOUR = 3600.0
STARTS = 6 * HOUR  # before midnight: from then on, the glass fills
SHOW = 120.0  # before midnight: from then on, the show has all lights of the home (the owner, 2026-12-31)
DARK = 10.0  # the last seconds, in which only the number shines
MADNESS = 60.0  # after midnight
FIREWORKS = 4 * 60.0  # after that: the lights are back five minutes after midnight
ENDS = -(MADNESS + FIREWORKS)
RATE = 30  # moments of the lamps a second
TOAST = 2.4  # seconds
MOST_LIGHT = 60_000  # red, green and blue of all LEDs together (docs/curtain-by-wire-pictures.md)

Colour = tuple[float, float, float]
Picture = list[float]  # red, green and blue of every LED, 0 to 1 and above
BLACK: Colour = (0.0, 0.0, 0.0)
CHAMPAGNE: Colour = (1.0, 0.52, 0.12)
GOLD: Colour = (1.0, 0.42, 0.03)
PALE: Colour = (1.0, 0.78, 0.42)
WHITE: Colour = (1.0, 0.86, 0.68)
FIRE: tuple[Colour, ...] = (GOLD, (0.0, 0.75, 1.0), (1.0, 0.0, 0.42), (0.1, 1.0, 0.25), (0.55, 0.05, 1.0), (1.0, 0.26, 0.0), PALE)

# The evening's colours: how long before midnight, the night above the champagne, the bubbles, the first figure and the second one.
EVENING: tuple[tuple[float, Colour, Colour, Colour, Colour], ...] = (
    (6 * HOUR, (0.0, 0.02, 0.10), CHAMPAGNE, PALE, CHAMPAGNE),
    (4 * HOUR, (0.0, 0.05, 0.12), CHAMPAGNE, PALE, (0.1, 0.7, 0.9)),
    (2 * HOUR, (0.05, 0.0, 0.14), (1.0, 0.40, 0.10), PALE, (0.45, 0.14, 1.0)),
    (1 * HOUR, (0.08, 0.0, 0.15), (1.0, 0.34, 0.08), PALE, (0.35, 0.16, 1.0)),
    (900.0, (0.12, 0.0, 0.14), (1.0, 0.30, 0.04), CHAMPAGNE, (0.0, 0.80, 1.0)),
    (60.0, (0.16, 0.0, 0.12), (1.0, 0.25, 0.02), GOLD, (0.05, 0.90, 0.75)),
)


def noise(*key: int) -> float:
    """The same number between 0 and 1 for the same key."""
    n = 2166136261
    for part in key:
        n = ((n ^ (part & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
        n ^= n >> 15
    return ((n * 2654435761) & 0xFFFFFFFF) / 0x100000000


def _mix(a: Colour, b: Colour, share: float) -> Colour:
    return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share, a[2] + (b[2] - a[2]) * share


def _times(colour: Colour, by: float) -> Colour:
    return colour[0] * by, colour[1] * by, colour[2] * by


def hue(turn: float) -> Colour:
    r, g, b = colorsys.hsv_to_rgb(turn % 1.0, 1.0, 1.0)
    return r**2.2, g**2.2, b**2.2


def _add(picture: Picture, x: int, y: int, colour: Colour, light: float) -> None:
    if 0 <= x < SIDE and 0 <= y < SIDE and light > 0:
        at = 3 * (y * SIDE + x)
        picture[at] += colour[0] * light
        picture[at + 1] += colour[1] * light
        picture[at + 2] += colour[2] * light


def _dot(picture: Picture, x: float, y: float, colour: Colour, light: float) -> None:
    """A point between LEDs: the four around it share its light."""
    x0, y0 = math.floor(x), math.floor(y)
    fx, fy = x - x0, y - y0
    for dx, wx in ((0, 1 - fx), (1, fx)):
        for dy, wy in ((0, 1 - fy), (1, fy)):
            _add(picture, x0 + dx, y0 + dy, colour, light * wx * wy)


def finished(picture: Picture) -> bytes:
    """As the curtain takes it. A picture with too much light gets darker as a whole, and so does nothing else."""
    out = [min(255.0, max(0.0, value) * 255) for value in picture]
    total = sum(out)
    share = min(1.0, MOST_LIGHT / total) if total else 1.0
    return bytes([int(value * share + 0.5) for value in out])


# ------------------------------------------------------------------ figures
SEGMENTS = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg"}
SMALL = {  # 5 wide and 7 high, for hours and minutes in one line
    "0": ".###. #...# #...# #...# #...# #...# .###.", "1": "..#.. .##.. ..#.. ..#.. ..#.. ..#.. .###.", "2": ".###. #...# ....# ..##. .#... #.... #####",
    "3": "####. ....# ....# .###. ....# ....# ####.", "4": "#...# #...# #...# ##### ....# ....# ....#", "5": "##### #.... ####. ....# ....# #...# .###.",
    "6": ".###. #.... #.... ####. #...# #...# .###.", "7": "##### ....# ...#. ..#.. ..#.. ..#.. ..#..", "8": ".###. #...# #...# .###. #...# #...# .###.",
    "9": ".###. #...# #...# .#### ....# ....# .###.",
}


@lru_cache(maxsize=200)
def figure(digit: str, wide: int, high: int, stroke: int) -> frozenset[tuple[int, int]]:
    """The LEDs of a figure of bars, like those of an alarm clock, from its top left."""
    middle = (high - stroke) // 2
    bars = {
        "a": (0, 0, wide, stroke), "g": (0, middle, wide, stroke), "d": (0, high - stroke, wide, stroke),
        "f": (0, 0, stroke, middle + stroke), "b": (wide - stroke, 0, stroke, middle + stroke),
        "e": (0, middle, stroke, high - middle), "c": (wide - stroke, middle, stroke, high - middle),
    }
    out = {(x, y) for name in SEGMENTS[digit] for x0, y0, w, h in [bars[name]] for x in range(x0, x0 + w) for y in range(y0, y0 + h)}
    if digit == "1":  # in the middle of its place, or the number looks as if it had slipped
        out = {(x - (wide - stroke) // 2, y) for x, y in out}
    return frozenset(out)


@lru_cache(maxsize=2000)
def number(text: str, top: int, wide: int, high: int, stroke: int, gap: int) -> frozenset[tuple[int, int]]:
    """A number in the middle of the curtain."""
    left = (SIDE - len(text) * wide - (len(text) - 1) * gap) // 2
    return frozenset((left + n * (wide + gap) + x, top + y) for n, digit in enumerate(text) for x, y in figure(digit, wide, high, stroke))


@lru_cache(maxsize=2000)
def in_a_line(hours: int, minutes: int, top: int) -> tuple[frozenset[tuple[int, int]], frozenset[tuple[int, int]]]:
    """Hours and minutes in small figures, and the colon between them."""
    out, left = set(), 0
    for digit, at in zip(f"{hours}{minutes:02d}", (0, 8, 14), strict=True):
        out |= {(left + at + x, top + y) for y, row in enumerate(SMALL[digit].split()) for x, mark in enumerate(row) if mark == "#"}
    return frozenset(out), frozenset({(6, top + 2), (6, top + 4)})


@lru_cache(maxsize=2000)
def in_a_narrow_line(hours: int, minutes: int, top: int) -> tuple[frozenset[tuple[int, int]], frozenset[tuple[int, int]]]:
    """The same for ten hours and more, which need four figures."""
    text = f"{hours:02d}{minutes:02d}"
    figures = {(1 + at + x, top + y) for digit, at in zip(text, (0, 4, 10, 14), strict=True) for x, y in figure(digit, 3, 7, 1)}
    return frozenset(figures), frozenset({(9, top + 2), (9, top + 4)})


def _room(picture: Picture, figures: frozenset[tuple[int, int]], leave: float) -> None:
    """What is behind a figure and right beside it gets dark, so that it can be read from the other end of the room."""
    near = {(x + dx, y + dy) for x, y in figures for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    for x, y in near:
        if 0 <= x < SIDE and 0 <= y < SIDE:
            at = 3 * (y * SIDE + x)
            share = 0.0 if (x, y) in figures else leave
            picture[at] *= share
            picture[at + 1] *= share
            picture[at + 2] *= share


def _write(picture: Picture, figures: frozenset[tuple[int, int]], colour: Colour, light: float, time: float, shimmer: float) -> None:
    """The figure is not flat: light wanders over it, like over metal."""
    for x, y in figures:
        wave = 1 - shimmer + shimmer * (0.5 + 0.5 * math.sin(0.55 * x + 0.35 * y - 2.1 * time))
        _add(picture, x, y, colour, light * wave)


# ------------------------------------------------------------------ the evening
def _palette(left: float) -> tuple[Colour, Colour, Colour, Colour]:
    for (above, *a), (below, *b) in zip(EVENING, EVENING[1:], strict=False):
        if left >= below:
            share = min(1.0, max(0.0, (above - left) / (above - below)))
            return tuple(_mix(x, y, share) for x, y in zip(a, b, strict=True))  # type: ignore[return-value]
    return EVENING[-1][1:]


def strength(left: float) -> float:
    """How far the evening has got, from 0 to 1. It counts for more the closer midnight is: half of it belongs to the last half hour."""
    left = min(STARTS, max(0.0, left))  # before that, the evening stands still
    return 1 - math.log1p(left / 90) / math.log1p(STARTS / 90)


def level(left: float) -> float:
    """The row in which the champagne ends. It rises evenly all evening: whoever looks at nine sees half a glass."""
    return SIDE - 1 - (SIDE - 2) * min(1.0, max(0.0, 1 - left / STARTS))


def _champagne(picture: Picture, left: float) -> None:
    time, power = -left, strength(left)
    night, gold, _first, _second = _palette(left)
    surface = level(left)
    swing = 0.35 + 0.9 * power
    for x in range(SIDE):
        top = surface + swing * (math.sin(0.55 * x + 0.8 * time) + 0.6 * math.sin(0.9 * x - 1.3 * time))
        for y in range(SIDE):
            under = y - top
            if under < 0:  # the night above, and it glows where the glass is close
                _add(picture, x, y, night, (0.35 + 0.65 * power) * (0.4 + 0.6 * math.exp(under / 4)))
            elif under < 1:  # the edge
                _add(picture, x, y, PALE, 0.10 + 0.22 * power)
            else:
                depth = 0.030 + 0.035 * power
                _add(picture, x, y, gold, depth * (1 + 0.8 * math.sin(0.4 * x + 0.5 * y + 0.7 * time) * math.sin(0.3 * y - 0.5 * time)))
    count, speed = 4 + int(34 * power), 1.1 + 6.5 * power * power
    for n in range(count):  # each bubble has a path of its own, and begins again at the bottom
        own = speed * (0.6 + 0.8 * noise(n, 1))
        way = (time * own + 40 * noise(n, 2)) / (SIDE + 6)
        turn, y = math.floor(way), SIDE + 2 - (way % 1) * (SIDE + 6)
        x = 1 + 18 * noise(n, turn, 3) + 0.8 * math.sin(0.9 * y + 6 * noise(n, 4))
        above = y < surface
        light = (0.30 + 0.55 * noise(n, turn, 5)) * (0.45 if above else 1.0)
        _dot(picture, x, y, _mix(PALE, gold, noise(n, turn, 6)), light)


def _stars(picture: Picture, left: float) -> None:
    """In the first hours, above the glass."""
    time, share = -left, min(1.0, max(0.0, (left - HOUR) / HOUR))
    for n in range(12):
        x, y = int(SIDE * noise(n, 11)), int((SIDE - 6) * noise(n, 12))
        if y < level(left) - 1:
            _add(picture, x, y, (0.55, 0.7, 1.0), share * 0.30 * max(0.0, math.sin(time * (0.25 + 0.3 * noise(n, 13)) + 6.3 * noise(n, 14))) ** 3)


def _toast(picture: Picture, left: float) -> None:
    """A wave of gold that runs up the glass every half hour, in the last hour every five minutes, and in the last ten minutes with each one."""
    every = HOUR / 2 if left > HOUR else 300.0 if left > 600 else 60.0
    since = (math.floor(left / every) + 1) * every - left
    if not 0 <= since < TOAST:
        return
    front = SIDE + 3 - (SIDE + 10) * since / TOAST
    for x in range(SIDE):
        edge = front + 1.5 * math.sin(0.7 * x + 3 * since)
        for y in range(SIDE):
            if 0 <= (behind := y - edge) < 7:
                _add(picture, x, y, GOLD if behind > 1.5 else PALE, 0.55 * (1 - behind / 7) ** 2 * (0.6 + 0.8 * noise(x, y, int(since * 15), 61)))


def _hit(left: float) -> float:
    """How long ago the last whole second began, from 0 to 1."""
    return math.ceil(left) - left if left != math.floor(left) else 0.0


def _evening(left: float) -> Picture:
    picture = [0.0] * (SIDE * SIDE * 3)
    time, power, whole = -left, strength(left), math.ceil(left)
    _night, _gold, first, second = _palette(left)
    _champagne(picture, left)
    if left > 60:
        _toast(picture, left)
    if left > HOUR:
        _stars(picture, left)
        minutes = math.ceil(left / 60)  # it says 6:00 until a minute has passed
        figures, colon = (in_a_line if minutes < 600 else in_a_narrow_line)(minutes // 60, minutes % 60, 6)
        _room(picture, figures | colon, 0.35)
        _write(picture, figures, first, 0.62 + 0.2 * power, time, 0.25)
        _write(picture, colon, second, 0.25 + 0.5 * (0.5 + 0.5 * math.cos(math.pi * time)), time, 0.0)
        return picture
    since = _hit(left)
    if left > 60:
        minutes, seconds = divmod(whole, 60)
        beat = math.exp(-5 * since) * min(1.0, 0.25 + power)
        above, below = number(f"{minutes:02d}", 0, 8, 9, 2, 2), number(f"{seconds:02d}", 11, 8, 9, 2, 2)
        _room(picture, above | below, 0.30)
        _write(picture, above, first, 0.55 + 0.2 * power, time, 0.25)
        _write(picture, below, second, 0.42 + 0.55 * beat, time, 0.20)
        return picture
    # The last minute: a ring runs out of each second, and it gets hotter all the time.
    heat = 1 - (left - DARK) / (60 - DARK)
    colour = hue(0.93 - 0.35 * noise(whole, 21))
    for x in range(SIDE):
        for y in range(SIDE):
            away = math.hypot(x - 9.5, y - 9.5) - 19 * since
            if abs(away) < 1.6:
                _add(picture, x, y, colour, (0.35 + 0.5 * heat) * (1 - since) * (1 - abs(away) / 1.6))
    figures = number(f"{whole:02d}", 1, 9, 18, 3, 2)
    _room(picture, figures, 0.15)
    _write(picture, figures, _mix(WHITE, first, since), 0.45 + 0.55 * math.exp(-4 * since), time, 0.15)
    return picture


def _last_seconds(left: float) -> Picture:
    """Black, and a number that burns out until the next one hits. The last three leave a ring behind."""
    picture = [0.0] * (SIDE * SIDE * 3)
    whole, since = max(1, math.ceil(left)), _hit(left)
    figures = number("10", 1, 9, 18, 3, 2) if whole == 10 else number(str(whole), 1, 13, 18, 4, 0)
    burnt = _mix(WHITE, _mix(GOLD, (1.0, 0.04, 0.10), (DARK - whole) / DARK), min(1.0, 2.2 * since))
    light = 1.0 if since < 0.14 else math.exp(-1.9 * (since - 0.14))
    _write(picture, figures, burnt, light, since, 0.10)
    if whole <= 3:
        for x in range(SIDE):
            for y in range(SIDE):
                away = math.hypot(x - 9.5, y - 9.5) - 26 * since
                if abs(away) < 1.2 and (x, y) not in figures:
                    _add(picture, x, y, burnt, 0.7 * (1 - since) * (1 - abs(away) / 1.2))
    return picture


# ------------------------------------------------------------------ midnight
class Scene(NamedTuple):
    """A part of the first minute: when it begins after midnight, and what it is."""

    at: float
    what: str


SCENES: tuple[Scene, ...] = (
    Scene(0.0, "blast"), Scene(2.5, "year"), Scene(7.5, "rays"), Scene(13.0, "strobe"), Scene(15.0, "year"), Scene(20.0, "rings"), Scene(26.0, "confetti"),
    Scene(32.0, "strobe"), Scene(34.0, "rays"), Scene(40.0, "year"), Scene(45.0, "rings"), Scene(50.0, "confetti"), Scene(55.0, "strobe"), Scene(57.0, "blast"),
)
PULSE = 0.5  # seconds: everything in the first minute moves with this pulse, 120 beats a minute
STROBE = 2 / 15  # a flash of a strobe with the darkness after it takes two pictures of the curtain: 7.5 a second
SLOW_STROBE = 6 / 15  # for a home that has not confirmed the warning of Party: 2.5 a second


def scene(after: float) -> tuple[Scene, float]:
    """The scene at this time after midnight, and how long it has been going on."""
    now = next(each for each in reversed(SCENES) if after >= each.at)
    return now, after - now.at


def _madness(after: float, year: int, fast: bool) -> Picture:
    picture = [0.0] * (SIDE * SIDE * 3)
    what, since = scene(after)
    beat, pulse = math.floor(after / PULSE), (after % PULSE) / PULSE
    kick = math.exp(-3.5 * pulse)
    base = 0.137 * beat
    if what.what == "strobe":
        length = STROBE if fast else SLOW_STROBE
        flash = math.floor(after / length + 1e-6)
        if after / length - flash < 0.5 - 1e-6:
            colour = WHITE if flash % 3 == 0 else hue(0.61 * flash)
            for x in range(SIDE):
                for y in range(SIDE):
                    if (x // 4 + y // 4 + flash) % 2 == 0:
                        _add(picture, x, y, colour, 0.9)
        return picture
    for x in range(SIDE):
        for y in range(SIDE):
            dx, dy = x - 9.5, y - 9.5
            away = math.hypot(dx, dy)
            if what.what == "blast":
                edge = 24 * since
                if away < edge:
                    _add(picture, x, y, _mix(WHITE, hue(0.10 - 0.05 * since - away / 110), min(1.0, 1.4 * since)), max(0.0, 1.2 * math.exp(-1.5 * since) + 0.5 * noise(x, y, beat) ** 6))
            elif what.what == "rays":
                turn = math.atan2(dy, dx) / (2 * math.pi)
                ray = (turn * 6 + 0.35 * since * (1 if beat % 8 < 4 else -1)) % 1
                if ray < 0.42 and away > 1:
                    _add(picture, x, y, hue(base + 0.5 * (math.floor(turn * 6 + 0.35 * since) % 2)), (0.30 + 0.65 * kick) * (1 - abs(ray / 0.42 - 0.5)))
            elif what.what == "rings":
                ring = (away / 5 - 2 * after) % 1
                if ring < 0.45:
                    _add(picture, x, y, hue(base + 0.33 * (math.floor(away / 5 - 2 * after) % 3)), (0.35 + 0.6 * kick) * (1 - ring))
            elif what.what == "confetti":
                fall = (y + 9 * after * (0.6 + 0.8 * noise(x, 31))) / 5
                if noise(x, math.floor(fall), 32) < 0.45 and fall % 1 < 0.45:
                    _add(picture, x, y, FIRE[int(7 * noise(x, math.floor(fall), 33))], 0.45 + 0.5 * kick)
            elif what.what == "year":
                if noise(x, y, beat, 34) > 0.86:
                    _add(picture, x, y, hue(base + 0.5), 0.8 * kick)
    if what.what == "year":
        text = f"{year:04d}"
        above, below = number(text[:2], 0, 8, 9, 2, 2), number(text[2:], 11, 8, 9, 2, 2)
        _room(picture, above | below, 0.1)
        _write(picture, above, _mix(hue(base), WHITE, kick), 0.45 + 0.55 * kick, after, 0.0)
        _write(picture, below, _mix(hue(base + 0.33), WHITE, kick), 0.45 + 0.55 * kick, after, 0.0)
    return picture


# ------------------------------------------------------------------ fireworks
RISE = 1.0  # seconds that a rocket flies
GLOWS = 2.4  # and that its sparks do


class Rocket(NamedTuple):
    bursts: float  # seconds after midnight
    x: float
    y: float
    size: float
    colour: Colour
    other: Colour
    number: int


@lru_cache(maxsize=1)
def rockets() -> tuple[Rocket, ...]:
    """All of them, the same every year. They come in waves, and the last ones all at once."""
    dice, out, at = random.Random(2027), [], MADNESS + 0.4
    end = MADNESS + FIREWORKS
    while at < end - GLOWS:
        wave = 0.5 + 0.5 * math.sin((at - MADNESS) / 11)
        for _ in range(3 if dice.random() < 0.12 + 0.2 * wave else 1):
            colour, other = dice.sample(FIRE, 2)
            out.append(Rocket(at + dice.uniform(0, 0.25), dice.uniform(3.5, 15.5), dice.uniform(3.5, 10.5), dice.uniform(4.5, 9.5), colour, other, len(out)))
        at += dice.uniform(0.35, 0.8) if at > end - 30 else dice.uniform(0.8, 2.4) - 0.7 * wave
    return tuple(sorted(out))


@lru_cache(maxsize=4)
def _bursting(second: int) -> tuple[Rocket, ...]:
    """The rockets to look at in this second."""
    return tuple(each for each in rockets() if second - GLOWS - 1 <= each.bursts <= second + RISE + 1)


def _fireworks(after: float) -> Picture:
    picture = [0.0] * (SIDE * SIDE * 3)
    for each in _bursting(int(after)):
        since = after - each.bursts
        if -RISE <= since < 0:  # it rises, and gets slower
            way = 1 - (since / RISE) ** 2
            y = SIDE - (SIDE - each.y) * way
            for tail in range(4):
                _dot(picture, each.x + 0.25 * math.sin(9 * since), y + tail, CHAMPAGNE, 0.55 * 0.45**tail)
        elif 0 <= since < GLOWS:
            reach, left = each.size * (1 - math.exp(-3.2 * since)), 1 - since / GLOWS
            if since < 0.10:
                for x in range(SIDE):
                    for y in range(SIDE):
                        near = 1 - math.hypot(x - each.x, y - each.y) / 5
                        _add(picture, x, y, WHITE, max(0.0, near))
            for n in range(26):
                turn, far = 2 * math.pi * (n / 26 + 0.02 * noise(each.number, n, 41)), reach * (1.0 if n % 2 else 0.62)
                colour = each.colour if n % 2 else each.other
                twinkle = 1.0 if since < 0.9 else 0.35 + 1.1 * noise(each.number, n, int(after * 15))
                _dot(picture, each.x + far * math.cos(turn), each.y + far * math.sin(turn) + 1.6 * since * since, colour, 0.95 * left**1.4 * twinkle)
    return picture


def picture(left: float, year: int, *, fast: bool = True) -> bytes:
    """The curtain's picture: red, green and blue of every LED in rows from the top left, as linear light. `fast`: the strobes may flash more than three times a second."""
    if left > DARK:
        return finished(_evening(min(left, 99 * HOUR)))
    if left > 0:
        return finished(_last_seconds(left))
    if left > -MADNESS:
        return finished(_madness(-left, year, fast))
    return finished(_fireworks(-left)) if left > ENDS else bytes(SIDE * SIDE * 3)


# ------------------------------------------------------------------ the lamps
def _before(left: float, places: Sequence[float], lamp: int, count: int) -> list[Colour]:
    """The last two minutes: the room is almost dark, and it beats with the seconds, stronger and stronger. Then the darkness."""
    if left <= DARK:
        return [BLACK] * len(places)
    far, second, since = 1 - (left - DARK) / (SHOW - DARK), math.ceil(left), _hit(left)
    fades = min(1.0, (left - DARK) / 0.4)
    beat, colour = math.exp(-4.5 * since) * (0.10 + 0.75 * far * far), _mix(GOLD, hue(0.93 - 0.35 * noise(second, 21)), far)
    if len(places) == 1:  # the lamps of the ceiling take turns, and beat together in the last half minute
        return [_times(colour, fades * beat if left <= 40 or second % count == lamp % count else 0.0)]
    return [_times(colour, fades * (beat + (0.015 + 0.035 * far) * (0.5 + noise(lamp, k, second // 2, 71)))) for k in range(len(places))]


def _lamp(after: float, places: Sequence[float], lamp: int, count: int, fast: bool) -> list[Colour]:
    """A strip or a lamp at this time after midnight. `places`: where its cells are along it, 0 to 1."""
    if after < 0:
        return _before(-after, places, lamp, count)
    if after >= MADNESS:
        out = [BLACK] * len(places)
        for each in _bursting(int(after)):
            since = after - each.bursts
            if not 0 <= since < GLOWS or (len(places) == 1 and each.number % count != lamp % count):
                continue  # each lamp has rockets of its own; a strip shows them all
            flash, glow = math.exp(-9 * since), 0.55 * math.exp(-2.2 * since)
            for k, x in enumerate(places):
                spark = 1.0 if len(places) == 1 else 0.25 + 1.5 * noise(each.number, k, int(after * 12)) ** 2
                colour = _mix(each.colour if (k + each.number) % 2 else each.other, WHITE, flash)
                share = (0.9 * flash + glow * spark) * (1.0 if len(places) == 1 else 0.35 + 0.65 * math.exp(-(((x - each.x / SIDE) / 0.35) ** 2)))
                out[k] = max(out[k][0], colour[0] * share), max(out[k][1], colour[1] * share), max(out[k][2], colour[2] * share)
        return out
    what, since = scene(after)
    beat, pulse = math.floor(after / PULSE), (after % PULSE) / PULSE
    kick = math.exp(-4.0 * pulse)
    if what.what == "strobe":
        length = STROBE if fast else SLOW_STROBE
        flash = math.floor(after / length + 1e-6)
        on = after / length - flash < 0.5 - 1e-6
        return [WHITE if flash % 3 == 0 else hue(0.61 * flash)] * len(places) if on else [BLACK] * len(places)
    if what.what == "blast":
        return [_times(_mix(WHITE, GOLD, min(1.0, since / 1.5)), min(1.0, 1.3 * math.exp(-0.9 * since)) * (1 if since < 0.4 else 0.5 + 0.5 * noise(lamp, k, int(after * 12)))) for k in range(len(places))]
    colour, other = hue(0.137 * beat + 0.21 * lamp), hue(0.137 * beat + 0.5)
    if len(places) == 1:  # the lamps of the ceiling take turns, and strike together on every fourth beat
        on = beat % 4 == 0 or beat % count == lamp % count
        return [_times(_mix(colour, WHITE, 0.6 * kick), kick if on else 0.0)]
    if what.what == "confetti":
        return [_times(FIRE[int(7 * noise(lamp, k, beat, 51))], kick if noise(lamp, k, beat, 52) < 0.6 else 0.05) for k in range(len(places))]
    half = [(x < 0.5) == (beat % 2 == 0) for x in places]  # its halves take turns. Nothing runs along a strip (docs/adr/038)
    return [_times(_mix(colour if first else other, WHITE, 0.5 * kick), kick if first else 0.35 * kick) for first in half]


def lights(lamps: Sequence[dict[str, Any]], *, fast: bool = True, seconds: float = SHOW + MADNESS + FIREWORKS) -> LightsFile:
    """The lamps' light from SHOW seconds before midnight on, as a lights file that plays as it is. For an executor: some seconds for a room."""
    known = [{"id": lamp["id"], "kind": STRIP if "wled" in lamp else SPOT, "cells": lamp["cells"] if "wled" in lamp else 1} for lamp in lamps]
    places = [[k / max(1, each["cells"] - 1) for k in range(each["cells"])] for each in known]
    spots = max(1, sum(each["kind"] == SPOT for each in known))
    numbers, seen = [], 0
    for each in known:
        numbers.append(seen)
        seen += each["kind"] == SPOT
    byte: Callable[[float], int] = lambda light: int(255 * math.sqrt(min(1.0, max(0.0, light))) + 0.5)
    out, dark = bytearray(), bytes(3 * sum(each["cells"] for each in known))
    for n in range(round(seconds * RATE)):
        after = n / RATE - SHOW
        if -DARK <= after < 0:
            out += dark
            continue
        if after > MADNESS and n % 2:  # half as many moments are enough for sparks, and the lamps' light is made in half the time
            out += out[-len(dark):]
            continue
        for number_, where in zip(numbers, places, strict=True):
            out += bytes(byte(value) for cell in _lamp(after, where, number_, spots, fast) for value in cell)
    header = {
        "song": {"title": "New Year", "artist": "Curtain Studio", "duration": seconds, "uris": []}, "choreography": "", "made": "", "by": "Curtain Studio",
        "designer": "automatic", "idea": "Two minutes that beat with the seconds, ten dark ones, a minute of everything at once, and fireworks.",
        "lights": known, "modes": [{"id": mode, "fps": RATE} for mode in MODES], "as_designed": True,
    }
    return LightsFile(header, bytes(out) * len(MODES))
