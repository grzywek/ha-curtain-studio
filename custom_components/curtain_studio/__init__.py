"""Curtain Studio: a standalone Home Assistant integration for Hello Fairy 20x20 LED curtains."""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import CoreState, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from . import protocol as proto
from .autoshow import AutoShows
from .backdrop import BACKDROP_VIEWS, BACKDROP_WS, BackdropManager
from .ble import CurtainLink
from .capture import CaptureManager
from .choreography import Choreographies
from .clicktrack import ClickTrackView
from .light_test import LightTest
from .light_test_sound import LightTestView
from .color import NAMED, RAINBOW, parse_color
from .dossier import DossierStore
from .const import (
    CONF_ADDRESS,
    CONF_FEEDS,
    CONF_FIRST_STRAND,
    CONF_LED_BOOST,
    CONF_LIGHT,
    DOMAIN,
    HF_DOMAIN,
    MOVEMENTS,
    PANEL_COMPONENT,
    PANEL_URL,
    PROFILES,
    STATIC_URL,
)
from .font import FONTS
from .gallery import CATEGORIES
from .library import Library
from .lighting import CONFIRM_PARTY, SETTINGS as LIGHTING_SETTINGS, Lighting, NeedsConfirmation
from .lights_file import MODES
from .listening import LiveBeats
from .live_drawing import LiveDrawings
from .player import REST_CHECK_S, CurtainEngine, curtain_device
from .plays import Plays
from .render import image_to_frames, render_clock, render_marquee, render_static, validate_frame
from .room import Room
from .runner import ShowManager
from .scheduler import Scheduler
from .showmodel import ShowStore
from .sync_watch import SyncWatch
from .home import HOME_SCHEMA, action_from_service as home_action_from_service
from .render import CLOCK_STYLES, SECONDS_MODES
from .sources import validate_action
from .transport import NATIVE_SCENES
from .wire import WiredLink, is_by_wire
from .wired_player import WiredEngine
from .worker_api import WORKER_VIEWS, WORKER_WS, WorkerQueue
from .ws_choreography import CHOREOGRAPHY_WS
from .ws_plays import PLAYS_WS
from .countdown import Countdown
from .countdown_sound import TicksView
from .ambience import Ambience
from .tv import Television
from .ws_countdown import COUNTDOWN_WS
from .ws_lighting import LIGHTING_WS
from .ws_room import ROOM_WS

