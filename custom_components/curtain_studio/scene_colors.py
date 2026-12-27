"""The colours of the song scenes (prelude.py, prelude_rgb.py), their own and those of a song's cover (docs/adr/015).

A scene has five colours. `ROLES` names what each one draws, in the order of a palette:

- `depth` and `ground`: the background
- `contrast`: the shape that crosses the main one
- `main`: the main movement
- `light`: the highlights

The cover replaces some of them, depending on the owner's choice (`STRENGTHS`). Colours are replaced and not mixed: half neon and
half cover is a colour that neither has.

In an action (sources.py) a palette is five "#rrggbb" in that order. Here a colour is linear light, red, green and blue
together 1: the hue and how pale it is, without how bright it is.
"""

from __future__ import annotations

import colorsys
from functools import lru_cache
from math import hypot
from typing import Any

from .color import hue_to_byte, linear
from .const import WARM_WHITE, WHITE
from .ground import white_mix

Light = tuple[float, float, float]
Palette = tuple[Light, Light, Light, Light, Light]

ROLES = ("depth", "ground", "contrast", "main", "light")
OWN = "own"
# What the cover replaces, as places in a palette. The order says which colour keeps its place when two are too close.
STRENGTHS: dict[str, tuple[int, ...]] = {
    OWN: (),
    "cover_light": (2, 4),
    "cover_medium": (3, 2, 4),
    "cover_strong": (3, 2, 1, 4, 0),
}
# The same choice for a universal choreography: how much of its colours comes from the cover.
COVER_SHARE = {OWN: 0.0, "cover_light": 0.33, "cover_medium": 0.67, "cover_strong": 1.0}
PALETTES = {
    "prism": ("#4614ff", "#00dcff", "#ff145e", "#ff4800", "#ffc726"),
    "drift": ("#5122e8", "#008def", "#10ebc8", "#f029ac", "#86ffff"),
    "vortex": ("#3323ff", "#00efdb", "#fd1369", "#ff8a17", "#ffe68f"),
    "resonance": ("#e10962", "#ff3012", "#ff8100", "#ffd026", "#ffe8b4"),
    "shear": ("#2045ff", "#00f6df", "#8623ff", "#fd135c", "#ffc413"),
    "spectrum": ("#2510ff", "#00f3dd", "#e3199e", "#ff6d00", "#ffd844"),
    "kaleidoscope": ("#3313ec", "#00e4ff", "#9309fa", "#ff0066", "#ffb718"),
    "cascade": ("#161de9", "#00dcfa", "#f31068", "#ff6000", "#ffd03e"),
    "butterfly": ("#4030fb", "#00eaff", "#9223fa", "#ff1385", "#ffd441"),
    "saturn": ("#2411cc", "#00ebff", "#d41387", "#ff4208", "#ffd633"),
    "highway": ("#4220ff", "#00ccff", "#ab18df", "#ff1364", "#ffbb00"),
    "ribbons": ("#2241ff", "#00e4ce", "#9a14df", "#ff1754", "#ff9807"),
}
WHITE_LIGHT: Light = (0.375, 0.25, 0.375)  # what the curtain's own controller mixes a white from

DRAWN = 330.0  # a line of a scene is about this bright (prelude_rgb.py); a colour stops at 255
OLIVE = (50, 105)  # degrees of hue that a colour of the cover may not be turned to
APART = 0.075  # two colours closer than this (in OKLab, as an LED shows them) look like one where their shapes cross


def mix(a: Light, b: Light, share: float) -> Light:
    return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share, a[2] + (b[2] - a[2]) * share


def norm(c: tuple[float, ...]) -> Light:
    total = max(1e-8, c[0] + c[1] + c[2])
    return c[0] / total, c[1] / total, c[2] / total


# ------------------------------------------------------------------ in and out of an action
@lru_cache(maxsize=256)
def from_hex(text: str) -> Light:
    return norm(tuple(linear(int(text[i : i + 2], 16) / 255) for i in (1, 3, 5)))


def to_hex(c: Light) -> str:
    """The colour as bright as a screen shows it."""
    top = max(c)
    return "#" + "".join(f"{round(255 * _coded(v / top)):02x}" for v in c)


