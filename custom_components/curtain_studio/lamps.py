"""The lamps of the room as the owner sets them up: how each is reached, how bright it gets and how late it is (docs/adr/033).

A lamp is a strip on a WLED controller or a light in Home Assistant. Its `id` is the one of the room file and of the lights files.
Several strips can hang on one controller, one after another. `Spread` puts the colours of a file's cells onto a strip's pixels.

This module only checks and calculates. `room_lamps.py` plays the lamps, and `check` gives it their settings.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

import voluptuous as vol

from .lights_file import CALM, MAX_CELLS, MAX_LIGHTS, PARTY, SPOT, ModeLight
from .showmodel import DEFAULT_BUDGET, MAX_OFFSET_MS

WEB_PORT = 80
MAX_PIXELS = 1500  # of one strip
MAX_PLACE = 8192  # WLED counts no further
MAX_WAY = 100  # metres
STRENGTH = 0.12  # as in the room preview (frontend/room_view.js)
CALM_SHARE = 0.7
PARTY_TIMES = 5
MIDDLE = 50  # the setting Brightness at which a lamp gets as much light as its strength says. 0 to 100
DIMS = 2.2  # below it, light falls so that the eye sees even steps
LIFT = 0.7  # of the way to its full light goes a colour of calm at Brightness 100
WHITE = (1.0, 0.9, 0.78)  # for the setting White in calm, in linear light. The owner found a warmer one yellow (2026-12-30)

# What a lamp does at the moment: nothing, or it plays, cannot be reached, belongs to somebody else until the next song, or cannot take part.
IDLE, PLAYING, NOT_REACHED, TAKEN, FAILED = "idle", "playing", "not_reached", "taken", "failed"


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise vol.Invalid("a number is needed")
    return value


def _whole(low: int, high: int) -> Any:
    def check(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise vol.Invalid(f"a whole number from {low} to {high} is needed")
        return value

    return check


def _ends(low: float, high: float) -> Any:
    def check(value: Any) -> list[float]:
        if not isinstance(value, list) or len(value) != 2 or not all(low <= _number(each) <= high for each in value):
            raise vol.Invalid(f"two numbers from {low} to {high} are needed, for the first and the last cell")
        return [float(each) for each in value]

    return check


def _host(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?", value.strip()):
        raise vol.Invalid("an address like 192.0.2.10 or a name like wled-shelf.local is needed, without http://")
    return value.strip().lower()


def _reach(lamp: dict[str, Any]) -> dict[str, Any]:
    if ("wled" in lamp) == ("light" in lamp):
        raise vol.Invalid("a lamp has either wled or light")
    return {**lamp, "name": lamp["name"] or lamp["id"]}


_share = vol.All(_number, vol.Range(min=0, max=1))
WLED = vol.Schema(
    {
        vol.Required("host"): _host,
        vol.Optional("port", default=WEB_PORT): _whole(1, 65535),  # of its web page; the light has ports of its own
        vol.Optional("first", default=0): _whole(0, MAX_PLACE - 1),
        vol.Required("pixels"): _whole(1, MAX_PIXELS),
        vol.Optional("reversed", default=False): bool,
    }
)
LAMP = vol.All(
    vol.Schema(
        {
            vol.Required("id"): vol.All(str, vol.Length(min=1, max=100)),
            vol.Optional("name", default=""): vol.All(str, vol.Length(max=200)),
            vol.Optional("wled"): WLED,
            vol.Optional("light"): vol.All(str, vol.Match(r"^light\.[a-z0-9_]+$", msg="an entity like light.shelf is needed")),
            vol.Optional("cells", default=1): _whole(1, MAX_CELLS),  # what a new lights file gives it; one that exists says itself how many it has
            # Where it is, for light that is made while a show plays (live_light.py): the metres that light runs from the curtain to its first and
            # its last cell, and which place between the curtain's left edge (0) and its right one (1) they continue.
            vol.Optional("way", default=[0.0, 0.0]): _ends(0, MAX_WAY),
            vol.Optional("side", default=[0.5, 0.5]): _ends(0, 1),
            vol.Optional("strength", default=STRENGTH): _share,
            vol.Optional("party", default=None): vol.Any(None, _share),
            vol.Optional("offset_ms", default=0): _whole(-MAX_OFFSET_MS, MAX_OFFSET_MS),
            vol.Optional("budget", default=DEFAULT_BUDGET): vol.All(_number, vol.Range(min=0.1, max=50)),  # commands a second for a `light`
            vol.Optional("enabled", default=True): bool,
            vol.Optional("television", default=True): bool,  # whether it follows the television's picture (tv.py). A ceiling lamp can light the screen
        }
    ),
    _reach,
)


def _agree(lamps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the lamps say about each other."""
    if len({lamp["id"] for lamp in lamps}) != len(lamps):
        raise vol.Invalid("two lamps have the same id")
    entities = [lamp["light"] for lamp in lamps if "light" in lamp]
    if len(set(entities)) != len(entities):
        raise vol.Invalid("two lamps use the same light")
    taken: dict[tuple[str, int], list[tuple[int, int, str]]] = {}
    for lamp in lamps:
        if (wled := lamp.get("wled")) is None:
            continue
        start, end = wled["first"], wled["first"] + wled["pixels"]
        if end > MAX_PLACE:
            raise vol.Invalid(f"{lamp['name']} ends behind pixel {MAX_PLACE}, the last one of a WLED controller")
        others = taken.setdefault((wled["host"], wled["port"]), [])
        for a, b, name in others:
            if start < b and a < end:
                raise vol.Invalid(f"{lamp['name']} and {name} share pixels on {wled['host']}")
        others.append((start, end, lamp["name"]))
    return lamps


