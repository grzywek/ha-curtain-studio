"""The countdown to the New Year for a curtain on Bluetooth (docs/adr/046), in colour bytes.

One message carries 79 changed LEDs and takes about a tenth of a second (docs/adr/010), and an LED has one brightness only. So here the figures stand on black, a few bubbles rise beside
them, and no picture changes more than one message holds, except when large figures change. After midnight, the fireworks go on without an end.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from . import countdown_art as art
from .const import OFF, WARM_WHITE, WHITE

SIDE = art.SIDE
MOST = 79  # changed LEDs in one message
STEP_S = 0.12  # between two pictures
GOLD, ORANGE, CYAN, VIOLET, PINK = 20, 12, 92, 138, 158  # hues, halved
FIRE = (GOLD, CYAN, PINK, 60, VIOLET, ORANGE, WHITE)
YEAR_S = 6.0  # after midnight
BURST_S = 1.1  # from one firework to the next
GLOWS_S = 2.2
SPARKS = 22

Point = tuple[int, int]


def _put(frame: list[int], points: Iterable[Point], colour: int) -> None:
    for x, y in points:
        if 0 <= x < SIDE and 0 <= y < SIDE:
            frame[y * SIDE + x] = colour


def _figures(left: float) -> list[tuple[frozenset[Point], int]]:
    """What has to be read, each part with its colour."""
    whole = math.ceil(left)
    if left > art.HOUR:
        minutes = math.ceil(left / 60)
        text, colon = (art.in_a_line if minutes < 600 else art.in_a_narrow_line)(minutes // 60, minutes % 60, 6)
        return [(text, WARM_WHITE), (colon if whole % 2 == 0 else frozenset(), GOLD)]
    if left > 60:
        minutes, seconds = divmod(whole, 60)
        return [(art.number(f"{minutes:02d}", 0, 8, 9, 2, 2), GOLD), (art.number(f"{seconds:02d}", 11, 8, 9, 2, 2), CYAN)]
    if left > art.DARK:
        return [(art.number(f"{whole:02d}", 1, 9, 18, 3, 2), GOLD)]  # one colour, or every second would change all of it
    if whole - left > 0.68:  # it goes out before the next one strikes
        return [(frozenset(), WHITE)]
    return [(art.number("10", 1, 9, 18, 3, 2) if whole >= 10 else art.number(str(whole), 1, 13, 18, 4, 0), WHITE)]


def _bubbles(frame: list[int], left: float, taken: set[Point]) -> None:
    """They rise one LED at a time, more of them and faster the closer midnight is. The surface of the champagne is a dotted line."""
    power = art.strength(left)
    surface = round(art.level(left))
    _put(frame, ((x, surface) for x in range(int(-left / 2) % 3, SIDE, 3) if (x, surface) not in taken), ORANGE)
    for n in range(5 + int(9 * power)):
        way = -left * (0.8 + 2.4 * power) * (0.6 + 0.8 * art.noise(n, 1)) + 40 * art.noise(n, 2)
        turn, y = math.floor(way / (SIDE + 4)), SIDE + 1 - int(way % (SIDE + 4))
        point = int(SIDE * art.noise(n, turn, 3)), y
        if point not in taken:
            _put(frame, [point], GOLD if art.noise(n, turn, 4) < 0.7 else WARM_WHITE)


def _burst(frame: list[int], number: int, since: float) -> None:
    """One firework: a rocket, then a ring of sparks that widens, falls and goes out one after the other."""
    x0, y0, size = 4 + 12 * art.noise(number, 1), 5 + 5 * art.noise(number, 2), 4.5 + 3.5 * art.noise(number, 3)
    colour = FIRE[int(len(FIRE) * art.noise(number, 4))]
    other = FIRE[(FIRE.index(colour) + 1 + int(5 * art.noise(number, 6))) % len(FIRE)]
    if since < 0:
        _put(frame, [(round(x0), round(y0 + (SIDE - y0) * (-since / 0.7) ** 1.5) + k) for k in range(2)], WARM_WHITE)
        return
    reach = size * (1 - math.exp(-2.6 * since))
    for n in range(SPARKS):
        if since > GLOWS_S * (0.55 + 0.45 * art.noise(number, n, 5)):
            continue
        turn, inner = 2 * math.pi * n / SPARKS, n % 3 == 0
        far = reach * (0.5 if inner else 1.0)
        _put(frame, [(round(x0 + far * math.cos(turn)), round(y0 + far * math.sin(turn) + 1.2 * since * since))], other if inner else colour)


def wanted(left: float, year: int) -> tuple[list[int], set[int]]:
    """The picture for this moment, and which LEDs of it have to be read, so they come first."""
    frame = [OFF] * (SIDE * SIDE)
    if left > 0:
        parts = _figures(left)
        points = {point for figure, _colour in parts for point in figure}
        beside = {(x + dx, y + dy) for x, y in points for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        if left > art.HOUR:  # later the figures fill the curtain, and a dot beside them would only disturb
            _bubbles(frame, left, beside)
        for figure, colour in parts:
            _put(frame, figure, colour)
        return frame, {y * SIDE + x for x, y in beside if 0 <= x < SIDE and 0 <= y < SIDE}
    after = -left
    if after < YEAR_S:
        text = f"{year:04d}"
        above, below = art.number(text[:2], 0, 8, 9, 2, 2), art.number(text[2:], 11, 8, 9, 2, 2)
        _put(frame, above, GOLD)
        _put(frame, below, WHITE if int(after) % 2 == 0 else PINK)
        return frame, set(range(SIDE * SIDE))
    now = (after - YEAR_S) / BURST_S
    for number in range(max(0, math.floor(now) - 2), math.floor(now) + 2):
        since = (now - number) * BURST_S - 0.7
        if -0.7 <= since < GLOWS_S:
            _burst(frame, number, since)
    return frame, set()


def step(shown: list[int] | None, left: float, year: int) -> list[int]:
    """The next picture for a curtain that shows `shown`: all of the figures, and as much of the rest as one message still holds."""
    frame, first = wanted(left, year)
    if shown is None or len(shown) != len(frame):
        return frame
    changed = [n for n in range(len(frame)) if frame[n] != shown[n]]
    room = max(0, MOST - sum(n in first for n in changed))
    dark = sorted((n for n in changed if n not in first), key=lambda n: frame[n] != OFF)  # what goes out comes first, or sparks would leave trails
    late = set(dark[room:])
    return [shown[n] if n in late else frame[n] for n in range(len(frame))]


__all__ = ["STEP_S", "step"]