_LOGGER = logging.getLogger(__name__)
VERSION = "2.46.0"
PLATFORMS = [
    Platform.BUTTON,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

MAX_IMAGE_BYTES = 8 * 1024 * 1024
SNAPSHOT_INTERVAL_S = 0.1  # the page gets at most about 10 snapshots a second


def engines(hass: HomeAssistant) -> dict[str, CurtainEngine]:
    return hass.data.setdefault(DOMAIN, {}).setdefault("engines", {})


ALL_CURTAINS = "all"


def _engine_of_device(pool: dict[str, CurtainEngine], device: dr.DeviceEntry | None) -> CurtainEngine | None:
    if device is None:
        return None
    for domain, ident in device.identifiers:
        if domain == DOMAIN and ident.upper() in pool:
            return pool[ident.upper()]
    for _conn_type, value in device.connections:
        if value.upper() in pool:
            return pool[value.upper()]
    return None


def _resolve_one(hass: HomeAssistant, pool: dict[str, CurtainEngine], curtain: str) -> CurtainEngine:
    key = curtain.strip()
    if key.upper() in pool:
        return pool[key.upper()]
    registry = dr.async_get(hass)
    if "." in key:
        # Any entity of the curtain's device (the light, a sensor…).
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

        ent = er.async_get(hass).async_get(key)
        if ent and ent.device_id and (engine := _engine_of_device(pool, registry.async_get(ent.device_id))):
            return engine
    elif engine := _engine_of_device(pool, registry.async_get(key)):
        # A device id, as the device selector of the actions sends it.
        return engine
    raise ServiceValidationError(f"Unknown curtain {curtain!r}")


def resolve_engines(hass: HomeAssistant, curtain: str | list[str] | None) -> list[CurtainEngine]:
    """The curtains a call means: empty or "all" is every curtain (docs/adr/004).

    `curtain` is a curtain's address, a device id, any entity of a curtain's
    device, "all", or a list of those. Duplicates are dropped, order is kept.
    """
    pool = engines(hass)
    if not pool:
        raise ServiceValidationError("No Curtain Studio curtain is set up")
    keys = curtain if isinstance(curtain, list) else [curtain]
    keys = [str(k).strip() for k in keys if k is not None and str(k).strip()]
    if not keys or any(k.lower() == ALL_CURTAINS for k in keys):
        return list(pool.values())
    found: dict[str, CurtainEngine] = {}
    for key in keys:
        engine = _resolve_one(hass, pool, key)
        found.setdefault(engine.address, engine)
    return list(found.values())


def resolve_engine(hass: HomeAssistant, curtain: str | list[str] | None) -> CurtainEngine:
    """Exactly one curtain: for the page's live view and the speed test."""
    chosen = resolve_engines(hass, curtain)
    if len(chosen) > 1:
        raise ServiceValidationError("Pick one curtain: there are several")
    return chosen[0]


def _color(value: Any, default: int | str) -> int | str:
    try:
        return parse_color(value, default)
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err


def _bg(value: Any) -> int:
    c = _color(value, 254)
    if c == RAINBOW:
        raise ServiceValidationError("background cannot be rainbow")
    return int(c)


async def _fetch_image(hass: HomeAssistant, url: str | None, path: str | None, data_b64: str | None) -> bytes:
    if data_b64:
        raw = base64.b64decode(data_b64.split(",", 1)[-1])
    elif path:
        if not hass.config.is_allowed_path(path):
            raise ServiceValidationError(f"{path} is not in allowlist_external_dirs")
        raw = await hass.async_add_executor_job(Path(path).read_bytes)
    elif url:
        if url.startswith("/"):
            local = url.split("?", 1)[0]
            if local.startswith("/local/"):
                raw = await hass.async_add_executor_job(
                    Path(hass.config.path("www", local[len("/local/") :])).read_bytes
                )
            elif local.startswith("/media/local/"):
                raw = await hass.async_add_executor_job(
                    Path("/media", local[len("/media/local/") :]).read_bytes
                )
            else:
                raise ServiceValidationError("relative URLs must start with /local/ or /media/local/")
        else:
            session = async_get_clientsession(hass)
            async with session.get(url, timeout=30) as resp:
                resp.raise_for_status()
                raw = await resp.content.read(MAX_IMAGE_BYTES + 1)
    else:
        raise ServiceValidationError("give url, path or data")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ServiceValidationError("image is larger than 8 MB")
    return raw


# --------------------------------------------------------------------------- services
CURTAIN = vol.Optional("curtain")
# One curtain or several: address, device id, entity of the curtain, or "all".
CURTAINS = vol.Any(cv.string, [cv.string])
COLOR = vol.Any(int, str, [vol.Coerce(int)])
MOVEMENT = vol.In(list(MOVEMENTS))

TEXT_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Required("text"): cv.string,
        vol.Optional("mode", default="auto"): vol.In(["auto", "static", "scroll", "native"]),
        vol.Optional("font", default="normal"): vol.In(list(FONTS)),
        vol.Optional("color", default="white"): COLOR,
        vol.Optional("background", default="off"): COLOR,
        vol.Optional("scale", default=1): vol.All(vol.Coerce(int), vol.Range(1, 2)),
        vol.Optional("hold", default=3): vol.All(vol.Coerce(float), vol.Range(0, 86400)),
        vol.Optional("step", default=1): vol.All(vol.Coerce(int), vol.Range(1, 10)),
        vol.Optional("frame_interval", default=0): vol.All(vol.Coerce(float), vol.Range(0, 60)),
        vol.Optional("loops", default=1): vol.All(vol.Coerce(int), vol.Range(0, 1000)),
        vol.Optional("movement", default="loop_left"): MOVEMENT,
        vol.Optional("speed", default=40): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    }
)
IMAGE_TUNING = {
    "white": vol.All(vol.Coerce(float), vol.Range(0, 1)),
    "rotate": vol.In([0, 90, 180, 270]),
    "zoom": vol.All(vol.Coerce(float), vol.Range(1, 8)),
    "pan_x": vol.All(vol.Coerce(float), vol.Range(-1, 1)),
    "pan_y": vol.All(vol.Coerce(float), vol.Range(-1, 1)),
    "hue_shift": vol.All(vol.Coerce(int), vol.Range(-360, 360)),
    "frame_step": vol.All(vol.Coerce(int), vol.Range(1, 20)),
    "mirror": cv.boolean,
}


def _image_options(d: dict[str, Any]) -> dict[str, Any]:
    opts = {
        "fit": d.get("fit", "contain"),
        "saturation": d.get("saturation", 1.6),
        "black": d.get("black", 0.2),
        "max_frames": d.get("max_frames", 120),
    }
    if "white" in d:
        opts["white_sat"] = d["white"]
    for key in ("rotate", "zoom", "pan_x", "pan_y", "hue_shift", "frame_step", "mirror"):
        if key in d:
            opts[key] = d[key]
    return opts


