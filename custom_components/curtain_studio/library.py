"""The shared library: saved items (any action, see sources.py) and playlists."""

from __future__ import annotations

import copy
import logging
from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HF_DOMAIN, MOVEMENTS, WIDTH
from .sources import thumbnail, validate_action
from .view import validate_place

_LOGGER = logging.getLogger(__name__)

SIGNAL_LIBRARY = f"{DOMAIN}_library"
MAX_ITEMS = 300
MAX_PLAYLISTS = 50
MAX_STEPS = 100
LIGHT_KEYS = ("picture", "animation")


def _name(value: Any) -> str:
    name = str(value or "").strip()
    if not 1 <= len(name) <= 80:
        raise ValueError("give it a name of 1-80 characters")
    return name


class Library:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store = Store(hass, 1, f"{DOMAIN}.library")
        self.data: dict[str, Any] = {"items": [], "playlists": []}

    async def async_load(self) -> None:
        stored = await self.store.async_load()
        if isinstance(stored, dict):
            self.data["items"] = [i for i in stored.get("items", []) if isinstance(i, dict) and "action" in i]
            self.data["playlists"] = [p for p in stored.get("playlists", []) if isinstance(p, dict)]

    async def _save(self) -> None:
        await self.store.async_save(self.data)
        self._notify()

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_LIBRARY)

    # ----------------------------------------------------------------- reading
    def item(self, item_id: str) -> dict[str, Any]:
        for item in self.data["items"]:
            if item["id"] == item_id or item["name"] == item_id:
                return item
        raise ValueError(f"library item {item_id!r} not found")

    def playlist(self, playlist_id: str) -> dict[str, Any]:
        for pl in self.data["playlists"]:
            if pl["id"] == playlist_id or pl["name"] == playlist_id:
                return pl
        raise ValueError(f"playlist {playlist_id!r} not found")

    def summary(self) -> dict[str, Any]:
        """Everything the page needs for its lists, without the heavy frame data."""
        items = []
        for item in self.data["items"]:
            action = item["action"]
            light = {k: v for k, v in action.items() if k not in ("frame", "frames", "durations")}
            if action.get("type") == "animation":
                light["frame_count"] = len(action.get("frames") or [])
            items.append({k: v for k, v in item.items() if k != "action"} | {"action": light})
        return {"items": items, "playlists": copy.deepcopy(self.data["playlists"])}

    # ----------------------------------------------------------------- writing
    async def save_item(
        self, name: Any, action: dict[str, Any], *, item_id: str | None = None, favorite: bool | None = None
    ) -> dict[str, Any]:
        action = copy.deepcopy(validate_action(self.hass, action))
        if action["type"] in ("off",):
            raise ValueError("'off' cannot be saved as an item")
        if action["type"] == "item":
            raise ValueError("an item cannot point to another item")
        now = dt_util.utcnow().isoformat()
        existing = None
        if item_id:
            existing = next((i for i in self.data["items"] if i["id"] == item_id), None)
            if existing is None:
                raise ValueError("the item to replace no longer exists")
        elif len(self.data["items"]) >= MAX_ITEMS:
            raise ValueError(f"the library holds at most {MAX_ITEMS} items")
        record = {
            "id": existing["id"] if existing else uuid4().hex[:12],
            "name": _name(name),
            "action": action,
            "favorite": bool(favorite if favorite is not None else (existing or {}).get("favorite", False)),
            "thumb": thumbnail(self.hass, action),
            "created": (existing or {}).get("created", now),
            "updated": now,
        }
        if existing:
            self.data["items"][self.data["items"].index(existing)] = record
        else:
            self.data["items"].append(record)
        await self._save()
        return record

    async def update_item(self, item_id: str, *, name: Any = None, favorite: bool | None = None) -> None:
        item = self.item(item_id)
        if name is not None:
            item["name"] = _name(name)
        if favorite is not None:
            item["favorite"] = bool(favorite)
        item["updated"] = dt_util.utcnow().isoformat()
        await self._save()

    async def delete_item(self, item_id: str) -> None:
        item = self.item(item_id)
        self.data["items"].remove(item)
        for pl in self.data["playlists"]:
            pl["steps"] = [s for s in pl["steps"] if s["item"] != item["id"]]
        await self._save()

    async def save_playlist(
        self, name: Any, steps: Any, *, loop: bool = True, shuffle: bool = False, playlist_id: str | None = None
    ) -> dict[str, Any]:
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
            raise ValueError(f"a playlist needs 1-{MAX_STEPS} steps")
        clean = []
        for step in steps:
            item = self.item(str(step.get("item", "")))
            if item["action"].get("type") == "playlist":
                raise ValueError("a playlist cannot contain another playlist")
            seconds = float(step.get("seconds", 30))
            if not 3 <= seconds <= 86400:
                raise ValueError("each step plays 3 s to 24 h")
            record = {"item": item["id"], "seconds": seconds}
            # Its own size, position and mirror on the curtain's visible area (docs/adr/009).
            if place := validate_place(step.get("place")):
                record["place"] = place
            clean.append(record)
        existing = None
        if playlist_id:
            existing = next((p for p in self.data["playlists"] if p["id"] == playlist_id), None)
            if existing is None:
                raise ValueError("the playlist to replace no longer exists")
        elif len(self.data["playlists"]) >= MAX_PLAYLISTS:
            raise ValueError(f"at most {MAX_PLAYLISTS} playlists")
        record = {
            "id": existing["id"] if existing else uuid4().hex[:12],
            "name": _name(name),
            "steps": clean,
            "loop": bool(loop),
            "shuffle": bool(shuffle),
        }
        if existing:
            self.data["playlists"][self.data["playlists"].index(existing)] = record
        else:
            self.data["playlists"].append(record)
        await self._save()
        return record

    async def duplicate_playlist(self, playlist_id: str, *, name: Any = None) -> dict[str, Any]:
        """A copy of a playlist with every step, under `name` or "<name> (copy)"."""
        source = self.playlist(playlist_id)
        if len(self.data["playlists"]) >= MAX_PLAYLISTS:
            raise ValueError(f"at most {MAX_PLAYLISTS} playlists")
        if name is None or not str(name).strip():
            taken = {p["name"] for p in self.data["playlists"]}
            n = 1
            while True:
                suffix = " (copy)" if n == 1 else f" (copy {n})"
                name = source["name"][: 80 - len(suffix)] + suffix
                if name not in taken:
                    break
                n += 1
        record = copy.deepcopy(source) | {"id": uuid4().hex[:12], "name": _name(name)}
        self.data["playlists"].append(record)
        await self._save()
        return record

    async def delete_playlist(self, playlist_id: str) -> None:
        self.data["playlists"].remove(self.playlist(playlist_id))
        await self._save()

    async def import_hello_fairy(self) -> int:
        """Copy the Hello Fairy studio's single-curtain designs into the library."""
        stored = await Store(self.hass, 1, f"{HF_DOMAIN}.studio_library").async_load()
        designs = (stored or {}).get("designs") or []
        have = {(i["name"], i["action"].get("type")) for i in self.data["items"]}
        added = 0
        for record in designs:
            design = record.get("design") or {}
            if design.get("width") != WIDTH or not design.get("frames"):
                continue
            settings = design.get("settings") or {}
            movement = settings.get("movement") if settings.get("movement") in MOVEMENTS else "still"
            frames = design["frames"]
            if design.get("kind") == "animation" and len(frames) > 1:
                action = {"type": "animation", "frames": frames, "durations": [1000] * len(frames), "loops": 0}
            else:
                action = {"type": "picture", "frame": frames[0], "movement": movement, "speed": settings.get("speed", 40)}
            name = str(record.get("name") or "Hello Fairy design")[:80]
            if (name, action["type"]) in have:
                continue
            try:
                await self.save_item(name, action)
                added += 1
            except ValueError as err:
                _LOGGER.debug("skipped Hello Fairy design %s: %s", name, err)
        return added
