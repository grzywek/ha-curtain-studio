"""Websocket API for the lighting mode of the home and the lamps of the room (docs/adr/033)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .light_test import LightTest
from .lighting import SETTINGS, Lighting, NeedsConfirmation
from .lights_file import SIGNAL_LIGHTING
from .tv import LEVELS, Television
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
        **{vol.Optional(name): vol.Any(int, float) for name in SETTINGS},
    }
)
@websocket_api.async_response
@_guard
async def ws_lighting_levels(hass, connection, msg):
    """Change settings of a mode, from 0 to 100 (docs/adr/034). `brightness` stands for all three kinds of light. Without `mode`, of the one that is on."""
    await lighting(hass).set_levels(msg.get("mode"), **{name: msg[name] for name in SETTINGS if name in msg})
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


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/lighting/hue/connect", vol.Required("bridge"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_lighting_hue_connect(hass, connection, msg):
    """Get a key from a Hue bridge whose button was just pressed, and play its lamps through its fast mode (hue.py)."""
    await lighting(hass).connect_hue(msg["bridge"])
    return lighting(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/lighting/hue/forget", vol.Required("bridge"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_lighting_hue_forget(hass, connection, msg):
    """Play a Hue bridge's lamps through Home Assistant again."""
    await lighting(hass).forget_hue(msg["bridge"])
    return lighting(hass).status()


def light_test(hass: HomeAssistant) -> LightTest:
    found = hass.data.get(DOMAIN, {}).get("light_test")
    if found is None:
        raise ValueError("The light test is not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/light_test"})
@websocket_api.async_response
@_guard
async def ws_light_test(hass, connection, msg):
    """Whether the light test plays, which lamp has its turn, and which speakers can play it (light_test.py)."""
    return light_test(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/light_test/start", vol.Optional("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_light_test_start(hass, connection, msg):
    """Play the light test on a speaker, over and over, until it is stopped."""
    await light_test(hass).start(msg.get("media_player"))
    return light_test(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/light_test/stop"})
@websocket_api.async_response
@_guard
async def ws_light_test_stop(hass, connection, msg):
    """End the light test and its music. The lamps go back to what they were before."""
    await light_test(hass).stop()
    return light_test(hass).status()


def television(hass: HomeAssistant) -> Television:
    found = lighting(hass).television
    if found is None:
        raise ValueError("The television is not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/lighting/elsewhere", vol.Required("lamps"): list})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_lighting_elsewhere(hass, connection, msg):
    """Save the lamps in other rooms that play along calmly (elsewhere.py)."""
    await lighting(hass).save_elsewhere(msg["lamps"])
    return lighting(hass).status()


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/television/set", vol.Optional("on"): bool, **{vol.Optional(kind): vol.Any(int, float) for kind in LEVELS}}
)
@websocket_api.async_response
@_guard
async def ws_television_set(hass, connection, msg):
    """Switch the light with the television on or off, or change how bright a kind of light gets with it, from 0 to 100 (tv.py)."""
    await television(hass).set(**{name: msg[name] for name in ("on", *LEVELS) if name in msg})
    return lighting(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/television/allow", vol.Required("address"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_television_allow(hass, connection, msg):
    """Let the projector at this address send its picture, in place of the one before."""
    await television(hass).allow(msg["address"])
    return lighting(hass).status()


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/ambience/set", vol.Optional("mood"): vol.Any(None, str), vol.Optional("brightness"): vol.Any(int, float)}
)
@websocket_api.async_response
@_guard
async def ws_ambience_set(hass, connection, msg):
    """Show a mood without music, or none with `mood: null`, or change how bright all moods are, from 0 to 100 (ambience.py)."""
    found = lighting(hass).ambience
    if found is None:
        raise ValueError("The ambience is not loaded.")
    if "brightness" in msg:
        await found.set_brightness(msg["brightness"])
    if "mood" in msg:
        await found.choose(msg["mood"])
    return lighting(hass).status()


LIGHTING_WS = (
    ws_ambience_set, ws_television_set, ws_television_allow,
    ws_lighting, ws_lighting_subscribe, ws_lighting_mode, ws_lighting_levels, ws_lighting_lamps, ws_lighting_elsewhere, ws_lighting_hue_connect, ws_lighting_hue_forget, ws_light_test, ws_light_test_start, ws_light_test_stop,
)
