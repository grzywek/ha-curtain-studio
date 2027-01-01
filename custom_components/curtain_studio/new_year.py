"""The New Year's film (docs/adr/049): three minutes in full colour that begin again where they end, for the days after midnight. There is no sound to it.

One spark leads through it. A sparkler catches fire in the dark and writes the year into the air. The figures crumble into snow, the snow shows the roofs of a town, and its windows
light up. Fireworks rise over it, and the sparks of the last one become the year again. Two glasses meet, their bubbles rise, and the wishes pass by with the spark below them. Then
the sun of the first morning comes up behind the roofs, and shrinks to the spark of the beginning.

What it keeps to:

- **Gold leads**, and it shimmers through rose and violet to azure and back. Snow, glass and roofs are cold.
- **Sharp shapes on black.** A spark is one LED, and what falls is at most two, one above the other. Before something big comes, it is dark for a moment.
- **Nothing flashes all over.** People pass by who did not choose to look, so only single LEDs sparkle fast, and two rockets never burst within half a second.

Everything is a function of the time, as in countdown_art.py, where the noise and the small figures come from. Light is linear. Pure Python: a picture takes about a millisecond.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from functools import lru_cache
from typing import NamedTuple

from . import countdown_art as art
from .countdown_art import GOLD, PALE, SIDE, WHITE, Colour, Picture, _add, _dot, _mix, noise
from .font import FONTS
from .prelude_rgb import FPS, bell, ease

LENGTH = 180.0
WISHES = "SZCZĘŚLIWEGO NOWEGO ROKU"
FAINTEST = 7  # of 255. Below that, an LED has hardly a colour (docs/curtain-by-wire-pictures.md), and it stays dark

EMBER: Colour = (1.0, 0.17, 0.01)
ROSE: Colour = (1.0, 0.07, 0.24)
VIOLET: Colour = (0.45, 0.05, 1.0)
AZURE: Colour = (0.0, 0.55, 1.0)
SNOW: Colour = (0.50, 0.74, 1.0)
GLASS: Colour = (0.10, 0.75, 0.90)
WALL: Colour = (0.16, 0.10, 0.46)
SHIMMER = (GOLD, (1.0, 0.24, 0.05), ROSE, (0.80, 0.05, 0.62), VIOLET, AZURE)

# When each part begins, in seconds.
WRITES, CRUMBLES, SETTLES, ROCKETS, NUMBER, EMPTIES, TOAST, CLINK, WORDS, DAWN = 13.5, 36.0, 47.0, 67.0, 98.0, 107.0, 110.5, 120.0, 131.5, 155.5
CORE = (9.5, 9.0)  # where the sparkler burns, and where the sun ends

Place = tuple[float, float]


def shimmer(turn: float) -> Colour:
    """A colour of the film's palette: gold at 0, azure at 0.5, and the same way back, so no two colours meet that make grey."""
    way = (1 - abs((turn % 1.0) * 2 - 1)) * (len(SHIMMER) - 1)
    at = min(int(way), len(SHIMMER) - 2)
    return _mix(SHIMMER[at], SHIMMER[at + 1], way - at)


def between(t: float, start: float, end: float) -> float:
    """From 0 at `start` to 1 at `end`, gently."""
    return ease((t - start) / (end - start))


def _point(picture: Picture, x: float, y: float, colour: Colour, light: float) -> None:
    """One LED, the nearest. Sparks are so fast that they need nothing between the LEDs."""
    _add(picture, round(x), round(y), colour, light)


def _fall(picture: Picture, x: float, y: float, colour: Colour, light: float) -> None:
    """Something slow that rises or falls: two LEDs of a column share its light, and it stays as narrow as one."""
    top = math.floor(y)
    _add(picture, round(x), top, colour, light * (1 - (y - top)))
    _add(picture, round(x), top + 1, colour, light * (y - top))


