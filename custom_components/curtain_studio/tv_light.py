"""The light of the room while somebody watches television: a soft glow in the colours of the picture (docs/adr/044).

**The room continues the picture.** Each light takes the colours of the part of the picture that is nearest to it: a strip under the screen shows its bottom edge from left
to right, a curtain at the side the left or the right edge. The further a light is from the screen, the wider the part it looks at and the slower it follows, so the lamps at the
other end of the room show the mean colour of the picture. The room file says where the screen and the lights are (docs/room-file.md). Without it, every light looks at the
whole picture.

**A glow, not a copy.** `shrink` turns a picture into 16 × 18 fields of linear light, without the black bars of a film. `Colours` takes each field apart: its colour without any white,
and its white. A light then shows

- **the clear colour** where the picture has one, as in the news, in sport or on a stage;
- **soft white with a touch of that colour** where the picture is mostly white, as a table in the sun: `whiteness` says how much of it, from the white and the colour that are there.

The owner found the way there on the first evening (2026-12-30): with the honest mean of the picture there was "too much white", because most of a television picture is pale and white
LEDs outshine the colours beside them, and without any white a scene in a sunny diner glowed in amber: "now the white is missing". So white gives half the light of a colour, and the
strips get exactly that much of it (`wled_protocol.with_dim_white`). A black picture is a dark room.

**No colour that is not in the picture.** Clear colours are never mixed. Where a light sees several, it takes the strongest one (`Colours`, `Points`). The mean of the blue and the yellow of a
news channel is grey, and what was left of it without its white was a strong pink that nobody could find on the screen (the owner, 2026-12-30). On the way from one colour to another,
a light gets dim in between.

The lighting mode of the home only decides how fast the light follows. In calm, nothing goes dark suddenly.

This is plain Python in the event loop, because Home Assistant has no numpy: a new picture takes about a millisecond, a new state of the lamps a tenth of that.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from .clock import REAL_TIME, TimeSource
from .color import LED_LIGHT, linear
from .const import HEIGHT, WIDTH
from .lights_file import CALM, NORMAL, PARTY
from .live_light import LiveLight
from .tv_pictures import Picture

COLS, ROWS = 16, 18
FIELDS = COLS * ROWS
SAMPLES = 4  # pixels of a field that are looked at in each direction
LIGHT = [linear(v / 255) for v in range(256)]
_BYTES = bytes(round(255 * v) for v in LIGHT)

BLACK = 0.006  # of the light of white: a field with less is black. A film's black is up to 16 of 255
BARS_S = 2.0  # black bars count once they have been there so long: a dark scene has dark edges too
MOST_ROWS, MOST_COLS = 4, 3  # of bars on each side

HUES = 12  # kinds of colours. A light shows one of them with its two neighbours: together a quarter of the circle, and no mixture of them is a colour from elsewhere
STAYS = 1.3  # so much stronger another colour has to be before a light changes to it: two that are equally strong would make it jump
PALE_FROM, PALE_ALL = 1.2, 4.5  # white begins to show where there is so much more of it than of the strongest colour, and from here on it is all white
WHITE_LEVEL = 0.5  # of the light of a colour
TINT = 2.0  # so much stronger than in the picture is the touch of colour in the white
LIFT = 0.55  # light to this power: a dim scene would hardly show on a wall

NEAR, WIDER, WIDEST = 0.07, 0.16, 0.6  # how much of the picture a light looks at: beside the screen, more for each metre, and at most (standard deviation, 1 = its width)
QUICK_S, SLOWER_S, SLOWEST_S = 0.35, 0.25, 1.2  # how slowly it follows: beside the screen, more for each metre, and at most
PACE = {CALM: 3.0, NORMAL: 1.0, PARTY: 0.6}
POINTS, NEAR_POINTS = 8, 32  # so many places of a light have colours of their own; its cells lie between them. Beside the screen, each cell has one
SIDE = 5  # points of the curtain in each direction

Fields = tuple[list[float], list[float], list[float]]  # red, green and blue of all fields, row by row, as linear light from 0 to 1
Point = tuple[float, float, float]
Glow = tuple[float, float, float, float]  # a clear colour, of which one part is 0, and the white with it


class Look(NamedTuple):
    """Which part of the picture a point of a light shows."""

    across: float = 0.5  # 0 at the left edge, 1 at the right one
    down: float = 0.5
    wide: float = 0.4
    slow: float = 0.8  # seconds


# ------------------------------------------------------------------ the picture
def shrink(picture: Picture) -> Fields:
    """The picture's fields, each the mean of a few of its pixels."""
    width, height, rgb = picture
    out: Fields = ([], [], [])
    for row in range(ROWS):
        top = row * height // ROWS
        rows = range(top, max(top + 1, (row + 1) * height // ROWS))
        lines = [rgb[3 * width * y : 3 * width * (y + 1)].translate(_BYTES) for y in rows[:: max(1, len(rows) // SAMPLES)]]
        for col in range(COLS):
            left = col * width // COLS
            pixels = range(left, max(left + 1, (col + 1) * width // COLS))
            step = max(1, len(pixels) // SAMPLES)
            count = 255 * len(lines) * len(pixels[::step])
            for c in range(3):
                out[c].append(sum(sum(line[3 * left + c : 3 * pixels.stop : 3 * step]) for line in lines) / count)
    return out


class Bars:
    """The black bars around a film, in fields. They are left out of the picture once they have been there for BARS_S."""

    def __init__(self) -> None:
        self.rows = self.cols = 0
        self._seen = (0, 0)
        self._since = 0.0

    def cut(self, fields: Fields, now: float) -> Fields:
        """The fields with those of the bars filled from the edges of the film."""
        dark = [max(values) < BLACK for values in zip(*fields, strict=True)]
        if not all(dark):  # a black picture says nothing
            self._look(dark, now)
        if not self.rows and not self.cols:
            return fields
        top, left = self.rows + bool(self.rows), self.cols + bool(self.cols)  # the field at the edge is partly bar
        from_ = [min(max(row, top), ROWS - 1 - top) * COLS + min(max(col, left), COLS - 1 - left) for row in range(ROWS) for col in range(COLS)]
        return tuple([values[n] for n in from_] for values in fields)

    def _look(self, dark: list[bool], now: float) -> None:
        def row(n: int, corners: bool) -> bool:
            line = dark[n * COLS : (n + 1) * COLS]
            return all(line[:MOST_COLS] + line[-MOST_COLS:] if corners else line)

        rows = cols = 0
        while rows < MOST_ROWS and row(rows, False) and row(ROWS - 1 - rows, True):  # subtitles are in the middle of the lower bar
            rows += 1
        while cols < MOST_COLS and all(dark[cols::COLS]) and all(dark[COLS - 1 - cols :: COLS]):
            cols += 1
        if (rows, cols) != self._seen:
            self._seen, self._since = (rows, cols), now
        # Where there is a picture now is no bar. A new bar has to stay for a while.
        self.rows, self.cols = min(self.rows, rows), min(self.cols, cols)
        if now - self._since >= BARS_S:
            self.rows, self.cols = rows, cols


class Colours:
    """The colours of a picture without their white, sorted by kind, and the white. White, grey and black fields have no colour."""

    def __init__(self, fields: Fields) -> None:
        self.white = [min(field) for field in zip(*fields, strict=True)]
        self.kinds: dict[int, list[float]] = {}  # how strong each field is, for each kind of colour that the picture has
        self._found: list[tuple[int, int, Point]] = []  # a field, its kind and its colour
        self._near: dict[int, Fields] = {}
        for n, (red, green, blue) in enumerate(zip(*fields, strict=True)):
            white, top = min(red, green, blue), max(red, green, blue)
            strong = top - white
            if strong <= BLACK:
                continue
            turn = ((green - blue) / strong % 6 if top == red else (blue - red) / strong + 2 if top == green else (red - green) / strong + 4) / 6
            kind = int(turn * HUES + 0.5) % HUES
            self.kinds.setdefault(kind, [0.0] * FIELDS)[n] = strong
            self._found.append((n, kind, (red - white, green - white, blue - white)))

    def near(self, kind: int) -> Fields:
        """The fields with a colour of this kind or a neighbouring one. The others are black."""
        if kind not in self._near:
            out: Fields = ([0.0] * FIELDS, [0.0] * FIELDS, [0.0] * FIELDS)
            for n, own, colour in self._found:
                if (own - kind + 1) % HUES <= 2:
                    for values, value in zip(out, colour, strict=True):
                        values[n] = value
            self._near[kind] = out
        return self._near[kind]


def whiteness(white: float, colour: float) -> float:
    """How much of a light is white, 0 to 1, for so much white and so much of the strongest colour in what it sees."""
    way = min(1.0, max(0.0, (white / max(colour, 1e-6) - PALE_FROM) / (PALE_ALL - PALE_FROM)))
    return way * way * (3 - 2 * way)


def _lifted(top: float) -> float:
    """By how much a light is multiplied whose brightest part is `top`."""
    return ((top - BLACK) / (1 - BLACK)) ** LIFT / top if top > BLACK else 0.0


def glow(red: float, green: float, blue: float, white: float = 0.0) -> Glow:
    """What a light shows for this colour of the picture, and so much white beside it."""
    low = min(red, green, blue)
    red, green, blue = red - low, green - low, blue - low
    colour = max(red, green, blue)
    pale = whiteness(white, colour)
    soft = WHITE_LEVEL * pale * _lifted(white + TINT * colour)
    share = (1 - pale) * _lifted(colour) + TINT * soft
    return red * share, green * share, blue * share, white * soft


# ------------------------------------------------------------------ the room
def _minus(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [x - y for x, y in zip(a, b, strict=True)]


def _between(start: Sequence[float], end: Sequence[float], share: float) -> list[float]:
    return [a + (b - a) * share for a, b in zip(start, end, strict=True)]


def _screen(room: dict[str, Any] | None) -> dict[str, Any] | None:
    return next((light for light in (room or {}).get("lights", []) if light["kind"] == "screen"), None)


def look_from(screen: dict[str, Any], place: Sequence[float]) -> Look:
    """What a light at this place in the room shows of the picture."""
    away = _minus(place, screen["at"])
    across, down = (
        min(1.0, max(0.0, sum(a * e for a, e in zip(away, edge, strict=True)) / sum(e * e for e in edge))) for edge in (screen["right"], screen["down"])
    )
    nearest = [a + r * across + d * down for a, r, d in zip(screen["at"], screen["right"], screen["down"], strict=True)]
    metres = math.dist(place, nearest)
    return Look(across, down, min(WIDEST, NEAR + WIDER * metres), min(SLOWEST_S, QUICK_S + SLOWER_S * metres))


def looks(room: dict[str, Any] | None, lamp: str, points: int) -> list[Look]:
    """What each point of a lamp shows, from its first cell to its last one."""
    screen, light = _screen(room), next((one for one in (room or {}).get("lights", []) if one["id"] == lamp), None)
    if screen is None or light is None:
        return [Look()] * points
    if light["kind"] == "strip":
        return [look_from(screen, _between(light["from"], light["to"], (n + 0.5) / points)) for n in range(points)]
    return [look_from(screen, light["at"])] * points


def curtain_looks(room: dict[str, Any] | None) -> list[Look]:
    """The same for SIDE × SIDE points of the curtain, row by row from its top left."""
    screen, curtain = _screen(room), next((one for one in (room or {}).get("lights", []) if one["kind"] == "curtain"), None)
    if screen is None or curtain is None:
        return [Look(x / (SIDE - 1), y / (SIDE - 1), 0.25, 0.6) for y in range(SIDE) for x in range(SIDE)]
    return [
        look_from(screen, [a + r * x / (SIDE - 1) + d * y / (SIDE - 1) for a, r, d in zip(curtain["at"], curtain["right"], curtain["down"], strict=True)])
        for y in range(SIDE) for x in range(SIDE)
    ]


class Points:
    """The colours of some points of the room, which follow the picture."""

    def __init__(self, looks: list[Look]) -> None:
        self.looks = looks
        self.colours: list[Glow] = [(0.0, 0.0, 0.0, 0.0)] * len(looks)
        self._aims = list(self.colours)
        self._kinds: list[int | None] = [None] * len(looks)
        self._seen: Colours | None = None
        self._at: float | None = None
        self._shares = [self._share(look) for look in looks]

    @staticmethod
    def _share(look: Look) -> list[float]:
        """How much each field counts for a point."""
        def bell(count: int, middle: float) -> list[float]:
            return [math.exp(-(((n + 0.5) / count - middle) ** 2) / (2 * look.wide**2)) for n in range(count)]

        rows, cols = bell(ROWS, look.down), bell(COLS, look.across)
        whole = sum(rows) * sum(cols)
        return [row * col / whole for row in rows for col in cols]

    def _aim(self, n: int, seen: Colours) -> Glow:
        """The strongest colour in what a point sees, and the white there. Its light is the share that this colour has."""
        shares = self._shares[n]
        white = math.sumprod(shares, seen.white)
        if not seen.kinds:
            return glow(0.0, 0.0, 0.0, white)
        strong = {kind: math.sumprod(shares, values) for kind, values in seen.kinds.items()}

        def around(kind: int) -> float:
            return sum(strong.get((kind + away) % HUES, 0.0) for away in (-1, 0, 1))

        kind, before = max(strong, key=around), self._kinds[n]
        if before is not None and STAYS * around(before) >= around(kind):
            kind = before
        self._kinds[n] = kind
        return glow(*(math.sumprod(shares, values) for values in seen.near(kind)), white)

    def follow(self, seen: Colours | None, now: float, mode: str) -> list[Glow]:
        """The colours at this moment. `seen`: the newest picture, or None for a black one."""
        if seen is not self._seen:
            self._seen = seen
            if seen is None:
                self._aims = [(0.0, 0.0, 0.0, 0.0)] * len(self.looks)
            else:
                self._aims = [self._aim(n, seen) for n in range(len(self.looks))]
        since, self._at = 0.0 if self._at is None else now - self._at, now
        if since > 0:
            pace, out = PACE[mode], []
            for look, (r, g, b, w), (x, y, z, v) in zip(self.looks, self.colours, self._aims, strict=True):
                part = 1 - math.exp(-since / (look.slow * pace))
                out.append((r + (x - r) * part, g + (y - g) * part, b + (z - b) * part, w + (v - w) * part))
            self.colours = out
        return self.colours


class TvLight(LiveLight):
    """The lamps of the room, in the place of a song's lights file. It is a `LiveLight` whose picture is the television's and that knows no beats."""

    dim_white = True
    bright_as = NORMAL  # the modes do not change how bright the lamps get: the television has settings of its own

    def __init__(
        self, seen: Callable[[], Colours | None], lamps: list[dict[str, Any]], room: Callable[[], dict[str, Any] | None], *, time: TimeSource = REAL_TIME
    ) -> None:
        self._seen, self._where = seen, room
        self._points: dict[str, Points] = {}
        self._between: dict[str, list[tuple[int, int, float]]] = {}
        super().__init__(lambda: None, lamps, beats=lambda: ((), ()), time=time)

    def arrange(self, lamps: list[dict[str, Any]]) -> None:
        super().arrange(lamps)
        room, before, self._points, self._between = self._where(), self._points, {}, {}
        for lamp in lamps:
            cells = lamp["cells"]
            seen = looks(room, lamp["id"], min(cells, NEAR_POINTS))
            if min(look.wide for look in seen) > 2 * NEAR:  # far away, neighbours show nearly the same
                seen = looks(room, lamp["id"], min(cells, POINTS))
            count = len(seen)
            old = before.get(lamp["id"])
            self._points[lamp["id"]] = old if old is not None and old.looks == seen else Points(seen)
            self._between[lamp["id"]] = [_neighbours((n + 0.5) / cells * count - 0.5, count) for n in range(cells)]

    def put(self, mode: str, t: float, out: list[float], lamp: str) -> None:
        colours = self._points[lamp].follow(self._seen(), self.time.now(), mode)
        out.clear()
        for first, second, share in self._between[lamp]:
            (r, g, b, w), (x, y, z, v) = colours[first], colours[second]
            r, g, b = r + (x - r) * share, g + (y - g) * share, b + (z - b) * share
            white = w + (v - w) * share - min(r, g, b)  # on the way from one clear colour to another, there is grey that is in neither of them
            out.extend((r + white, g + white, b + white))


def _neighbours(place: float, count: int) -> tuple[int, int, float]:
    first = min(count - 1, max(0, math.floor(place)))
    return first, min(count - 1, first + 1), min(1.0, max(0.0, place - first))


class TvCurtain:
    """The curtain's pictures: 20 × 20 LEDs without shapes, only colours that pass into each other."""

    def __init__(self, room: dict[str, Any] | None) -> None:
        self._points = Points(curtain_looks(room))
        self._cells = [(*_neighbours(y / (HEIGHT - 1) * (SIDE - 1), SIDE), *_neighbours(x / (WIDTH - 1) * (SIDE - 1), SIDE)) for y in range(HEIGHT) for x in range(WIDTH)]
        # A dim light has only a few steps. If all LEDs took the next one together, a slow change would be seen as a jump. So each rounds at a place of its own.
        self._round = [(x * 0.7548777 + y * 0.5698403 + 0.5) % 1.0 for y in range(HEIGHT) for x in range(WIDTH)]

    def picture(self, seen: Colours | None, now: float, mode: str, share: float) -> list[int]:
        """Red, green and blue of every LED as linear light, for a curtain at full brightness. `share`: of its light, 0 to 1."""
        points = []
        for r, g, b, w in self._points.follow(seen, now, mode):  # each colour gets the same light, whatever it is mixed from
            whole = r + g + b + 3 * w
            light = share * LED_LIGHT * (max(r, g, b) + w) / whole if whole > 1e-9 else 0.0
            points.append((r * light, g * light, b * light, w * light))
        out: list[int] = []
        for (up, low, down, left, right, across), at in zip(self._cells, self._round, strict=True):
            mixed = []
            for a, b, c, d in zip(points[up * SIDE + left], points[up * SIDE + right], points[low * SIDE + left], points[low * SIDE + right], strict=True):
                above, below = a + (b - a) * across, c + (d - c) * across
                mixed.append(above + (below - above) * down)
            white = mixed.pop() - min(mixed)
            for value in mixed:
                value += white
                out.append(int(value + (at if value >= 2 else 0.5)))  # close to dark, single LEDs would stand out
        return out


__all__ = ["Bars", "Colours", "Fields", "Look", "Points", "TvCurtain", "TvLight", "curtain_looks", "glow", "look_from", "looks", "shrink", "whiteness"]
