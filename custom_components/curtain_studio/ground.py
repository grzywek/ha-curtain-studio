"""The colours behind another app's lyrics, or of an album cover, flowing over the curtain (docs/adr/010).

An LED shows one pure hue, white or nothing, all at the curtain's one brightness, so a soft dark picture
cannot be copied as it is:

- a cell's hue comes from the picture, whatever its lightness;
- a pale colour is mixed from two whites and a pure hue, as light mixes, and the lit LEDs around are shared out like
  that. Cream is the warm white itself, a full orange has no white in it, and a tinted grey has both whites
  (docs/adr/012);
- how light a cell is decides how many of the LEDs around it are lit (an even scatter), because one LED
  cannot be darker than the next.

Only the hues move. Which LEDs are lit, and which of them are white, is settled for the whole song by the middle of
the picture: an LED cannot fade, so one that goes on or off is a blink, and the owner wants blinks only in time with
the music.

What makes it smooth is many small changes: up to ten pictures a second, in which a hue moves a few degrees. Two
movements make the hues flow: the window the curtain shows wanders over the wider picture and sways, and waves
like the Plasma effect's turn every hue a little, so that a cover of a single colour moves, too.

`Ground.follow` starts from whatever picture is on the curtain. The next song's colours grow out of the last one's:
the hues turn towards the new ones, and the LEDs that have to go on or off do so spread over a few seconds. The
curtain turns one way (`turn`): with every LED on its own short way, gold became blue through green and pink at once.
"""

from __future__ import annotations

import base64
import binascii
import colorsys
import math
from typing import Any

from .color import hue_to_byte
from .const import HEIGHT, OFF, PIXELS, WARM_WHITE, WHITE, WIDTH
from .protocol import PIXELS_PER_MESSAGE

Frame = list[int]

NO_HUE = (OFF, WHITE, WARM_WHITE)  # these cannot turn with the others

MIN_SIDE = 2
MAX_SIDE = 64
WINDOW = 0.86  # the window's side, as a share of the picture's shorter side
ROUND_S = 60.0  # the window is back where it started after this long
SWAY = 0.25  # how far it sways besides, as a share of its side
SWAY_S = (9.0, 13.0)  # one sway across and one up and down; together they repeat only after minutes
WAVE = 6.0  # hue bytes the waves turn a hue at most (180 are the whole circle)
WAVE_S = (11.0, 14.0, 19.0)  # how long one wave across, one down and one along the diagonal take
FRAME_S = 0.1  # a new picture this often, if the curtain takes them that fast (on the *max* profile)
HUE_PER_S = 30.0  # hue bytes an LED may move in a second: the next song's colours arrive in about 5 seconds
FAR = 60  # hue bytes; between two songs, an LED with further to go turns the way the whole curtain turns
CHANGE_S = 6.0  # that long after a new song's start, its colours are there
JUMPS_PER_S = 60.0  # LEDs that may go on, off, white or coloured in a second when the picture changes to another
LONGEST_S = 1.5  # after a pause the picture catches up at this pace, too
DARKEST = 0.3  # the share of LEDs lit in the darkest part of a picture
LIGHTEST = 0.93  # and in the lightest
WHITES = 0.55  # white LEDs shine brighter than coloured ones, so fewer of them are lit
# The warm white in light, red to blue. The owner matched it with two covers on 2026-12-23: the gold letters of one
# (230, 217, 185) and the cream wall of the other look like it.
WARM_LIGHT = (1.0, 0.88, 0.615)
FULL = 0.85  # with this share of its pure hue in the mix, a colour has no white LEDs
NEAR_WARM = 0.25  # with less than this next to the warm white, it is the warm white: that cream wall has up to 0.35
NEAR_COOL = 0.1  # and the same next to the cool white
FINE = 4  # colours are looked up at this many points along a cell's side


