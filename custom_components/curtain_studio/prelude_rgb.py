"""The song scenes of prelude.py in full colour, for a curtain by wire (docs/adr/015).

A port of the owner's JavaScript prototype, in the version whose sharpness he approved on the curtain on 2026-12-25;
tests/test_prelude_rgb.py compares the two. The shapes stay sharp, with dark gaps between them: a line moves by the
brightness of the LEDs next to it. There is no glow and no second copy of a line, and pictures are not mixed with the one before.
A short weak trail belongs to only two scenes, `cascade` and the satellite of `saturn`.

A picture depends only on the song's position, the beats and the palette. It can therefore be drawn in any thread and for any
moment, and a computer that is too slow shows fewer pictures of the same movement.

Home Assistant has no numpy, so this is plain Python: what an LED needs of its place is worked out once, and a scene that
is its own mirror image is drawn once for each half, quarter or eighth.
"""

from __future__ import annotations

from bisect import bisect_right
from math import atan2, cos, floor, hypot, pi, sin, sqrt
from typing import Any, NamedTuple

from .const import HEIGHT, WIDTH
from .prelude import select_style, validate
from .scene_colors import WHITE_LIGHT, Light, Palette, mix, palette_light

FPS = 15
FRAME_S = 1 / FPS
TURN_S = 0.8  # the colours change to another palette in this time
TAU = 2 * pi
BLACK: Light = (0.0, 0.0, 0.0)

# So that every scene is about as bright as the others. They do not depend on the picture: a gain that followed the
# light would dim the whole picture on a beat.
GAINS = {
    "prism": 0.88, "drift": 1.04, "vortex": 0.94, "resonance": 1.0, "shear": 0.99, "spectrum": 1.04,
    "kaleidoscope": 1.14, "cascade": 1.22, "butterfly": 1.0, "saturn": 1.12, "highway": 1.0, "ribbons": 1.34,
}
DESIGNED_FOR = 68_000  # the load the scenes were made to stay below (docs/curtain-by-wire-pictures.md)

Pixels = list[Light]  # rows from the top left


class Board(NamedTuple):
    """What the load of a picture depends on, for the curtain as the audience sees it."""

    feeds: int = 1
    led_boost: float = 1.5
    first_left: bool = False

    @property
    def limit(self) -> int:
        """The load above which the board dims the picture."""
        return int(102_000 / self.led_boost)

    def load(self, frame: list[int]) -> float:
        """The light of a picture; columns far from the cable count more (levels.h)."""
        light = [sum(frame[3 * x :: 60]) + sum(frame[3 * x + 1 :: 60]) + sum(frame[3 * x + 2 :: 60]) for x in range(WIDTH)]
        if not self.first_left:
            light.reverse()
        return max(sum(light), sum(v * cube for v, cube in zip(light, _CUBES[self.feeds], strict=True)))


def _cubes(feeds: int) -> list[float]:
    ways = [(n if feeds == 1 else n * (2 * WIDTH - n) / (2 * WIDTH)) ** 3 for n in range(1, WIDTH + 1)]
    return [way * WIDTH / sum(ways) for way in ways]


USUAL = Board()
_CUBES = {feeds: _cubes(feeds) for feeds in (1, 2)}


# ------------------------------------------------------------------ shapes
def ease(v: float) -> float:
    return 0.0 if v <= 0 else 1.0 if v >= 1 else v * v * (3 - 2 * v)


def reach(width: float) -> float:
    """How far a line of this width reaches: just enough to pass from one LED to the next, so the gap beside it stays dark."""
    return max(0.001, 1.8 * width if width <= 0.31 else max(0.94, 1.58 * width))


def bell(distance: float, far: float) -> float:
    """How bright a line is at a distance from its middle; `far` is its `reach`."""
    v = 1 - abs(distance) / far
    return (v * v * (3 - 2 * v)) ** 1.25 if v > 0 else 0.0


