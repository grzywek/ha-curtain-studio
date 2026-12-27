"""Websocket API for choreographies: the panel's list of songs, what plays with each, and the pictures for a preview (docs/adr/016 and 017)."""

from __future__ import annotations

import base64
import zlib
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .choreography import FPS, MAX_NOTE, PICTURE_BYTES, Choreographies, song_key
from .clock import Track
from .color import ON_SCREEN
from .const import DOMAIN
from .live_drawing import live_on
from .ma import MusicAssistantMissing, fetch_song
from .ws import _guard

MAX_PICTURES = 450  # in one answer: half a minute of a song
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
    choreography = f"{msg['song_key']}:{msg['universal_id']}" if "universal_id" in msg else msg["song_key"]
    pictures = await store.pictures(choreography)
    part = pictures[msg["start"] * PICTURE_BYTES : (msg["start"] + msg["count"]) * PICTURE_BYTES]
    data = await hass.async_add_executor_job(lambda: base64.b64encode(zlib.compress(part.translate(ON_SCREEN), 1)).decode())
    return {
        "start": msg["start"], "count": len(part) // PICTURE_BYTES, "total": len(pictures) // PICTURE_BYTES, "fps": FPS,
        "strongest": store.strongest(choreography), "pictures": data,
    }


CHOREOGRAPHY_WS = (
    ws_choreographies, ws_request, ws_cancel, ws_switch, ws_delete, ws_pick, ws_universal_switch, ws_pictures,
)
