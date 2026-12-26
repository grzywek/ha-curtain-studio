"""Websocket API for songs' own choreographies: the panel's list of songs and what the owner can do with each (docs/adr/016)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .choreography import MAX_NOTE, Choreographies
from .const import DOMAIN
from .ma import MusicAssistantMissing, fetch_song
from .ws import _guard


def choreographies(hass: HomeAssistant) -> Choreographies:
    found = hass.data.get(DOMAIN, {}).get("choreographies")
    if found is None:
        raise ValueError("The choreographies are not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/choreographies"})
@websocket_api.async_response
@_guard
async def ws_choreographies(hass, connection, msg):
    store = choreographies(hass)
    await store.prune()
    return {"songs": store.status()}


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
        try:
            song = (await fetch_song(hass, msg["media_player"]))["song"]
        except MusicAssistantMissing as err:
            raise ValueError(str(err)) from err
        key = await store.request(song, msg["note"])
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


CHOREOGRAPHY_WS = (ws_choreographies, ws_request, ws_cancel, ws_switch)
