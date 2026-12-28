"""The room of the panel's 3D preview (docs/adr/029): one room file, stored as the page sends it, after a check.

The page reads the file with `frontend/room_scene.js`, and this check is the server's side of the same rules: what the page cannot read must not
be stored. `tests/fixtures/room_files.json` has the cases, and both sides are tested with them. The format: docs/room-file.md.

The images of the room's surfaces are most of the file and hardly ever change. They have a store of their own, and a room that is saved without the
key `images` keeps them.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORE_VERSION = 1
STORE_KEY = f"{DOMAIN}.room"
IMAGE_STORE_KEY = f"{DOMAIN}.room_images"
ROOM_VERSION = 1
MAX_BYTES = 512 * 1024  # without the images
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # Home Assistant closes the connection at a message above 4 MB
MAX_IMAGES = 48
FAR = 100.0  # metres: nothing in a room is further from its corner

PATTERNS = ("plain", "planks", "wood", "fabric", "blind", "battens", "metal", "rug")
FACES = ("+x", "-x", "+y", "-y", "+z", "-z")
SHAPES = ("box", "round", "pillow")
LINKS = ("direct", "wled", "hue", "hue_fast")


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise vol.Invalid("a number is needed")
    return value


def _above_zero(value: Any) -> float:
    if _number(value) <= 0:
        raise vol.Invalid("a number above 0 is needed")
    return value


def _colour(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise vol.Invalid('a colour is written as "#rrggbb"')
    return value


def _image(value: Any) -> str:
    """A picture in the file itself. An address would make the page ask a stranger's server."""
    if not isinstance(value, str) or not re.match(r"data:image/(jpeg|png|webp);base64,", value):
        raise vol.Invalid("a picture inside the file is needed (data:image/jpeg;base64,…)")
    return value


def _faces(value: Any) -> dict[str, str]:
    """A function, because a dict inside a schema that lets unknown keys pass would let unknown faces pass too."""
    if not isinstance(value, dict) or not all(isinstance(name, str) for name in value.values()):
        raise vol.Invalid("faces have to name a material each")
    if unknown := [face for face in value if face not in FACES]:
        raise vol.Invalid(f"unknown face “{unknown[0]}”")
    return value


_metres = vol.All(_number, vol.Range(min=-FAR, max=FAR))
_place = vol.All(list, vol.ExactSequence([_metres] * 3), list)
_size = vol.All(list, vol.ExactSequence([vol.All(_above_zero, vol.Range(max=FAR))] * 3), list)
_pair = vol.All(list, vol.ExactSequence([_above_zero] * 2), list)
_round = vol.Any(_above_zero, vol.All(list, vol.ExactSequence([_above_zero] * 3), list))
_name = vol.All(str, vol.Length(max=200))
_entity = vol.Any(None, vol.All(str, vol.Match(r"^light\.[a-z0-9_]+$")))


def _object(fields: dict[Any, Any]) -> vol.Schema:
    return vol.Schema(fields, extra=vol.ALLOW_EXTRA)


_SHARED = {
    vol.Required("id"): vol.All(str, vol.Length(min=1, max=100)), vol.Optional("name"): _name, vol.Optional("note"): _name, vol.Optional("group"): _name,
    vol.Required("lumens"): _above_zero, vol.Optional("strength"): vol.All(_number, vol.Range(min=0, max=1)), vol.Optional("link"): vol.In(LINKS),
    vol.Optional("on"): bool, vol.Optional("show"): bool, vol.Optional("entity"): _entity, vol.Optional("white"): vol.Any(None, _colour),
}
_FLAT = {vol.Required("at"): _place, vol.Required("right"): _place, vol.Required("down"): _place}
_LIGHTS = {
    "curtain": _object({**_SHARED, **_FLAT, vol.Optional("curtain"): _name}),
    "screen": _object({**_SHARED, **_FLAT}),
    "spot": _object({**_SHARED, vol.Required("at"): _place, vol.Optional("aim"): _place, vol.Optional("beam"): vol.All(_above_zero, vol.Range(max=180))}),
    "strip": _object({**_SHARED, vol.Required("from"): _place, vol.Required("to"): _place, vol.Optional("facing"): _place, vol.Optional("parts"): _above_zero}),
}


def _light(value: Any) -> dict[str, Any]:
    kind = value.get("kind") if isinstance(value, dict) else None
    if kind not in _LIGHTS:
        raise vol.Invalid(f"kind has to be one of {', '.join(_LIGHTS)}")
    light = _LIGHTS[kind](value)
    if kind == "strip" and math.dist(light["from"], light["to"]) < 0.05:
        raise vol.Invalid("from and to are the same place")
    return light