class Ground:
    """A small picture of the colours: `width` × `height` cells of sRGB."""

    def __init__(self, width: int, height: int, rgb: bytes) -> None:
        self.width = width
        self.height = height
        self._rgb = rgb
        self._seen: dict[tuple[int, int], tuple[float, int, float, float]] = {}
        self._still: Frame | None = None
        self._cells = [
            tuple(_linear(rgb[i + c] / 255.0) for c in range(3)) for i in range(0, width * height * 3, 3)
        ]
        self._lightest = max((_light(c) for c in self._cells), default=0.0)

    @classmethod
    def from_dict(cls, data: Any) -> Ground:
        """A checked ground from {"width", "height", "rgb": base64}. Raises ValueError with a readable reason."""
        if not isinstance(data, dict):
            raise ValueError("ground must be an object with width, height and rgb")
        width, height = data.get("width"), data.get("height")
        for name, side in (("width", width), ("height", height)):
            if isinstance(side, bool) or not isinstance(side, int) or not MIN_SIDE <= side <= MAX_SIDE:
                raise ValueError(f"the ground's {name} must be a whole number from {MIN_SIDE} to {MAX_SIDE}")
        rgb = data.get("rgb")
        try:
            raw = base64.b64decode(rgb, validate=True) if isinstance(rgb, str) else None
        except (binascii.Error, ValueError):
            raw = None
        if raw is None:
            raise ValueError("the ground's rgb must be base64")
        if len(raw) != width * height * 3:
            raise ValueError(f"the ground's rgb has {len(raw)} bytes, {width}×{height} needs {width * height * 3}")
        return cls(width, height, raw)

    @property
    def pixels(self) -> bytes:
        """The picture itself: red, green and blue of every cell (sRGB), from the top left."""
        return self._rgb

    def look(self) -> dict[str, Any]:
        """The action that shows this ground (sources.py)."""
        return {"type": "ground", "width": self.width, "height": self.height, "rgb": base64.b64encode(self._rgb).decode()}

    def _at(self, x: float, y: float) -> tuple[float, float, float]:
        """The colour at a point of the picture (cells' centres at .5), between the cells around it."""
        x = min(max(x - 0.5, 0.0), self.width - 1.0)
        y = min(max(y - 0.5, 0.0), self.height - 1.0)
        x0, y0 = int(x), int(y)
        x1, y1 = min(x0 + 1, self.width - 1), min(y0 + 1, self.height - 1)
        fx, fy = x - x0, y - y0
        a, b = self._cells[y0 * self.width + x0], self._cells[y0 * self.width + x1]
        c, d = self._cells[y1 * self.width + x0], self._cells[y1 * self.width + x1]
        return tuple(
            (a[i] * (1 - fx) + b[i] * fx) * (1 - fy) + (c[i] * (1 - fx) + d[i] * fx) * fy for i in range(3)
        )  # type: ignore[return-value]

    def still(self) -> Frame:
        """The middle of the picture. It settles which LEDs are lit, and which of them are white."""
        if self._still is None:
            side = min(self.width, self.height) * WINDOW
            left, top = (self.width - side) / 2, (self.height - side) / 2
            self._still = []
            for y in range(HEIGHT):
                for x in range(WIDTH):
                    at_x, at_y = left + (x + 0.5) * side / WIDTH, top + (y + 0.5) * side / HEIGHT
                    lit, hue, coloured, warm = self._led(at_x, at_y)
                    kind = _scatter_kinds(x, y)
                    if lit <= _scatter(x, y):
                        self._still.append(OFF)
                    elif kind < coloured:
                        self._still.append(hue)
                    else:
                        self._still.append(WARM_WHITE if kind < coloured + (1 - coloured) * warm else WHITE)
        return self._still

    def frame(self, at: float) -> Frame:
        """The 20×20 picture at the moment `at`, in seconds."""
        side = min(self.width, self.height) * WINDOW
        turn = 2 * math.pi * at / ROUND_S
        # Across the whole picture once a round, up and down twice: the path does not run back over itself.
        left = (self.width - side) * (0.5 + 0.5 * math.sin(turn))
        top = (self.height - side) * (0.5 + 0.5 * math.sin(2 * turn))
        across, down = (2 * math.pi * at / seconds for seconds in SWAY_S)
        wave_x, wave_y, wave_z = (2 * math.pi * at / seconds for seconds in WAVE_S)
        out = list(self.still())
        for i, own in enumerate(out):
            if own in NO_HUE:
                continue
            y, x = divmod(i, WIDTH)
            _lit, hue, coloured, _warm = self._led(
                left + side * ((x + 0.5) / WIDTH + SWAY * math.sin(across + y * 0.24 + x * 0.11)),
                top + side * ((y + 0.5) / HEIGHT + SWAY * math.sin(down + x * 0.21)),
            )
            wave = (math.sin(wave_x + x * 0.3) + math.sin(wave_y - y * 0.27) + math.sin(wave_z + (x + y) * 0.19)) / 3
            out[i] = round((hue if coloured else own) + WAVE * wave) % 180
        return out

    def turn(self, shown: Frame, at: float) -> int:
        """The way round the circle of hues, 1 or -1, on which the LEDs of `shown` get to this picture sooner."""
        pairs = zip(shown, self.frame(at), strict=True)
        ways = [(then - now) % 180 for now, then in pairs if now not in NO_HUE and then not in NO_HUE]
        far = [way for way in ways if FAR < way < 180 - FAR]
        return 1 if sum(far) <= 90 * len(far) else -1

    def follow(self, shown: Frame, at: float, gone: float, turn: int = 0) -> Frame:
        """The picture after `shown`, `gone` seconds later: as near to `frame(at)` as small changes get.

        `turn` is the way the hues with far to go take between two songs (see `turn`). Without it, every hue takes
        its short way: within a song, red gets to blue through purple, not through a green the cover does not have."""
        gone = min(gone, LONGEST_S)
        glide = max(1, int(HUE_PER_S * gone))
        jumps = max(1, int(JUMPS_PER_S * gone + 1e-6))
        out, target = list(shown), self.frame(at)
        moves = []
        for i in TURNS:
            now, then = shown[i], target[i]
            if now == then:
                continue
            if now in NO_HUE or then in NO_HUE:
                if jumps:
                    # A new LED starts in its neighbours' colour and turns with them.
                    out[i] = then if then in NO_HUE else _beside(shown, i, then)
                    jumps -= 1
                    continue
                if now in NO_HUE:
                    continue
                then = _beside(target, i, now)  # it goes out later, and until then it turns with its neighbours
            way = (then - now + 90) % 180 - 90  # the short way round the circle
            if abs(way) > FAR and way * turn < 0:
                way += 180 * turn
            moves.append((way, i))
        # A picture that fits one Bluetooth message is the fastest there is: the hues furthest behind go first, the
        # others have their turn in one of the next pictures. Between two songs all have far to go and move together.
        moves.sort(key=lambda move: -abs(move[0]))
        behind = sum(1 for way, _i in moves if abs(way) > 2 * glide)
        room = PIXELS_PER_MESSAGE - sum(a != b for a, b in zip(shown, out, strict=True))
        for way, i in moves[: max(behind, room)]:
            out[i] = (shown[i] + max(-glide, min(glide, way))) % 180
        return out

    def _led(self, x: float, y: float) -> tuple[float, int, float, float]:
        """At a point of the picture: the share of LEDs lit, its hue, the share of the lit ones that show it, and the
        share of warm white among the others."""
        key = (round(min(max(x, 0.0), self.width) * FINE), round(min(max(y, 0.0), self.height) * FINE))
        found = self._seen.get(key)
        if found is None:
            found = self._seen[key] = self._mix(self._at(key[0] / FINE, key[1] / FINE))
        return found

    def _mix(self, colour: tuple[float, float, float]) -> tuple[float, int, float, float]:
        light = _light(colour)
        if self._lightest <= 0 or light <= 0:
            return 0.0, 0, 0.0, 0.0
        # The eye's own scale, so half as light looks half lit.
        lit = DARKEST + (LIGHTEST - DARKEST) * (light / self._lightest) ** (1 / 2.2)
        warm, cool, rest = white_mix(colour)
        whites = (warm + cool) / (warm + cool + max(rest))
        warm = warm / (warm + cool) if whites else 0.0
        coloured = _share(1 - whites, NEAR_COOL + (NEAR_WARM - NEAR_COOL) * warm, FULL)
        # The coloured LEDs show what the white ones leave. Where no LED is white, that is the whole colour.
        shown = min(1.0, (1 - coloured) / whites) if whites else 0.0
        top = max(colour)
        left = (_coded(top * r + (c - top * r) * (1 - shown)) for c, r in zip(colour, rest, strict=True))
        hue = colorsys.rgb_to_hsv(*left)[0] * 360.0
        return lit * (WHITES + (1 - WHITES) * coloured), hue_to_byte(hue), coloured, warm


