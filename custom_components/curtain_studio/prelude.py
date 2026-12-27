"""Small, song-position based scenes for a curtain without a bespoke show.

The scene runs as soon as the player has a position. Markers add movement to
the continuous paths, so learning the rhythm doesn't restart an animation.

These pictures are for a curtain on Bluetooth: one colour byte for each LED, and few changes from one to the next. A curtain
by wire gets the same scenes in full colour (prelude_rgb.py). The action is the same for both. Its optional `palette` holds
five colours (scene_colors.py) in place of the scene's own.

An LED on Bluetooth cannot fade. So a new look, and new colours, come LED by LED in a scattered order.
"""

from __future__ import annotations

from bisect import bisect_right
from math import cos, floor, hypot, pi, sin
from typing import Any
from zlib import crc32

from .const import OFF, PIXELS, WARM_WHITE, WHITE, WIDTH
from .ground import TURNS
from .protocol import PIXELS_PER_MESSAGE
from .scene_colors import byte_table, validate_palette

ABSTRACT = ("prism", "drift", "vortex", "resonance", "shear", "spectrum", "kaleidoscope", "cascade")
SCENES = ("butterfly", "saturn", "highway", "ribbons")
STYLES = (*ABSTRACT, *SCENES)
CHOICES = ("auto", *STYLES)

ARRIVE_S = 1.5  # a new look takes over the LEDs in this time
RECOLOUR_S = 0.8  # another palette does
RANK = [0.0] * PIXELS  # when an LED's turn comes, as a share of that time
for _place, _led in enumerate(TURNS):
    RANK[_led] = _place / PIXELS


def select_style(style: str, song: dict[str, Any]) -> str:
    if style not in CHOICES:
        raise ValueError("Unknown opening scene")
    name = " · ".join((song.get(k) or "").strip().casefold() for k in ("title", "artist"))
    return ABSTRACT[crc32(name.encode()) % len(ABSTRACT)] if style == "auto" else style


def validate(action: dict[str, Any]) -> None:
    select_style(action.get("style", "auto"), {})
    rate = action.get("rate", 1)
    if type(rate) not in (int, float) or not 0.25 <= rate <= 4:
        raise ValueError("Opening scene rate must be between 0.25 and 4")
    for field in ("times", "strong"):
        times = action.get(field, [])
        if (
            not isinstance(times, list)
            or len(times) > 10000
            or any(type(t) not in (int, float) or not 0 <= t <= 10800 for t in times)
        ):
            raise ValueError(f"Invalid opening scene {field}")
    validate_palette(action.get("palette"))


