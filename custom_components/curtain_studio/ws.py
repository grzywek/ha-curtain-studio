"""Websocket API for the page: effects, gallery, library, playlists, schedule."""

from __future__ import annotations

from datetime import timedelta
from functools import wraps

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .effects import PALETTES, effect_list, make_effect, preview_frames
from .gallery import CATEGORIES, gallery_list
from .library import SIGNAL_LIBRARY
from .player import REST_MOST_MIN
from .scheduler import SIGNAL_SCHEDULE
from .sources import preview_action, thumbnail, validate_action


def _guard(func):
    """Turn ValueError/ServiceValidationError into a websocket error message."""

    @wraps(func)
    async def wrapper(hass: HomeAssistant, connection, msg) -> None:
        try:
            result = await func(hass, connection, msg)
        except (ValueError, ServiceValidationError, KeyError) as err:
            connection.send_error(msg["id"], "invalid", str(err).strip("'\""))
            return
        connection.send_result(msg["id"], result)

    return wrapper


def _lib(hass):
    return hass.data[DOMAIN]["library"]


def _sched(hass):
    return hass.data[DOMAIN]["scheduler"]


# --------------------------------------------------------------- catalogue
@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/catalogue"})
@websocket_api.async_response
@_guard
async def ws_catalogue(hass, connection, msg):
    return {"effects": effect_list(), "gallery": gallery_list(), "categories": CATEGORIES, "palettes": PALETTES}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/effect_preview",
        vol.Required("effect"): str,
        vol.Optional("params", default=dict): dict,
        vol.Optional("frames", default=36): vol.All(int, vol.Range(1, 120)),
    }
)
@websocket_api.async_response
@_guard
async def ws_effect_preview(hass, connection, msg):
    effect = make_effect(msg["effect"], msg["params"], seed=11)
    return {"frames": preview_frames(effect, msg["frames"]), "kind": effect.kind, "movement": effect.movement}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/thumbnail", vol.Required("action"): dict}
)
@websocket_api.async_response
@_guard
async def ws_thumbnail(hass, connection, msg):
    validate_action(hass, msg["action"])
    return {"frame": thumbnail(hass, msg["action"])}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/preview_action",
        vol.Required("action"): dict,
        vol.Optional("frames", default=60): vol.All(int, vol.Range(1, 200)),
        # With a curtain the frames are what its LEDs would get: its visible area and mirror (docs/adr/009),
        # with `place` (a playlist step's) over the action's own placement.
        vol.Optional("curtain"): vol.Any(str, None),
        vol.Optional("place"): vol.Any(dict, None),
    }
)
@websocket_api.async_response
@_guard
async def ws_preview_action(hass, connection, msg):
    view = rgb = None
    if msg.get("curtain"):
        from . import resolve_engine  # noqa: PLC0415

        engine = resolve_engine(hass, msg["curtain"])
        view, rgb = engine.view, engine.board()
    return await preview_action(hass, msg["action"], msg["frames"], view=view, place=msg.get("place"), rgb=rgb)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/curtain_view/save",
        vol.Required("curtain"): str,
        vol.Required("view"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_curtain_view_save(hass, connection, msg):
    """One curtain's visible area, mirror and picture size (docs/adr/009)."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg["curtain"])
    view = await engine.set_view(msg["view"])
    return {"curtain": engine.address, "view": view.as_dict()}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/curtain_rest/save",
        vol.Required("curtain"): str,
        vol.Required("minutes"): vol.All(int, vol.Range(0, REST_MOST_MIN)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_curtain_rest_save(hass, connection, msg):
    """After how many minutes without a change one curtain switches itself off; 0 means never (docs/adr/028)."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg["curtain"])
    engine.set_rest(msg["minutes"])
    return {"curtain": engine.address, "rest_after": engine.rest_after}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/curtain_board/save", vol.Required("curtain"): str, vol.Required("plays"): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_curtain_board_save(hass, connection, msg):
    """Whether the board of a curtain by wire shows choreographies by its own clock (docs/adr/032)."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg["curtain"])
    if not engine.capabilities["rgb"]:
        raise ValueError("this curtain is connected over Bluetooth, so it has no board that could play by itself")
    engine.set_board_plays(msg["plays"])
    return {"curtain": engine.address, "plays": engine.board_plays}


# ------------------------------------------------------------------ playing
@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/play_action",
        vol.Optional("curtain"): vol.Any(str, [str], None),
        vol.Required("action"): dict,
        vol.Optional("duration"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(1, 7 * 86400))),
        vol.Optional("name"): vol.Any(None, vol.All(str, vol.Length(max=80))),
    }
)
@websocket_api.async_response
@_guard
async def ws_play_action(hass, connection, msg):
    from . import on_each  # noqa: PLC0415

    action = validate_action(hass, msg["action"])
    await on_each(
        hass,
        msg.get("curtain"),
        lambda e: e.play(action, duration=msg.get("duration"), origin="page", name=msg.get("name") or None),
    )
    return {"ok": True}


# ------------------------------------------------------------------ library
@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/library"})
@websocket_api.async_response
@_guard
async def ws_library(hass, connection, msg):
    return _lib(hass).summary()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/library/subscribe"})
@callback
def ws_library_subscribe(hass, connection, msg) -> None:
    @callback
    def push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], _lib(hass).summary()))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_LIBRARY, push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/library/get", vol.Required("item_id"): str})
@websocket_api.async_response
@_guard
async def ws_library_get(hass, connection, msg):
    return _lib(hass).item(msg["item_id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/library/save",
        vol.Required("name"): str,
        vol.Required("action"): dict,
        vol.Optional("item_id"): vol.Any(str, None),
        vol.Optional("favorite"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_library_save(hass, connection, msg):
    item = await _lib(hass).save_item(msg["name"], msg["action"], item_id=msg.get("item_id"), favorite=msg.get("favorite"))
    return {"item_id": item["id"]}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/library/update",
        vol.Required("item_id"): str,
        vol.Optional("name"): str,
        vol.Optional("favorite"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_library_update(hass, connection, msg):
    await _lib(hass).update_item(msg["item_id"], name=msg.get("name"), favorite=msg.get("favorite"))
    return {"ok": True}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/library/delete", vol.Required("item_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_library_delete(hass, connection, msg):
    await _lib(hass).delete_item(msg["item_id"])
    return {"ok": True}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/library/import_hello_fairy"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_library_import(hass, connection, msg):
    return {"added": await _lib(hass).import_hello_fairy()}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/playlist/save",
        vol.Required("name"): str,
        vol.Required("steps"): [dict],
        vol.Optional("loop", default=True): bool,
        vol.Optional("shuffle", default=False): bool,
        vol.Optional("playlist_id"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_playlist_save(hass, connection, msg):
    pl = await _lib(hass).save_playlist(
        msg["name"], msg["steps"], loop=msg["loop"], shuffle=msg["shuffle"], playlist_id=msg.get("playlist_id")
    )
    return {"playlist_id": pl["id"]}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/playlist/duplicate",
        vol.Required("playlist_id"): str,
        vol.Optional("name"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_playlist_duplicate(hass, connection, msg):
    pl = await _lib(hass).duplicate_playlist(msg["playlist_id"], name=msg.get("name"))
    return {"playlist_id": pl["id"]}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/playlist/delete", vol.Required("playlist_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_playlist_delete(hass, connection, msg):
    await _lib(hass).delete_playlist(msg["playlist_id"])
    return {"ok": True}


# ----------------------------------------------------------------- schedule
@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/schedule/subscribe"})
@callback
def ws_schedule_subscribe(hass, connection, msg) -> None:
    @callback
    def push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], _sched(hass).snapshot()))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_SCHEDULE, push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/schedule/save", vol.Required("config"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_schedule_save(hass, connection, msg):
    result = await _sched(hass).save(msg["config"])
    from homeassistant.helpers.dispatcher import async_dispatcher_send  # noqa: PLC0415

    async_dispatcher_send(hass, SIGNAL_SCHEDULE)
    return result


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/schedule/resume", vol.Optional("curtain"): vol.Any(str, [str], None)}
)
@websocket_api.async_response
@_guard
async def ws_schedule_resume(hass, connection, msg):
    from . import resolve_engines  # noqa: PLC0415

    curtain = msg.get("curtain")
    targets = None if curtain in (None, "", "all") else [e.address for e in resolve_engines(hass, curtain)]
    await _sched(hass).resume(targets)
    return {"ok": True}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/schedule/set_enabled",
        vol.Required("enabled"): bool,
        vol.Optional("curtain"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_schedule_set_enabled(hass, connection, msg):
    """The page's schedule switch: for one curtain, or (no curtain) the default for all."""
    from . import resolve_engine  # noqa: PLC0415

    curtain = msg.get("curtain")
    targets = None if curtain in (None, "", "all") else [resolve_engine(hass, curtain).address]
    await _sched(hass).set_enabled(msg["enabled"], targets)
    return _sched(hass).snapshot()


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/schedule/preview", vol.Required("rules"): list}
)
@websocket_api.async_response
@_guard
async def ws_schedule_preview(hass, connection, msg):
    """Concrete windows (this week) of unsaved rules, for the timeline."""
    from homeassistant.util import dt as dt_util  # noqa: PLC0415

    from .scheduler import parse_when  # noqa: PLC0415

    sched = _sched(hass)
    now = dt_util.now()
    week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for index, rule in enumerate(msg["rules"]):
        if parse_when(rule.get("start", "")) is None or parse_when(rule.get("end", "")) is None:
            out.append({"index": index, "windows": [], "error": "bad time"})
            continue
        r = {"days": [int(d) for d in rule.get("days", [])], "start": rule["start"], "end": rule["end"]}
        windows = [
            [(s - week_start).total_seconds() / 3600, (e - week_start).total_seconds() / 3600]
            for s, e in sched.windows(r, week_start, days_back=1, days_ahead=7)
        ]
        out.append({"index": index, "windows": windows})
    return {"rules": out, "now_hours": (now - week_start).total_seconds() / 3600}


EXTRA_WS = (
    ws_catalogue,
    ws_effect_preview,
    ws_thumbnail,
    ws_preview_action,
    ws_curtain_view_save,
    ws_curtain_rest_save,
    ws_curtain_board_save,
    ws_play_action,
    ws_library,
    ws_library_subscribe,
    ws_library_get,
    ws_library_save,
    ws_library_update,
    ws_library_delete,
    ws_library_import,
    ws_playlist_save,
    ws_playlist_duplicate,
    ws_playlist_delete,
    ws_schedule_subscribe,
    ws_schedule_save,
    ws_schedule_resume,
    ws_schedule_set_enabled,
    ws_schedule_preview,
)
