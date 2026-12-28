"""Websocket API for the panel's tab Room: the room file of the 3D preview (docs/adr/029)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .room import Room
from .ws import _guard


def room(hass: HomeAssistant) -> Room:
    found = hass.data.get(DOMAIN, {}).get("room")
    if found is None:
        raise ValueError("The room is not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/room"})
@websocket_api.async_response
@_guard
async def ws_room(hass, connection, msg):
    return {"room": room(hass).file}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/room/save", vol.Required("room"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_room_save(hass, connection, msg):
    await room(hass).save(msg["room"])
    return {}


ROOM_WS = (ws_room, ws_room_save)
