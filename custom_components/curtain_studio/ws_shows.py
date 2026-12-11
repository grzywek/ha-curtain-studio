"""Websocket API for shows (the Shows tab of phase 4 builds on it) and the Brightness test."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .ble import CurtainLinkError
from .const import DOMAIN
from .showmodel import normalize_show
from .ws import _guard


def _store(hass: HomeAssistant):
    return hass.data[DOMAIN]["shows"]


def _manager(hass: HomeAssistant):
    return hass.data[DOMAIN]["show_manager"]


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows"})
@websocket_api.async_response
@_guard
async def ws_shows(hass, connection, msg):
    return {"shows": _store(hass).summary(), "running": _manager(hass).status()}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/get", vol.Required("id"): str})
@websocket_api.async_response
@_guard
async def ws_show_get(hass, connection, msg):
    return _store(hass).show(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/save", vol.Required("show"): dict})
@websocket_api.async_response
@_guard
async def ws_show_save(hass, connection, msg):
    show = await _store(hass).save_show(msg["show"])
    return {"show": show, "issues": await _manager(hass).check(show)}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/delete", vol.Required("id"): str})
@websocket_api.async_response
@_guard
async def ws_show_delete(hass, connection, msg):
    await _store(hass).delete_show(msg["id"])
    return {}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/shows/check", vol.Exclusive("id", "what"): str, vol.Exclusive("show", "what"): dict}
)
@websocket_api.async_response
@_guard
async def ws_show_check(hass, connection, msg):
    """The budget checker's issues, for a stored show or a draft that is not saved yet."""
    if "show" in msg:
        show = normalize_show(hass, msg["show"])
    elif "id" in msg:
        show = _store(hass).show(msg["id"])
    else:
        raise ValueError("give id or show")
    return {"issues": await _manager(hass).check(show)}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/status"})
@websocket_api.async_response
@_guard
async def ws_show_status(hass, connection, msg):
    return {"running": _manager(hass).status()}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/settings"})
@websocket_api.async_response
@_guard
async def ws_show_settings(hass, connection, msg):
    """Offsets and fixture settings, plus the lights and players they can be set for."""
    return {**_store(hass).settings(), "available": _manager(hass).candidates()}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/shows/settings/save",
        vol.Optional("players", default=dict): dict,
        vol.Optional("fixtures", default=dict): dict,
    }
)
@websocket_api.async_response
@_guard
async def ws_show_settings_save(hass, connection, msg):
    return await _store(hass).save_settings({"players": msg["players"], "fixtures": msg["fixtures"]})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/shows/light_test",
        vol.Required("entity_id"): str,
        vol.Optional("seconds", default=5.0): vol.All(vol.Coerce(float), vol.Range(1, 20)),
    }
)
@websocket_api.async_response
@_guard
async def ws_light_test(hass, connection, msg):
    """Flash a light at its accent rate (within its budget and flash cap), then put it back."""
    try:
        return await _manager(hass).flash_test(msg["entity_id"], msg["seconds"])
    except ServiceValidationError:
        raise
    except HomeAssistantError as err:
        raise ValueError(str(err)) from err


# ------------------------------------------------------------- brightness test
@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/brightness_test",
        vol.Optional("curtain"): str,
        vol.Optional("level"): vol.All(int, vol.Range(1, 100)),
    }
)
@websocket_api.async_response
@_guard
async def ws_brightness_test(hass, connection, msg):
    """Hardware check 3: one D0 packet with another brightness for the shown picture, no upload."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg.get("curtain"))
    level = msg.get("level")
    if level is None:
        current = engine.brightness
        level = 15 if current > 40 else 100
    try:
        result = await engine.probe_brightness(level)
    except CurtainLinkError as err:
        raise ValueError(f"The curtain did not take the packet: {err}") from err
    return {"curtain": engine.address, **result}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/brightness_test/answer",
        vol.Optional("curtain"): str,
        vol.Required("works"): bool,
        vol.Optional("flicker", default=False): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_brightness_answer(hass, connection, msg):
    """The owner's answer: did the curtain change brightness? Then the old brightness goes back."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg.get("curtain"))
    entry = await _store(hass).record_brightness_test(engine.address, works=msg["works"], flicker=msg["flicker"])
    try:
        await engine.end_brightness_probe()
    except CurtainLinkError as err:
        raise ValueError(f"Answer saved, but the old brightness did not go back: {err}") from err
    return {"curtain": engine.address, **entry}


SHOW_WS = (
    ws_shows,
    ws_show_get,
    ws_show_save,
    ws_show_delete,
    ws_show_check,
    ws_show_status,
    ws_show_settings,
    ws_show_settings_save,
    ws_light_test,
    ws_brightness_test,
    ws_brightness_answer,
)