IMAGE_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Exclusive("url", "src"): cv.string,
        vol.Exclusive("path", "src"): cv.string,
        vol.Exclusive("data", "src"): cv.string,
        vol.Optional("fit", default="contain"): vol.In(["contain", "cover", "stretch"]),
        vol.Optional("saturation", default=1.6): vol.All(vol.Coerce(float), vol.Range(0, 4)),
        vol.Optional("black", default=0.2): vol.All(vol.Coerce(float), vol.Range(0, 1)),
        vol.Optional("loops", default=0): vol.All(vol.Coerce(int), vol.Range(0, 1000)),
        vol.Optional("frame_interval"): vol.All(vol.Coerce(float), vol.Range(0, 60)),
        vol.Optional("max_frames", default=120): vol.All(vol.Coerce(int), vol.Range(1, 600)),
        **{vol.Optional(k): v for k, v in IMAGE_TUNING.items()},
        vol.Optional("movement", default="still"): MOVEMENT,
        vol.Optional("speed", default=40): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    }
)
PIXELS_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Required("pixels"): [COLOR],
        vol.Optional("movement", default="still"): MOVEMENT,
        vol.Optional("speed", default=40): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    }
)
CLOCK_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Optional("hours_color", default="white"): COLOR,
        vol.Optional("minutes_color", default="yellow"): COLOR,
        vol.Optional("background", default="off"): COLOR,
        vol.Optional("style", default="big"): vol.In(CLOCK_STYLES),
        vol.Optional("accent_color", default="cyan"): COLOR,
        vol.Optional("seconds", default="off"): vol.In(SECONDS_MODES),
        vol.Optional("lang", default="auto"): vol.In(["auto", "en", "pl"]),
        vol.Optional("target"): cv.string,
        vol.Optional("label"): cv.string,
        vol.Optional("weather_entity"): cv.entity_id,
        vol.Optional("temperature_entity"): cv.entity_id,
        vol.Optional("duration"): vol.All(vol.Coerce(float), vol.Range(1, 7 * 86400)),
    }
)
LIVE_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Required("template"): cv.string,
        vol.Optional("mode", default="auto"): vol.In(["auto", "static", "scroll"]),
        vol.Optional("font", default="normal"): vol.In(list(FONTS)),
        vol.Optional("color", default="white"): COLOR,
        vol.Optional("background", default="off"): COLOR,
        vol.Optional("interval", default=30): vol.All(vol.Coerce(float), vol.Range(1, 86400)),
    }
)
SETTINGS_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Optional("profile"): vol.In(list(PROFILES)),
        vol.Optional("brightness"): vol.All(vol.Coerce(int), vol.Range(1, 100)),
    }
)
EFFECT_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Required("effect"): cv.string,
        vol.Optional("params", default=dict): dict,
        vol.Optional("duration"): vol.All(vol.Coerce(float), vol.Range(1, 7 * 86400)),
    }
)
PICTURE_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Required("picture"): cv.string,
        vol.Optional("movement"): MOVEMENT,
        vol.Optional("speed"): vol.All(vol.Coerce(int), vol.Range(0, 100)),
        vol.Optional("duration"): vol.All(vol.Coerce(float), vol.Range(1, 7 * 86400)),
    }
)
PLAY_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Exclusive("item", "what"): cv.string,
        vol.Exclusive("playlist", "what"): cv.string,
        vol.Optional("duration"): vol.All(vol.Coerce(float), vol.Range(1, 7 * 86400)),
    }
)
SCENE_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Required("scene"): vol.All(vol.Coerce(int), vol.Range(1, NATIVE_SCENES)),
        vol.Optional("speed"): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    }
)
MUSIC_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Optional("mode", default=1): vol.All(vol.Coerce(int), vol.Range(1, 4)),
        vol.Optional("sensitivity", default=60): vol.All(vol.Coerce(int), vol.Range(1, 100)),
        vol.Optional("color", default="auto"): cv.string,
    }
)
SPEED_SCHEMA = vol.Schema(
    {
        CURTAIN: CURTAINS,
        vol.Optional("profile", default="safe"): vol.In(list(PROFILES)),
        vol.Optional("frames", default=8): vol.All(vol.Coerce(int), vol.Range(2, 30)),
        vol.Optional("delta", default=False): cv.boolean,
    }
)
PLAY_SHOW_SCHEMA = vol.Schema(
    {
        vol.Required("show"): cv.string,
        vol.Required("media_player"): cv.entity_domain("media_player"),
        vol.Optional("fixtures"): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("start", default="auto"): vol.In(["auto", "play", "follow"]),
    }
)
LEVEL = vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
LIGHTING_MODE_SCHEMA = vol.Schema(
    {
        vol.Required("mode"): vol.In(MODES),
        **{vol.Optional(name): LEVEL for name in LIGHTING_SETTINGS},
        vol.Optional("accept_warning", default=False): cv.boolean,
    }
)
RELEASE_SCHEMA = vol.Schema({vol.Required("lamps"): vol.All(cv.ensure_list, [cv.string])})
STOP_SHOW_SCHEMA = vol.Schema(
    {
        vol.Optional("media_player"): cv.entity_domain("media_player"),
        vol.Optional("show"): cv.string,
    }
)


async def _text_call(engine: CurtainEngine, d: dict[str, Any]) -> dict[str, Any]:
    return await engine.show_text(
        d["text"],
        mode=d.get("mode", "auto"),
        font=d.get("font", "normal"),
        color=_color(d.get("color"), 255),
        bg=_bg(d.get("background")),
        scale=d.get("scale", 1),
        hold=d.get("hold", 3),
        step=d.get("step", 1),
        frame_interval=d.get("frame_interval", 0),
        loops=d.get("loops", 1),
        movement=d.get("movement", "loop_left"),
        speed=d.get("speed", 40),
    )


async def _image_plan(hass: HomeAssistant, d: dict[str, Any]) -> list[tuple[list[int], float]]:
    raw = await _fetch_image(hass, d.get("url"), d.get("path"), d.get("data"))
    opts = _image_options(d)
    frames = await hass.async_add_executor_job(lambda: image_to_frames(raw, **opts))
    interval = d.get("frame_interval")
    return [(f, interval if interval is not None else ms / 1000.0) for f, ms in frames]


