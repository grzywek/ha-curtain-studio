"""Websocket API for choreographies: the panel's list of songs, what plays with each, and the pictures for a preview (docs/adr/016 and 017)."""

from __future__ import annotations

import base64
import zlib
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .choreography import FPS, MAX_NOTE, OWN, PICTURE_BYTES, SCENE, Choreographies, ChoreographyError, song_key
from .clock import Track
from .color import ON_SCREEN
from .const import DOMAIN
from .live_drawing import Drawing, live_on
from .ma import MusicAssistantMissing, fetch_song
from .ws import _guard

MAX_PICTURES = 450  # in one answer: half a minute of a song
LIGHT_PIECE_BYTES = 1_048_576  # of a lights file in one answer: whole ones have up to 12 MB
PLAYS = ("playing", "paused", "buffering")


def choreographies(hass: HomeAssistant) -> Choreographies:
    found = hass.data.get(DOMAIN, {}).get("choreographies")
    if found is None:
        raise ValueError("The choreographies are not loaded.")
    return found


def playing(hass: HomeAssistant, player: str) -> dict[str, Any] | None:
    """The song that a player plays, what the owner chose for it, and what shows now (``now``, None if that is no choreography)."""
    state = hass.states.get(player)
    track = Track.from_state(state)
    if state is None or state.state not in PLAYS or track is None or not track.title:
        return None
    auto = hass.data[DOMAIN].get("auto_shows")
    status = auto.snapshot().get(player) if auto is not None else None
    running = hass.data[DOMAIN]["show_manager"].running_on(player) if "show_manager" in hass.data[DOMAIN] else []
    song = choreographies(hass).of_track(track)
    live, ears = live_on(running), hass.data[DOMAIN].get("live_beats")
    # What the player's listener can draw while the song plays needs no analysis (docs/adr/025).
    able = ears.players[player].draws if ears is not None and ears.has(player) else []
    song["unavailable"] = {pick: why for pick, why in song["unavailable"].items() if pick not in able or not choreographies(hass).universal[pick]["on"]}
    if song["pick"] not in song["unavailable"]:
        song["why"] = ""
    return {
        **song, "now": (auto.shows(player) if auto is not None else None) or (live.universal if live is not None else None),
        "auto": status is not None, "wired": auto is not None and auto.by_wire(player), "state": (status or {}).get("state"), "line": (status or {}).get("line"),
        "details": (status or {}).get("details") or [], "beat_note": next((r.beat_note for r in running if r.beat_note), None),
    }


def _why(hass: HomeAssistant, song: dict[str, Any], drawn: Drawing | None) -> str:
    """Why this plays with the song and nothing else, in a sentence."""
    if not song["auto"]:
        return ""
    if song["state"] == "show":
        return "Your saved show for this song plays instead."
    if not song["wired"]:
        return "Only curtains connected by wire can show choreographies, and there is none here."
    store, picked = choreographies(hass), song["pick"] if not song["why"] else None
    if song["now"] == OWN:
        return "It was made for this song."
    if song["now"] is not None:
        return "You chose it for this song." if picked == song["now"] else (
            f"Picked automatically from the {sum(u['on'] for u in store.universal.values())} default choreographies that are on. This song always gets the same one.")
    if picked == SCENE:
        return "You chose the scene for this song."
    if drawn is not None and drawn.ended is None and not drawn.came:
        return f"“{drawn.name}” is being drawn. Until it is ready, the curtain stays dark or shows a scene."
    if drawn is not None and drawn.note:
        return f"“{drawn.name}” could not be drawn while the song plays: {drawn.note}"
    if not any(u["on"] for u in store.universal.values()):
        return "All default choreographies are off."
    ears = hass.data[DOMAIN].get("live_beats")
    if ears is None or not ears.players:
        return "This song has not been analysed yet, and no listener is set up that could draw a choreography while it plays (Settings → Sync with the music)."
    return "Nothing has been drawn for this song yet."


def _named(msg: dict[str, Any]) -> str:
    """The choreography that a command names: a universal one's drawing for the song, or the song's own."""
    return f"{msg['song_key']}:{msg['universal_id']}" if "universal_id" in msg else msg["song_key"]