# ------------------------------------------------------------------ the spark
def _burn(picture: Picture, t: float, where: Callable[[float], Place | None], reach: Callable[[float], float], count: int, own: int) -> None:
    """A sparkler: needles of light that fly off a burning point, get redder and go out. Some of them break up into a little star.

    Each spark starts where the point was when it was born, so a point that moves leaves them behind."""
    for n in range(count):
        life = 0.35 + 0.5 * noise(own, n, 1)
        way = t / life + noise(own, n, 2)
        turn, age = math.floor(way), way % 1
        born = t - age * life
        far = reach(born)
        if far <= 0 or (place := where(born)) is None:
            continue
        angle = 2 * math.pi * noise(own, n, turn, 3)
        flown = far * (0.45 + 0.55 * noise(own, n, turn, 4)) * (1 - math.exp(-2.6 * age)) / 0.926
        x, y = place[0] + flown * math.cos(angle), place[1] + flown * math.sin(angle) + 0.16 * far * age * age
        colour = _mix(PALE, GOLD, 2.5 * age) if age < 0.4 else _mix(GOLD, EMBER, (age - 0.4) / 0.6)
        light = 1.0 - 0.75 * age
        _point(picture, x, y, colour, light)
        if far > 4:
            for back in (1, 2):
                _point(picture, x - back * math.cos(angle), y - back * math.sin(angle), colour, 0.45 * light / back)
            if 0.66 < age < 0.86 and noise(own, n, turn, 5) > 0.6:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    _add(picture, round(x) + dx, round(y) + dy, PALE, 0.55)
    if (place := where(t)) is not None:
        _dot(picture, *place, WHITE, 1.0)


def _sparkler(picture: Picture, t: float) -> None:
    """The ember glows, catches, burns higher and higher, and gathers itself before it takes off."""
    if t < 3.0:
        glow = (0.55 + 0.20 * math.sin(2.4 * t) * min(1.0, t)) * (1 + 0.8 * between(t, 2.3, 3.0))
        _dot(picture, *CORE, EMBER if t < 2.3 else _mix(EMBER, PALE, between(t, 2.3, 3.0)), 1.3 * glow)
        return

    def reach(born: float) -> float:
        if born < 2.8 or born > WRITES:
            return 0.0
        return 2.0 + 8.5 * between(born, 3.5, 9.5) - 7.5 * between(born, 11.6, WRITES - 0.2) + 0.8 * math.sin(5 * born)

    _burn(picture, t, lambda at: CORE if at < WRITES else None, reach, 28, 11)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):  # the hot middle
        if t < WRITES:
            _add(picture, round(CORE[0]) + dx, round(CORE[1]) + dy, GOLD, 0.45 * between(t, 4, 7))


# ------------------------------------------------------------------ the year, written by hand
FIGURES = {  # drawn by hand, 8 wide and 9 high
    "0": "..####.. .######. ###..### ##....## ##....## ##....## ###..### .######. ..####..", "1": "...##... ..###... .####... ...##... ...##... ...##... ...##... .######. .######.",
    "2": ".######. ######## ##....## .....### ....###. ..####.. .###.... ######## ########", "3": ".######. ######## ##...### ....###. ..####.. ....#### ##....## ######## .######.",
    "4": "....###. ...####. ..##.##. .##..##. ##...##. ######## ######## .....##. .....##.", "5": "######## ######## ##...... ######.. #######. .....### ##....## #######. .#####..",
    "6": "..#####. .######. ###..... ##.###.. #######. ###..### ##....## ######## .######.", "7": "######## ######## .....### ....###. ....##.. ...###.. ...##... ..###... ..##....",
    "8": ".######. ######## ##....## .######. .######. ##....## ##....## ######## .######.", "9": ".######. ######## ##....## ######## .####### ......## .....### .######. .#####..",
}
STROKES: dict[str, tuple[tuple[Place, ...], ...]] = {  # the way of the hand, line by line
    "0": (((3.5, 0.5), (1, 2), (0.5, 4), (1, 6), (3.5, 7.5), (6, 6), (6.5, 4), (6, 2), (3.5, 0.5)),), "1": (((1.5, 2), (3.5, 0.5), (3.5, 7.5)), ((1.5, 7.5), (6, 7.5))),
    "2": (((0.5, 2), (2, 0.5), (5, 0.5), (6.5, 2), (5.5, 4), (0.7, 7), (1, 7.5), (7, 7.5)),), "3": (((0.5, 1.5), (2, 0.5), (5, 0.5), (6.5, 1.8), (3, 4), (6.5, 6), (5, 7.5), (2, 7.5), (0.5, 6.2)),),
    "4": (((5, 0.5), (0.5, 5), (7, 5.5)), ((5.5, 1), (5.5, 8))), "5": (((7, 0.5), (0.5, 0.5), (0.5, 3.5), (4.5, 3.5), (6.5, 5.5), (5, 7.5), (2, 7.5), (0.5, 6.5)),),
    "6": (((6, 0.5), (2.5, 0.5), (0.5, 3), (0.5, 6), (2, 7.5), (5, 7.5), (6.5, 6), (5, 4), (1, 4.5)),), "7": (((0, 0.5), (6.8, 0.5), (4.5, 4), (2.5, 8)),),
    "8": (((3.5, 3.5), (0.7, 2), (2, 0.5), (5, 0.5), (6.3, 2), (0.5, 5.5), (2, 7.5), (5, 7.5), (6.5, 5.5), (3.5, 3.5)),), "9": (((6.3, 3), (2, 3.7), (0.5, 2), (2, 0.5), (5, 0.5), (6.5, 2), (6.5, 5), (5, 7), (1.5, 7.7)),),
}
PEN = 11.5  # LEDs a second
LIFTED = 14.0