async def _play_image(engine: CurtainEngine, plan: list[tuple[list[int], float]], d: dict[str, Any]) -> None:
    await engine.play_frames(
        plan,
        loops=d.get("loops", 0) if len(plan) > 1 else 1,
        movement=d.get("movement", "still"),
        speed=d.get("speed", 40),
        job="image" if len(plan) == 1 else "animation",
    )


async def on_each(
    hass: HomeAssistant, curtain: str | list[str] | None, work: Callable[[CurtainEngine], Awaitable[Any]]
) -> list[Any]:
    """Run `work` on every curtain the call names, all at once.

    One curtain out of reach must not keep the others dark: every curtain gets
    its turn, then the failures are raised together, each with its curtain.
    """
    chosen = resolve_engines(hass, curtain)
    results = await asyncio.gather(*(work(engine) for engine in chosen), return_exceptions=True)
    failures = [(engine, err) for engine, err in zip(chosen, results, strict=True) if isinstance(err, BaseException)]
    if not failures:
        return results
    if len(chosen) == 1:
        raise failures[0][1]
    for engine, err in failures:
        _LOGGER.warning("Curtain Studio: %s failed: %s", engine.display_name, err)
    detail = "; ".join(f"{engine.display_name}: {err}" for engine, err in failures)
    if all(isinstance(err, ServiceValidationError | ValueError) for _e, err in failures):
        raise ServiceValidationError(detail)
    raise HomeAssistantError(detail)


