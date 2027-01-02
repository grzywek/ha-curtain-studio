"""What a curtain shows now, in words for a page in Home Assistant: whose choreography it is, for which song, and what the room's lamps do.

The state of the sensor "Now showing" is one name, such as "Own choreography: Paper Boats". On 2026-12-31, the owner wanted to see on his phone which show plays
and whether it was made for the song. `showing` gives that as attributes, so that a page can say it in its own language."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

from .ambience import ITEM as MOOD_ITEM
from .const import DOMAIN
from .cover import COVER_LABEL
from .lights_file import LightsFile
from .tv import ITEM as TV_ITEM

if TYPE_CHECKING:
    from .player import CurtainEngine
    from .runner import ShowRunner

OWN, DEFAULT, SCENE, COLOURS, FALLBACK = "own", "default", "scene", "colours", "fallback"
SAVED, DRAFT, TEST, TELEVISION, AMBIENCE = "saved_show", "draft", "light_test", "television", "ambience"


def showing(hass: HomeAssistant, engine: CurtainEngine) -> dict[str, Any]:
    """`kind`: one of the above, or None for everything that is no show. `choreography`: the name of a default choreography, or of the ambience's mood. `room_light`: "designed"
    for this song, or "live", made from the curtain's pictures."""
    home = hass.data.get(DOMAIN, {})
    nothing = {"kind": None, "choreography": None, "title": None, "artist": None, "room_light": None}
    if engine.status.get("item") == TV_ITEM and engine.status.get("state") == "playing":
        return {**nothing, "kind": TELEVISION}
    if (item := str(engine.status.get("item") or "")).startswith(MOOD_ITEM) and engine.status.get("state") == "playing":
        return {**nothing, "kind": AMBIENCE, "choreography": item.removeprefix(MOOD_ITEM)}
    manager = home.get("show_manager")
    if manager is None:
        return nothing
    runner = next((r for r in manager.runners.values() if not r.done and any(w.fixture.id == engine.address for w in r.workers)), None)
    if runner is None:
        return nothing
    kind, name = _picture(hass, engine, runner)
    track, lighting = runner.clock.track, home.get("lighting")
    light = None
    if lighting is not None and lighting.runner is runner and lighting.room.file is not None:
        light = "designed" if isinstance(lighting.room.file, LightsFile) else "live"
    return {
        "kind": kind, "choreography": name, "title": track.title if track is not None else None, "artist": track.artist if track is not None else None,
        "room_light": light,
    }


def _picture(hass: HomeAssistant, engine: CurtainEngine, runner: ShowRunner) -> tuple[str, str | None]:
    from .runner import LIGHT_TEST  # noqa: PLC0415

    if runner.trigger == LIGHT_TEST:
        return TEST, None
    if runner.live is not None and runner.live.came and runner.live.ended is None:
        return DEFAULT, runner.live.name
    worker = next(w for w in runner.workers if w.fixture.id == engine.address)
    looks = [cue["look"] for cue in worker.cues]
    if looks and all(look.get("type") == "choreography" for look in looks):
        name = hass.data[DOMAIN]["choreographies"].name(looks[-1]["id"]) if "choreographies" in hass.data[DOMAIN] else ""
        return (DEFAULT, name) if name else (OWN, None)
    if runner.trigger != "auto" or runner.show.get("id") in _saved(hass):  # a saved show for a song also begins by itself
        return SAVED, runner.show.get("name")
    if looks and all(look.get("type") == "prelude" for look in looks):
        return SCENE, None
    origin = runner.show.get("origin") or {}
    return (COLOURS if origin.get("label") == COVER_LABEL else FALLBACK if origin.get("kind") == "fallback" else DRAFT), None


def _saved(hass: HomeAssistant) -> set[str]:
    store = hass.data[DOMAIN].get("shows")
    return {show["id"] for show in store.data["shows"]} if store is not None else set()
