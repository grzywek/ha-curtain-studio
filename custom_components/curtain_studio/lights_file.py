"""The light of a room during a song: lights files (docs/lights-format.md, docs/adr/033).

A file has the colours of every lamp and strip in up to three lighting modes, and in some modes pictures of its own for the curtain.
`read` checks one and unpacks it, which takes long enough for an executor. After that, `ModeLight` answers for any second of the song:
songs jump, so nothing here remembers what was asked before.

Strips ask 30 times a second. So a light's colours go into a list that the caller keeps, and nothing is copied on the way there.
"""

from __future__ import annotations

import copy
import json
import math
import zlib
from typing import Any, NamedTuple

import voluptuous as vol
from homeassistant.util import dt as dt_util

from .choreography import HEADER as CHOREOGRAPHY_HEADER, MAX_FILE_BYTES, MAX_HEADER_BYTES, MAX_IDEA, PICTURE_BYTES
from .const import DOMAIN

MAGIC, VERSION = b"CSLT", 1
CALM, NORMAL, PARTY = MODES = ("calm", "normal", "party")
STRIP, SPOT = KINDS = ("strip", "spot")
SIGNAL_LIGHTING = f"{DOMAIN}_lighting"  # the lighting mode or a lamp's state has changed (lighting.py)
MAX_LIGHTS = 20
MAX_CELLS = 600
MAX_FPS = 60
MAX_PARTS, MAX_SONG_S = 200, 900
MAX_LIGHT_BYTES = 200_000_000  # unpacked: more than any file of 30 moments a second can need, and little enough for a small computer

SHARES = tuple((value / 255) ** 2 for value in range(256))  # the light that a byte of the file stands for


class LightsError(ValueError):
    """Why a file is no lights file, or why it cannot be played."""