LAMPS = vol.All([LAMP], vol.Length(max=MAX_LIGHTS), _agree)


def check(raw: Any) -> list[dict[str, Any]]:
    """The lamps with every setting filled in. Raises ValueError with the place of the first mistake."""
    try:
        return LAMPS(raw)
    except vol.Invalid as err:
        first = err.errors[0] if isinstance(err, vol.MultipleInvalid) else err
        where = " → ".join(str(step + 1) if isinstance(step, int) else str(step) for step in first.path)
        raise ValueError(f"The lamps cannot be saved{f': {where}' if where else ''}: {first.msg}.") from err


def brightest(lamp: dict[str, Any], mode: str, brightness: float = MIDDLE) -> float:
    """The share of its full light that a lamp gives in a mode at most: docs/lights-format.md, "How bright a lamp gets".

    `brightness`: the mode's setting (docs/adr/034). At MIDDLE, the strength counts as it is, and at 100, every lamp gives all the light it has."""
    strength = lamp["strength"]
    if mode == CALM:
        most = CALM_SHARE * strength
    elif mode == PARTY:
        most = min(1.0, PARTY_TIMES * strength) if lamp["party"] is None else lamp["party"]
    else:
        most = strength
    if brightness <= MIDDLE or not most:
        return most * (max(0.0, brightness) / MIDDLE) ** DIMS
    return most ** (1 - min(1.0, brightness / MIDDLE - 1))


def lift(brightness: float) -> float:
    """How much of the way to their full light the colours of calm go, 0 to LIFT. Calm is designed dim. A strip that gives all its light would still
    show the dim design, so above MIDDLE the colours themselves get brighter."""
    return LIFT * min(1.0, max(0.0, brightness / MIDDLE - 1))