async def _register_services(hass: HomeAssistant) -> None:
    async def show_text(call: ServiceCall) -> None:
        await on_each(hass, call.data.get("curtain"), lambda e: _text_call(e, call.data))

    async def show_image(call: ServiceCall) -> None:
        resolve_engines(hass, call.data.get("curtain"))  # fail fast before fetching
        plan = await _image_plan(hass, call.data)
        await on_each(hass, call.data.get("curtain"), lambda e: _play_image(e, plan, call.data))

    async def show_pixels(call: ServiceCall) -> None:
        pixels = []
        for p in call.data["pixels"]:
            c = _color(p, 254)
            pixels.append(0 if c == RAINBOW else int(c))
        try:
            frame = validate_frame(pixels)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await on_each(
            hass,
            call.data.get("curtain"),
            lambda e: e.play_frames(
                [(frame, 0)], movement=call.data["movement"], speed=call.data["speed"], job="pixels"
            ),
        )

    async def show_clock(call: ServiceCall) -> None:
        keep = ("style", "hours_color", "minutes_color", "background", "accent_color", "seconds", "lang",
                "target", "label", "weather_entity", "temperature_entity")
        await _play(call, {"type": "clock", **{k: call.data[k] for k in keep if k in call.data}})

    async def show_home(call: ServiceCall) -> None:
        await _play(call, home_action_from_service(call.data))

    async def show_live(call: ServiceCall) -> None:
        await on_each(
            hass,
            call.data.get("curtain"),
            lambda e: e.show_live(
                call.data["template"],
                mode=call.data["mode"],
                font=call.data["font"],
                color=_color(call.data["color"], 255),
                bg=_bg(call.data["background"]),
                interval=call.data["interval"],
            ),
        )

    async def stop(call: ServiceCall) -> None:
        await on_each(hass, call.data.get("curtain"), lambda e: e.stop())

    async def settings(call: ServiceCall) -> None:
        async def apply(engine: CurtainEngine) -> None:
            if "profile" in call.data:
                engine.profile = call.data["profile"]
            engine._changed()  # noqa: SLF001
            if "brightness" in call.data:
                await engine.set_brightness(call.data["brightness"])

        await on_each(hass, call.data.get("curtain"), apply)

    async def speed_test(call: ServiceCall) -> ServiceResponse:
        # One Bluetooth link at a time: the numbers only mean something per curtain.
        engine = resolve_engine(hass, call.data.get("curtain"))
        try:
            return await engine.speed_test(
                profile=call.data["profile"], frames=call.data["frames"], delta=call.data["delta"]
            )
        except Exception as err:
            raise HomeAssistantError(f"Speed test failed: {err}") from err

    async def color_test(call: ServiceCall) -> None:
        try:
            await on_each(hass, call.data.get("curtain"), lambda e: e.color_test())
        except HomeAssistantError:
            raise
        except Exception as err:
            raise HomeAssistantError(f"Colour test failed: {err}") from err

    async def _play(call: ServiceCall, action: dict[str, Any]) -> None:
        try:
            validate_action(hass, action)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await on_each(hass, call.data.get("curtain"), lambda e: e.play(action, duration=call.data.get("duration")))

    async def show_effect(call: ServiceCall) -> None:
        await _play(call, {"type": "effect", "effect": call.data["effect"], "params": call.data["params"]})

    async def show_picture(call: ServiceCall) -> None:
        action = {"type": "gallery", "id": call.data["picture"]}
        for key in ("movement", "speed"):
            if key in call.data:
                action[key] = call.data[key]
        await _play(call, action)

    async def play(call: ServiceCall) -> None:
        if "playlist" in call.data:
            await _play(call, {"type": "playlist", "id": call.data["playlist"]})
        elif "item" in call.data:
            await _play(call, {"type": "item", "id": call.data["item"]})
        else:
            raise ServiceValidationError("give item or playlist")

    async def scene(call: ServiceCall) -> None:
        action = {"type": "scene", "scene": call.data["scene"]}
        if "speed" in call.data:
            action["speed"] = call.data["speed"]
        await _play(call, action)

    async def music(call: ServiceCall) -> None:
        await _play(call, {"type": "music", **{k: call.data[k] for k in ("mode", "sensitivity", "color")}})

    async def resume_schedule(call: ServiceCall) -> None:
        chosen = resolve_engines(hass, call.data.get("curtain"))
        await hass.data[DOMAIN]["scheduler"].resume([e.address for e in chosen])

    async def play_show(call: ServiceCall) -> ServiceResponse:
        result = await hass.data[DOMAIN]["show_manager"].play(
            call.data["show"],
            call.data["media_player"],
            fixtures=call.data.get("fixtures"),
            start=call.data["start"],
        )
        return result if call.return_response else None

    async def stop_show(call: ServiceCall) -> None:
        await hass.data[DOMAIN]["show_manager"].stop(player=call.data.get("media_player"), show=call.data.get("show"))

    async def set_lighting_mode(call: ServiceCall) -> None:
        lighting, mode = hass.data[DOMAIN]["lighting"], call.data["mode"]
        try:
            await lighting.set_mode(mode, accept_warning=call.data["accept_warning"])
            await lighting.set_levels(mode, **{name: call.data[name] for name in LIGHTING_SETTINGS if name in call.data})
        except NeedsConfirmation as err:
            raise ServiceValidationError(f"{err} {CONFIRM_PARTY}") from err
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    async def release_lamps(call: ServiceCall) -> None:
        lighting = hass.data[DOMAIN]["lighting"]
        try:
            await (lighting.rejoin if call.service == "rejoin_lamps" else lighting.release)(call.data["lamps"])
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    hass.services.async_register(DOMAIN, "show_effect", show_effect, schema=EFFECT_SCHEMA)
    hass.services.async_register(DOMAIN, "show_picture", show_picture, schema=PICTURE_SCHEMA)
    hass.services.async_register(DOMAIN, "play", play, schema=PLAY_SCHEMA)
    hass.services.async_register(DOMAIN, "scene", scene, schema=SCENE_SCHEMA)
    hass.services.async_register(DOMAIN, "music", music, schema=MUSIC_SCHEMA)
    hass.services.async_register(
        DOMAIN, "resume_schedule", resume_schedule, schema=vol.Schema({CURTAIN: CURTAINS})
    )
    hass.services.async_register(DOMAIN, "show_text", show_text, schema=TEXT_SCHEMA)
    hass.services.async_register(DOMAIN, "show_image", show_image, schema=IMAGE_SCHEMA)
    hass.services.async_register(DOMAIN, "show_pixels", show_pixels, schema=PIXELS_SCHEMA)
    hass.services.async_register(DOMAIN, "show_clock", show_clock, schema=CLOCK_SCHEMA)
    hass.services.async_register(DOMAIN, "show_live", show_live, schema=LIVE_SCHEMA)
    hass.services.async_register(DOMAIN, "show_home", show_home, schema=HOME_SCHEMA)
    hass.services.async_register(DOMAIN, "stop", stop, schema=vol.Schema({CURTAIN: CURTAINS}))
    hass.services.async_register(DOMAIN, "settings", settings, schema=SETTINGS_SCHEMA)
    hass.services.async_register(DOMAIN, "color_test", color_test, schema=vol.Schema({CURTAIN: CURTAINS}))
    hass.services.async_register(
        DOMAIN, "speed_test", speed_test, schema=SPEED_SCHEMA, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register(
        DOMAIN, "play_show", play_show, schema=PLAY_SHOW_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, "stop_show", stop_show, schema=STOP_SHOW_SCHEMA)
    hass.services.async_register(DOMAIN, "set_lighting_mode", set_lighting_mode, schema=LIGHTING_MODE_SCHEMA)
    hass.services.async_register(DOMAIN, "release_lamps", release_lamps, schema=RELEASE_SCHEMA)
    hass.services.async_register(DOMAIN, "rejoin_lamps", release_lamps, schema=RELEASE_SCHEMA)


# -------------------------------------------------------------------------- websocket
def _ws_engine(hass: HomeAssistant, connection, msg) -> CurtainEngine | None:
    try:
        return resolve_engine(hass, msg.get("curtain"))
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return None


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/info"})
@callback
def ws_info(hass: HomeAssistant, connection, msg) -> None:
    connection.send_result(
        msg["id"],
        {
            "version": VERSION,
            "curtains": [e.snapshot() for e in engines(hass).values()],
            "fonts": list(FONTS),
            "profiles": list(PROFILES),
            "movements": list(MOVEMENTS),
            "colors": [RAINBOW, *NAMED],
            "scenes": NATIVE_SCENES,
            "scene_names": proto.SCENE_NAMES,
            "categories": CATEGORIES,
        },
    )


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/subscribe", vol.Optional("curtain"): str}
)
@callback
def ws_subscribe(hass: HomeAssistant, connection, msg) -> None:
    """The curtain's snapshot on every change: the picture, or the native look, and the brightness on it.

    A show can change the brightness several times a second, so pushes come at most every
    SNAPSHOT_INTERVAL_S; a change in between is sent with the next push, never dropped."""
    engine = _ws_engine(hass, connection, msg)
    if engine is None:
        return
    pending: dict[str, Any] = {"last": -1e9, "handle": None}

    @callback
    def send_now() -> None:
        pending["handle"] = None
        pending["last"] = hass.loop.time()
        connection.send_message(websocket_api.event_message(msg["id"], engine.snapshot()))

    @callback
    def push() -> None:
        if pending["handle"] is not None:
            return  # a push is due; it sends the latest snapshot
        wait = pending["last"] + SNAPSHOT_INTERVAL_S - hass.loop.time()
        if wait <= 0:
            send_now()
        else:
            pending["handle"] = hass.loop.call_later(wait, send_now)

    remove = engine.add_listener(push)

    @callback
    def unsubscribe() -> None:
        remove()
        if pending["handle"] is not None:
            pending["handle"].cancel()

    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"])
    send_now()


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/render",
        vol.Required("kind"): vol.In(["text", "clock"]),
        vol.Optional("text", default=""): str,
        vol.Optional("mode", default="auto"): str,
        vol.Optional("font", default="normal"): vol.In(list(FONTS)),
        vol.Optional("color", default="white"): COLOR,
        vol.Optional("background", default="off"): COLOR,
        vol.Optional("scale", default=1): vol.All(int, vol.Range(1, 2)),
        vol.Optional("step", default=1): vol.All(int, vol.Range(1, 10)),
        vol.Optional("hours_color", default="white"): COLOR,
        vol.Optional("minutes_color", default="yellow"): COLOR,
        vol.Optional("style", default="big"): str,
    }
)
@callback
def ws_render(hass: HomeAssistant, connection, msg) -> None:
    try:
        bg = _bg(msg["background"])
        if msg["kind"] == "clock":
            from homeassistant.util import dt as dt_util  # noqa: PLC0415

            now = dt_util.now()
            frames = [
                render_clock(
                    now.hour,
                    now.minute,
                    hours_color=_color(msg["hours_color"], 255),
                    minutes_color=_color(msg["minutes_color"], 30),
                    bg=bg,
                    style=msg["style"],
                )
            ]
            connection.send_result(msg["id"], {"frames": frames, "mode": "static"})
            return
        color = _color(msg["color"], 255)
        pages = render_static(msg["text"], font=msg["font"], color=color, bg=bg, scale=msg["scale"])
        mode = msg["mode"]
        if mode == "auto":
            mode = "static" if len(pages) == 1 else "scroll"
        if mode == "scroll":
            frames = render_marquee(
                msg["text"], font=msg["font"], color=color, bg=bg, scale=msg["scale"], step=msg["step"]
            )
        else:
            frames = pages if mode == "static" else pages[:1]
        connection.send_result(msg["id"], {"frames": frames, "mode": mode})
    except (ValueError, ServiceValidationError) as err:
        connection.send_error(msg["id"], "invalid", str(err))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/convert",
        vol.Required("data"): str,
        vol.Optional("fit", default="contain"): vol.In(["contain", "cover", "stretch"]),
        vol.Optional("saturation", default=1.6): vol.Coerce(float),
        vol.Optional("black", default=0.2): vol.Coerce(float),
        vol.Optional("max_frames", default=120): vol.All(int, vol.Range(1, 600)),
        **{vol.Optional(k): v for k, v in IMAGE_TUNING.items()},
    }
)
@websocket_api.async_response
async def ws_convert(hass: HomeAssistant, connection, msg) -> None:
    try:
        raw = base64.b64decode(msg["data"].split(",", 1)[-1])
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("image is larger than 8 MB")
        opts = _image_options(msg)
        frames = await hass.async_add_executor_job(lambda: image_to_frames(raw, **opts))
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "invalid", f"Could not read the image: {err}")
        return
    connection.send_result(
        msg["id"], {"frames": [f for f, _ in frames], "durations": [ms for _, ms in frames]}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/play",
        vol.Optional("curtain"): vol.Any(str, [str]),
        vol.Required("frames"): [[int]],
        vol.Optional("durations"): [vol.Coerce(float)],
        vol.Optional("hold", default=0): vol.Coerce(float),
        vol.Optional("loops", default=0): vol.All(int, vol.Range(0, 1000)),
        vol.Optional("movement", default="still"): MOVEMENT,
        vol.Optional("speed", default=40): vol.All(int, vol.Range(0, 100)),
        vol.Optional("delta", default=True): bool,
    }
)
@websocket_api.async_response
async def ws_play(hass: HomeAssistant, connection, msg) -> None:
    try:
        frames = [validate_frame(f) for f in msg["frames"]]
        durations = msg.get("durations")
        plan = [
            (f, (durations[i] / 1000.0) if durations and i < len(durations) else msg["hold"])
            for i, f in enumerate(frames)
        ]
        await on_each(
            hass,
            msg.get("curtain"),
            lambda engine: engine.play_frames(
                plan,
                loops=msg["loops"] if len(plan) > 1 else 1,
                movement=msg["movement"],
                speed=msg["speed"],
                delta=msg["delta"],
                job="drawing" if len(plan) == 1 else "animation",
            ),
        )
    except ServiceValidationError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "failed", str(err))
        return
    connection.send_result(msg["id"], {"frames": len(frames)})