class Canvas:
    def __init__(self) -> None:
        self.frame = [OFF] * PIXELS

    def dot(self, x: float, y: float, color: int) -> None:
        i, j = floor(x + 0.5), floor(y + 0.5)
        if 0 <= i < WIDTH and 0 <= j < 20:
            self.frame[j * WIDTH + i] = color

    def pair(self, x: float, y: float, color: int) -> None:
        i = floor(x + 0.5)
        self.dot(i, y, color)
        self.dot(19 - i, y, color)

    def prism(self, t: float, hit: float, strong: float) -> None:
        # Move one depth plane at a time, keeping all four quadrants aligned.
        distance = 2.45 * t + 1.15 * sin(t * 0.71)
        for u in range(10):
            for v in range(10):
                if u == v:
                    self.quad(u, v, 109 if (u + floor(t * 3)) % 5 else 92)
                if u == 9 and v < 1 + round(4 * hit):
                    self.quad(u, v, 22 if v < 2 else 4)
                if v == 9 and u < 1 + round(4 * strong):
                    self.quad(u, v, 94)
        for j, c in enumerate((169, 9, 92)):
            r = floor(distance + j / 3 + 6 * j + 3) % 18
            for u in range(10):
                v = r - u
                if 0 <= v <= 9:
                    self.quad(u, v, c)
                if 1 <= v <= 10 and j == 1:
                    self.quad(u, v - 1, 1)
        core = round(1 + hit + 1.6 * strong)
        for u in range(core + 1):
            self.quad(u, core - u, WARM_WHITE if strong > 0.35 else 24)
        self.quad(0, 0, 9)

    def quad(self, u: int, v: int, color: int) -> None:
        self.pair(9 - u, 9 - v, color)
        self.pair(9 - u, 10 + v, color)

    def drift(self, t: float, hit: float, strong: float) -> None:
        # Two interference fields weave into a soft band of light.
        palette = (138, 127, 114, 105, 96, 89, 82, 75, 86, 100, 116, 135, 148, 157, 164, 170)
        for x in range(20):
            a = sin(0.31 * x - 0.49 * t) + 0.6 * sin(0.56 * x + 0.28 * t)
            b = cos(0.26 * x + 0.34 * t)
            for y in range(20):
                v = abs(y - 9.5 + 3.4 * a + 1.9 * sin(0.4 * y + b + 0.4 * t))
                shade = 5.2 - v + 0.85 * cos(0.69 * y - 0.24 * t + x * 0.31) + 0.75 * b + 0.72 * hit
                if shade <= 0:
                    continue
                k = int(1.34 * (shade - 0.72 * hit) + 1.1 * (1 + b) + 0.28 * strong)
                self.dot(x, y, palette[max(0, min(15, k))])

    def vortex(self, t: float, hit: float, strong: float) -> None:
        # Three strands orbit a dark centre. A brighter ripple follows each arc.
        rotation = 0.47 * t + 0.17 * sin(t * 0.84)
        bend = 0.39 + 0.075 * cos(t * 0.27)
        for i, (tail, edge, peak) in enumerate(((121, 97, 82), (144, 164, 9), (103, 87, WHITE))):
            for j in range(24, 118):
                r = j * 0.104
                a = i * 2 * pi / 3 + rotation + bend * r + 0.15 * sin(0.68 * r - t)
                x = 9.5 + r * cos(a)
                y = 9.5 + r * sin(a)
                c = peak if (r - 2.7 * t) % 8 < 1 + 1.6 * hit else edge
                self.dot(x, y, c)
                if r > 3.5:
                    self.dot(x + 0.85 * cos(a), y + 0.85 * sin(a), tail)
                if r < 3.2 + strong:
                    self.dot(x, y, WARM_WHITE if strong > 0.35 else 24)

    def resonance(self, t: float, hit: float, strong: float) -> None:
        # Four contours cross like echoes moving at different speeds.
        for layer, color in enumerate((166, 2, 13, 24)):
            for step in range(58):
                x = step / 3
                p = 0.36 * x + 0.9 * layer - 1.6 * t
                q = sin(0.21 * x - 0.65 * layer + 0.74 * t)
                y = 5 + layer * 3 + (0.95 + 1.1 * hit) * q + (2.2 + 0.65 * cos(0.5 * t) + 0.7 * strong) * sin(p)
                self.dot(x, y, color)
                if layer in (1, 2):
                    self.dot(x, y + 0.9, 174 if layer == 1 else 8)
                if layer == 3 and sin(p) < -0.8:
                    self.dot(x, y, WARM_WHITE)

    def shear(self, t: float, hit: float, strong: float) -> None:
        # Opposed diagonal tracks slide past a travelling seam.
        shift = 2.95 * t + 1.1 * sin(t * 0.95)
        for y in range(20):
            edge = 9.5 + 3.6 * sin(0.27 * y - 0.81 * t) + 1.25 * sin(0.32 * t)
            for x in range(20):
                left = x < edge
                d = abs(edge - x)
                q = (x + 0.74 * y - shift) if left else (x - 0.74 * y + shift)
                phase = q % 7
                if phase < 2.1 + 0.8 * hit and d > 1:
                    self.dot(x, y, (89 if phase < 0.95 else 102) if left else (166 if phase < 0.95 else 147))
                if d < 0.54 + 0.7 * strong:
                    self.dot(x, y, 24 if int(y + t * 3) % 6 < 4 else WARM_WHITE)

    def spectrum(self, t: float, hit: float, strong: float) -> None:
        # Leave negative space between two independently travelling envelopes.
        for x in range(20):
            for side in (-1, 1):
                a = 0.49 * x + side * 1.72 * t
                b = 0.29 * x - 1.1 * t + side * 2.7
                height = round(4.5 + 1.85 * sin(a) + 1.35 * cos(b) + 1.6 * hit + 0.85 * strong)
                for k in range(min(height, 9)):
                    y = k if side == 1 else 19 - k
                    c = ((121, 114, 106, 99, 95, 89, 85, 79, 73) if side == 1 else (146, 155, 165, 174, 3, 9, 15, 19, 25))[k]
                    if k == height - 1 and (x + floor(t * 3) * side) % 7 < 2:
                        c = WHITE if side == 1 else WARM_WHITE
                    self.dot(x, y, c)

    def kaleidoscope(self, t: float, hit: float, strong: float) -> None:
        # Draw one eighth. Mirror the moving intersections in the axes and both diagonals.
        stretch = 0.79 + 0.105 * sin(0.61 * t)
        offset = 0.86 * t + 0.32 * sin(t * 0.52)
        for u in range(10):
            for v in range(u + 1):
                a = cos(stretch * (u + v + 1) - offset)
                b = cos((u - v) * 1.08 + 0.92 * t)
                light = a + b + 0.37 * cos(0.93 * u - 1.31 * t)
                if light > 0.95 - 0.46 * hit:
                    color = 167 if a > b else 146
                    if light > 1.65 - 0.25 * strong:
                        color = 18 if light < 1.95 else WARM_WHITE
                elif light < -0.99 + 0.35 * strong:
                    color = 90 if light < -1.6 else 111
                else:
                    continue
                self.quad(u, v, color)
                self.quad(v, u, color)

    def cascade(self, t: float, hit: float, strong: float) -> None:
        # Two trains of streaks on each string. The curved fronts drift across one another.
        for x in range(20):
            advance = 3.65 * t + 1.35 * sin(t * 0.73 + x * 0.23)
            crest = 4.4 * sin(x * 0.48 - t * 0.65) + 2.1 * cos(x * 0.22 + 0.46 * t)
            for band in range(2):
                front = (advance + 14 * band + (1 - 2 * band) * crest + x * 0.73) % 28
                length = 6 + round(1.6 * sin(t * 0.91 + x * 0.67 + band * pi) + 1.65 * hit)
                trail = (WHITE, 88, 88, 104, 104, 119) if band == 0 else (WARM_WHITE, 18, 18, 2, 2, 163)
                for k in range(length - 1, -1, -1):
                    color = trail[min(k, len(trail) - 1)]
                    if k == 1 and strong > 0.4:
                        color = 78 if not band else 28
                    self.dot(x, (front - k + 0.5) % 28 - 0.5, color)

    def butterfly(self, t: float, hit: float, strong: float) -> None:
        # Draw one stained-glass wing, then reflect its ribs in the body.
        open_ = 0.76 + 0.18 * cos(2.6 * t) + 0.08 * cos(1.13 * t) + 0.14 * hit
        dy = round(0.71 * sin(0.46 * t))
        for y, (lo, hi) in enumerate(
            (
                (7, 8),
                (5, 9),
                (3, 9),
                (2, 9),
                (1, 9),
                (1, 8),
                (1, 8),
                (1, 6),
                (1, 4),
                (1, 6),
                (1, 7),
                (2, 7),
                (2, 7),
                (3, 6),
                (4, 5),
            ),
            3,
        ):
            start, end = max(1, round(lo * open_)), max(1, round(hi * open_))
            for u in range(start, end + 1):
                edge = u in (start, end)
                vein = abs((u - 1) * 0.84 - abs(y - 11)) < 0.55
                hue = 138 + round(14 * sin(t * 0.23 + y * 0.37 - u * 0.41))
                color = (96 if y < 11 else 164) if edge else (171 if vein else hue)
                if (y in (6, 7, 13, 14) and u == end - 2) or (y == 9 and u == 2):
                    color = WARM_WHITE if strong > 0.35 else 24
                if edge and (y + round(3 * t)) % 12 in (0, 1):
                    color = 85
                self.pair(9 - u, y + dy, color)
        for i in range(3):
            self.pair(9 - i, 6 - i + dy, 19 if i < 2 else WARM_WHITE)
        for y in range(7, 15):
            self.pair(9, y + dy, (WARM_WHITE if hit > 0.55 else 26) if y < 10 else 12)

    def saturn(self, t: float, hit: float, strong: float) -> None:
        # A tilted ring with the planet hiding its far arc.
        for x, y in ((1, 2), (4, 4), (7, 1), (14, 2), (18, 1), (2, 17), (5, 19), (13, 17), (18, 15)):
            self.dot(x, y, 108 if x % 2 else 123)
        slope = -0.38 + 0.17 * sin(t * 0.36)
        for front in (False, True):
            for i in range(72):
                a = pi * i / 71
                u = (9.1 + 0.65 * hit) * cos(a)
                v = (1 if front else -1) * (2.6 + 0.6 * strong) * sin(a) + slope * u
                self.dot(9.5 + u, 9.5 + v, (94 if front else 116))
            if not front:
                for y in range(4, 16):
                    for x in range(4, 16):
                        u, v = x - 9.5, y - 9.5
                        if hypot(u, v) > 5.75:
                            continue
                        band = v - slope * u + 0.72 * sin(u * 0.56 + t * 1.25) + 0.5 * hit
                        color = [28, 23, 17, 9, 3, 174, 162, 149][max(0, min(7, int(4 + band / 1.5)))]
                        if u * u + (v + 1) ** 2 > 27 and u > 1:
                            color = 135
                        self.dot(x, y, color)
        a = t * 0.84
        for j, c in enumerate((WHITE, 91, 104, 116)):
            u = 9 * cos(a - j * 0.14)
            self.dot(9.5 + u, 9.5 + 6 * sin(a - j * 0.14) + slope * u, c)
        x, y = 14, 2
        if hit > 0.18:
            for d in (-1, 1):
                self.dot(x + d, y, 95)
                self.dot(x, y + d, 95)
            self.dot(x, y, WHITE if strong > 0.28 else 85)

    def highway(self, t: float, hit: float, strong: float) -> None:
        # The skyline is fixed. Road markings grow as they approach.
        for y in range(10):
            for x in range(4, 16):
                if hypot(x - 9.5, y - 5.8) < 5.2 and y not in (6, 8):
                    self.dot(x, y, [29, 27, 24, 21, 17, 11, 7, 4, 0, 172][y])
        for x, h in enumerate((6, 6, 3, 4, 4, 2, 2, 1, 1, 0, 0, 1, 1, 2, 3, 3, 6, 6, 4, 4)):
            for y in range(10 - h, 10):
                self.dot(x, y, 127 if y == 10 - h or x % 2 else OFF)
            if h >= 3:
                self.dot(x, 11 - h, 94 if (x + floor(t * 2)) % 4 == 0 else 112)
        for y in range(10, 20):
            z = y - 10
            shift = sin(t * 0.72) * (1 - z / 9) * 1.95
            cx = 9.5 + shift
            width = 1 + z * 0.94
            phase = (2.7 * t - 4.1 * (z / 9) ** 0.53) % 1
            for sign in (-1, 1):
                self.dot(cx + sign * width, y, 91 if phase < 0.34 else 110)
                self.dot(cx + sign * (width + 1), y, 152)
                if phase < 0.41:
                    self.dot(cx + sign * width * 0.42, y, WARM_WHITE if strong > 0.3 else 20)
            if z in (2, 4, 7):
                for x in range(20):
                    if abs(x - cx) > width + 1:
                        self.dot(x, y, 138)
        for j in range(1 + round(4 * hit)):
            self.pair(j, 10, 165 if j else WARM_WHITE)

    def ribbons(self, t: float, hit: float, strong: float) -> None:
        # Two strands exchange depth at each crossing.
        for y in range(20):
            a = 0.39 * y + t * 1.24 + 0.72 * sin(t * 0.39)
            u = (6 + 1.25 * cos(y * 0.36 - t * 0.78) + 1.15 * hit) * cos(a)
            if y % 3 == 1:
                for x in range(round(10 - abs(u)), round(10 + abs(u))):
                    self.dot(x, y, 129)
            front = 1 if sin(a) > 0 else -1
            for sign in (-front, front):
                x = 9.5 + sign * u
                color = (87 if sign > 0 else 166) if sign == front else (108 if sign > 0 else 146)
                self.dot(x, y, color)
                self.dot(x + sign, y, color)
                if sign == front:
                    self.dot(x - sign, y, 99 if sign > 0 else 8)
                    if (y - round(4.5 * t)) % 10 < 2 + round(strong * 2):
                        self.dot(x, y, WHITE if sign > 0 else WARM_WHITE)


