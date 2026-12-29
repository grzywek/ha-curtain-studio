"""Websocket API for the lighting mode of the home and the lamps of the room (docs/adr/033)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .lighting import Lighting, NeedsConfirmation
from .lights_file import SIGNAL_LIGHTING
from .ws import _guard


def lighting(hass: HomeAssistant) -> Lighting:
    found = hass.data.get(DOMAIN, {}).get("lighting")
    if found is None:
        raise ValueError("The lighting mode is not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/lighting"})
@websocket_api.async_response
@_guard
async def ws_lighting(hass, connection, msg):
    """The mode, and the lamps with what each of them does now."""
    return lighting(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/lighting/subscribe"})
@callback
def ws_lighting_subscribe(hass, connection, msg) -> None:
    """The same with every change, so that all open pages show the mode that somebody else has chosen."""

    @callback
    def push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], lighting(hass).status()))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_LIGHTING, push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/lighting/mode", vol.Required("mode"): str, vol.Optional("accept_warning", default=False): bool}
)
@websocket_api.async_response
async def ws_lighting_mode(hass, connection, msg) -> None:
    """Change the mode everywhere. The first party is refused with the code `warning` and the text to show, until it comes with `accept_warning`."""
    try:
        await lighting(hass).set_mode(msg["mode"], accept_warning=msg["accept_warning"])
    except NeedsConfirmation as err:
        connection.send_error(msg["id"], "warning", str(err))
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
    else:
        connection.send_result(msg["id"], lighting(hass).status())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/lighting/levels", vol.Optional("mode"): str,
        vol.Optional("brightness"): vol.Any(int, float), vol.Optional("darkness"): vol.Any(int, float),
    }
)
@websocket_api.async_response
@_guard
async def ws_lighting_levels(hass, connection, msg):
    """Change the settings Brightness and Darkness, from 0 to 100, of a mode. Without `mode`, of the one that is on (docs/adr/034)."""
    await lighting(hass).set_levels(msg.get("mode"), brightness=msg.get("brightness"), darkness=msg.get("darkness"))
    return lighting(hass).status()


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/lighting/lamps", vol.Required("lamps"): list, vol.Optional("curtain", default=None): vol.Any(None, str)}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_lighting_lamps(hass, connection, msg):
    """Save the lamps of the room. `curtain`: the address of the curtain that hangs there."""
    await lighting(hass).save_lamps(msg["lamps"], msg["curtain"])
    return lighting(hass).status()


LIGHTING_WS = (ws_lighting, ws_lighting_subscribe, ws_lighting_mode, ws_lighting_levels, ws_lighting_lamps)
