"""What the curtain and the lamps show in the countdown to the New Year (docs/adr/046). `left` is always the time to midnight in seconds; after midnight it is negative.

**The number comes first.** On the real curtain, a tenth of the light looks like a quarter, so a dim background shone nearly as much as the figures, and in a lit room they ran into each
other (the owner's photo of 2026-12-31). Now the figures have all the light, and nothing is behind or right beside them.

- more than an hour: hours and minutes. Around them, the curtain is a glass that fills with champagne: a line that rises all evening, and bubbles, more and faster ones as it gets late;
- the last hour: minutes over seconds, as large as the curtain, and each second hits;
- the last minute: only the seconds;
- the last ten seconds: the room is black. Each number strikes, throws sparks and burns out before the next one;
- midnight: a minute from one score for the curtain and all lamps (`score`), and then fireworks (`shells`).

**Dark, and then a blow.** The first version gave the room seven times the light of a song in Party, and the owner said: "not enough punch, and too bright; any song has better lights than
our fireworks". So the room is black for most of the time. A hit has all the light, is gone within a tenth of a second, and there are silences, so that the next one counts.

Everything is a function of `left`, so a picture can be drawn again, and the lamps' light can be made ahead for exactly the same fireworks. Light is linear. Pure Python: a picture
takes a few milliseconds.
"""

from __future__ import annotations

import bisect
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
TOAST = 2.0  # seconds
MOST_LIGHT = 60_000  # red, green and blue of all LEDs together (docs/curtain-by-wire-pictures.md)

Colour = tuple[float, float, float]
Picture = list[float]  # red, green and blue of every LED, 0 to 1 and above
BLACK: Colour = (0.0, 0.0, 0.0)
CHAMPAGNE: Colour = (1.0, 0.52, 0.12)
GOLD: Colour = (1.0, 0.42, 0.03)
PALE: Colour = (1.0, 0.78, 0.42)
WHITE: Colour = (1.0, 0.86, 0.68)
FIRE: tuple[Colour, ...] = (GOLD, (0.0, 0.75, 1.0), (1.0, 0.0, 0.42), (0.1, 1.0, 0.25), (0.55, 0.05, 1.0), (1.0, 0.26, 0.0), PALE)