from .ws import EXTRA_WS  # noqa: E402
from .ws_shows import SHOW_WS  # noqa: E402
from .ws_sync import SYNC_WS  # noqa: E402


# ------------------------------------------------------------------------------ setup
async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    data = hass.data.setdefault(DOMAIN, {})
    data.setdefault("engines", {})
    library = Library(hass)
    await library.async_load()
    data["library"] = library
    scheduler = Scheduler(hass)
    await scheduler.async_load()
    data["scheduler"] = scheduler
    shows = ShowStore(hass)
    await shows.async_load()
    data["shows"] = shows
    show_manager = ShowManager(hass, shows)
    data["show_manager"] = show_manager
    # Song captures for the analysis worker (docs/plans/custom-shows-2026-12-13.md).
    dossiers = DossierStore(hass)
    await dossiers.async_load()
    data["dossiers"] = dossiers
    # Songs' own choreographies and the requests for them (docs/adr/016).
    choreographies = Choreographies(hass, dossiers)
    choreographies.cover_share = lambda: shows.cover_share
    await choreographies.async_load()
    data["choreographies"] = choreographies
    worker = WorkerQueue(hass, dossiers, choreographies=choreographies)
    await worker.async_load()
    data["worker"] = worker
    capture = CaptureManager(hass, worker, store=shows)
    capture.song_began, capture.song_unlike, capture.no_place = show_manager.song_began, show_manager.song_unlike, show_manager.no_place

    async def _measured(track):
        """The analysis of the song that plays, for finding the place in it by its sound (place.py)."""
        return None if track is None or worker.measurements is None else await choreographies.measured(track, worker.measurements.bands)

    capture.measured = _measured
    capture.is_analysed = lambda track: track is not None and choreographies.is_analysed(track)
    data["capture"] = choreographies.captures = capture
    # Songs played often go to a playlist, and its songs can get their own choreography (docs/adr/018).
    plays = Plays(hass, shows, choreographies)
    await plays.async_load()
    data["plays"] = plays
    auto_shows = AutoShows(hass, shows, show_manager, capture=capture, choreographies=choreographies, plays=plays)
    data["auto_shows"] = auto_shows
    # Beats found while a song plays, for songs that nobody has analysed (docs/adr/023).
    live_beats = LiveBeats(hass, shows, show_manager, drawings=LiveDrawings(hass, show_manager, choreographies))
    data["live_beats"] = capture.ears = live_beats
    # Whether the lights are in step with the sound, and how the devices are reached (docs/adr/030).
    sync_watch = SyncWatch(hass, shows, show_manager, live_beats)
    data["sync_watch"] = sync_watch
    choreographies.records_live = lambda: bool(shows.listeners())
    # Another app's colours while it plays a song (docs/adr/010).
    backdrop = BackdropManager(hass, show_manager, choreographies=choreographies)
    await backdrop.async_load()
    data["backdrop"] = backdrop
    # One lighting mode for the home, and the lamps that play beside the curtain (docs/adr/033).
    data["lighting"] = show_manager.lighting = lighting = Lighting(hass, choreographies)
    await lighting.async_load()
    # Every lamp one after another, then all in time with music (docs/adr/041).
    data["light_test"] = light_test = LightTest(hass, shows, show_manager, lighting, choreographies, live_beats, auto_shows)
    # The room in 3D that the panel's tab Room shows (docs/adr/029).
    data["room"] = room = Room(hass)
    await room.async_load()
    # The lights follow the picture of the projector (docs/adr/044).
    lighting.television = television = Television(hass, show_manager, lighting, room, scheduler, auto_shows)
    await television.async_load()
    # Light without music, in the mood that somebody chooses (docs/adr/050).
    lighting.ambience = ambience = Ambience(hass, show_manager, lighting, scheduler, auto_shows)
    await ambience.async_load()
    # The countdown to the New Year, over everything else (docs/adr/046).
    data["countdown"] = countdown = Countdown(hass, lighting, offset=shows.player_offset)
    await countdown.async_load()
    await _register_services(hass)
    for cmd in (ws_info, ws_subscribe, ws_render, ws_convert, ws_play, *EXTRA_WS, *SHOW_WS, *WORKER_WS, *BACKDROP_WS, *CHOREOGRAPHY_WS, *PLAYS_WS, *SYNC_WS, *ROOM_WS, *LIGHTING_WS, *COUNTDOWN_WS):
        websocket_api.async_register_command(hass, cmd)

    async def _prune_worker_jobs(_now=None) -> None:
        # Leases that ran out, jobs older than 7 days and stray audio files (worker_api.py).
        await worker.prune()
        await choreographies.prune()

    async def _start_scheduler(_event=None) -> None:
        scheduler.start()
        await _prune_worker_jobs()
        async_track_time_interval(hass, _prune_worker_jobs, timedelta(hours=1), cancel_on_shutdown=True)
        # Auto shows wait for Home Assistant to start, so Music Assistant and its players are there.
        auto_shows.start()
        plays.start()
        live_beats.start()
        await television.start()
        await ambience.start()
        countdown.start()

    if hass.state is CoreState.running:
        await _start_scheduler()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _start_scheduler)
    hass.bus.async_listen_once("homeassistant_stop", lambda _e: scheduler.shutdown())

    async def _stop_shows(_event) -> None:
        # Put the lights back before Home Assistant goes down; their snapshot does not survive a restart.
        await countdown.shutdown()
        await ambience.shutdown()
        await television.shutdown()
        await light_test.shutdown()
        await backdrop.shutdown()
        await sync_watch.shutdown()
        await live_beats.shutdown()
        await auto_shows.shutdown()
        await plays.shutdown()
        await show_manager.shutdown()
        await lighting.shutdown()

    hass.bus.async_listen_once("homeassistant_stop", _stop_shows)
    frontend_dir = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(frontend_dir), False)]
    )
    # The countdown's card, for any dashboard. Home Assistant loads it with every page.
    if frontend.DATA_EXTRA_MODULE_URL in hass.data:
        frontend.add_extra_js_url(hass, f"{STATIC_URL}/countdown_card.js?v={VERSION}")
    # The sync click track: Music Assistant fetches it like any stream URL, without a login.
    hass.http.register_view(ClickTrackView())
    hass.http.register_view(LightTestView())
    hass.http.register_view(TicksView())
    # The analysis worker's API and the singing app's: their own keys, not Home Assistant's login (api_token.py).
    for view in (*WORKER_VIEWS, *BACKDROP_VIEWS):
        hass.http.register_view(view())
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name=PANEL_COMPONENT,
        module_url=f"{STATIC_URL}/panel.js?v={await hass.async_add_executor_job(_frontend_hash)}",
        sidebar_title="Curtain Studio",
        sidebar_icon="mdi:string-lights",
        require_admin=True,
        embed_iframe=False,
    )
    return True