def wrap(v: float, period: float) -> float:
    """The distance to the nearest multiple of `period`."""
    return v - period * floor(v / period + 0.5)


def scale(c: Light, k: float) -> Light:
    return c[0] * k, c[1] * k, c[2] * k


# The reach of the widths scenes use. THIN is that of every width from 0.32 to 0.59.
THIN = 0.94
R166, R30 = reach(0.166), reach(0.3)
R60, R61, R62, R63, R64, R65, R66 = (reach(w) for w in (0.6, 0.61, 0.62, 0.63, 0.64, 0.65, 0.66))
R72, R77, R80, R82, R87, R88 = (reach(w) for w in (0.72, 0.77, 0.8, 0.82, 0.87, 0.88))
R100, R126 = reach(1.0), reach(1.26)

ROWS = range(HEIGHT)
COLUMNS = range(WIDTH)
HALF = [abs(x - 9.5) - 0.5 for x in COLUMNS]  # how far a column is from the middle, 0 to 9 on either side
QUARTER = [(int(HALF[i % WIDTH]), int(HALF[i // WIDTH])) for i in range(WIDTH * HEIGHT)]
POLAR = [(hypot(i % WIDTH - 9.5, i // WIDTH - 9.5), atan2(i // WIDTH - 9.5, i % WIDTH - 9.5)) for i in range(WIDTH * HEIGHT)]


class Moment(NamedTuple):
    """The beat at a moment: how much of an accent (`hit`) and of a push of the movement (`move`) it gives.

    `strong` and `down` are the same for the first beat of a bar only."""

    hit: float = 0.0
    strong: float = 0.0
    move: float = 0.0
    down: float = 0.0


# ------------------------------------------------------------------ scenes
def _prism(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    offset = 2.45 * t + 1.15 * sin(t * 0.71) + 2.5
    rings = [(offset + j * (6 + 1 / 3), scale(color, 345)) for j, color in enumerate((c, d, b))]
    edge, bottom, middle = scale(e, 330), scale(b, 354), scale(d, 302)
    core = scale(mix(e, spark, beat.strong), 350 + 74 * beat.hit)
    core_at = 1 + 0.85 * beat.move + 1.10 * beat.down
    quarter = {}
    for v in range(10):
        for u in range(10):
            r = u + v
            line = bell(u - v, THIN)
            z = scale(mix(a, b, bell(wrap(r / 2 + 3 * t, 5), R72)), 245 * line) if line else BLACK
            for at, color in rings:
                near = bell(wrap(r - at, 18), THIN)
                if near:
                    z = mix(z, color, near)
            z = mix(z, edge, bell(u - 9, THIN) * ease((1.85 + 2.62 * beat.move - v) / 1.8))
            z = mix(z, bottom, bell(v - 9, THIN) * ease((1.85 + 2.62 * beat.down - u) / 1.8))
            z = mix(z, core, bell(r - core_at, R62))
            quarter[u, v] = mix(z, middle, bell(r, THIN))
    return [quarter[place] for place in QUARTER]


def _drift(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, _c, d, e = p
    columns = []
    for x in COLUMNS:
        phase = cos(0.26 * x + 0.34 * t)
        path = 3.4 * (sin(0.31 * x - 0.49 * t) + 0.6 * sin(0.56 * x + 0.28 * t)) - 9.5
        columns.append((phase, path, x * 0.31 - 0.24 * t, 0.48 + 0.25 * cos(0.7 * x + t) + 0.22 * beat.hit))
    out = []
    for y in ROWS:
        for phase, path, turn, crest_light in columns:
            v = abs(y + path + 1.9 * sin(0.4 * y + phase + 0.4 * t))
            shade = 5.2 - v + 0.85 * cos(0.69 * y + turn) + 0.75 * phase
            light = ease((shade + 0.52 + 0.64 * beat.move) / 2)
            if not light:
                out.append(BLACK)
                continue
            q = min(1.0, max(0.0, (1.34 * shade + 1.1 * (1 + phase) + 0.28 * beat.strong) / 12.1))
            color = mix(a, b, ease(q / 0.46)) if q < 0.46 else mix(b, d, ease((q - 0.46) / 0.54))
            crest = bell(shade - 4.9, R80) * crest_light
            out.append(scale(mix(color, e, 0.51 * crest), light**2.2 * (116 + 132 * q + 82 * crest)))
    return out


def _vortex(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    turn = 0.47 * t + 0.17 * sin(t * 0.84)
    bend = 0.39 + 0.075 * cos(t * 0.27)
    pulse_reach = reach(0.64 + 0.65 * beat.move)
    core = mix(e, spark, beat.strong)
    arms = ((b, e, a), (c, d, c), (b, spark, a))
    third = TAU / 3
    out = []
    for r, theta in POLAR:
        light = ease((r - 1.64) / 1.63) * ease((13.26 - r) / 2)
        if not light:
            out.append(BLACK)
            continue
        wave = 0.68 * r - t
        arc = theta - turn - bend * r - 0.15 * sin(wave)
        k = floor(arc / third + 0.5)
        near = bell((arc - k * third) * r / sqrt(1 + (r * (bend + 0.102 * cos(wave))) ** 2), R64)
        if not near:
            out.append(BLACK)
            continue
        low, high, edge = arms[k % 3]
        pulse = bell(wrap(r - 2.7 * t - 0.6, 8), pulse_reach)
        color = mix(mix(low, high, pulse), core, ease((3.75 + beat.strong - r) / 1.36))
        out.append(scale(mix(edge, color, near), light * near * (287 + 74 * pulse)))
    return out


def _resonance(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    amp = 2.2 + 0.65 * cos(0.5 * t) + 0.42 * beat.down
    swing = 0.95 + 0.75 * beat.move
    columns = []
    for x in COLUMNS:
        lines = []
        for i in range(4):
            q, f = 0.36 * x + 0.9 * i - 1.6 * t, 0.21 * x - 0.65 * i + 0.74 * t
            slope = 0.21 * swing * cos(f) + 0.36 * amp * cos(q)
            color = mix(d, spark, ease((-sin(q) - 0.68) / 0.34)) if i == 3 else (a, b, c)[i]
            lines.append((
                5 + i * 3 + swing * sin(f) + amp * sin(q),
                R66 * sqrt(1 + 0.48 * slope * slope),
                scale(color, 315 + 54 * beat.hit * bell(sin(q) + 1, R30)),
            ))
        columns.append(lines)
    out = []
    for y in ROWS:
        for lines in columns:
            z = BLACK
            for middle, far, color in lines:
                near = bell(y - middle, far)
                if near:
                    z = mix(z, color, near)
            out.append(z)
    return out


def _shear(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    shift = 2.95 * t + 1.1 * sin(t * 0.95)
    band_reach, seam_reach = reach(0.65 + 0.05 * beat.move), reach(0.62 + 0.08 * beat.strong)
    out = []
    for y in ROWS:
        edge = 9.5 + 3.6 * sin(0.27 * y - 0.81 * t) + 1.25 * sin(0.32 * t)
        seam = scale(mix(e, spark, bell(wrap(y + t * 3, 6), R82)), 356)
        slide = 0.74 * y - shift
        for x in COLUMNS:
            distance = x - edge
            left = distance < 0
            q = wrap(x + (slide if left else -slide) - 1, 7)
            z = BLACK
            band = bell(q, band_reach)
            if band:
                band *= ease((abs(distance) - 0.28) / 1.65)
                z = scale(mix(b, a, ease(q + 0.55)) if left else mix(d, c, ease(q + 0.55)), 286 * band)
            near = bell(distance, seam_reach)
            out.append(mix(z, seam, near) if near else z)
    return out


def _spectrum(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    halves = []
    for side, low, high in ((1, a, b), (-1, c, d)):
        columns = []
        for x in COLUMNS:
            height = min(
                9.0,
                4.5 + 1.85 * sin(0.49 * x + side * 1.72 * t) + 1.35 * cos(0.29 * x - 1.1 * t + side * 2.7)
                + 1.25 * beat.move + 0.5 * beat.down,
            )
            columns.append((height, bell(wrap(x + side * 3 * t - 1, 7), R100)))
        rows = []
        for k in range(10):
            shade = mix(low, high, ease(k / 6.7))
            row = []
            for height, passing in columns:
                peak = bell(k - height + 1, R65) * passing
                row.append(scale(mix(shade, spark, peak), (127 + 18 * k + 99 * peak) * ease((height + 0.35 - k) / 1.68)))
            rows.append(row)
        halves.append(rows)
    top, bottom = halves
    return [color for row in (*top, *reversed(bottom)) for color in row]


def _kaleidoscope(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    stretch, offset = 0.79 + 0.105 * sin(0.61 * t), 0.86 * t + 0.32 * sin(t * 0.52)
    eighth: dict[tuple[int, int], Light] = {}
    for i in range(10):
        ripple = 0.37 * cos(0.93 * i - 1.31 * t)
        for j in range(i + 1):
            along, across = cos(stretch * (i + j + 1) - offset), cos((i - j) * 1.08 + 0.92 * t)
            q = along + across + ripple
            if q < 0:
                color = scale(mix(a, b, ease((-q - 1.05) / 0.93)), 234 * ease((-q - 0.53 + 0.12 * beat.strong) / 1.02) ** 1.5)
            else:
                hot = ease((q - 1.52 + 0.22 * beat.strong) / 0.57)
                color = scale(
                    mix(mix(c, d, ease(0.5 + 0.97 * (along - across))), mix(e, spark, ease((q - 1.93) / 0.46)), hot),
                    (250 + hot * 84) * ease((q - 0.5 + 0.13 * beat.move) / 1.1) ** 1.5,
                )
            eighth[i, j] = eighth[j, i] = color
    return [eighth[place] for place in QUARTER]


def _cascade(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    columns = []
    for x in COLUMNS:
        advance = 3.65 * t + 1.35 * sin(t * 0.73 + x * 0.23)
        crest = 4.4 * sin(x * 0.48 - t * 0.65) + 2.1 * cos(x * 0.22 + 0.46 * t)
        columns.append([
            (advance + 14 * i + (1 - 2 * i) * crest + x * 0.73, 2.15 + 0.28 * sin(t * 0.91 + x * 0.67 + i * pi) + 0.35 * beat.move, *colors)
            for i, colors in enumerate(((b, a, WHITE_LIGHT), (d, c, spark)))
        ])
    out = []
    for y in ROWS:
        for bands in columns:
            z = BLACK
            for front, length, near, far, tip in bands:
                distance = wrap(front - y, 28)
                if not -1.08 < distance < length:
                    continue
                f = max(0.0, distance / length)
                head = bell(distance, R77)
                light = (head * (302 + 66 * beat.strong) + 22 * (1 - f)) * ease((distance + 1.08) / 1.12) * ease((length - distance) / 0.92)
                if light > 0:
                    z = mix(z, scale(mix(mix(near, far, ease(f)), tip, 0.85 * head), light), ease(light / 46))
            out.append(z)
    return out


_WING = tuple(zip((7, 5, 3, 2, 1, 1, 1, 1, 1, 1, 1, 2, 2, 3, 4), (8, 9, 9, 9, 9, 8, 8, 6, 4, 6, 7, 7, 7, 6, 5), strict=True))


def _butterfly(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    spread = 0.76 + 0.18 * cos(2.6 * t) + 0.08 * cos(1.13 * t) + 0.095 * beat.move
    lift = 0.71 * sin(0.46 * t)
    eye, feeler = mix(e, spark, beat.strong), scale(e, 290)
    out: Pixels = []
    for y in ROWS:
        yy = y - lift
        q = min(1.0, max(0.0, (yy - 3) / 14)) * 14
        j = min(13, floor(q))
        (lo0, hi0), (lo1, hi1) = _WING[j], _WING[j + 1]
        lo, hi = max(1, (lo0 + (lo1 - lo0) * (q - j)) * spread), (hi0 + (hi1 - hi0) * (q - j)) * spread
        tall = ease((yy - 1.97) / 1.67) * ease((18.13 - yy) / 1.72)
        rim = mix(b if yy < 11 else d, spark, 0.55 * bell(wrap(yy + 3 * t - 0.5, 12), R88))
        eyes_here = max(bell(yy - 6.5, R87), bell(yy - 13.5, R87))
        body = scale(mix(e, spark, beat.hit * ease((11 - yy) / 2)), 313)
        body_here = ease((yy - 6) / 1.51) * ease((15 - yy) / 1.47)
        half = []
        for u in range(10):
            side = min(u - lo, hi - u)
            wing = ease((side + 1.06) / 1.5) * tall
            z = BLACK
            if wing:
                vein = bell((u - 1) * 0.84 - abs(yy - 11), THIN)
                edge = bell(side, THIN)
                color = mix(mix(a, c, 0.48 + 0.41 * sin(t * 0.23 + yy * 0.37 - u * 0.41)), d, vein)
                color = mix(color, rim, edge)
                eyes = max(bell(u - hi + 2, R63) * eyes_here, bell(hypot(yy - 9, u - 2), THIN))
                z = scale(mix(color, eye, eyes), wing * (143 + 146 * edge + 107 * eyes + 52 * vein))
            z = mix(z, feeler, bell(yy - 6 + u, THIN) * ease((2.91 - u) / 1.32))
            half.append(mix(z, body, bell(u, THIN) * body_here))
        out += half[::-1]
        out += half
    return out


_STARS = ((1, 2), (4, 4), (7, 1), (14, 2), (18, 1), (2, 17), (5, 19), (13, 17), (18, 15))
_BESIDE = {
    y * WIDTH + x: (sx, hypot(x - sx, y - sy))
    for sx, sy in _STARS
    for y in range(max(0, sy - 1), min(HEIGHT, sy + 2))
    for x in range(max(0, sx - 1), min(WIDTH, sx + 2))
}


def _saturn(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    slope = -0.38 + 0.17 * sin(t * 0.36)
    rx, ry = 9.1 + 0.59 * beat.move, 2.6 + 0.5 * beat.strong
    behind, before = scale(a, 230), scale(b, 355)
    moons = []
    for j in (1, 0):
        angle = t * 0.84 - j * 0.14
        xx = 9 * cos(angle)
        moons.append((xx, 6 * sin(angle) + slope * xx, scale(b if j else WHITE_LIGHT, 26 if j else 399)))
    flare = scale(mix(b, spark, beat.strong), 324)
    out = []
    for i, (r, _theta) in enumerate(POLAR):
        y, x = divmod(i, WIDTH)
        dx, dy = x - 9.5, y - 9.5
        z = BLACK
        if i in _BESIDE:
            star, away = _BESIDE[i]
            z = scale(a, (128 + 42 * sin(t * 0.92 + star)) * bell(away, THIN))
        yy = dy - slope * dx
        # How far the LED is from the ring, an ellipse: along the way from the middle through the LED.
        along, up = dx / rx, yy / ry
        size = hypot(along, up)
        ring = (size - 1) / hypot(along / size / rx, up / size / ry)
        if yy < 0:
            near = bell(ring, THIN)
            if near:
                z = mix(z, behind, near)
        planet = ease((6.49 - r) / 1.55)
        if planet:
            wave = sin(dx * 0.56 + t * 1.25)
            f = min(1.0, max(0.0, 0.5 + (yy + 0.72 * wave + 0.38 * beat.move) / 12))
            shade = mix(mix(e, d, f * 2) if f < 0.5 else mix(d, c, f * 2 - 1), a, ease((hypot(dx, dy + 1) - 4.5) / 1.4) * ease(dx / 3))
            z = mix(z, scale(shade, 209 + 51 * cos(yy * 1.71 + wave)), planet)
        if yy >= 0:
            near = bell(ring, R60)
            if near:
                z = mix(z, before, near)
        for xx, down, color in moons:
            near = bell(hypot(dx - xx, dy - down), R61)
            if near:
                z = mix(z, color, near)
        if beat.hit:
            star = bell(x - 14, THIN) * bell(y - 2, R126) + bell(y - 2, THIN) * bell(x - 14, R126)
            if star:
                z = mix(z, flare, beat.hit * min(1.0, star))
        out.append(z)
    return out


_SKYLINE = (6, 6, 3, 4, 4, 2, 2, 1, 1, 0, 0, 1, 1, 2, 3, 3, 6, 6, 4, 4)


def _highway(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    wall = scale(a, 174)
    windows = [scale(mix(a, b, bell(wrap(x + 2 * t, 4), R62)), 234) for x in COLUMNS]
    out = []
    for y in range(10):
        sun = scale(mix(e, mix(d, c, ease((y - 5) / 5)), ease(y / 6)), 325 * (0.055 if y in (6, 8) else 1))
        for x in COLUMNS:
            height = _SKYLINE[x]
            row = 10 - height
            if y < row:
                out.append(scale(sun, ease((5.94 - hypot(x - 9.5, y - 5.8)) / 1.55)))
            elif y == row + 1 and height >= 3:
                out.append(windows[x])
            else:
                out.append(wall if y == row or x % 2 else BLACK)
    lane = scale(mix(e, spark, beat.strong), 339)
    horizon = [(scale(mix(d, spark, bell(9 - u, R62)), 305), ease((u - 7.5 + 2.62 * beat.move) / 1.52)) for u in HALF]
    for k in range(10):
        middle = 9.5 + 1.95 * sin(0.72 * t) * (1 - k / 9)
        width = 1 + 0.94 * k
        stripe = bell(wrap(2.7 * t - 4.1 * (k / 9) ** 0.53 - 0.19, 1), R166)
        kerb = scale(mix(a, b, stripe), 287)
        far = bell(k, THIN)
        for x in COLUMNS:
            dx = abs(x - middle)
            z = scale(c, 119 * ease((dx - width - 0.53) / 1.42)) if k in (2, 4, 7) else BLACK
            z = mix(z, kerb, bell(dx - width, R63))
            z = mix(z, lane, bell(dx - 0.42 * width, THIN) * stripe)
            out.append(mix(z, horizon[x][0], far * horizon[x][1]) if far else z)
    return out


def _ribbons(t: float, beat: Moment, p: Palette) -> Pixels:
    a, b, c, d, e = p
    spark = mix(e, WHITE_LIGHT, 0.78)
    peak_reach = reach(0.91 + 0.78 * beat.strong)
    out = []
    for y in ROWS:
        phase = 0.39 * y + t * 1.24 + 0.72 * sin(t * 0.39)
        at = (6 + 1.25 * cos(y * 0.36 - t * 0.78) + 0.88 * beat.move) * cos(phase)
        rung = 106 * bell(wrap(y - 1, 3), THIN)
        passing = bell(wrap(y - 4.5 * t - 1, 10), peak_reach)
        front = 1 if sin(phase) > 0 else -1
        bands = []
        for sign in (-front, front):
            f = 0.5 + 0.5 * sign * sin(phase)
            peak = passing * f
            color = mix(mix(a, b, f) if sign > 0 else mix(c, d, f), WHITE_LIGHT if sign > 0 else spark, peak)
            bands.append((sign * at + 0.34 * sign, reach(0.68 + 0.13 * f), scale(color, 161 + 127 * f + 108 * peak)))
        for x in COLUMNS:
            dx = x - 9.5
            z = scale(a, rung * ease((abs(at) - abs(dx) + 0.49) / 1.47)) if rung else BLACK
            for middle, far, color in bands:
                near = bell(dx - middle, far)
                if near:
                    z = mix(z, color, near)
            out.append(z)
    return out


DRAW = {
    "prism": _prism, "drift": _drift, "vortex": _vortex, "resonance": _resonance, "shear": _shear, "spectrum": _spectrum,
    "kaleidoscope": _kaleidoscope, "cascade": _cascade, "butterfly": _butterfly, "saturn": _saturn, "highway": _highway,
    "ribbons": _ribbons,
}


def draw(style: str, t: float, beat: Moment, palette: Palette, board: Board = USUAL) -> list[int]:
    """A scene's picture `t` seconds into the song: red, green and blue of every LED as linear light, from the top left."""
    gain = GAINS[style] * min(1.0, board.limit / DESIGNED_FOR)
    out: list[int] = []
    for r, g, b in DRAW[style](t, beat, palette):
        # An LED that would only glimmer beside a line goes dark, all three colours alike, so its hue does not change on the way.
        light = gain * ease((gain * max(r, g, b) - 9) / 33)
        if light:
            out += (min(255, int(r * light + 0.5)), min(255, int(g * light + 0.5)), min(255, int(b * light + 0.5)))
        else:
            out += (0, 0, 0)
    # Scenes stay below the limit. This is for a palette or a board nobody has tried.
    load = board.load(out)
    if load > board.limit:
        share = board.limit / load
        out = [int(value * share) for value in out]
    return out


# ------------------------------------------------------------------ with a song
class PreludeRGB:
    """A song's scene, like prelude.Prelude."""

    def __init__(self, action: dict[str, Any], board: Board = USUAL) -> None:
        validate(action)
        self.style = select_style(action.get("style", "auto"), {})
        self.rate = action.get("rate", 1)
        self.board = board
        strong = set(action.get("strong", []))
        self.beats = sorted(strong | set(action.get("times", [])))
        self.first = [t in strong for t in self.beats]
        self.palette = action.get("palette")
        self._light = self._from = palette_light(self.style, self.palette)
        self._turned_at: float | None = None

    def wear(self, palette: list[str] | None, now: float) -> None:
        """Change to another palette within TURN_S. The movement goes on."""
        if palette == self.palette:
            return
        self._from = self._colors(now)
        self.palette, self._light, self._turned_at = palette, palette_light(self.style, palette), now

    def hear(self, times: list[float], strong: list[float]) -> None:
        """The beats in song time, as they are found while the song plays (docs/adr/023). Both lists are sorted; `times` has the bar starts too."""
        first = set(strong)
        self.beats, self.first = [t * self.rate for t in times], [t in first for t in times]

    def _colors(self, now: float) -> Palette:
        if self._turned_at is None:
            return self._light
        share = ease((now - self._turned_at) / TURN_S)
        if share >= 1:
            self._turned_at = None
            return self._light
        return tuple(mix(a, b, share) for a, b in zip(self._from, self._light, strict=True))  # type: ignore[return-value]

    def _beat(self, t: float) -> Moment:
        # A picture stays for a while: a beat in the first half of that time counts.
        t += FRAME_S / 2
        hit = strong = move = down = 0.0
        for i in range(bisect_right(self.beats, t) - 1, -1, -1):
            age = t - self.beats[i]
            if age > 0.61:
                break
            accent = 1 - ease((age - 2 * FRAME_S) / 0.39)
            push = ease(age / 0.19) * (1 - ease((age - 0.19) / 0.36))
            hit, move = max(hit, accent), max(move, push)
            if self.first[i]:
                strong, down = max(strong, accent), max(down, push)
        return Moment(hit, strong, move, down)

    def frame(self, position: float, now: float = 0.0) -> list[int]:
        """The picture at a position in the song; `now` (any clock) is for a change of the palette."""
        t = max(0.0, position) * self.rate
        return draw(self.style, t, self._beat(t), self._colors(now), self.board)
