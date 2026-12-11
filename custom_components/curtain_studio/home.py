"""Home screens: Home Assistant entities drawn as small dashboards on the curtain.

Action:
  {"type": "home", "seconds": 10, "background": "off", "screens": [
      {"entity": "sensor.outdoor_temperature",
       "attribute": "",          # optional: show an attribute instead of the state
       "style": "value",         # value | graph | icon
       "label": "OUT",           # short text (small font); "" = the unit
       "icon": "auto",           # auto | none | a name from icons.py
       "color": "auto",          # auto | temperature | humidity | battery | co2 | scale | <colour name>
       "min": null, "max": null, # range for the bar, the graph and "scale"
       "bar": false,             # value style: a level bar under the number
       "decimals": "auto",       # auto | 0 | 1 | 2
       "unit": null,             # override the unit; "" hides it
       "hours": 24}]}            # graph style: how much history
One screen stays up while the entity changes (redrawn on every state change);
several screens take turns, each for `seconds`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .color import RAINBOW, parse_color
from .const import HEIGHT, OFF, PIXELS, WHITE, WIDTH
from .font import FONTS, text_mask, text_width
from .icons import ICON_NAMES, WEATHER_ICONS, draw_icon
from .render import Frame, draw_mask, temperature_color

if TYPE_CHECKING:
    from .sources import Show

_LOGGER = logging.getLogger(__name__)

STYLES = ("value", "graph", "icon")
COLOR_MODES = ("auto", "temperature", "humidity", "battery", "co2", "scale")
MAX_SCREENS = 12
MIN_GAP = 2.0  # seconds between redraws caused by state changes

STEPS: dict[str, list[tuple[float, int]]] = {
    "humidity": [(-1, 15), (30, 60), (60, 100), (75, 120)],
    "battery": [(-1, 0), (20, 20), (50, 60)],
    "co2": [(-1, 60), (800, 30), (1200, 15), (1600, 0)],
}

BINARY_WORDS = {
    "door": ("OPEN", "SHUT"), "garage_door": ("OPEN", "SHUT"), "opening": ("OPEN", "SHUT"), "window": ("OPEN", "SHUT"),
    "lock": ("OPEN", "LOCK"), "motion": ("MOVE", "CALM"), "occupancy": ("HOME", "AWAY"), "presence": ("HOME", "AWAY"),
    "moisture": ("WET", "DRY"), "smoke": ("ALERT", "OK"), "gas": ("ALERT", "OK"), "problem": ("ALERT", "OK"),
    "safety": ("ALERT", "OK"), "plug": ("ON", "OFF"), "power": ("ON", "OFF"), "light": ("ON", "OFF"),
}


# ------------------------------------------------------------------ validation
def validate_home(action: dict[str, Any]) -> dict[str, Any]:
    screens = action.get("screens")
    if not isinstance(screens, list) or not 1 <= len(screens) <= MAX_SCREENS:
        raise ValueError(f"a home screen needs 1 to {MAX_SCREENS} entities")
    for s in screens:
        if not isinstance(s, dict) or "." not in str(s.get("entity", "")):
            raise ValueError("every home screen needs an entity, e.g. sensor.outdoor_temperature")
        if s.get("style", "value") not in STYLES:
            raise ValueError(f"style must be one of {', '.join(STYLES)}")
        if s.get("icon", "auto") not in ("auto", "none", "", *ICON_NAMES):
            raise ValueError(f"unknown icon {s.get('icon')!r}")
    return action


# ------------------------------------------------------------------ values
def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def read(hass: HomeAssistant | None, screen: dict[str, Any]) -> dict[str, Any]:
    """What a screen shows right now: value, text, unit, device class, icon hint."""
    eid = screen["entity"]
    st: State | None = hass.states.get(eid) if hass is not None else None
    domain = eid.split(".", 1)[0]
    out: dict[str, Any] = {"domain": domain, "available": st is not None and st.state not in ("unavailable", "unknown")}
    if st is None:
        out.update(value=None, text="--", unit="", device_class="", condition="", name=eid)
        return out
    attrs = st.attributes
    out["name"] = attrs.get("friendly_name", eid)
    out["device_class"] = str(attrs.get("device_class") or "")
    unit = str(attrs.get("unit_of_measurement") or "")
    attr = screen.get("attribute") or ""
    if domain == "weather":
        out["condition"] = st.state
        attr = attr or "temperature"
        unit = str(attrs.get("temperature_unit") or "°C") if attr == "temperature" else unit
        out["device_class"] = out["device_class"] or ("temperature" if attr == "temperature" else "")
    elif domain == "climate":
        attr = attr or "current_temperature"
        unit = unit or "°C"
        out["device_class"] = "temperature"
        out["target"] = attrs.get("temperature")
        out["action"] = attrs.get("hvac_action") or st.state
    raw = attrs.get(attr) if attr else st.state
    out["raw"] = raw
    out["value"] = _num(raw)
    out["unit"] = unit
    if domain == "binary_sensor" or (out["value"] is None and str(raw) in ("on", "off")):
        on = str(raw) == "on"
        words = BINARY_WORDS.get(out["device_class"], ("ON", "OFF"))
        out["on"] = on
        out["text"] = words[0 if on else 1]
    elif out["value"] is None:
        out["text"] = str(raw if raw is not None else "--").upper()[:6]
    return out


def _scale_unit(value: float, unit: str) -> tuple[float, str]:
    if unit in ("W", "Wh") and abs(value) >= 1000:
        return value / 1000, "k" + unit
    if unit in ("kW", "kWh") and abs(value) >= 1000:
        return value / 1000, "M" + unit[1:]
    return value, unit


def format_value(value: float, unit: str, decimals: Any = "auto", device_class: str = "") -> tuple[str, str]:
    value, unit = _scale_unit(value, unit)
    if decimals in (0, 1, 2, "0", "1", "2"):
        d = int(decimals)
    elif device_class == "temperature" and abs(value) < 100:
        d = 1
    elif unit.startswith(("k", "M")) and abs(value) < 100:
        d = 1
    else:
        d = 1 if abs(value) < 10 and value != int(value) else 0
    text = f"{value:.{d}f}"
    if text in ("-0", "-0.0"):
        text = text[1:]
    if abs(value) >= 100000:
        text = f"{value / 1000:.0f}K"
    return text, unit


def value_color(screen: dict[str, Any], info: dict[str, Any], value: float | None = None) -> int:
    mode = screen.get("color") or "auto"
    v = info.get("value") if value is None else value
    dc = info.get("device_class", "")
    if mode == "auto":
        if info.get("on") is not None:
            return 15 if info["on"] else 60
        if dc == "temperature":
            mode = "temperature"
        elif dc in ("humidity", "moisture"):
            mode = "humidity"
        elif dc == "battery":
            mode = "battery"
        elif dc in ("carbon_dioxide", "co2"):
            mode = "co2"
        elif dc in ("power", "energy") or info.get("unit", "").endswith(("W", "Wh")):
            return 30 if _is_solar(screen) else (60 if (v or 0) >= 0 else 0)
        else:
            return WHITE
    if v is None:
        return WHITE
    if mode == "temperature":
        return temperature_color(v)
    if mode in STEPS:
        color = STEPS[mode][0][1]
        for limit, c in STEPS[mode]:
            if v >= limit:
                color = c
        return color
    if mode == "scale":
        lo, hi = _num(screen.get("min")), _num(screen.get("max"))
        if lo is None or hi is None or hi == lo:
            return WHITE
        f = max(0.0, min(1.0, (v - lo) / (hi - lo)))
        return int(round(120 - f * 120))  # blue → red
    c = parse_color(mode, WHITE)
    return WHITE if c == RAINBOW else int(c)


def _is_solar(screen: dict[str, Any]) -> bool:
    eid = screen.get("entity", "").lower()
    return any(k in eid for k in ("pv", "solar", "sun", "slon", "fotow", "inverter", "falown"))


def pick_icon(screen: dict[str, Any], info: dict[str, Any]) -> str | None:
    icon = screen.get("icon") or "auto"
    if icon == "none":
        return None
    if icon != "auto":
        return icon
    dc, domain = info.get("device_class", ""), info.get("domain", "")
    if info.get("condition"):
        return WEATHER_ICONS.get(info["condition"], "cloud")
    if domain == "climate":
        return "fire" if info.get("action") == "heating" else "thermometer"
    if info.get("on") is not None:
        if dc in ("door", "garage_door", "opening", "lock"):
            return "door_open" if info["on"] else "door"
        if dc == "window":
            return "window_open" if info["on"] else "window"
        if dc in ("motion", "occupancy", "presence"):
            return "person"
        if dc == "moisture":
            return "drop"
        if dc in ("smoke", "gas", "heat"):
            return "fire"
        if dc in ("light",):
            return "bulb"
        return "dot"
    unit = info.get("unit", "")
    return {
        "temperature": "thermometer", "humidity": "drop", "moisture": "drop", "battery": "battery",
        "carbon_dioxide": "leaf", "co2": "leaf", "illuminance": "sun", "pressure": "gauge", "atmospheric_pressure": "gauge",
        "wind_speed": "wind", "precipitation": "rain", "precipitation_intensity": "rain", "water": "water",
        "voltage": "bolt", "current": "bolt", "gas": "fire",
    }.get(dc) or (("solar" if _is_solar(screen) else "bolt") if dc in ("power", "energy") or unit.endswith(("W", "Wh")) else "dot")


# ------------------------------------------------------------------ drawing
def _text(frame: Frame, text: str, font: str, y: int, color: int, *, x: int | None = None, right: int | None = None) -> int:
    f = FONTS[font]
    mask = text_mask(text, f)
    w = len(mask[0]) if mask and mask[0] else 0
    if x is None:
        x = right - w + 1 if right is not None else (WIDTH - w) // 2
    draw_mask(frame, mask, x, y, color)
    return w


def _fits(text: str, font: str, width: int = WIDTH) -> bool:
    return text_width(text, FONTS[font]) <= width


def _range(screen: dict[str, Any], info: dict[str, Any], history: list[float | None] | None) -> tuple[float, float] | None:
    lo, hi = _num(screen.get("min")), _num(screen.get("max"))
    if lo is not None and hi is not None and hi > lo:
        return lo, hi
    if info.get("device_class") in ("battery", "humidity") or info.get("unit") == "%":
        return 0.0, 100.0
    vals = [v for v in (history or []) if v is not None]
    if info.get("value") is not None:
        vals.append(info["value"])
    if not vals:
        return None
    lo2, hi2 = min(vals), max(vals)
    if lo is not None:
        lo2 = lo
    if hi is not None:
        hi2 = hi
    if info.get("device_class") in ("power", "energy") or info.get("unit", "").endswith(("W", "Wh")):
        lo2 = min(0.0, lo2)
    if hi2 - lo2 < 1e-6:
        hi2 = lo2 + 1
    return lo2, hi2


def render_screen(hass: HomeAssistant | None, screen: dict[str, Any], *, history: list[float | None] | None = None, bg: int = OFF) -> Frame:
    info = read(hass, screen)
    frame = [bg] * PIXELS
    style = screen.get("style", "value")
    color = value_color(screen, info)
    label = str(screen.get("label") or "").upper()
    unit_override = screen.get("unit")
    value = info.get("value")
    if value is not None:
        text, unit = format_value(value, info.get("unit", ""), screen.get("decimals", "auto"), info.get("device_class", ""))
    else:
        text, unit = info.get("text", "--"), ""
    if unit_override is not None:
        unit = str(unit_override)
    icon = pick_icon(screen, info)
    level = None
    rng = _range(screen, info, history)
    if value is not None and rng:
        level = (value - rng[0]) / (rng[1] - rng[0])

    if style == "icon":
        if icon:
            draw_icon(frame, icon, 3, 0, color, scale=2, level=level)
        word = label or (text + ("°" if unit in ("°C", "°F") else "%" if unit == "%" else ""))
        if not _fits(word, "small"):
            word = text
        _text(frame, word, "small", 15, color if not label else WHITE)
        return frame

    if style == "graph":
        top = text + ("°" if unit in ("°C", "°F") else unit if unit in ("%", "W", "kW") else "")
        if not _fits(top, "small"):
            top = text
        if label and _fits(f"{label} {top}", "small"):
            _text(frame, label, "small", 1, WHITE, x=0)
            _text(frame, top, "small", 1, color, right=19)
        else:
            _text(frame, top, "small", 1, color)
        data = list(history or [])
        if value is not None:
            data = data[1:] + [value] if data else [value]
        data = data[-WIDTH:]
        if rng and data:
            lo, hi = rng
            base = 7
            rows = HEIGHT - base
            for i, v in enumerate(data):
                if v is None:
                    continue
                x = WIDTH - len(data) + i
                f = max(0.0, min(1.0, (v - lo) / (hi - lo)))
                h = max(1, int(round(f * rows)))
                c = value_color(screen, info, v)
                for k in range(h):
                    frame[(HEIGHT - 1 - k) * WIDTH + x] = c
        return frame

    # value: icon + label/unit on top, the big number, an optional bar
    if icon:
        draw_icon(frame, icon, 0, 0, color, level=level)
    corner = label or unit
    if corner and not _fits(corner, "small", WIDTH - 8):
        corner = corner[:3]
    if corner:
        _text(frame, corner, "small", 1, WHITE if label else color, right=19)
    big = text
    if label and unit in ("°C", "°F") and _fits(big + "°", "normal"):
        big += "°"
    has_bar = bool(screen.get("bar")) and level is not None
    y = 9 if has_bar else 10
    if _fits(big, "normal"):
        _text(frame, big, "normal", y, color)
    else:
        _text(frame, big, "small", y + 2, color)
    if has_bar:
        fill = int(round(max(0.0, min(1.0, level)) * 18))
        for x in range(18):
            c = color if x < fill else 135
            frame[18 * WIDTH + 1 + x] = c
            frame[19 * WIDTH + 1 + x] = c if x < fill else OFF
    return frame


# ------------------------------------------------------------------ history
async def history_buckets(hass: HomeAssistant, screen: dict[str, Any], buckets: int = WIDTH) -> list[float | None]:
    """Mean value per time slot over the last `hours` (oldest first); [] without the recorder."""
    if "recorder" not in hass.config.components:
        return []
    try:
        from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415
    except ImportError:
        return []
    hours = max(1.0, min(168.0, float(screen.get("hours", 24) or 24)))
    end = dt_util.utcnow()
    start = end - timedelta(hours=hours)
    eid = screen["entity"]
    attr = screen.get("attribute") or {"weather": "temperature", "climate": "current_temperature"}.get(eid.split(".")[0], "")
    try:
        result = await get_instance(hass).async_add_executor_job(
            lambda: history.state_changes_during_period(
                hass, start, end, eid, no_attributes=not attr, include_start_time_state=True
            )
        )
    except Exception as err:  # noqa: BLE001 - a graph is optional
        _LOGGER.debug("history for %s failed: %s", eid, err)
        return []
    states = result.get(eid, [])
    width = (end - start) / buckets
    sums = [0.0] * buckets
    counts = [0] * buckets
    last: float | None = None
    for st in states:
        v = _num(st.attributes.get(attr) if attr else st.state)
        if v is None:
            continue
        i = int((max(st.last_updated, start) - start) / width)
        if 0 <= i < buckets:
            sums[i] += v
            counts[i] += 1
    out: list[float | None] = []
    for i in range(buckets):
        if counts[i]:
            last = sums[i] / counts[i]
        out.append(last)
    return out


# ------------------------------------------------------------------ source
async def home_source(hass: HomeAssistant, action: dict[str, Any]) -> AsyncIterator[Show]:
    from homeassistant.helpers.event import async_track_state_change_event  # noqa: PLC0415

    from .sources import Show, _bg  # noqa: PLC0415

    screens = validate_home(action)["screens"]
    per = max(3.0, float(action.get("seconds", 10) or 10))
    bg = _bg(action.get("background"))
    wake = asyncio.Event()
    current = {"entity": screens[0]["entity"]}

    @callback
    def changed(event: Event) -> None:
        if event.data.get("entity_id") == current["entity"]:
            wake.set()

    unsub = async_track_state_change_event(hass, list({s["entity"] for s in screens}), changed)
    cache: dict[int, tuple[float, list[float | None]]] = {}
    try:
        idx = 0
        shown_at = monotonic()
        last_frame_at = 0.0
        while True:
            screen = screens[idx]
            current["entity"] = screen["entity"]
            history = None
            if screen.get("style") == "graph" or screen.get("bar") or screen.get("color") == "scale":
                hours = float(screen.get("hours", 24) or 24)
                fresh = cache.get(idx)
                if fresh is None or monotonic() - fresh[0] > max(120.0, hours * 3600 / WIDTH / 2):
                    cache[idx] = (monotonic(), await history_buckets(hass, screen))
                history = cache[idx][1]
            since = monotonic() - last_frame_at
            if since < MIN_GAP:
                await asyncio.sleep(MIN_GAP - since)
            frame = render_screen(hass, screen, history=history, bg=bg)
            wake.clear()
            last_frame_at = monotonic()
            if len(screens) > 1:
                hold = max(0.5, per - (monotonic() - shown_at))
            else:
                hold = 60.0 if history is not None else 300.0
            yield Show(frame, hold, wake=wake)
            if len(screens) > 1 and monotonic() - shown_at >= per - 0.05:
                idx = (idx + 1) % len(screens)
                shown_at = monotonic()
    finally:
        unsub()


async def preview_home(hass: HomeAssistant, action: dict[str, Any]) -> list[Frame]:
    from .sources import _bg  # noqa: PLC0415

    bg = _bg(action.get("background"))
    frames = []
    for screen in validate_home(action)["screens"]:
        history = await history_buckets(hass, screen) if screen.get("style") == "graph" or screen.get("bar") else None
        frames.append(render_screen(hass, screen, history=history, bg=bg))
    return frames


# ------------------------------------------------------------------ service
HOME_SCHEMA = vol.Schema(
    {
        vol.Optional("curtain"): vol.Any(cv.string, [cv.string]),
        vol.Required("entity"): cv.entity_ids,
        vol.Optional("style", default="value"): vol.In(list(STYLES)),
        vol.Optional("label"): cv.string,
        vol.Optional("icon", default="auto"): vol.In(["auto", "none", *ICON_NAMES]),
        vol.Optional("color", default="auto"): cv.string,
        vol.Optional("min"): vol.Coerce(float),
        vol.Optional("max"): vol.Coerce(float),
        vol.Optional("bar", default=False): cv.boolean,
        vol.Optional("hours", default=24): vol.All(vol.Coerce(float), vol.Range(1, 168)),
        vol.Optional("seconds", default=10): vol.All(vol.Coerce(float), vol.Range(3, 3600)),
        vol.Optional("duration"): vol.All(vol.Coerce(float), vol.Range(1, 7 * 86400)),
    }
)


def action_from_service(data: dict[str, Any]) -> dict[str, Any]:
    screens = []
    for eid in data["entity"]:
        s = {k: data[k] for k in ("style", "icon", "color", "bar", "hours") if k in data}
        s["entity"] = eid
        for k in ("min", "max", "label"):
            if k in data:
                s[k] = data[k]
        screens.append(s)
    return validate_home({"type": "home", "screens": screens, "seconds": data.get("seconds", 10)})