# ------------------------------------------------------------------ the header
def _rate(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= MAX_FPS:
        raise vol.Invalid(f"a number from 1 to {MAX_FPS} is needed")
    return value


def _cells(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_CELLS:
        raise vol.Invalid(f"a whole number from 1 to {MAX_CELLS} is needed")
    return value


def _lights(lights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len({light["id"] for light in lights}) != len(lights):
        raise vol.Invalid("two lights have the same id")
    if any(light["kind"] == SPOT and light["cells"] != 1 for light in lights):
        raise vol.Invalid("a spot has one cell")
    if sum(light["cells"] for light in lights) > MAX_CELLS:
        raise vol.Invalid(f"the lights have more than {MAX_CELLS} cells together")
    return lights


def _modes(modes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len({mode["id"] for mode in modes}) != len(modes):
        raise vol.Invalid("a mode is there twice")
    return modes


def _second(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_SONG_S:
        raise vol.Invalid(f"a part begins at a second from 0 to {MAX_SONG_S}")
    return float(value)


def _parts(parts: list[list[Any]]) -> list[list[Any]]:
    if any(b[0] <= a[0] for a, b in zip(parts, parts[1:], strict=False)):
        raise vol.Invalid("the parts of the song are not in order")
    return parts


HEADER = vol.Schema(
    {
        vol.Required("song"): CHOREOGRAPHY_HEADER.schema["song"],
        vol.Required("choreography"): vol.All(str, vol.Length(max=40)),
        vol.Required("made"): vol.All(str, vol.Length(max=40)),
        vol.Required("by"): vol.All(str, vol.Length(max=200)),
        vol.Required("designer"): vol.All(str, vol.Length(max=100)),
        vol.Required("idea"): vol.All(str, vol.Length(max=MAX_IDEA)),
        vol.Required("lights"): vol.All(
            [vol.Schema({vol.Required("id"): vol.All(str, vol.Length(min=1, max=100)), vol.Required("kind"): vol.In(KINDS), vol.Required("cells"): _cells},
                        extra=vol.REMOVE_EXTRA)],
            vol.Length(min=1, max=MAX_LIGHTS), _lights,
        ),
        vol.Required("modes"): vol.All(
            [vol.Schema({vol.Required("id"): vol.In(MODES), vol.Required("fps"): _rate, vol.Optional("curtain"): _rate}, extra=vol.REMOVE_EXTRA)],
            vol.Length(min=1, max=len(MODES)), _modes,
        ),
        vol.Optional("parts"): vol.All([vol.ExactSequence([_second, vol.All(str, vol.Length(min=1, max=8))])], vol.Length(max=MAX_PARTS), _parts),
        vol.Optional("wings"): vol.All([vol.All(str, vol.Length(min=1, max=100))], vol.Length(max=MAX_LIGHTS)),
    },
    extra=vol.REMOVE_EXTRA,
)


# ------------------------------------------------------------------ the light
class Light(NamedTuple):
    """A lamp or a strip in the file. `at`: where its bytes begin in a moment."""

    id: str
    kind: str
    cells: int
    at: int

    @property
    def size(self) -> int:
        return self.cells * 3


class Between(NamedTuple):
    """A place between two moments: the one before it, the one after it, and how far it is on the way from one to the other."""

    first: int
    second: int
    share: float


def between(t: float, fps: float, count: int) -> Between:
    """The first moment holds before the song begins, and the last one after its end."""
    place = t * fps
    if place <= 0:
        return Between(0, 0, 0.0)
    if place >= count - 1:
        return Between(count - 1, count - 1, 0.0)
    first = int(place)
    return Between(first, first + 1, place - first)


class ModeLight:
    """What the lights do in one lighting mode, and the curtain if the mode has pictures of its own for it."""

    def __init__(self, mode: dict[str, Any], lights: tuple[Light, ...], moments: memoryview, pictures: memoryview) -> None:
        self.id: str = mode["id"]
        self.fps: float = mode["fps"]
        self.lights = lights
        self.everything = Light("", STRIP, sum(light.cells for light in lights), 0)  # all lights one after another
        self.moments = moments
        self.count = len(moments) // self.everything.size
        self.curtain_fps: float | None = mode.get("curtain")
        self.pictures = pictures  # empty: the choreography's own play
        self.picture_count = len(pictures) // PICTURE_BYTES

    def lit(self, moments: memoryview) -> ModeLight:
        """The same mode with other light for its lamps."""
        return ModeLight({"id": self.id, "fps": self.fps, "curtain": self.curtain_fps}, self.lights, moments, self.pictures)

    def moment(self, number: int, light: Light) -> memoryview:
        """The bytes of a light at one moment, as they are in the file."""
        at = number * self.everything.size + light.at
        return self.moments[at : at + light.size]

    def shares(self, t: float, out: list[float], light: Light | None = None) -> None:
        """Put red, green and blue of every cell at second `t` into `out`, as shares (0 to 1) of the light the lamp gives in this mode at most.

        Without a `light`, those of all lights, in the file's order. The bytes are mixed first and turned into light afterwards."""
        light = light or self.everything
        first, second, share = between(t, self.fps, self.count)
        now = self.moment(first, light)
        if share < 0.002:
            out[:] = [SHARES[a] for a in now]
        else:
            out[:] = [((a + (b - a) * share) / 255) ** 2 for a, b in zip(now, self.moment(second, light), strict=True)]

    def picture(self, t: float) -> bytes | None:
        """The curtain's own picture at second `t`, in rows from the top left like those of a choreography. None: the mode has none."""
        if not self.picture_count or self.curtain_fps is None:
            return None
        first, second, share = between(t, self.curtain_fps, self.picture_count)
        now = self.pictures[first * PICTURE_BYTES : (first + 1) * PICTURE_BYTES]
        if share < 0.002:
            return bytes(now)
        return bytes([int(a + (b - a) * share + 0.5) for a, b in zip(now, self.pictures[second * PICTURE_BYTES : (second + 1) * PICTURE_BYTES], strict=True)])


class LightsFile:
    """A lights file that was read: its header, its lights and its modes by id."""

    def __init__(self, header: dict[str, Any], light: bytes) -> None:
        self.header = header
        self.duration: float = header["song"]["duration"]
        self.parts: tuple[tuple[float, str], ...] = tuple((float(start), letter) for start, letter in header.get("parts", []))
        self.wings: tuple[str, ...] = tuple(header.get("wings", []))  # the strips that continue the curtain's picture
        lights, at = [], 0
        for entry in header["lights"]:
            lights.append(Light(entry["id"], entry["kind"], entry["cells"], at))
            at += lights[-1].size
        self.lights = tuple(lights)
        self.by_id = {light.id: light for light in lights}
        self.modes: dict[str, ModeLight] = {}
        rest = memoryview(light)
        for mode in header["modes"]:
            moments, pictures = _lengths(mode, self.duration, at)
            self.modes[mode["id"]] = ModeLight(mode, self.lights, rest[:moments], rest[moments : moments + pictures])
            rest = rest[moments + pictures :]


def with_modes(file: LightsFile, modes: dict[str, ModeLight]) -> LightsFile:
    """The same file with these modes in place of its own."""
    other = copy.copy(file)
    other.modes = modes
    return other


def _lengths(mode: dict[str, Any], duration: float, moment: int) -> tuple[int, int]:
    """How many bytes the lamps and the curtain have in a mode."""
    return math.ceil(duration * mode["fps"]) * moment, math.ceil(duration * mode["curtain"]) * PICTURE_BYTES if "curtain" in mode else 0


def read(data: bytes) -> LightsFile:
    """Check and unpack a lights file. Raises LightsError. Slow enough for an executor."""
    if data[:4] != MAGIC:
        raise LightsError("This is not a lights file.")
    if len(data) > MAX_FILE_BYTES:
        raise LightsError(f"The lights file is larger than {MAX_FILE_BYTES // 1_000_000} MB.")
    if data[4:5] != bytes((VERSION,)):
        raise LightsError(f"The lights file has version {data[4] if len(data) > 4 else 'none'}. This Curtain Studio reads version {VERSION}.")
    length = int.from_bytes(data[5:9], "big")
    if not 2 <= length <= MAX_HEADER_BYTES or len(data) < 9 + length:
        raise LightsError("The header of the lights file is cut off or too long.")
    try:
        header = HEADER(json.loads(data[9 : 9 + length].decode()))
    except vol.Invalid as err:
        raise LightsError(f"The header of the lights file is wrong: {err}") from err
    except ValueError as err:
        raise LightsError(f"The header of the lights file is not JSON: {err}") from err
    for key in ("made", "choreography"):
        if dt_util.parse_datetime(header[key]) is None:
            raise LightsError(f"The header of the lights file is wrong: {key} is not a time")
    moment = 3 * sum(light["cells"] for light in header["lights"])
    size = sum(sum(_lengths(mode, header["song"]["duration"], moment)) for mode in header["modes"])
    if size > MAX_LIGHT_BYTES:
        raise LightsError(f"The light in the file takes {size // 1_000_000} MB unpacked. Curtain Studio reads at most {MAX_LIGHT_BYTES // 1_000_000} MB.")
    unpack = zlib.decompressobj()
    try:
        light = unpack.decompress(data[9 + length :], size + 1)  # no more than it promises, however much is packed in it
    except zlib.error as err:
        raise LightsError(f"The light in the file cannot be unpacked: {err}") from err
    if len(light) != size or not unpack.eof:
        raise LightsError("The light in the file does not have the length that its header promises.")
    return LightsFile(header, light)
