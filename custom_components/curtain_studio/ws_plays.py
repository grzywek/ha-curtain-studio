"""Websocket API for songs that are played often: the playlist they go to and what the owner set for it (docs/adr/018)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .plays import SETTINGS, NotAdded, Plays
from .ws import _guard


def plays(hass: HomeAssistant) -> Plays:
    found = hass.data.get(DOMAIN, {}).get("plays")
    if found is None:
        raise ValueError("The counted plays are not loaded.")
    return found


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/plays"})
@websocket_api.async_response
@_guard
async def ws_plays(hass, connection, msg):
    return plays(hass).status()


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/plays/settings",
        **{vol.Optional(str(name)): rule for name, rule in SETTINGS.schema.items()},  # without defaults: only what changes
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_plays_settings(hass, connection, msg):
    await plays(hass).save_settings({k: v for k, v in msg.items() if k not in ("id", "type")})
    return plays(hass).status()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/plays/check", vol.Optional("now", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_plays_check(hass, connection, msg):
    """Look for new songs on the playlist: at once when the owner refreshes the list, else at most once a minute."""
    return await plays(hass).ask_for_choreographies(now=msg["now"])


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/plays/songs"})
@websocket_api.async_response
@_guard
async def ws_plays_songs(hass, connection, msg):
    """The songs on the playlist, each with its key in the list of choreographies."""
    return await plays(hass).listed()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/plays/add", vol.Required("media_player"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_plays_add(hass, connection, msg):
    """Put the song that plays now on the playlist."""
    try:
        return {"line": await plays(hass).add_playing(msg["media_player"])}
    except NotAdded as err:
        raise ValueError(f"{err} {err.action}") from err


PLAYS_WS = (ws_plays, ws_plays_settings, ws_plays_check, ws_plays_songs, ws_plays_add)
