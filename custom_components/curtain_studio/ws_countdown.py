"""Websocket commands of the countdown to the New Year (countdown.py), for its card on a dashboard (frontend/countdown_card.js)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .countdown import SIGNAL_COUNTDOWN, TESTS, Countdown
from .countdown_sound import VOLUMES
from .ws import _guard


def countdown(hass: HomeAssistant) -> Countdown:
    found = hass.data.get(DOMAIN, {}).get("countdown")
    if found is None:
        raise ValueError("The countdown is not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/countdown"})
@websocket_api.async_response
@_guard
async def ws_countdown(hass, connection, msg):
    """Whether it is on, how long it is to midnight, and by which clock it counts."""
    return countdown(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/countdown/subscribe"})
@callback
def ws_countdown_subscribe(hass, connection, msg):
    """The same whenever it changes. The card counts by itself in between."""

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], countdown(hass).status()))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_COUNTDOWN, send)
    connection.send_result(msg["id"])
    send()


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/countdown/set", vol.Optional("on"): bool, vol.Optional("by_itself"): bool, vol.Optional("half_hours"): bool,
        vol.Optional("lights"): [str], vol.Optional("always"): [str], **{vol.Exclusive(name, "clock"): vol.Any(int, float) for name in ("late", "move", "minute_at")},
    }
)
@websocket_api.async_response
@_guard
async def ws_countdown_set(hass, connection, msg):
    """Switch it on or off, by hand or by itself, name other lights that get dimmer with it (`lights`) and curtains on Bluetooth that show it all the time (`always`), or set its clock: `late` is how late the television is in seconds, `move` adds to that,
    and `minute_at` is when the television's clock reached a whole minute (seconds since 1970)."""
    await countdown(hass).set(**{name: msg[name] for name in ("on", "by_itself", "half_hours", "lights", "always", "late", "move", "minute_at") if name in msg})
    return countdown(hass).status()


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/countdown/ticks", vol.Optional("on"): bool, vol.Optional("media_player"): str,
        vol.Optional("volumes"): {vol.In(VOLUMES): vol.All(vol.Any(int, float), vol.Range(0, 100))}, vol.Optional("move"): vol.Any(int, float),
    }
)
@websocket_api.async_response
@_guard
async def ws_countdown_ticks(hass, connection, msg):
    """The ticking: whether it plays, on which speaker of Music Assistant, how loud each of its sounds is, and so many seconds later."""
    await countdown(hass).set_ticks(on=msg.get("on"), player=msg.get("media_player"), volumes=msg.get("volumes"), move=msg.get("move"))
    return countdown(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/countdown/test", vol.Optional("what", default=None): vol.Any(None, vol.In(TESTS))})
@websocket_api.async_response
@_guard
async def ws_countdown_test(hass, connection, msg):
    """Play a part of the countdown now, with all lights and the sound. Without `what`, stop that."""
    await countdown(hass).test(msg["what"])
    return countdown(hass).status()


COUNTDOWN_WS = (ws_countdown, ws_countdown_subscribe, ws_countdown_set, ws_countdown_ticks, ws_countdown_test)