def fuller(mode: ModeLight, strips: float, spots: float, white: float) -> ModeLight:
    """Calm light with brighter colours, and with `white` of white in it, 0 to 1. `strips`, `spots`: from `lift`. The hues stay. For an executor."""
    data, size, out = bytes(mode.moments), mode.everything.size, bytearray(mode.moments)
    for light in mode.lights:
        way = spots if light.kind == SPOT else strips
        if not way:
            continue
        tops = [int(top ** (1 - way) * 255**way + 0.5) for top in range(256)]
        for at in range(light.at, light.at + light.size, 3):
            cell = [data[at + c :: size] for c in range(3)]
            for c, values in enumerate(cell):
                out[at + c :: size] = bytes([value * tops[top] // top if top else 0 for value, top in zip(values, map(max, *cell), strict=True)])
    if white:
        for c, share in enumerate(WHITE):
            table = bytes(int(255 * math.sqrt((1 - white) * (value / 255) ** 2 + white * share) + 0.5) for value in range(256))
            out[c::3] = out[c::3].translate(table)
    return mode.lit(memoryview(bytes(out)))


# ------------------------------------------------------------------ cells onto pixels
class Spread:
    """The colours of a strip's cells on its pixels.

    With more pixels than cells, a pixel's colour lies between those of the two cells next to it. With fewer, a pixel gets the mean of the cells it
    covers: picking single cells would lose a narrow light that runs along the strip whenever it is between two of them.

    The chips take 8 bits of light, and a strip at 12 % strength uses 30 of the 255 steps. A slow fade would jump from step to step along the whole
    strip at once. So each pixel rounds at a place of its own, and the pixels follow one after another. Close to dark they round alike, because
    single pixels would stand out there."""

    def __init__(self, cells: int, pixels: int, *, backwards: bool = False) -> None:
        self.cells, self.pixels = cells, pixels
        shares = [self._covered(p, cells, pixels) if cells > pixels else self._next_to(p, cells, pixels) for p in range(pixels)]
        if backwards:
            shares.reverse()
        rounding = [(p * 0.618034 + 0.5) % 1.0 for p in range(pixels)]
        self._pairs: list[tuple[int, float, int, float, float]] = []  # for each value: a cell's value and its share, another's, and where it rounds
        self._wide: list[tuple[list[tuple[int, float]], float]] = []  # the same for a pixel over more than two cells
        if all(len(share) <= 2 for share in shares):
            for share, place in zip(shares, rounding, strict=True):
                (first, a), (second, b) = share[0], share[1] if len(share) == 2 else (share[0][0], 0.0)
                self._pairs += [(first * 3 + c, a, second * 3 + c, b, place) for c in range(3)]
        else:
            for share, place in zip(shares, rounding, strict=True):
                self._wide += [([(cell * 3 + c, part) for cell, part in share], place) for c in range(3)]

    @staticmethod
    def _next_to(pixel: int, cells: int, pixels: int) -> list[tuple[int, float]]:
        place = min(max((pixel + 0.5) / pixels * cells - 0.5, 0.0), cells - 1.0)
        first = min(int(place), cells - 1)
        share = place - first
        return [(first, 1.0)] if share < 1e-9 else [(first, 1 - share), (first + 1, share)]

    @staticmethod
    def _covered(pixel: int, cells: int, pixels: int) -> list[tuple[int, float]]:
        width = cells / pixels
        start, end = pixel * width, (pixel + 1) * width
        parts = [(cell, min(end, cell + 1) - max(start, cell)) for cell in range(int(start), min(cells, math.ceil(end - 1e-9)))]
        return [(cell, part / width) for cell, part in parts if part > 1e-9]

    def light(self, shares: Sequence[float], brightest: float) -> bytes:
        """The strip's pixels in linear light, 0 to 255: red, green and blue of each, from its first pixel. `shares`: 3 for each cell, 0 to 1."""
        top = 255 * brightest
        if self._pairs:
            values = [((shares[i] * a + shares[j] * b) * top, r) for i, a, j, b, r in self._pairs]
        else:
            values = [(sum(shares[i] * part for i, part in share) * top, r) for share, r in self._wide]
        return bytes([int(v + (r if v >= 2 else 0.5)) if v < 254.5 else 255 for v, r in values])


def mean(shares: Sequence[float]) -> tuple[float, float, float]:
    """One colour for a lamp that has only one, from all cells of its light."""
    cells = max(1, len(shares) // 3)
    return sum(shares[0::3]) / cells, sum(shares[1::3]) / cells, sum(shares[2::3]) / cells