def white_mix(colour: tuple[float, float, float]) -> tuple[float, float, tuple[float, float, float]]:
    """A colour (in light) as a mix: so much warm white, so much cool white, and the pure hue that is left.

    Of all the mixes it is the one with the least left over. That is always one in which a colour's red, green or
    blue is used up twice, or once with a single white, so there are only five to look at."""
    top = max(colour)
    c = [v / top for v in colour]
    mixes = [(0.0, min(c)), (min(v / w for v, w in zip(c, WARM_LIGHT, strict=True)), 0.0)]
    for i, j in ((0, 1), (0, 2), (1, 2)):
        warm = (c[i] - c[j]) / (WARM_LIGHT[i] - WARM_LIGHT[j])
        mixes.append((warm, c[i] - warm * WARM_LIGHT[i]))
    best, least = (0.0, 0.0), c
    for warm, cool in mixes:
        rest = [v - warm * w - cool for v, w in zip(c, WARM_LIGHT, strict=True)]
        if warm >= 0 and cool >= 0 and min(rest) > -1e-9 and sum(rest) < sum(least):
            best, least = (warm, cool), rest
    return *best, tuple(max(0.0, v) for v in least)  # type: ignore[return-value]


def _scatter(x: int, y: int) -> float:
    """An even scatter of thresholds from 0 to 1 over the LEDs (the R2 sequence)."""
    return (0.7548776662466927 * x + 0.5698402909980532 * y) % 1.0


def _share(v: float, none: float, all_: float) -> float:
    """How far `v` is on the way from `none` to `all_`, from 0 to 1."""
    return min(1.0, max(0.0, (v - none) / (all_ - none)))


def _scatter_kinds(x: int, y: int) -> float:
    """Another even scatter, so that white LEDs lie among the lit ones and not in lines with the dark ones."""
    return (0.5545497 * x + 0.308517 * y + 0.37) % 1.0


# The order LEDs get their turn in to go on or off: spread over the curtain, not from its top.
TURNS = [i * 163 % PIXELS for i in range(PIXELS)]


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _coded(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _light(c: tuple[float, ...]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _beside(frame: Frame, i: int, other: int) -> int:
    """The hue of a lit LED next to `i`, or `other` when there is none."""
    y, x = divmod(i, WIDTH)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (1, -1), (-1, 1)):
        if 0 <= x + dx < WIDTH and 0 <= y + dy < HEIGHT and frame[(y + dy) * WIDTH + x + dx] not in NO_HUE:
            return frame[(y + dy) * WIDTH + x + dx]
    return other