async def _known(hass: HomeAssistant, key: str) -> dict[str, Any] | None:
    """What the analysis of a song found, for the page Playing: tempo, key and parts."""
    dossier = await hass.data[DOMAIN]["dossiers"].async_get(key) if "dossiers" in hass.data[DOMAIN] else None
    if dossier is None:
        return None
    paces = sorted(p["bpm"] for p in dossier["tempo"]["bpm"])
    return {
        "bpm": round(paces[len(paces) // 2]) if paces else None, "key": (dossier.get("harmony") or {}).get("key"), "beats": len(dossier["tempo"]["beats"]),
        "sections": [{k: s[k] for k in ("start", "end", "label")} for s in dossier["sections"]],
    }


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/playing", vol.Required("media_player"): str, vol.Optional("known"): str})
@websocket_api.async_response
@_guard
async def ws_playing(hass, connection, msg):
    """The song that plays, what is known about it so far, and what its choreography makes of that (docs/adr/026).

    ``known`` is the key of a song whose analysis the page has already. ``story`` is the diary: from the drawing that runs (``live``) or from the
    file of a song that was drawn before (``file``)."""
    song = playing(hass, msg["media_player"])
    if song is None:
        return {"playing": None}
    store, ears = choreographies(hass), hass.data[DOMAIN].get("live_beats")
    running = hass.data[DOMAIN]["show_manager"].running_on(msg["media_player"]) if "show_manager" in hass.data[DOMAIN] else []
    drawn = next((r.live for r in running if r.live is not None), None)
    story, now = None, song["now"]
    if now is not None and drawn is not None and drawn.universal == now and drawn.report is not None:
        story = {"from": "live", **drawn.report}
    elif now not in (None, OWN) and song["key"] is not None:
        try:
            said = await store.diary(f"{song['key']}:{now}")
        except ChoreographyError:
            said = None
        story = {"from": "file", **said} if said is not None else None
    settings = hass.data[DOMAIN]["shows"].settings() if "shows" in hass.data[DOMAIN] else {}
    clock = next((r.clock for r in running), None)
    return {
        "playing": {**song, "reason": _why(hass, song, drawn)}, "story": story, "cover": drawn.colours if drawn is not None else None,
        "colours": settings.get("scene_colours", "own"), "listener": ears.status(msg["media_player"]) if ears is not None else None,
        "at": round(clock.position(), 1) if clock is not None and clock.playing else None,
        "analysis": await _known(hass, song["key"]) if song["key"] is not None and song["key"] != msg.get("known") else None,
    }


async def _playing_song(hass: HomeAssistant, player: str) -> dict[str, Any]:
    """The song a player plays, from Music Assistant. A choreography that was sent by hand for it takes on its URIs."""
    try:
        song = (await fetch_song(hass, player))["song"]
    except MusicAssistantMissing as err:
        raise ValueError(str(err)) from err
    track = Track.from_state(hass.states.get(player))
    if track is not None and (track.source or track.content_id in song["uris"]):
        await choreographies(hass).adopt(track, song["uris"])
    return song


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/choreographies", vol.Optional("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_choreographies(hass, connection, msg):
    store = choreographies(hass)
    await store.prune()
    return {
        "songs": store.status(), "universal": store.universal_status(),
        "playing": playing(hass, msg["media_player"]) if msg.get("media_player") else None,
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/choreographies/request",
        # A song from the list, or what a media player plays now.
        vol.Exclusive("song_key", "song"): str,
        vol.Exclusive("media_player", "song"): str,
        vol.Optional("note", default=""): vol.All(str, vol.Length(max=MAX_NOTE)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_request(hass, connection, msg):
    store = choreographies(hass)
    if "song_key" in msg:
        key = await store.request_again(msg["song_key"], msg["note"])
    elif "media_player" in msg:
        key = await store.request(await _playing_song(hass, msg["media_player"]), msg["note"])
    else:
        raise ValueError("Say which song: song_key or media_player.")
    return {"key": key, "line": store.line(key)}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/choreographies/cancel", vol.Required("song_key"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_cancel(hass, connection, msg):
    await choreographies(hass).cancel(msg["song_key"])
    return {}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/choreographies/switch", vol.Required("song_key"): str, vol.Required("on"): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_switch(hass, connection, msg):
    await choreographies(hass).switch(msg["song_key"], msg["on"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/choreographies/delete", vol.Required("song_key"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete(hass, connection, msg):
    await choreographies(hass).delete(msg["song_key"])
    return {}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/choreographies/pick",
        # A song from the list, or what a media player plays now.
        vol.Exclusive("song_key", "song"): str,
        vol.Exclusive("media_player", "song"): str,
        vol.Required("pick"): vol.Any(None, str),  # None: Automatic; "own", "scene" or the id of a universal choreography
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_pick(hass, connection, msg):
    store = choreographies(hass)
    song = None
    if "song_key" in msg:
        key = msg["song_key"]
    elif "media_player" in msg:
        now = playing(hass, msg["media_player"])
        if now is None:
            raise ValueError("This player plays no song.")
        key = now["key"]
        if key is None:
            song = await _playing_song(hass, msg["media_player"])
            key = song_key(song)
    else:
        raise ValueError("Say which song: song_key or media_player.")
    await store.pick(key, msg["pick"], song)
    choice = store.choice(key)
    return {"key": key, "pick": choice.pick, "plays": choice.plays, "why": choice.why}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/choreographies/universal/switch", vol.Required("universal_id"): str, vol.Required("on"): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_universal_switch(hass, connection, msg):
    await choreographies(hass).universal_switch(msg["universal_id"], msg["on"])
    return {}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/choreographies/pictures",
        vol.Required("song_key"): str,
        vol.Optional("universal_id"): str,
        vol.Required("start"): vol.All(int, vol.Range(min=0)),
        vol.Required("count"): vol.All(int, vol.Range(min=1, max=MAX_PICTURES)),
    }
)
@websocket_api.async_response
@_guard
async def ws_pictures(hass, connection, msg):
    """Some of a choreography's pictures for the panel's player: red, green and blue as a screen shows them, packed with zlib, as base64."""
    store = choreographies(hass)
    choreography = _named(msg)
    pictures = await store.pictures(choreography)
    part = pictures[msg["start"] * PICTURE_BYTES : (msg["start"] + msg["count"]) * PICTURE_BYTES]
    data = await hass.async_add_executor_job(lambda: base64.b64encode(zlib.compress(part.translate(ON_SCREEN), 1)).decode())
    return {
        "start": msg["start"], "count": len(part) // PICTURE_BYTES, "total": len(pictures) // PICTURE_BYTES, "fps": FPS,
        "strongest": store.strongest(choreography), "pictures": data,
    }


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/choreographies/beats", vol.Required("song_key"): str, vol.Optional("universal_id"): str}
)
@websocket_api.async_response
@_guard
async def ws_beats(hass, connection, msg):
    """The song's beats as a choreography's file has them, for the preview of the room (docs/adr/029): ``times`` in seconds, ``bars`` as numbers of beats."""
    return await choreographies(hass).beats(_named(msg))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/choreographies/lights", vol.Required("song_key"): str, vol.Optional("universal_id"): str,
        vol.Required("start"): vol.All(int, vol.Range(min=0)),
    }
)
@websocket_api.async_response
@_guard
async def ws_lights(hass, connection, msg):
    """A piece of a choreography's lights file (docs/lights-format.md) for the preview of the room, from byte ``start`` on, as base64."""
    data = await choreographies(hass).lights.file(_named(msg))
    piece = data[msg["start"] : msg["start"] + LIGHT_PIECE_BYTES]
    return {"start": msg["start"], "piece": LIGHT_PIECE_BYTES, "total": len(data), "data": base64.b64encode(piece).decode()}


CHOREOGRAPHY_WS = (
    ws_choreographies, ws_playing, ws_request, ws_cancel, ws_switch, ws_delete, ws_pick, ws_universal_switch, ws_pictures, ws_beats, ws_lights,
)