def _frontend_hash() -> str:
    """Short fingerprint of the page files, so browsers never run a stale copy."""
    import hashlib

    digest = hashlib.sha1()
    for path in sorted((Path(__file__).parent / "frontend").glob("*.js")):
        digest.update(path.read_bytes())
    return f"{VERSION}-{digest.hexdigest()[:10]}"


def hello_fairy_entry(hass: HomeAssistant, address: str) -> ConfigEntry | None:
    """An enabled Hello Fairy Bluetooth Lights entry for the same curtain, if any.

    Two integrations cannot share one curtain: each would hold its own
    Bluetooth connection and they would interrupt each other.
    """
    for other in hass.config_entries.async_entries(HF_DOMAIN):
        ids = {str(other.unique_id or "").upper(), str(other.data.get(CONF_ADDRESS, "")).upper()}
        if address in ids and other.disabled_by is None:
            return other
    return None


def _engine_by_wire(hass: HomeAssistant, entry: ConfigEntry, address: str) -> WiredEngine:
    data = entry.data
    link = WiredLink(
        hass, address, entry.title, data[CONF_LIGHT],
        first_strand=data[CONF_FIRST_STRAND], feeds=data[CONF_FEEDS], led_boost=data[CONF_LED_BOOST],
    )
    return WiredEngine(hass, link, entry.title, entry.entry_id)