class Written:
    """The year as the spark writes it: where the spark is at each moment, and when each LED catches light."""

    def __init__(self, year: int) -> None:
        self.way: list[tuple[float, float, float]] = [(WRITES, *CORE)]  # when the spark is where
        self.lit: dict[tuple[int, int], float] = {}
        for n, digit in enumerate(f"{year:04d}"[-4:]):
            left, top = 1 + 10 * (n % 2), 11 * (n // 2)
            ink: list[tuple[float, float, float]] = []
            for line in STROKES[digit]:
                for k, (x, y) in enumerate(line):
                    when, x0, y0 = self.way[-1]
                    far = math.hypot(left + x - x0, top + y - y0)
                    self.way.append((when + far / (PEN if k else LIFTED), left + x, top + y))
                    if k:
                        steps = max(1, round(8 * far))
                        ink += [(when + far / PEN * i / steps, x0 + (left + x - x0) * i / steps, y0 + (top + y - y0) * i / steps) for i in range(steps + 1)]
            for y, row in enumerate(FIGURES[digit].split()):
                for x, mark in enumerate(row):
                    if mark == "#":
                        away = [(math.hypot(left + x - px, top + y - py), when) for when, px, py in ink]
                        self.lit[left + x, top + y] = next((when for far, when in away if far < 1.1), min(away)[1])
        self.done = self.way[-1][0]

    def spark(self, t: float) -> Place | None:
        if not WRITES <= t <= self.done:
            return None
        for (t0, x0, y0), (t1, x1, y1) in zip(self.way, self.way[1:], strict=False):
            if t <= t1:
                share = (t - t0) / (t1 - t0) if t1 > t0 else 1.0
                return x0 + (x1 - x0) * share, y0 + (y1 - y0) * share
        return None


@lru_cache(maxsize=4)
def written(year: int) -> Written:
    return Written(year)


def _year(picture: Picture, t: float, year: int) -> None:
    own = written(year)
    _burn(picture, t, own.spark, lambda born: 4.2 if WRITES <= born < own.done else 0.0, 26, 12)
    colours = between(t, own.done - 0.5, own.done + 2.5)
    for (x, y), lit in own.lit.items():
        if (age := t - lit) < 0:
            continue
        # It lets go from the bottom up, falls, and is a snowflake by the time it has left its place.
        falls = t - (CRUMBLES + 5.0 * (0.62 * (SIDE - 1 - y) / (SIDE - 1) + 0.38 * noise(x, y, 21)))
        wave = 0.5 + 0.5 * math.sin(0.45 * x + 0.35 * y - 1.7 * t)
        ink = _mix(WHITE, GOLD, min(1.0, 1.6 * age))
        colour = _mix(ink, shimmer(colours * (0.022 * x + 0.030 * y - 0.085 * (t - own.done))), colours)
        light = 1.0 - (0.15 + 0.25 * wave) * min(1.0, age)
        if falls <= 0:
            _add(picture, x, y, colour, light)
            continue
        down = 4.6 * (falls - 0.5 * (1 - math.exp(-2 * falls)))
        _fall(picture, x + 0.7 * math.sin(1.6 * falls + 6 * noise(x, y, 22)) * min(1.0, falls), y + down, _mix(colour, SNOW, min(1.0, 1.2 * falls)), light * (1 - 0.35 * min(1.0, falls)))


# ------------------------------------------------------------------ snow and the town
TOWN = (  # its lowest eight rows. s: a roof with snow on it, |: a wall, _: snow on the ground
    "................s.|.",
    "...s...........s.s|.",
    "..s.s.........s...s.",
    ".s...s...s...s.....s",
    "s.....s.s.s..|.....|",
    "|.....|s...s.|.....|",
    "|.....||...|.|.....|",
    "____________________",
)
STREET = SIDE - len(TOWN)  # the row of the first one
ROOFS = tuple(next(STREET + n for n, row in enumerate(TOWN) if row[x] != ".") for x in range(SIDE))  # where the snow stops on each column
WINDOWS = (((2, 17), (2, 18)), ((9, 18),), ((15, 16),), ((17, 18),), ((4, 17), (4, 18)), ((17, 16),), ((15, 18),))  # in the order in which they light up


def _snow(picture: Picture, t: float, start: float, end: float, roofs: bool) -> None:
    """Flakes that are near are bright and fall faster. They end on the roofs."""
    for n in range(34):
        near = noise(n, 31)
        speed = 2.2 + 3.0 * near
        way = t * speed / (SIDE + 3) + noise(n, 32)
        turn, y = math.floor(way), (way % 1) * (SIDE + 3) - 2
        born = (turn - noise(n, 32)) * (SIDE + 3) / speed
        if not start <= born <= end:
            continue
        x = SIDE * noise(n, turn, 33) + 0.9 * math.sin(0.9 * t + 6 * noise(n, 34))
        if roofs and y > ROOFS[max(0, min(SIDE - 1, round(x)))] - 0.5:
            continue
        _fall(picture, x, y, SNOW, 0.35 + 0.6 * near)


def _town(picture: Picture, t: float, snow: Callable[[int], float], walls: float, windows: Callable[[int], float], glow: Colour = art.BLACK) -> None:
    """Snow on the roofs and on the ground, a line for each wall, and windows. The houses hide what is behind them. `glow`: light from the sky on the snow."""
    for x in range(SIDE):
        white = snow(x)
        for y in range(ROOFS[x], SIDE):
            at = 3 * (y * SIDE + x)
            picture[at : at + 3] = [value * (1 - max(white, walls)) for value in picture[at : at + 3]]
            mark = TOWN[y - STREET][x]
            if mark == "|":
                _add(picture, x, y, WALL, walls)
            elif mark != ".":
                light = white * (1.0 if mark == "s" else 0.72)
                _add(picture, x, y, SNOW, light * (0.55 + 0.08 * math.sin(0.8 * x + 0.9 * t)))
                _add(picture, x, y, glow, light)
    for n, window in enumerate(WINDOWS):
        for x, y in window:
            _add(picture, x, y, _mix(GOLD, PALE, 0.35 * noise(n, 41)), windows(n) * (0.84 + 0.10 * math.sin(1.3 * t + 7 * noise(n, 42))))


# ------------------------------------------------------------------ fireworks
RISE = 0.9  # seconds that a rocket flies


class Rocket(NamedTuple):
    bursts: float
    x: float
    y: float
    size: float
    colour: Colour
    other: Colour  # what its sparks turn into
    kind: str


class Kind(NamedTuple):
    sparks: int
    life: float  # seconds
    tail: int  # how many points a spark draws
    falls: float
    even: float  # 1: all sparks fly equally far


KINDS = {"peony": Kind(30, 2.0, 2, 0.9, 0.45), "ring": Kind(24, 1.8, 1, 0.5, 1.0), "palm": Kind(9, 2.2, 5, 1.0, 0.9), "crackle": Kind(30, 2.3, 1, 0.9, 0.5), "willow": Kind(26, 3.6, 5, 1.15, 0.55)}
# Six with time to look at each, the last one big and slow. A dark moment. Then they come closer and closer together, until three golden willows cover the sky.
SHELLS = tuple(Rocket(*each) for each in (
    (69.0, 9.5, 5.5, 7.5, GOLD, ROSE, "peony"), (71.0, 4.5, 6.0, 5.5, AZURE, VIOLET, "ring"), (72.7, 14.5, 5.5, 7.5, VIOLET, ROSE, "palm"), (74.4, 5.5, 5.0, 7.0, ROSE, GOLD, "peony"),
    (76.0, 14.0, 6.0, 6.5, GOLD, PALE, "crackle"), (77.8, 9.5, 3.5, 11.0, GOLD, EMBER, "willow"),
    (83.0, 5.0, 5.5, 7.0, GLASS, AZURE, "peony"), (84.1, 14.5, 6.0, 6.0, VIOLET, AZURE, "ring"), (85.2, 9.5, 5.0, 8.5, GOLD, EMBER, "palm"), (86.2, 4.5, 6.5, 6.5, ROSE, PALE, "crackle"),
    (87.1, 15.0, 4.5, 7.0, AZURE, VIOLET, "peony"), (88.0, 6.0, 4.5, 7.0, VIOLET, ROSE, "peony"), (88.8, 14.0, 6.5, 6.0, GOLD, ROSE, "ring"), (89.6, 9.5, 5.0, 8.5, ROSE, VIOLET, "palm"),
    (90.3, 4.0, 6.0, 6.5, GOLD, PALE, "crackle"), (91.0, 15.5, 5.0, 7.0, GLASS, AZURE, "peony"), (91.6, 8.0, 4.0, 7.5, VIOLET, ROSE, "peony"),
    (92.5, 4.5, 3.0, 9.0, GOLD, EMBER, "willow"), (93.1, 15.0, 3.0, 9.0, GOLD, EMBER, "willow"), (93.7, 9.5, 2.5, 13.0, PALE, GOLD, "willow"),
))


def _rises(picture: Picture, x: float, y: float, left: float) -> None:
    """A rocket on its way up, `left` seconds before it bursts. It gets slower."""
    at = SIDE - (SIDE - y) * (1 - (left / RISE) ** 2)
    for tail in range(4):
        _point(picture, x + 0.3 * math.sin(9 * left), at + tail, PALE if tail == 0 else GOLD, 0.95 * 0.5**tail)


def _burst(picture: Picture, number: int, each: Rocket, since: float) -> None:
    """The sparks of a rocket. Each draws a line behind it, and turns from white to its colour, and to another one before it goes out."""
    kind = KINDS[each.kind]
    if since < 0.14:  # the heart, small
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            _add(picture, round(each.x) + dx, round(each.y) + dy, _mix(WHITE, each.colour, since / 0.14), 1.0)
    for n in range(kind.sparks):
        lasts = kind.life * (0.65 + 0.35 * noise(number, n, 43))
        if since >= lasts:
            continue
        angle = 2 * math.pi * (n + (0 if each.kind == "ring" else 0.6 * noise(number, n, 44))) / kind.sparks - math.pi / 2
        far = each.size * (kind.even + (1 - kind.even) * noise(number, n, 45))
        old = since / lasts
        colour = _mix(WHITE, each.colour, 5 * since) if since < 0.2 else _mix(each.colour, each.other, max(0.0, 2 * old - 1))
        light = 1.1 * (1 - old) ** 0.7
        if each.kind == "crackle" and old > 0.4:
            light, colour = (1.0 if noise(number, n, int(since * FPS), 46) > 0.62 else 0.0), PALE
        drawn = set()
        for k in range(kind.tail):
            if (age := since - 0.085 * k) < 0:
                break
            flown = far * (1 - math.exp(-2.9 * age))
            point = round(each.x + flown * math.cos(angle)), round(each.y + flown * math.sin(angle) + kind.falls * age * age)
            if point not in drawn:
                drawn.add(point)
                _add(picture, *point, colour, light * (1 - k / kind.tail))


def _sky(picture: Picture, t: float) -> Colour:
    """All rockets. It gives the light that falls on the snow of the town."""
    glow = art.BLACK
    for number, each in enumerate(SHELLS):
        since = t - each.bursts
        if -RISE <= since < 0:
            _rises(picture, each.x, each.y, -since)
        elif 0 <= since < KINDS[each.kind].life:
            _burst(picture, number, each, since)
            light = 0.6 * math.exp(-2.0 * since)
            glow = glow[0] + each.colour[0] * light, glow[1] + each.colour[1] * light, glow[2] + each.colour[2] * light
    return glow


@lru_cache(maxsize=4)
def in_the_sky(year: int) -> tuple[tuple[int, int], ...]:
    """The year in one line over the town."""
    return tuple(sorted((5 * n + x, 2 + y) for n, digit in enumerate(f"{year:04d}"[-4:]) for x, y in art.figure(digit, 4, 7, 1)))


def _number(picture: Picture, t: float, year: int) -> None:
    """The last rocket: its sparks fly to their places and stay there as the year. Later they fall, like the ash of a firework."""
    since = t - NUMBER
    if since < 0:
        if since >= -RISE:
            _rises(picture, 9.5, 5, -since)
        return
    for x, y in in_the_sky(year):
        arrives = 0.7 + 0.7 * noise(x, y, 51)
        way = 1 - (1 - min(1.0, since / arrives)) ** 3
        burst = math.sin(math.pi * way) * (1.5 + 2.5 * noise(x, y, 52))  # they fly a little too far out on their way
        angle = math.atan2(y - 5, x - 9.5)
        gone = t - (EMPTIES - 1.6 + 2.0 * noise(x, y, 53))
        colour = _mix(_mix(WHITE, GOLD, min(1.0, 1.3 * since)), shimmer(between(since, 1.2, 3.5) * (0.028 * x + 0.02 * y - 0.11 * since)), between(since, 1.2, 3.5))
        light = 1.0 - 0.22 * (0.5 + 0.5 * math.sin(0.5 * x - 2.2 * t))
        px, py = 9.5 + (x - 9.5) * way + burst * math.cos(angle), 5 + (y - 5) * way + burst * math.sin(angle)
        if gone > 0:
            py, light, colour = py + 2.6 * gone * gone, light * max(0.0, 1 - gone / 1.3), _mix(colour, EMBER, min(1.0, 1.5 * gone))
        _point(picture, px, py, colour, light)


def _evening(picture: Picture, t: float, year: int) -> None:
    """Snow falls on a town that nobody has seen before, its windows light up, and then it is midnight there, too."""
    glow = _sky(picture, t) if t > ROCKETS else art.BLACK
    if t > NUMBER - 1:
        _number(picture, t, year)
    leaves = 1 - between(t, EMPTIES + 0.3, EMPTIES + 2.4)
    _town(
        picture, t,
        lambda x: between(t, SETTLES + 6 * noise(x, 61), SETTLES + 2.5 + 6 * noise(x, 61)) * leaves,
        between(t, SETTLES + 5, SETTLES + 9) * leaves,
        lambda n: between(t, 55.5 + 1.3 * n, 56.0 + 1.3 * n) * (1 - between(t, EMPTIES - 1.0 + 0.4 * n, EMPTIES - 0.6 + 0.4 * n)),
        glow,
    )
    _snow(picture, t, CRUMBLES + 3, 62.5, t > SETTLES)


# ------------------------------------------------------------------ the toast
BOWL = (3, 3, 3, 3, 3, 2, 2, 1)  # half the width of a glass, from the rim down
STEM, FOOT = 5, 2
RIM = 5  # the row of the rim
BASE = RIM + len(BOWL) + STEM


def _tilt(t: float) -> float:
    """How far the glasses lean towards each other: they draw back, meet, stay for a moment and part again."""
    if t < CLINK:
        return -0.06 * between(t, CLINK - 1.8, CLINK - 0.6) + 0.26 * between(t, CLINK - 0.45, CLINK)
    return 0.20 * (1 - between(t, CLINK + 0.7, CLINK + 1.8))


def _glass(picture: Picture, t: float, middle: float, leans: int) -> None:
    """One of the two. `leans`: to which side it tilts. Rows stay rows, so the champagne stays level while the glass leans."""
    drawn = (t - TOAST) * 7.0  # LEDs of the outline so far
    leaves = 1 - between(t, 127.5, 130.5)
    tilt = _tilt(t) * leans
    level = RIM + 1.2 + (len(BOWL) - 1.2) * (1 - between(t, TOAST + 3.0, TOAST + 7.0))
    sway = 0.28 * math.exp(-0.9 * (t - CLINK)) * math.sin(7 * (t - CLINK)) if t > CLINK else 0.0
    rings = math.exp(-2.5 * (t - CLINK)) if t > CLINK else 0.0
    shine = lambda y: _mix(_mix(GLASS, VIOLET, 0.5 + 0.5 * math.sin(0.5 * y - 1.4 * t)), WHITE, rings)  # noqa: E731

    def line(x: float, y: int, colour: Colour, light: float) -> None:
        _add(picture, middle + x + round(tilt * (BASE - y)), y, colour, light)

    for n, half in enumerate(BOWL):
        y = RIM + n
        fresh = drawn - n
        if fresh <= 0:
            break
        colour = _mix(WHITE, shine(y), min(1.0, 0.5 * fresh))
        for side in (-half, half):
            line(side, y, colour, 0.85 * leaves)
        for x in range(1 - half, half):
            depth = y - level - sway * x
            if depth > -0.5:
                surface = depth < 0.5
                bubble = noise(x + 7 * leans, round(y + 5.0 * t), 71) > 0.86
                line(x, y, PALE if bubble else GOLD, (1.0 if bubble else 0.9 if surface else 0.5) * leaves * min(1.0, depth + 0.5))
    for n in range(STEM + 1):
        y = RIM + len(BOWL) + n
        if (fresh := drawn - len(BOWL) - n) > 0:
            for x in range(-FOOT, FOOT + 1) if n == STEM else (0,):
                line(x, y, _mix(WHITE, shine(y), min(1.0, 0.5 * fresh)), 0.85 * leaves)


def _toast(picture: Picture, t: float) -> None:
    if t < 131:
        _glass(picture, t, 4, 1)
        _glass(picture, t, 15, -1)
    for middle in (4, 15):  # the sparks that draw them
        _burn(
            picture, t, lambda at, middle=middle: (middle, RIM + (at - TOAST) * 7.0) if TOAST <= at < TOAST + 2.0 else None,
            lambda born: 3.2 if TOAST <= born < TOAST + 2.0 else 0.0, 12, 13 + middle,
        )
    since = t - CLINK
    if 0 <= since < 2.2:  # where the rims meet. The glasses stay in front
        taken = {at for at in range(0, len(picture), 3) if any(picture[at : at + 3])}
        for n in range(30):
            angle, life = 2 * math.pi * (n + 0.5 * noise(n, 72)) / 30, 1.2 + 1.0 * noise(n, 73)
            for k in range(3):
                if since >= life or (age := since - 0.08 * k) < 0:
                    break
                far = (5 + 8 * noise(n, 74)) * (1 - math.exp(-2.8 * age))
                x, y = round(9.5 + far * math.cos(angle)), round(RIM - 1 + far * math.sin(angle) + 1.4 * age * age)
                if 3 * (y * SIDE + x) not in taken:
                    _add(picture, x, y, _mix(WHITE, shimmer(n / 30), min(1.0, 3 * since)), (1 - since / life) * (1 - 0.3 * k))
    _bubbles(picture, t)


def _bubbles(picture: Picture, t: float) -> None:
    """After the toast they leave the glasses, more and more of them, until the curtain is full of them. Then they run dry."""
    for n in range(46):
        speed = 4.0 + 5.0 * noise(n, 81)
        way = t * speed / (SIDE + 4) + noise(n, 82)
        turn, risen = math.floor(way), (way % 1) * (SIDE + 4)
        born = (turn - noise(n, 82)) * (SIDE + 4) / speed
        if not CLINK + 0.4 + 4.5 * n / 46 <= born <= 130.0:
            continue
        loose = between(born, 123.5, 127.5)  # the first ones come from the glasses, the later ones from everywhere
        glass, wide = (4, 15)[n % 2], 5 * noise(n, turn, 83) - 2.5
        x = (glass + wide) * (1 - loose) + (SIDE - 1) * noise(n, turn, 84) * loose
        y = (RIM - 1) * (1 - loose) + (SIDE + 1) * loose - risen
        _fall(picture, x + 0.8 * math.sin(0.7 * risen + 6 * noise(n, 85)), y, shimmer(noise(n, turn, 86) * 0.5 + 0.02 * risen), 0.55 + 0.4 * noise(n, 87))


# ------------------------------------------------------------------ the wishes
PACE = FPS / 2  # LEDs a second. One LED with every second picture is the only way in which letters stay sharp
TALL = (1, 2, 3, 1, 3, 2, 1, 1)  # how many rows each row of the font gets: the letters are twice as high, to be read from the street, and their lines stay thin
ABOVE = 3  # the first row of the letters; an accent is over it


@lru_cache(maxsize=1)
def words() -> tuple[tuple[int, ...], ...]:
    """For each column of the wishes, the rows that shine."""
    columns: list[tuple[int, ...]] = []
    for letter in WISHES:
        glyph = FONTS["normal"].glyph({"Ś": "S"}.get(letter, letter))  # the font squeezes the letter to make room for the accent; here it has room above
        rows = [row for row, times in zip(glyph.rows, TALL, strict=True) for _ in range(times)]
        for x in range(glyph.width):
            accent = {("Ś", 3): (0,), ("Ś", 2): (1,)}.get((letter, x), ())
            columns.append(accent + tuple(ABOVE + y for y, row in enumerate(rows) if row[x] == "#"))
        columns += [(), ()]
    return tuple(columns[:-2])


def _wishes(picture: Picture, t: float) -> None:
    columns, first = words(), math.floor((t - WORDS) * PACE) - SIDE
    for x in range(SIDE):
        if 0 <= first + x < len(columns):
            for y in columns[first + x]:
                _add(picture, x, y, shimmer(0.014 * (first + x) + 0.012 * y - 0.05 * t), 1.0)

    def under(when: float) -> Place | None:
        """The spark runs along below the words, in their direction of reading."""
        way = (when - WORDS - 1.0) / 5.5
        return (-4 + 28 * (way % 1), 18.6 + 0.5 * math.sin(5 * when)) if 0 <= way < 4 else None

    _burn(picture, t, under, lambda born: 2.4 if under(born) else 0.0, 12, 14)


# ------------------------------------------------------------------ the first morning
def _morning(picture: Picture, t: float) -> None:
    """Rings of light run out from behind the roofs, violet first, then rose and gold, and the sun follows them. At the end everything gathers in it."""
    light, ends = between(t, DAWN + 2.0, DAWN + 13.0), between(t, 173.5, 178.5)
    sun = 23.0 - 14.0 * between(t, DAWN + 4.0, DAWN + 15.5)
    size = 3.4 * (1 - ends)
    for n in range(14):  # the last stars
        x, y = int(SIDE * noise(n, 91)), int(11 * noise(n, 92))
        _add(picture, x, y, SNOW, (0.30 + 0.22 * math.sin(1.1 * t + 6 * noise(n, 93))) * between(t, DAWN + 0.5, DAWN + 2.5) * (1 - between(t, DAWN + 4 + 4 * noise(n, 94), DAWN + 6 + 4 * noise(n, 94))))
    for x in range(SIDE):
        for y in range(SIDE):
            away = math.hypot(x - CORE[0], y - sun)
            ring = (away - 3.2 * (t - DAWN)) % 5.0
            line = bell(min(ring, 5.0 - ring), 1.05)
            reaches = 6.0 + 24.0 * light
            if line > 0 and away > size + 1.2 and away < reaches * (1 - ends):
                warm = min(1.0, away / (7.0 + 17.0 * light))
                colour = _mix(GOLD, ROSE, 2 * warm) if warm < 0.5 else _mix(ROSE, VIOLET, 2 * warm - 1)
                _add(picture, x, y, colour, line * (0.35 + 0.55 * light) * (1 - 0.55 * warm) * min(1.0, 3 * light))
            if size > 0.3 and (disc := min(1.0, size + 0.5 - away)) > 0:
                _add(picture, x, y, _mix(PALE, GOLD, away / max(1.0, size)), disc)
    leaves = 1 - between(t, 173.0, 176.5)
    _town(
        picture, t, lambda x: between(t, DAWN + 0.2, DAWN + 2.2) * leaves, between(t, DAWN + 0.2, DAWN + 2.2) * leaves,
        lambda n: between(t, DAWN + 0.4 + 0.1 * n, DAWN + 1.4 + 0.1 * n) * (1 - between(t, DAWN + 6 + 1.1 * n, DAWN + 6.8 + 1.1 * n)),
        tuple(0.55 * light * value for value in ROSE),
    )
    if ends > 0:
        _dot(picture, *CORE, _mix(GOLD, EMBER, ends), 0.72 * ends)


# ------------------------------------------------------------------ all of it
def draw(t: float, year: int) -> Picture:
    """The picture at a second of the film, before its light is fitted to the curtain."""
    t, picture = t % LENGTH, [0.0] * (SIDE * SIDE * 3)
    if t < WRITES + 1:
        _sparkler(picture, t)
    if WRITES <= t < SETTLES + 4:
        _year(picture, t, year)
    if CRUMBLES <= t < TOAST:
        _evening(picture, t, year)
    if TOAST <= t < 136:
        _toast(picture, t)
    if WORDS <= t < DAWN + 1:
        _wishes(picture, t)
    if t >= DAWN:
        _morning(picture, t)
    return picture


def picture(t: float, year: int) -> bytes:
    """Red, green and blue of every LED in rows from the top left, at a second since the film began. It begins again after LENGTH."""
    out = bytearray(art.finished(draw(round(t * FPS) / FPS, year)))  # a picture that is asked for a little late is still the same one, or the letters would jerk
    for at in range(0, len(out), 3):
        if max(out[at : at + 3]) < FAINTEST:
            out[at : at + 3] = b"\0\0\0"
    return bytes(out)