def _agrees(room: dict[str, Any]) -> dict[str, Any]:
    """What one part of the file says about another."""
    known = room.get("materials", {})
    for box in room.get("boxes", []):
        for name in (box["material"], *box.get("faces", {}).values()):
            if name not in known:
                raise vol.Invalid(f"a box uses the material “{name}”, which the file does not describe")
    for rod in room.get("rods", []):
        if rod["material"] not in known:
            raise vol.Invalid(f"a rod uses the material “{rod['material']}”, which the file does not describe")
    lights = room.get("lights", [])
    if len({light["id"] for light in lights}) != len(lights):
        raise vol.Invalid("two lights have the same id")
    if sum(light["kind"] == "curtain" for light in lights) > 1:
        raise vol.Invalid("a room can have one curtain")
    return room


ROOM = vol.All(
    _object({
        vol.Required("version"): vol.All(_number, ROOM_VERSION),
        vol.Optional("name"): _name,
        vol.Required("spaces"): vol.All([_object({vol.Required("at"): _place, vol.Required("size"): _size})], vol.Length(min=1, max=50)),
        vol.Optional("materials"): {str: _object({vol.Required("color"): _colour, vol.Optional("pattern"): vol.In(PATTERNS), vol.Optional("gloss"): _number, vol.Optional("scale"): _above_zero, vol.Optional("image"): _name, vol.Optional("covers"): _pair})},
        vol.Optional("boxes"): vol.All([_object({
            vol.Required("at"): _place, vol.Required("size"): _size, vol.Required("material"): str, vol.Optional("name"): _name, vol.Optional("turn"): _number,
            vol.Optional("faces"): _faces, vol.Optional("shape"): vol.In(SHAPES), vol.Optional("round"): _round, vol.Optional("puff"): _number, vol.Optional("lean"): _number,
        })], vol.Length(max=1000)),
        vol.Optional("lights"): vol.All([_light], vol.Length(max=60)),
        vol.Optional("drawings"): vol.All([_object({
            vol.Required("at"): _place, vol.Required("right"): _place, vol.Required("up"): _place, vol.Optional("color"): _colour, vol.Optional("width"): _above_zero,
            vol.Optional("pictures"): [_object({vol.Required("rect"): list, vol.Required("image"): _name})],
        })], vol.Length(max=100)),
        vol.Optional("rods"): vol.All([_object({vol.Required("from"): _place, vol.Required("to"): _place, vol.Required("material"): str, vol.Optional("width"): _above_zero})], vol.Length(max=300)),
        vol.Optional("images"): vol.All({_name: _image}, vol.Length(max=MAX_IMAGES)),
        vol.Optional("views"): vol.All([_object({
            vol.Required("eye"): _place, vol.Required("look"): _place, vol.Optional("id"): _name, vol.Optional("name"): _name, vol.Optional("up"): _place,
            vol.Optional("fov"): vol.All(_above_zero, vol.Range(max=170)), vol.Optional("outside"): bool,
        })], vol.Length(max=30)),
    }),
    _agrees,
)


def check(raw: Any, stored: dict[str, str] | None = None) -> dict[str, Any]:
    """A room file that the page can read. `stored`: the images it can use when it brings none. Raises ValueError with the place of the first mistake."""
    try:
        room = ROOM(raw)
    except vol.Invalid as err:
        first = err.errors[0] if isinstance(err, vol.MultipleInvalid) else err
        where = " → ".join(str(step + 1) if isinstance(step, int) else str(step) for step in first.path)
        raise ValueError(f"The room file cannot be saved{f': {where}' if where else ''}: {first.msg}.") from err
    images = room.get("images", stored or {})
    used = [m.get("image") for m in room.get("materials", {}).values()] + [p["image"] for d in room.get("drawings", []) for p in d.get("pictures", [])]
    for name in used:
        if name is not None and name not in images:
            raise ValueError(f"The room file cannot be saved: it uses the image “{name}”, which it does not have.")
    if len(json.dumps({k: v for k, v in room.items() if k != "images"})) > MAX_BYTES:
        raise ValueError(f"The room file cannot be saved: without its images it is larger than {MAX_BYTES // 1024} KB.")
    if len(json.dumps(room.get("images", {}))) > MAX_IMAGE_BYTES:
        raise ValueError(f"The room file cannot be saved: its images are larger than {MAX_IMAGE_BYTES // 1024**2} MB together.")
    return room


class Room:
    """The stored room file with its images, or None."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self._image_store: Store = Store(hass, STORE_VERSION, IMAGE_STORE_KEY)
        self._room: dict[str, Any] | None = None
        self._images: dict[str, str] = {}

    async def async_load(self) -> None:
        self._room = ((await self._store.async_load()) or {}).get("room")
        self._images = ((await self._image_store.async_load()) or {}).get("images", {})

    @property
    def file(self) -> dict[str, Any] | None:
        if self._room is None:
            return None
        return {**self._room, "images": self._images} if self._images else self._room

    async def save(self, raw: Any) -> None:
        """Store a room file. One without the key ``images`` keeps the stored images; an empty one removes them. Raises ValueError."""
        room = dict(check(raw, self._images))
        images = room.pop("images", None)
        if images is not None and images != self._images:
            await self._image_store.async_save({"images": images})
            self._images = images
        await self._store.async_save({"room": room})
        self._room = room