class Prelude:
    def __init__(self, action: dict[str, Any]) -> None:
        validate(action)
        self.style = select_style(action.get("style", "auto"), {})
        self.rate = action.get("rate", 1)
        self.times = sorted(set(action.get("times", [])))
        self.strong = sorted(set(action.get("strong", [])))
        self.palette = action.get("palette")
        self._table = self._table_before = byte_table(self.style, self.palette)
        self._recoloured_at: float | None = None
        self._arrived_at: float | None = None

    def arrive(self, now: float) -> None:
        """The scene replaces another look: from `now` on, its LEDs join in one by one."""
        self._arrived_at = now

    def wear(self, palette: list[str] | None, now: float) -> None:
        """Change to another palette within RECOLOUR_S. The movement goes on."""
        if palette == self.palette:
            return
        self.palette, self._table_before, self._table = palette, self._table, byte_table(self.style, palette)
        self._recoloured_at = now

    def hear(self, times: list[float], strong: list[float]) -> None:
        """The beats in song time, as they are found while the song plays (docs/adr/023)."""
        self.times, self.strong = [t * self.rate for t in times], [t * self.rate for t in strong]

    def frame(self, position: float, previous: list[int] | None = None, now: float = 0.0) -> list[int]:
        """The picture at a position in the song. After `previous`, it changes no more LEDs than fit in one message.

        `now` (any clock) is for the changes of `arrive` and `wear`."""
        t = max(0.0, position) * self.rate

        def pulse(times: list[float], length: float) -> float:
            i = bisect_right(times, t)
            return max(0.0, 1 - (t - times[i - 1]) / length) ** 2 if i else 0.0

        stage = Canvas()
        getattr(stage, self.style)(t, pulse(self.times, 0.38), pulse(self.strong, 0.68))
        target = [self._table[c] for c in stage.frame]
        if self._recoloured_at is not None:
            done = (now - self._recoloured_at) / RECOLOUR_S
            if done < 1:
                target = [c if RANK[i] < done else self._table_before[stage.frame[i]] for i, c in enumerate(target)]
            else:
                self._recoloured_at = None
        if previous is None:
            return target
        arrived = 1.0 if self._arrived_at is None else (now - self._arrived_at) / ARRIVE_S
        if arrived < 1:
            target = [c if RANK[i] < arrived else previous[i] for i, c in enumerate(target)]
        changed = [i for i, c in enumerate(target) if c != previous[i]]
        if len(changed) <= PIXELS_PER_MESSAGE:
            return target
        if arrived < 1:
            out = previous.copy()
            for i in sorted(changed, key=RANK.__getitem__)[:PIXELS_PER_MESSAGE]:
                out[i] = target[i]
            return out
        # Preserve left/right pairs for the butterfly, including during a seek.
        if self.style == "kaleidoscope":
            # Keep each group of four or eight reflections together even when the frame is full.
            def orbit(i: int) -> tuple[float, float]:
                x, y = abs(i % WIDTH - 9.5), abs(i // WIDTH - 9.5)
                return max(x, y), min(x, y)

            changed.sort(key=orbit)
            limit = PIXELS_PER_MESSAGE
            while limit and orbit(changed[limit - 1]) == orbit(changed[limit]):
                limit -= 1
            changed = changed[:limit]
        elif self.style == "prism":
            changed.sort(key=lambda i: (abs(i // WIDTH - 9.5) + abs(i % WIDTH - 9.5), abs(i % WIDTH - 9.5)))
            changed = changed[: PIXELS_PER_MESSAGE // 4 * 4]
        elif self.style == "butterfly":
            changed.sort(key=lambda i: (i // 20, abs(i % 20 - 9.5)))
            changed = changed[: PIXELS_PER_MESSAGE - 1]
        else:
            changed.sort(key=lambda i: (previous[i] != OFF and target[i] != OFF, i))
        out = previous.copy()
        for i in changed[:PIXELS_PER_MESSAGE]:
            out[i] = target[i]
        return out