def _engine_on_bluetooth(hass: HomeAssistant, entry: ConfigEntry, address: str) -> CurtainEngine:
    other = hello_fairy_entry(hass, address)
    if other is not None:
        raise ConfigEntryError(
            f"This curtain is also set up in Hello Fairy Bluetooth Lights ({other.title}). "
            "Disable or remove that entry; both cannot drive one curtain."
        )
    return CurtainEngine(hass, CurtainLink(hass, address, entry.title), entry.title, entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    address = entry.data[CONF_ADDRESS].upper()
    engine = (_engine_by_wire if is_by_wire(entry) else _engine_on_bluetooth)(hass, entry, address)
    link = engine.link
    engines(hass)[address] = engine
    entry.runtime_data = engine
    link.start()

    @callback
    def _device_details() -> None:
        info = link.info
        if info is None or getattr(link, "_registered_info", None) == info:
            return
        link._registered_info = info  # noqa: SLF001
        registry = dr.async_get(hass)
        device = curtain_device(hass, address, entry.entry_id)
        if device:
            registry.async_update_device(
                device.id, sw_version=info.firmware or None, hw_version=info.model or None
            )

    entry.async_on_unload(link.add_listener(_device_details))
    entry.async_on_unload(async_track_time_interval(hass, engine.rest, timedelta(seconds=REST_CHECK_S), cancel_on_shutdown=True))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    engine: CurtainEngine = entry.runtime_data
    await engine.stop()
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await engine.link.stop()
        engines(hass).pop(engine.address, None)
    return ok
