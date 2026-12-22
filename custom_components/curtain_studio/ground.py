"""The colours behind another app's lyrics, as curtain pictures that drift slowly (docs/adr/010).

An LED shows one pure hue, white or nothing, all at the curtain's one brightness, so a soft dark picture
cannot be copied as it is:

- a cell's hue comes from the picture, whatever its lightness; a cell without a colour of its own is white;
- how light a cell is decides how many of the LEDs around it are lit (an even scatter), because one LED
  cannot be darker than the next.

`Ground.frame` draws the picture for one step of the drift: a square window that wanders over the wider
picture and back. `drift` turns the steps into frames that each change at most as many LEDs as one pixel
message carries, so a step costs the shortest upload there is.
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
STEPS = 24  # steps of the drift until it is back where it started
SHIMMER = 0.02  # how far the scatter moves each step: a few LEDs swap places
GREY = 0.16  # a cell less saturated than this has no colour of its own
DARKEST = 0.3  # the share of LEDs lit in the darkest part of a picture
LIGHTEST = 0.93  # and in the lightest: with a few dark LEDs left to move, an even colour still shimmers
WHITES = 0.55  # white LEDs shine brighter than coloured ones, so fewer of them are lit
HUE_STEP = 4  # hue bytes; smaller changes are not worth an LED's turn in an upload


class Ground:
    """A small picture of the colours: `width` × `height` cells of sRGB."""

    def __init__(self, width: int, height: int, rgb: bytes) -> None:
        self.width = width
        self.height = height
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

    def frame(self, step: int) -> Frame:
        """The 20×20 picture at one step of the drift."""
        side = min(self.width, self.height) * WINDOW
        turn = 2 * math.pi * step / STEPS
        # Across the whole picture once a round, up and down twice: the path does not run back over itself.
        left = (self.width - side) * (0.5 + 0.5 * math.sin(turn))
        top = (self.height - side) * (0.5 + 0.5 * math.sin(2 * turn))
        out: Frame = []
        for y in range(HEIGHT):
            for x in range(WIDTH):
                colour = self._at(left + (x + 0.5) * side / WIDTH, top + (y + 0.5) * side / HEIGHT)
                out.append(self._led(colour, _scatter(x, y, step)))
        return out

    def _led(self, colour: tuple[float, float, float], threshold: float) -> int:
        light = _light(colour)
        if self._lightest <= 0 or light <= 0:
            return OFF
        # The eye's own scale, so half as light looks half lit.
        lit = DARKEST + (LIGHTEST - DARKEST) * (light / self._lightest) ** (1 / 2.2)
        hue, saturation, _value = colorsys.rgb_to_hsv(*(_coded(c) for c in colour))
        grey = saturation < GREY
        if lit * (WHITES if grey else 1.0) <= threshold:
            return OFF
        return WHITE if grey else hue_to_byte(hue * 360.0)


def drift(ground: Ground, count: int, *, budget: int = PIXELS_PER_MESSAGE) -> list[Frame]:
    """`count` pictures of the drift. Each differs from the one before in at most `budget` LEDs: the ones
    furthest from where the drift has got to, so an LED left behind has its turn in a later picture."""
    if count <= 0:
        return []
    frames = [ground.frame(0)]
    for step in range(1, count):
        now, target = list(frames[-1]), ground.frame(step)
        changes = sorted(
            ((_distance(now[i], target[i]), -i) for i in range(PIXELS) if _distance(now[i], target[i]) >= HUE_STEP),
            reverse=True,
        )
        for _far, i in changes[:budget]:
            now[-i] = target[-i]
        frames.append(now)
    return frames


def _distance(a: int, b: int) -> int:
    """How different two LEDs look: hues by the way round the circle (at most 90), lit against dark the most."""
    if a == b:
        return 0
    if OFF in (a, b):
        return 100
    if WHITE in (a, b):
        return 95
    apart = abs(a - b) % 180
    return min(apart, 180 - apart)


def _scatter(x: int, y: int, step: int) -> float:
    """An even scatter of thresholds from 0 to 1 over the LEDs (the R2 sequence), moving a little each step."""
    return (0.7548776662466927 * x + 0.5698402909980532 * y + SHIMMER * step) % 1.0


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _coded(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _light(c: tuple[float, ...]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
