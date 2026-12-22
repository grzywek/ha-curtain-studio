"""The colours behind another app's lyrics, or of an album cover, flowing over the curtain (docs/adr/010).

An LED shows one pure hue, white or nothing, all at the curtain's one brightness, so a soft dark picture
cannot be copied as it is:

- a cell's hue comes from the picture, whatever its lightness; a cell without a colour of its own is white;
- how light a cell is decides how many of the LEDs around it are lit (an even scatter), because one LED
  cannot be darker than the next.

What makes it smooth is many small changes: up to ten pictures a second, in which a hue moves a few degrees. Each
picture changes no more LEDs than one Bluetooth message carries, because that is the fastest upload there is. Two
movements lie on top of each other. The window the curtain shows wanders slowly over the wider picture, which
also decides which LEDs are lit. Inside it the hues sway like the Plasma effect's. An LED cannot fade in, so only
a few go on or off in one picture, and a lighter part grows LED by LED.
"""

from __future__ import annotations

import base64
import binascii
import colorsys
import math
from typing import Any

from .color import hue_to_byte
from .const import HEIGHT, OFF, PIXELS, WHITE, WIDTH
from .protocol import PIXELS_PER_MESSAGE

Frame = list[int]

MIN_SIDE = 2
MAX_SIDE = 64
WINDOW = 0.86  # the window's side, as a share of the picture's shorter side
ROUND_S = 120.0  # the window is back where it started after this long
SWAY = 0.2  # how far the hues sway, as a share of the window's side
SWAY_S = (13.0, 17.0)  # one sway across and one up and down; together they repeat only after minutes
FRAME_S = 0.1  # a new picture this often, if the curtain takes them that fast (on the *max* profile)
HUE_PER_S = 30.0  # hue bytes an LED may move in a second (180 are the whole circle)
JUMPS_PER_S = 12.0  # LEDs that may go on, off, white or coloured in a second: the eye catches these first
LONGEST_S = 1.5  # after a pause the picture catches up at this pace, too
GREY = 0.16  # a cell less saturated than this has no colour of its own
DARKEST = 0.3  # the share of LEDs lit in the darkest part of a picture
LIGHTEST = 0.93  # and in the lightest
WHITES = 0.55  # white LEDs shine brighter than coloured ones, so fewer of them are lit
FINE = 4  # colours are looked up at this many points along a cell's side


class Ground:
    """A small picture of the colours: `width` × `height` cells of sRGB."""

    def __init__(self, width: int, height: int, rgb: bytes) -> None:
        self.width = width
        self.height = height
        self._rgb = rgb
        self._seen: dict[tuple[int, int], tuple[float, int]] = {}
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

    def frame(self, at: float) -> Frame:
        """The 20×20 picture at the moment `at`, in seconds."""
        side = min(self.width, self.height) * WINDOW
        turn = 2 * math.pi * at / ROUND_S
        # Across the whole picture once a round, up and down twice: the path does not run back over itself.
        left = (self.width - side) * (0.5 + 0.5 * math.sin(turn))
        top = (self.height - side) * (0.5 + 0.5 * math.sin(2 * turn))
        across, down = (2 * math.pi * at / seconds for seconds in SWAY_S)
        out: Frame = []
        for y in range(HEIGHT):
            for x in range(WIDTH):
                px, py = left + (x + 0.5) * side / WIDTH, top + (y + 0.5) * side / HEIGHT
                lit, colour = self._led(px, py)
                if lit <= _scatter(x, y):
                    out.append(OFF)
                    continue
                if colour != WHITE:
                    _lit, swayed = self._led(
                        px + SWAY * side * math.sin(across + y * 0.24 + x * 0.11), py + SWAY * side * math.sin(down + x * 0.21)
                    )
                    colour = colour if swayed == WHITE else swayed
                out.append(colour)
        return out

    def follow(self, shown: Frame, at: float, gone: float) -> Frame:
        """The picture after `shown`, `gone` seconds later: as near to `frame(at)` as small changes get."""
        gone = min(gone, LONGEST_S)
        glide = max(1, round(HUE_PER_S * gone))
        jumps = max(1, int(JUMPS_PER_S * at) - int(JUMPS_PER_S * (at - gone)))  # exact over many short steps
        out, target = list(shown), self.frame(at)
        left, moves = PIXELS_PER_MESSAGE, []
        for i in _TURNS:
            now, then = shown[i], target[i]
            if now == then:
                continue
            if now in (OFF, WHITE) or then in (OFF, WHITE):
                if jumps:
                    out[i] = then
                    jumps -= 1
                    left -= 1
                continue
            moves.append(((then - now + 90) % 180 - 90, i))  # the short way round the circle
        # The hues furthest behind go first; the others have their turn in one of the next pictures.
        moves.sort(key=lambda move: -abs(move[0]))
        for way, i in moves[: max(0, left)]:
            out[i] = target[i] if abs(way) <= glide else (shown[i] + (glide if way > 0 else -glide)) % 180
        return out

    def _led(self, x: float, y: float) -> tuple[float, int]:
        """The share of LEDs lit at a point of the picture, and their colour."""
        key = (round(min(max(x, 0.0), self.width) * FINE), round(min(max(y, 0.0), self.height) * FINE))
        found = self._seen.get(key)
        if found is None:
            found = self._seen[key] = self._mix(self._at(key[0] / FINE, key[1] / FINE))
        return found

    def _mix(self, colour: tuple[float, float, float]) -> tuple[float, int]:
        light = _light(colour)
        if self._lightest <= 0 or light <= 0:
            return 0.0, WHITE
        # The eye's own scale, so half as light looks half lit.
        lit = DARKEST + (LIGHTEST - DARKEST) * (light / self._lightest) ** (1 / 2.2)
        hue, saturation, _value = colorsys.rgb_to_hsv(*(_coded(c) for c in colour))
        if saturation < GREY:
            return lit * WHITES, WHITE
        return lit, hue_to_byte(hue * 360.0)


def _scatter(x: int, y: int) -> float:
    """An even scatter of thresholds from 0 to 1 over the LEDs (the R2 sequence)."""
    return (0.7548776662466927 * x + 0.5698402909980532 * y) % 1.0


# The order LEDs get their turn in to go on or off: spread over the curtain, not from its top.
_TURNS = [i * 163 % PIXELS for i in range(PIXELS)]


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _coded(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _light(c: tuple[float, ...]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