# The evening's colours: how long before midnight, the first figure and the second one. Never white beside red: that is the Polish flag (the owner, 2026-12-26).
EVENING: tuple[tuple[float, Colour, Colour], ...] = (
    (6 * HOUR, PALE, CHAMPAGNE), (3 * HOUR, PALE, (0.1, 0.7, 0.9)), (1 * HOUR, GOLD, (0.0, 0.62, 1.0)), (900.0, GOLD, (0.0, 0.85, 0.75)), (300.0, (1.0, 0.30, 0.0), (0.25, 0.35, 1.0)),
    (60.0, (1.0, 0.18, 0.02), (0.75, 0.05, 1.0)),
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
    """As the curtain takes it. The pictures were drawn on a screen, where dim light looks darker than on the LEDs, so what is dim gets dimmer (docs/curtain-by-wire-pictures.md). A
    picture with too much light gets darker as a whole."""
    out: list[float] = []
    for at in range(0, len(picture), 3):
        top = max(picture[at], picture[at + 1], picture[at + 2])
        share = 255 / top if top > 1 else 255 * top**0.77 if top > 0 else 0.0
        out += (picture[at] * share, picture[at + 1] * share, picture[at + 2] * share)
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


def _beside(figures: frozenset[tuple[int, int]], far: int = 1) -> set[tuple[int, int]]:
    """The figures and what is right beside them."""
    return {(x + dx, y + dy) for x, y in figures for dx in range(-far, far + 1) for dy in range(-far, far + 1)}


def _clear(picture: Picture, figures: frozenset[tuple[int, int]], far: int = 1) -> None:
    """Nothing is behind a figure or beside it."""
    for x, y in _beside(figures, far):
        if 0 <= x < SIDE and 0 <= y < SIDE:
            picture[3 * (y * SIDE + x) : 3 * (y * SIDE + x) + 3] = BLACK


def _write(picture: Picture, figures: frozenset[tuple[int, int]], colour: Colour, light: float, time: float, shimmer: float) -> None:
    """The figure is not flat: light wanders over it, like over metal."""
    for x, y in figures:
        wave = 1 - shimmer + shimmer * (0.5 + 0.5 * math.sin(0.55 * x + 0.35 * y - 2.1 * time))
        _add(picture, x, y, colour, light * wave)


# ------------------------------------------------------------------ the evening
def _palette(left: float) -> tuple[Colour, Colour]:
    for (above, *a), (below, *b) in zip(EVENING, EVENING[1:], strict=False):
        if left >= below:
            share = min(1.0, max(0.0, (above - left) / (above - below)))
            return _mix(a[0], b[0], share), _mix(a[1], b[1], share)
    return EVENING[-1][1], EVENING[-1][2]


def strength(left: float) -> float:
    """How far the evening has got, from 0 to 1. It counts for more the closer midnight is: half of it belongs to the last half hour."""
    left = min(STARTS, max(0.0, left))  # before that, the evening stands still
    return 1 - math.log1p(left / 90) / math.log1p(STARTS / 90)


def level(left: float) -> float:
    """The row in which the champagne ends. It rises evenly all evening: whoever looks at nine sees half a glass."""
    return SIDE - 1 - (SIDE - 2) * min(1.0, max(0.0, 1 - left / STARTS))


def _champagne(picture: Picture, left: float) -> None:
    """The surface, bubbles, and glints that flash up below it, more and more of them. The rest is black."""
    time, power = -left, strength(left)
    surface, swing = level(left), 0.35 + 0.9 * power
    for x in range(SIDE):
        top = round(surface + swing * (math.sin(0.55 * x + 0.8 * time) + 0.6 * math.sin(0.9 * x - 1.3 * time)))
        _add(picture, x, top, GOLD, 0.42)
        for y in range(top + 1, SIDE):
            pace = 1.0 + 2.5 * power
            turn = time * pace + 5 * noise(x, y, 7)
            if noise(x, y, math.floor(turn), 8) > 0.93 - 0.10 * power:  # it flashes up and fades
                _add(picture, x, y, GOLD, 0.9 * math.exp(-4 * (turn % 1)))
    count, speed = 5 + int(16 * power), 1.1 + 6.5 * power * power
    for n in range(count):  # each bubble has a path of its own, and begins again at the bottom
        own = speed * (0.6 + 0.8 * noise(n, 1))
        way = (time * own + 40 * noise(n, 2)) / (SIDE + 6)
        turn, y = math.floor(way), SIDE + 2 - (way % 1) * (SIDE + 6)
        _dot(picture, 1 + 18 * noise(n, turn, 3) + 0.8 * math.sin(0.9 * y + 6 * noise(n, 4)), y, _mix(PALE, GOLD, noise(n, turn, 6)), 0.45 + 0.45 * noise(n, turn, 5))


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
            if 0 <= (behind := y - edge) < 5:
                _add(picture, x, y, GOLD if behind > 1.5 else PALE, (1 - behind / 5) ** 2 * (0.5 + 0.7 * noise(x, y, int(since * 15), 61)))


def _hit(left: float) -> float:
    """How long ago the last whole second began, from 0 to 1."""
    return math.ceil(left) - left if left != math.floor(left) else 0.0


DEEP: Colour = (0.16, 0.0, 0.85)  # far from every colour of the figures


def _pump(picture: Picture, left: float, since: float, much: float, spark: Colour) -> None:
    """What is around the figures. It goes out when they strike, swells until the next second, and flickers all the time: the figures are read while it is dark."""
    time, second = -left, math.ceil(left)
    swell = max(0.0, since - 0.22) / 0.78
    for x in range(SIDE):
        for y in range(SIDE):
            wave = 0.5 + 0.5 * math.sin(0.5 * x * math.cos(second) + 0.5 * y * math.sin(second) - 7 * time * (0.5 + much))
            flick = noise(x, y, int(time * (6 + 9 * much)), 62)
            if flick > 0.97:
                _add(picture, x, y, spark, swell)
            elif (light := much * swell * swell * wave**3) > 0.02:
                _add(picture, x, y, DEEP, 0.6 * light)


def _sparks(picture: Picture, figures: frozenset[tuple[int, int]], number_: int, since: float, count: int, colour: Colour) -> None:
    """What a figure throws off when it strikes: from its edge outwards, falling, gone within the second."""
    places = sorted(figures)
    for n in range(count):
        x, y = places[int(len(places) * noise(number_, n, 81))]
        dx, dy = x - 9.5, y - 9.5
        far, speed, life = max(1.0, math.hypot(dx, dy)), 9 + 16 * noise(number_, n, 82), 0.35 + 0.45 * noise(number_, n, 83)
        if since < life:
            _dot(picture, x + speed * since * dx / far, y + speed * since * dy / far + 9 * since * since, colour, 0.95 * (1 - since / life))


def _evening(left: float) -> Picture:
    picture = [0.0] * (SIDE * SIDE * 3)
    time, power, whole = -left, strength(left), math.ceil(left)
    first, second = _palette(left)
    if left > HOUR:
        _champagne(picture, left)
        _toast(picture, left)
        minutes = math.ceil(left / 60)  # it says 6:00 until a minute has passed
        figures, colon = (in_a_line if minutes < 600 else in_a_narrow_line)(minutes // 60, minutes % 60, 6)
        _clear(picture, figures | colon, 2)
        _write(picture, figures, first, 1.0, time, 0.08)
        _write(picture, colon, second, 0.55 + 0.45 * math.cos(math.pi * time), time, 0.0)
        return picture
    since = _hit(left)
    _pump(picture, left, since, 0.45 + 0.55 * power, first)
    if left > 60:
        _toast(picture, left)
        minutes, seconds = divmod(whole, 60)
        beat = math.exp(-7 * since)
        above, below = number(f"{minutes:02d}", 0, 8, 9, 2, 2), number(f"{seconds:02d}", 11, 8, 9, 2, 2)
        _clear(picture, above | below)
        _write(picture, above, first, 0.85, time, 0.08)
        _write(picture, below, _mix(second, WHITE, 0.7 * beat * power), 0.75 + 0.25 * beat, time, 0.08)
        return picture
    # The last minute: every second strikes white and burns down to its colour, and throws more and more sparks.
    figures = number(f"{whole:02d}", 1, 9, 18, 3, 2)
    _sparks(picture, figures, whole, since, int(4 + 14 * (1 - left / 60)), first)
    _clear(picture, figures)
    _write(picture, figures, _mix(WHITE, second if whole % 2 else first, min(1.0, 3 * since)), 0.75 + 0.25 * math.exp(-8 * since), time, 0.0)
    return picture


def _last_seconds(left: float) -> Picture:
    """Black. A number strikes with all the light, throws sparks and is an ember before the next one comes. The last three leave a ring behind."""
    picture = [0.0] * (SIDE * SIDE * 3)
    whole, since = max(1, math.ceil(left)), _hit(left)
    figures = number("10", 1, 9, 18, 3, 2) if whole == 10 else number(str(whole), 1, 13, 18, 4, 0)
    burnt = _mix(WHITE, _mix(GOLD, (1.0, 0.03, 0.08), (DARK - whole) / DARK), min(1.0, 5 * max(0.0, since - 0.07)))
    _sparks(picture, figures, 100 + whole, since, 20 + 3 * int(DARK - whole), burnt)
    if whole <= 3:
        for x in range(SIDE):
            for y in range(SIDE):
                away = math.hypot(x - 9.5, y - 9.5) - 34 * since
                if abs(away) < 1.2:
                    _add(picture, x, y, burnt, (1 - since) * (1 - abs(away) / 1.2))
    _clear(picture, figures, 0)
    _write(picture, figures, burnt, 1.0 if since < 0.10 else 0.70 * math.exp(-1.9 * (since - 0.10)), since, 0.0)
    return picture


# ------------------------------------------------------------------ midnight
BEAT = 60 / 128  # seconds. Nobody hears this rhythm, but a set has one, or it would only flicker
FALL = 0.07  # seconds in which a hit loses most of its light
ALL, SPOTS, STRIPS = "all", "spots", "strips"
SLOWEST_GAP = 0.36  # between two hits in a home that has not confirmed the warning of Party: fewer than three flashes a second


class Hit(NamedTuple):
    """A blow of light: when (seconds after midnight), which lamps, its colour and force, how long it stands and falls, and on which part of a strip."""

    at: float
    who: str  # ALL, SPOTS, STRIPS, or one of them: "spot 1", "strip 0"
    colour: Colour
    force: float = 1.0
    stands: float = 0.05
    falls: float = FALL
    part: str = ""  # "a" or "b": one half; "ends"; "dust": single cells
    shape: str = ""  # what the curtain shows with it


ICE: Colour = (0.70, 0.86, 1.0)
MAGENTA: Colour = (1.0, 0.0, 0.38)
CYAN: Colour = (0.0, 0.75, 1.0)
VIOLET: Colour = (0.42, 0.03, 1.0)
LIME: Colour = (0.25, 1.0, 0.05)
HOT: Colour = (1.0, 0.24, 0.0)


@lru_cache(maxsize=2)
def score(fast: bool = True) -> tuple[Hit, ...]:
    """The first minute: eight parts of sixteen beats, each with an idea of its own, and black between the blows."""
    out: list[Hit] = []

    def hit(beat: float, who: str, colour: Colour, force: float = 1.0, stands: float = 0.034, falls: float = FALL, part: str = "", shape: str = "") -> None:
        out.append(Hit(beat * BEAT, who, colour, force, stands, falls, part, shape))

    def strobe(beat: float, beats: float, colour: Colour, *, spots: bool = False, shape: str = "blocks") -> None:
        """It jumps from lamp to lamp. All of them at once, white, did not flicker for the owner: they lit the room (2026-12-31)."""
        for n in range(round(beats * 4)):
            hit(beat + n / 4, f"spot {n}" if spots or n % 2 else f"strip {n // 2}", colour, 0.9, 0.034, 0.02, shape=shape)

    # 1. The explosion: everything white at once, a breath of nothing, and a burst of fire.
    hit(0, ALL, WHITE, 1.0, 0.05, 0.04, shape="blast")
    strobe(2, 1.5, WHITE, shape="shards")
    hit(4, ALL, GOLD, 1.0, 0.06, 0.08, shape="year")
    for n, beat in enumerate((5, 5.5, 6, 6.25, 6.5, 6.75)):
        hit(beat, f"spot {n}", GOLD, 0.9 - 0.08 * n, 0.034, 0.05)
    for n in range(12):  # the ceiling fires round and round
        hit(8 + n / 4, f"spot {n}", CYAN, 1.0, 0.034, 0.04, shape="dart" if n % 2 == 0 else "")
    hit(11, STRIPS, CYAN, 1.0, 0.05, 0.08, shape="ring")
    hit(12, ALL, MAGENTA, 1.0, 0.06, 0.07, shape="star")
    hit(15.5, STRIPS, MAGENTA, 0.6, 0.034, 0.05, "ends")
    hit(15.75, STRIPS, WHITE, 0.8, 0.034, 0.05, "ends")
    # 2. The duel: strips against strips, and the ceiling answers off the beat.
    for n in range(16):
        one, other = ((GOLD, VIOLET), (CYAN, HOT))[n // 8]
        hit(16 + n, "strip 2" if n % 2 else "strip 0", one, 1.0, 0.034, 0.045, shape=("left", "right")[n % 2])
        hit(16 + n, "strip 2" if n % 2 else "strip 1", one, 1.0, 0.034, 0.045)
        hit(16.5 + n, f"spot {n}", other, 0.9, 0.034, 0.05)
        if n % 8 == 7:
            strobe(16 + n + 0.25, 0.75, WHITE, spots=True)
    # 3. Silence with dust in it, and a roll that comes out of nowhere.
    for n in range(8):
        hit(32 + n, STRIPS, ICE, 0.5, 0.034, 0.10, "dust", "dust")
    for n in range(8):
        hit(40 + n / 2, f"spot {n}", VIOLET, 0.25 + 0.05 * n, 0.034, 0.05, shape="dust")
    for n in range(12):
        hit(44 + n / 4, f"spot {n}", _mix(VIOLET, WHITE, n / 12), 0.6 + 0.03 * n, 0.034, 0.04, shape="dart")
    # 4. The drop: a blow with every beat, and the last one of each second bar is a strobe.
    for n in range(16):
        colour = (WHITE, MAGENTA, GOLD, CYAN, HOT, LIME)[n % 8] if n % 8 < 6 else WHITE
        if n % 8 < 6:
            hit(48 + n, ALL if n % 2 == 0 else (SPOTS, STRIPS)[n // 2 % 2], colour, 1.0, 0.04, 0.045, shape=("year", "star", "ring", "cross")[n % 4])
            hit(48.5 + n, STRIPS, colour, 0.5, 0.034, 0.03, "ab"[n % 2])
        elif n % 8 == 6:
            strobe(48 + n, 1.5, WHITE if n < 8 else ICE)
    # 5. Lightning: cold, in two strokes, nobody knows where or when.
    for n, (beat, who) in enumerate(((64.3, "strip 0"), (65.9, "spot 1"), (66.6, "strip 2"), (68.8, ALL), (71.1, "spot 0"), (71.5, "strip 1"), (73.4, "spot 2"), (74.0, "strip 0"), (76.2, ALL), (78.3, "strip 2"), (78.9, "spot 1"))):
        hit(beat, who, ICE, 0.8, 0.034, 0.02, shape="bolt")
        hit(beat + 0.22, who, ICE, 1.0, 0.04, 0.08, shape="bolt")
    # 6. Volleys: the halves of the strips and the ceiling in eighths, in two colours.
    for n in range(32):
        one, other = ((MAGENTA, CYAN), (LIME, VIOLET), (GOLD, MAGENTA), (HOT, CYAN))[n // 8]
        if n % 8 == 7:
            continue  # a hole in each bar, so that the next one begins
        hit(80 + n / 2, STRIPS, one if n % 2 == 0 else other, 1.0, 0.034, 0.05, "ab"[n % 2], ("left", "right", "ring", "star")[n % 4])
        if n % 2 == 0:
            hit(80 + n / 2, f"spot {n // 2}", other, 1.0, 0.034, 0.05)
    # 7. It builds up: beats, eighths, sixteenths, from violet to gold. Then black for a beat and a half.
    for n in range(4):
        hit(96 + n, STRIPS, VIOLET, 0.35 + 0.05 * n, 0.05, 0.07, shape="ring")
    for n in range(8):
        hit(100 + n / 2, STRIPS if n % 2 == 0 else SPOTS, _mix(VIOLET, MAGENTA, n / 8), 0.55 + 0.03 * n, 0.04, 0.05, shape="ring")
    for n in range(26):
        hit(104 + n / 4, SPOTS if n % 2 else STRIPS, _mix(MAGENTA, GOLD, n / 26), 0.7 + 0.012 * n, 0.034, 0.03, shape="blocks" if n > 15 else "ring")
    # 8. Everything.
    hit(112, ALL, WHITE, 1.0, 0.05, 0.04, shape="blast")
    for n in range(1, 8):
        hit(112 + n, ALL if n % 2 == 0 else STRIPS, (GOLD, MAGENTA, CYAN)[n % 3], 1.0, 0.04, 0.045, shape=("year", "star", "cross")[n % 3])
        hit(112.5 + n, f"spot {n}", WHITE, 1.0, 0.034, 0.03, shape="shards")
    strobe(120, 2.5, WHITE)
    hit(125.5, ALL, GOLD, 1.0, 0.07, 0.14, shape="year")  # and it stands for a moment, before the first rocket
    out.sort()
    if fast:
        return tuple(out)
    slow: list[Hit] = []
    for each in out:
        if not slow or each.at == slow[-1].at or each.at - slow[-1].at >= SLOWEST_GAP:
            slow.append(each)
    return tuple(slow)


def _light(each: Hit, since: float) -> float:
    """How much of its force a hit still has."""
    return 0.0 if since < 0 else each.force * (1.0 if since < each.stands else math.exp(-(since - each.stands) / each.falls))


@lru_cache(maxsize=2)
def _times_of(fast: bool) -> list[float]:
    return [each.at for each in score(fast)]


def _struck(after: float, fast: bool, long: float = 0.7) -> tuple[Hit, ...]:
    """The hits that may still be seen."""
    at = _times_of(fast)
    return score(fast)[bisect.bisect_left(at, after - long) : bisect.bisect_right(at, after + 1e-6)]


def _shape(picture: Picture, each: Hit, number_: int, since: float, year: int) -> None:
    """What the curtain does with a hit. Shapes with thick black between them: a full curtain has no more light than a third of it."""
    glow = _light(each, since * 0.6)  # it burns a little longer than the lamps
    if glow < 0.03 and each.shape not in ("ring", "blast", "shards", "dart"):
        return
    if each.shape == "year":
        text = f"{year:04d}"
        both = number(text[:2], 0, 8, 9, 2, 2) | number(text[2:], 11, 8, 9, 2, 2)
        _write(picture, both, _mix(WHITE, each.colour, min(1.0, 8 * since)), max(glow, 0.55 * max(0.0, 1 - since / 0.42)), 0, 0)
        return
    if each.shape in ("dart", "dust"):
        for n in range(5 if each.shape == "dart" else 7):
            x, y = SIDE * noise(number_, n, 91), SIDE * noise(number_, n, 92)
            if each.shape == "dust":
                _add(picture, int(x), int(y), each.colour, 0.9 * glow)
            elif since < 0.3:  # shots that fly up
                _dot(picture, x, SIDE - 1 - 70 * since - 6 * noise(number_, n, 93), each.colour, 1.0)
                _dot(picture, x, SIDE + 1 - 70 * since - 6 * noise(number_, n, 93), each.colour, 0.35)
        return
    turned = 6.3 * noise(number_, 94)
    for y in range(SIDE):
        for x in range(SIDE):
            dx, dy = x - 9.5, y - 9.5
            away, light = math.hypot(dx, dy), 0.0
            if each.shape in ("ring", "blast"):  # they run out of the picture
                edge = (46 if each.shape == "ring" else 60) * since
                light = max(0.0, 1 - abs(away - edge) / (1.6 if each.shape == "ring" else 3.0)) * max(0.0, 1 - since / 0.45)
                if each.shape == "blast" and away < 7:
                    light = max(light, glow * (1 - away / 7))
            elif each.shape == "star":
                light = glow if (math.atan2(dy, dx) + turned) % (2 * math.pi / 7) < 0.36 and away > 1.2 else 0.0
            elif each.shape == "cross":
                light = glow if abs(abs(dx) - abs(dy)) < 2.2 else 0.0
            elif each.shape in ("left", "right"):
                near = dx if each.shape == "right" else -dx
                light = glow if near > 1 and (y + number_) % 5 < 2 else 0.0
            elif each.shape == "blocks":
                light = glow if noise(x // 5, y // 5, number_, 95) < 0.25 else 0.0
            elif each.shape == "bolt":
                line = 4 + 12 * noise(number_ // 2, 96) + 3.5 * (noise(number_ // 2, y // 3, 97) - 0.5) * 2 + (y % 3 - 1) * (1 if noise(number_ // 2, y // 3, 98) > 0.5 else -1)
                light = glow * max(0.0, 1.4 - abs(x - line))
            elif each.shape == "shards":
                light = max(0.0, 1 - since / 0.12) if noise(x // 2, y // 2, number_, 99) < 0.22 else 0.0
            if light > 0:
                _add(picture, x, y, _mix(WHITE, each.colour, min(1.0, 7 * since)) if each.force > 0.9 else each.colour, light)


def _madness(after: float, year: int, fast: bool) -> Picture:
    picture = [0.0] * (SIDE * SIDE * 3)
    for each in _struck(after, fast):
        if each.shape:
            _shape(picture, each, round(each.at * 1000), after - each.at, year)
    return picture


# ------------------------------------------------------------------ fireworks
RISE = 0.8  # seconds that a rocket flies
GLOWS = 2.6  # and that its sparks do at most
KINDS = ("peony", "ring", "crackle", "willow", "strobe", "salute")


class Shell(NamedTuple):
    bursts: float  # seconds after midnight
    x: float
    y: float
    size: float
    colour: Colour
    other: Colour
    kind: str
    number: int


@lru_cache(maxsize=2)
def shells(fast: bool = True) -> tuple[Shell, ...]:
    """All of them, the same every year. They come in salvos with darkness between, and the last ones all at once. Without `fast`, fewer than three burst in a second."""
    dice, out, at, end = random.Random(2027), [], MADNESS + 1.4, MADNESS + FIREWORKS

    def fire(when: float, kind: str, size: float | None = None, x: float | None = None) -> None:
        colour, other = dice.sample((GOLD, CYAN, MAGENTA, LIME, VIOLET, HOT), 2)
        big = size if size is not None else dice.uniform(6.0, 10.5)
        out.append(Shell(when, x if x is not None else dice.uniform(3.5, 15.5), dice.uniform(4.5, 9.5), big, GOLD if kind == "willow" else colour, PALE if kind == "crackle" else other, kind, len(out)))

    salvo = 0
    while at < end - 24:
        salvo += 1
        if salvo % 8 == 0:  # a barrage, and then nothing for a while
            for n in range(9):
                fire(at + 0.17 * n, dice.choice(("peony", "ring", "crackle")), 6.0)
            fire(at + 1.9, "salute", 12.0, 9.5)
            at += dice.uniform(4.6, 5.4)
        elif salvo % 4 == 0:  # a big slow one alone
            fire(at, "willow", 11.0, 9.5)
            at += 3.4
        elif salvo % 3 == 0:  # three across the sky
            for n in range(3):
                fire(at + 0.22 * n, "ring" if salvo % 2 else "peony", 6.5, 4.0 + 5.5 * n)
            at += dice.uniform(2.4, 3.0)
        elif salvo % 5 == 0:
            fire(at, "salute", 12.0)
            fire(at + 0.28, "salute", 12.0)
            at += dice.uniform(2.2, 3.0)
        else:
            fire(at, dice.choice(("peony", "crackle", "strobe", "ring")))
            at += dice.uniform(1.5, 2.3)
    while at < end - 4.2:  # the finale
        fire(at, dice.choice(("peony", "ring", "crackle", "crackle", "strobe", "salute")), dice.uniform(6, 9))
        at += dice.uniform(0.14, 0.42)
    for n in range(4):
        fire(end - 3.6 + 0.16 * n, "salute", 12.0)
    fire(end - 2.7, "willow", 14.0, 9.5)
    out.sort()
    if fast:
        return tuple(out)
    slow: list[Shell] = []
    for each in out:
        if not slow or each.bursts - slow[-1].bursts >= SLOWEST_GAP:
            slow.append(each)
    return tuple(slow)


@lru_cache(maxsize=4)
def _bursting(second: int, fast: bool = True) -> tuple[Shell, ...]:
    """The shells to look at in this second."""
    return tuple(each for each in shells(fast) if second - GLOWS - 1 <= each.bursts <= second + RISE + 1)


def _fireworks(after: float, fast: bool) -> Picture:
    picture = [0.0] * (SIDE * SIDE * 3)
    for each in _bursting(int(after), fast):
        since = after - each.bursts
        if -RISE <= since < 0 and each.kind != "salute":  # it rises, and gets slower
            y = SIDE - (SIDE - each.y) * (1 - (since / RISE) ** 2)
            for tail in range(3):
                _dot(picture, each.x + 0.25 * math.sin(9 * since), y + tail, PALE, 0.75 * 0.4**tail)
        elif 0 <= since < GLOWS:
            if since < 0.07:  # the flash. A large white one would light the room
                reach_ = each.size * (0.55 if each.kind == "salute" else 0.4)
                for x in range(SIDE):
                    for y in range(SIDE):
                        _add(picture, x, y, WHITE, max(0.0, 1.3 * (1 - math.hypot(x - each.x, y - each.y) / reach_)))
            _spread(picture, each, since, int(after * 15))
    return picture


def _spread(picture: Picture, each: Shell, since: float, moment: int) -> None:
    """The sparks of a shell. Each kind has its own way to go out."""
    if each.kind == "salute":
        return
    life = {"willow": 2.4, "strobe": 1.7, "crackle": 1.5}.get(each.kind, 1.05)
    if since >= life:
        return
    count = {"ring": 20, "willow": 26}.get(each.kind, 28)
    for n in range(count):
        turn = 2 * math.pi * (n / count + 0.03 * noise(each.number, n, 41))
        reach = each.size * (1 - math.exp(-4.2 * since)) * (1.0 if each.kind == "ring" else 0.45 + 0.55 * noise(each.number, n, 42))
        fall = (3.6 if each.kind == "willow" else 1.5) * since * since
        light = max(0.0, 1 - since / (life * (0.55 + 0.45 * noise(each.number, n, 43))))
        colour = each.colour if n % 3 or each.kind == "ring" else each.other
        if each.kind == "strobe" and since > 0.35:
            light, colour = (1.0 if noise(each.number, n, moment // 2) > 0.75 else 0.0) * min(1.0, 3 * light), WHITE
        elif each.kind == "crackle" and since > 0.3:
            light, colour = (1.0 if noise(each.number, n, moment) > 0.72 else 0.0) * min(1.0, 3 * light), PALE
        x, y = each.x + reach * math.cos(turn), each.y + reach * math.sin(turn) + fall
        _dot(picture, x, y, colour, 1.15 * light)
        if each.kind == "willow":
            _dot(picture, x, y - 1.2, colour, 0.35 * light)


def picture(left: float, year: int, *, fast: bool = True) -> bytes:
    """The curtain's picture: red, green and blue of every LED in rows from the top left, as linear light. `fast`: it may flash more than three times a second."""
    if left > DARK:
        return finished(_evening(min(left, 99 * HOUR)))
    if left > 0:
        return finished(_last_seconds(left))
    if left > -MADNESS:
        return finished(_madness(-left, year, fast))
    return finished(_fireworks(-left, fast)) if left > ENDS else bytes(SIDE * SIDE * 3)


# ------------------------------------------------------------------ the lamps
def _most(a: Colour, b: Colour) -> Colour:
    return max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2])


def _before(left: float, places: Sequence[float], lamp: int, count: int, fast: bool) -> list[Colour]:
    """The last two minutes: black, and a kick with every second. It gets stronger, then double, then it rolls. And then the darkness."""
    out = [BLACK] * len(places)
    if left <= DARK:
        return out
    second, since, spot = math.ceil(left), _hit(left), len(places) == 1
    far = 1 - (left - DARK) / (SHOW - DARK)
    kick = lambda gone: 0.0 if gone < 0 else 1.0 if gone < 0.045 else math.exp(-(gone - 0.045) / 0.035)  # noqa: E731
    if fast and left <= DARK + 2.0:  # the roll: eight a second, everybody, whiter and whiter, and it breaks off
        step = (DARK + 2.0 - left) * 8
        return [_times(_mix(MAGENTA, WHITE, min(1.0, step / 14)), kick((step % 1) / 8) * (0.45 + 0.55 * step / 16))] * len(places)
    colour = _mix(HOT, MAGENTA if second % 2 else VIOLET, far)
    if spot:
        if left > 60:
            light = 0.0 if second % 4 or (second // 4) % count != lamp % count else 0.35 + 0.4 * far  # one of them, every fourth second
        elif left > 30:
            light = 0.8 if second % count == lamp % count else 0.0
        else:
            light = 1.0 if second % 2 == 0 or second % count == lamp % count else 0.0
        return [_times(colour, light * kick(since))]
    light = (0.25 + 0.6 * far) * kick(since)
    if left <= 30:  # and off the beat, one half of each strip
        light_b = 0.7 * kick(since - 0.5)
        return [_times(colour, max(light, light_b if (x < 0.5) == (second % 2 == 0) else 0.0)) for x in places]
    return [_times(colour, light)] * len(places)


def _lamp(after: float, places: Sequence[float], lamp: int, count: int, strip: int, fast: bool) -> list[Colour]:
    """A strip or a lamp at this time after midnight. `places`: where its cells are along it, 0 to 1. `lamp`: which of `count` lamps, `strip`: which strip it is."""
    if after < 0:
        return _before(-after, places, lamp, count, fast)
    out, spot = [BLACK] * len(places), len(places) == 1
    if after < MADNESS:
        mine = (ALL, SPOTS) if spot else (ALL, STRIPS)
        for each in _struck(after, fast):
            who, _, one = each.who.partition(" ")
            if each.who not in mine and not (one and (who == "spot") == spot and int(one) % (count if spot else 3) == (lamp % count if spot else strip % 3)):
                continue
            if (light := _light(each, after - each.at)) < 0.02:
                continue
            for k, x in enumerate(places):
                if each.part == "dust" and noise(strip, k, round(each.at * 1000)) > 0.12:
                    continue
                if (each.part == "ends" and 0.18 < x < 0.82) or (each.part in ("a", "b") and (x < 0.5) != (each.part == "a")):
                    continue
                out[k] = _most(out[k], _times(each.colour, light))
        return out
    moment = int(after * RATE)
    for each in _bursting(int(after), fast):
        since = after - each.bursts
        if not 0 <= since < GLOWS:
            continue
        loud, wide = each.kind == "salute", each.kind == "willow"
        mine = wide or (each.number % count == lamp % count if spot else each.number % 3 == strip % 3)
        # The bang: one strip and one lamp in its colour, and black again. White only for the salutes, for a moment: the owner's room was too bright (2026-12-31).
        if mine and since < 0.45:
            blow = (0.6 if wide else 1.0) * (1.0 if since < 0.045 else math.exp(-(since - 0.045) / (0.03 if loud else 0.07)))
            for k in range(len(places)):
                out[k] = _most(out[k], _times(WHITE if loud else each.colour, blow))
        if spot:
            if fast and each.kind == "strobe" and mine and 0.4 < since < 1.5 and int(since * 7) % 2 == 0 and since * 7 % 1 < 0.35:
                out[0] = _most(out[0], _times(ICE, 0.5))
            continue
        # What rains down afterwards: single cells that flash and are gone.
        rain = {"crackle": 0.05, "willow": 0.06, "strobe": 0.02}.get(each.kind, 0.008) * max(0.0, 1 - since / (2.4 if each.kind == "willow" else 1.4))
        for k in range(len(places)):
            if since > 0.15 and noise(each.number, strip, k, moment // 2) < rain:
                out[k] = _most(out[k], _times(GOLD if each.kind == "willow" else PALE if each.kind in ("crackle", "strobe") else each.other, 0.7))
    return out


def lights(lamps: Sequence[dict[str, Any]], *, fast: bool = True, seconds: float = SHOW + MADNESS + FIREWORKS) -> LightsFile:
    """The lamps' light from SHOW seconds before midnight on, as a lights file that plays as it is. For an executor: some seconds for a room."""
    known = [{"id": lamp["id"], "kind": STRIP if "wled" in lamp else SPOT, "cells": lamp["cells"] if "wled" in lamp else 1} for lamp in lamps]
    places = [[k / max(1, each["cells"] - 1) for k in range(each["cells"])] for each in known]
    spots = max(1, sum(each["kind"] == SPOT for each in known))
    numbers, seen = [], {SPOT: 0, STRIP: 0}
    for each in known:
        numbers.append((seen[SPOT], seen[STRIP]))
        seen[each["kind"]] += 1
    byte: Callable[[float], int] = lambda light: int(255 * math.sqrt(min(1.0, max(0.0, light))) + 0.5)
    out, dark = bytearray(), bytes(3 * sum(each["cells"] for each in known))
    for n in range(round(seconds * RATE)):
        after = n / RATE - SHOW
        if -DARK <= after < 0:
            out += dark
            continue
        for (lamp, strip), where in zip(numbers, places, strict=True):
            out += bytes(byte(value) for cell in _lamp(after, where, lamp, spots, strip, fast) for value in cell)
    header = {
        "song": {"title": "New Year", "artist": "Curtain Studio", "duration": seconds, "uris": []}, "choreography": "", "made": "", "by": "Curtain Studio",
        "designer": "automatic", "idea": "Two minutes that beat with the seconds, ten dark ones, a minute of everything at once, and fireworks.",
        "lights": known, "modes": [{"id": mode, "fps": RATE} for mode in MODES], "as_designed": True,
    }
    return LightsFile(header, bytes(out) * len(MODES))