def _coded(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def validate_palette(value: Any) -> None:
    if value is None:
        return
    if not isinstance(value, list) or len(value) != len(ROLES):
        raise ValueError(f"a scene's palette needs {len(ROLES)} colours")
    for color in value:
        if not isinstance(color, str) or len(color) != 7 or color[0] != "#" or any(c not in "0123456789abcdef" for c in color[1:].lower()):
            raise ValueError(f"palette colour {color!r} is not #rrggbb")
        if color == "#000000":
            raise ValueError("a scene cannot draw in black")


def palette_light(style: str, palette: list[str] | None) -> Palette:
    """The five colours a scene draws with: those of the action, else its own."""
    return tuple(from_hex(c) for c in palette or PALETTES[style])  # type: ignore[return-value]


# ------------------------------------------------------------------ the cover
def cover_palette(pixels: bytes) -> Palette | None:
    """Five colours from a small picture (sRGB, three bytes a pixel), or None if it has no colour.

    Only how much there is of each colour counts, not where it is. The picture itself is not shown."""
    bins: dict[tuple[int, int, int], list[float]] = {}
    for r, g, b in zip(pixels[0::3], pixels[1::3], pixels[2::3], strict=True):
        top = max(r, g, b)
        if top < 24:
            continue
        saturation = 1 - min(r, g, b) / top
        if saturation < 0.065:
            continue
        key = (int(r / top * 8 + 0.5), int(g / top * 8 + 0.5), int(b / top * 8 + 0.5))
        weight = (top / 255) ** 0.85 * saturation
        found = bins.setdefault(key, [0.0, 0.0, 0.0, 0.0])
        found[0] += weight * _LINEAR[r]
        found[1] += weight * _LINEAR[g]
        found[2] += weight * _LINEAR[b]
        found[3] += weight
    colors = sorted(((norm(tuple(v[:3])), v[3]) for v in bins.values()), key=lambda entry: -entry[1])
    if not colors:
        return None
    most = colors[0][1]

    def furthest(chosen: list[Light]) -> Light:
        best, best_score = chosen[0], 0.0
        for color, weight in colors:
            score = min(_distance(c, color) for c in chosen) * (weight / most) ** 0.32
            if score > best_score:
                best, best_score = color, score
        return best

    first = colors[0][0]
    second = furthest([first])
    third = furthest([first, second])
    main = _vivid(first)
    accent = _vivid(second) if _distance(first, second) > 0.14 else norm((main[2] + 0.025, main[1] + 0.025, main[0] + 0.025))
    contrast = _vivid(third) if min(_distance(third, second), _distance(third, first)) > 0.11 else mix(main, accent, 0.4)
    cool, warm = (accent, main) if accent[2] - accent[0] > main[2] - main[0] else (main, accent)
    return norm(tuple(v**1.5 for v in cool)), mix(cool, WHITE_LIGHT, 0.16), contrast, warm, mix(warm, WHITE_LIGHT, 0.39)


_LINEAR = [linear(v / 255) for v in range(256)]


def _distance(a: Light, b: Light) -> float:
    return hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vivid(c: Light) -> Light:
    least = 0.77 * min(c)
    return norm(tuple(max(0.0, v - least) ** 1.25 for v in c))


def scene_palette(style: str, cover: Palette | None, strength: str) -> list[str] | None:
    """The palette for an action: the scene's own colours, some of them replaced by the cover's. None: all its own.

    Shapes that cross have to stay two shapes. So a colour of the cover that comes too close to another one of the
    palette is made paler or gets another hue, as little as it takes."""
    replaced = STRENGTHS[strength]
    if cover is None or not replaced:
        return None
    out: list[Light] = list(palette_light(style, None))
    taken = [color for role, color in enumerate(out) if role not in replaced]
    for role in replaced:
        out[role] = _apart(cover[role], taken)
        taken.append(out[role])
    return [to_hex(c) if role in replaced else PALETTES[style][role] for role, c in enumerate(out)]


def _apart(color: Light, taken: list[Light]) -> Light:
    """`color`, or the colour nearest to it that looks like none of `taken`."""
    best, best_gap = color, _gap(color, taken)
    for step in range(1, 9):
        if best_gap >= APART:
            break
        for candidate in (mix(color, WHITE_LIGHT, 0.09 * step), _turned(color, 9 * step), _turned(color, -9 * step)):
            if _olive(candidate) and not _olive(color):
                continue
            gap = _gap(candidate, taken)
            if gap > best_gap:
                best, best_gap = candidate, gap
    return best


def _olive(color: Light) -> bool:
    """A hue between yellow and green. Dimmed next to black it looks olive, which an orange or red cover does not have."""
    return OLIVE[0] <= colorsys.rgb_to_hsv(*(_coded(v) for v in color))[0] * 360 <= OLIVE[1]


def _gap(color: Light, taken: list[Light]) -> float:
    return min((difference(color, other) for other in taken), default=1.0)


def _turned(color: Light, degrees: float) -> Light:
    top = max(color)
    hue, saturation, _value = colorsys.rgb_to_hsv(*(_coded(v / top) for v in color))
    return norm(tuple(linear(v) for v in colorsys.hsv_to_rgb((hue + degrees / 360) % 1.0, saturation, 1.0)))


def difference(a: Light, b: Light) -> float:
    """How different two colours look on neighbouring LEDs of a drawn line (OKLab, where 1 is black to white)."""
    return hypot(*(x - y for x, y in zip(_oklab(a), _oklab(b), strict=True)))


@lru_cache(maxsize=1024)
def _oklab(color: Light) -> tuple[float, float, float]:
    r, g, b = (min(1.0, v * DRAWN / 255) for v in color)
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)  # noqa: E741 - the names of the published formula
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
    )


# ------------------------------------------------------------------ a curtain on Bluetooth
def byte_table(style: str, palette: list[str] | None) -> list[int]:
    """What each colour byte of a scene becomes in `palette`, as a table of 256.

    A byte belongs to the nearest of the scene's own five hues and keeps its distance from it, so the shades within a
    shape stay. White LEDs stay white. Where the palette has the scene's own colour, nothing changes."""
    table = list(range(256))
    if palette is None:
        return table
    own = [from_hex(c) for c in PALETTES[style]]
    hues = [_hue(c) for c in own]
    new = [from_hex(c) for c in palette]
    same = [to_hex(a) == to_hex(b) for a, b in zip(new, own, strict=True)]
    for value in range(181):
        role = min(range(len(hues)), key=lambda i: abs(_way(value, hues[i])))
        if same[role]:
            continue
        white = _nearest_white(new[role])
        table[value] = (_hue(new[role]) + _way(value, hues[role])) % 180 if white is None else white
    return table


def _hue(color: Light) -> int:
    return hue_to_byte(colorsys.rgb_to_hsv(*(_coded(v) for v in color))[0] * 360)


def _way(value: int, hue: int) -> int:
    """From a hue to a value on the circle of 180, the short way."""
    return (value - hue + 90) % 180 - 90


def _nearest_white(color: Light) -> int | None:
    """The white LED that comes nearest to a pale colour; None for a colour that is mostly hue (docs/adr/012)."""
    warm, cool, rest = white_mix(color)
    if warm + cool <= max(rest):
        return None
    return WARM_WHITE if warm >= cool else WHITE
