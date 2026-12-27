"""Colour handling for the curtain's one-byte LED colours.

Each LED shows a fully saturated hue (byte 0..180 = hue/2 degrees), white (255), warm white (253) or off (254).
The values 181..252 repeat the hues 1..72 (seen on a real curtain, docs/adr/012).
"""

from __future__ import annotations

import colorsys
from collections.abc import Sequence
from typing import Any

from .const import MAX_HUE_BYTE, OFF, PIXELS, WARM_WHITE, WHITE, WIDTH

NAMED = {
    "off": OFF,
    "black": OFF,
    "none": OFF,
    "white": WHITE,
    "red": 0,
    "orange": 15,
    "amber": 20,
    "gold": 24,
    "yellow": 30,
    "lime": 45,
    "green": 60,
    "mint": 75,
    "cyan": 90,
    "sky": 100,
    "blue": 120,
    "indigo": 135,
    "purple": 140,
    "violet": 145,
    "magenta": 150,
    "pink": 165,
    "rose": 172,
}

# Special colour modes that are resolved per pixel while rendering.
RAINBOW = "rainbow"


def byte_to_rgb(value: int) -> tuple[int, int, int]:
    if value == OFF:
        return (0, 0, 0)
    if value == WHITE:
        return (255, 255, 255)
    if value == WARM_WHITE:
        return (255, 240, 205)
    r, g, b = colorsys.hsv_to_rgb((value * 2 % 360) / 360.0, 1.0, 1.0)
    return (round(r * 255), round(g * 255), round(b * 255))


def linear(value: float) -> float:
    """The light of an sRGB value, both 0 to 1."""
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def screen(value: float) -> float:
    """The sRGB value of a light, both 0 to 1."""
    return value * 12.92 if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


# What a screen shows for a light of 0 to 255, for bytes.translate. The panel has the same table for its previews (frontend/ui.js, SCREEN).
ON_SCREEN = bytes(round(255 * screen(v / 255)) for v in range(256))


# ------------------------------------------------------------------ a curtain by wire (docs/adr/014)
# Red, green and blue of an LED together, as linear light. 400 LEDs like this are what the board shows without dimming the
# picture (docs/curtain-by-wire-pictures.md), so a curtain lit all over keeps its brightness.
LED_LIGHT = 170
COOL_MIX = (15, 10, 15)  # what the curtain's own controller mixes a white from
WARM_SHARE = tuple(linear(v / 255) for v in (230, 217, 185))  # the owner's warm white (docs/adr/012)


def _to_total(mix: tuple[float, ...]) -> tuple[int, int, int]:
    """A mix of red, green and blue with a total of LED_LIGHT. What rounding leaves goes to the strongest colour."""
    out = [round(LED_LIGHT * v / sum(mix)) for v in mix]
    out[max(range(3), key=lambda c: mix[c])] += LED_LIGHT - sum(out)
    return out[0], out[1], out[2]


def hue_light(degrees: float) -> tuple[int, int, int]:
    """A pure hue as linear light. The hue is the one a screen shows, so the preview and the curtain agree."""
    return _to_total(tuple(linear(v) for v in colorsys.hsv_to_rgb(degrees % 360 / 360.0, 1.0, 1.0)))


COOL_LIGHT = _to_total(COOL_MIX)
WARM_LIGHT = _to_total(tuple(m * s for m, s in zip(COOL_MIX, WARM_SHARE, strict=True)))


def _byte_light(value: int) -> tuple[int, int, int]:
    if value == OFF:
        return (0, 0, 0)
    if value == WHITE:
        return COOL_LIGHT
    if value == WARM_WHITE:
        return WARM_LIGHT
    return hue_light(value * 2)


# One table for each of red, green and blue, for bytes.translate.
_LIGHT = tuple(bytes(_byte_light(value)[c] for value in range(256)) for c in range(3))


def is_rgb(frame: Sequence[int], pixels: int = PIXELS) -> bool:
    """Whether a frame holds red, green and blue of every pixel (linear light, 0 to 255) instead of one colour byte."""
    return len(frame) == pixels * 3


def frame_light(frame: Sequence[int]) -> bytes:
    """A frame as red, green and blue of every LED in linear light, row by row. Colour bytes go through the table."""
    if is_rgb(frame):
        return bytes(frame)
    if len(frame) != PIXELS:
        raise ValueError(f"a frame has {PIXELS} colour bytes or {PIXELS * 3} values of red, green and blue, not {len(frame)}")
    values = bytes(frame)
    out = bytearray(PIXELS * 3)
    for c in range(3):
        out[c::3] = values.translate(_LIGHT[c])
    return bytes(out)


def hue_to_byte(hue_degrees: float) -> int:
    return min(MAX_HUE_BYTE, max(0, round((hue_degrees % 360) / 2.0)))


def rgb_to_byte(
    r: int, g: int, b: int, *, black: float = 0.20, white_sat: float = 0.25
) -> int:
    """Map an RGB colour to the nearest LED colour.

    black: brightness (0..1) below which a pixel is off.
    white_sat: saturation below which a bright pixel becomes white (grey -> white/off).
    """
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    if v < black:
        return OFF
    if s < white_sat:
        return WHITE if v >= 0.5 else OFF
    return hue_to_byte(h * 360.0)


def parse_color(value: Any, default: int | str = WHITE) -> int | str:
    """Accept a byte, name, #rrggbb, [r,g,b], 'hNNN' (hue degrees) or 'rainbow'."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError("invalid colour")
    if isinstance(value, int):
        if 0 <= value <= MAX_HUE_BYTE or value in (OFF, WHITE, WARM_WHITE):
            return value
        raise ValueError(f"colour byte {value} out of range")
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return rgb_to_byte(*(int(c) for c in value))
    if isinstance(value, str):
        text = value.strip().lower()
        if text == RAINBOW:
            return RAINBOW
        if text in NAMED:
            return NAMED[text]
        if text.startswith("#") and len(text) == 7:
            return rgb_to_byte(int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16))
        if text.startswith("h") and text[1:].replace(".", "", 1).isdigit():
            return hue_to_byte(float(text[1:]))
        if text.isdigit():
            return parse_color(int(text), default)
    raise ValueError(f"unknown colour {value!r}")


def resolve(color: int | str, x: int, y: int, phase: int = 0) -> int:
    """Resolve special colours (rainbow) for a pixel."""
    if color == RAINBOW:
        return (x * 9 + y * 3 + phase * 6) % (MAX_HUE_BYTE + 1)
    return int(color)


# Known colours in the chart's top row: red, orange, yellow, green, cyan, blue, violet, magenta, red, white.
CHART_KNOWN = (0, 15, 30, 60, 90, 120, 145, 160, 180, WHITE)
CHART_UNKNOWN = range(MAX_HUE_BYTE + 1, OFF)  # 181 to 253


def color_chart() -> list[int]:
    """The colour values past the hues, as blocks of 2×2 LEDs, ten in a row: what each does was seen on one curtain only.

    The top row holds known colours, to compare with and to see which way round a photo is. After a dark row come
    181-190, 191-200 and so on; the last row ends with 253 and, in the corner, a white block."""
    frame = [OFF] * PIXELS
    blocks = [(i % 10, 0, value) for i, value in enumerate(CHART_KNOWN)]
    blocks += [(i % 10, 3 + i // 10 * 2, value) for i, value in enumerate(CHART_UNKNOWN)]
    blocks.append((9, 17, WHITE))
    for column, top, value in blocks:
        for y in (top, top + 1):
            for x in (column * 2, column * 2 + 1):
                frame[y * WIDTH + x] = value
    return frame
