"""Actions → frame sources.

An *action* is a small JSON-able dict that says what to show. The library,
playlists, the scheduler, services and the page all use the same format:

  {"type": "picture",   "frame": [400 bytes], "movement": "still", "speed": 40}
  {"type": "animation", "frames": [[...], ...], "durations": [ms, ...], "loops": 0}
  {"type": "text",      "text": "...", "mode": "auto", "font": "normal", "color": "white", ...}
  {"type": "clock",     "style": "big", "hours_color": "white", "minutes_color": "yellow",
                        "accent_color": "cyan", "seconds": "off|dot|fill", "lang": "auto|en|pl",
                        "target": "12-24", "label": "XMAS", "weather_entity": "weather.home"}
                        styles: big small analog binary date time_date countdown weather
  {"type": "home",      "screens": [{"entity": "sensor.x", "style": "value", ...}], "seconds": 10}  (home.py)
  {"type": "live",      "template": "{{ ... }}", "mode": "auto", "interval": 30, ...}
  {"type": "effect",    "effect": "fire", "params": {...}}   by wire in full colour, if the effect has that (new_year)
  {"type": "gallery",   "id": "xmas_tree", "movement": "still", "speed": 40}
  {"type": "prelude",   "style": "vortex", "palette": ["#rrggbb" × 5]}  a scene that follows the song position (prelude.py;
                        by wire prelude_rgb.py), in its own colours or those of `palette` (scene_colors.py)
  {"type": "choreography", "id": "<the song's key>", "style": "vortex"}  the song's own pictures, or those of a universal
                        choreography with the id "<the song's key>:<universal id>" (choreography.py); on Bluetooth the scene `style`
  {"type": "ground",    "width": 64, "height": 36, "rgb": "<base64>"}   a small picture's colours, flowing (ground.py)
  {"type": "item",      "id": "<library item id>"}
  {"type": "playlist",  "id": "<playlist id>"}      (handled by the engine)
  {"type": "scene",     "scene": 1..106, "speed": 50}  the curtain's own built-in scenes
  {"type": "music",     "mode": 1..4, "sensitivity": 60, "color": "auto"}  curtain microphone
  {"type": "off"}                                    (scene, music, playlist, off: run by the engine)

Any action may carry "place": {"size", "x", "y", "mirror"}, where it goes on a curtain with a visible
area or a mirror (view.py, docs/adr/009). A playlist step's own "place" wins over it.

A source is an async generator of Show steps: a frame, how long to keep it
before the next one (None = keep it; the source is finished), and the curtain's
native movement for it. Frames are what the audience should see; CurtainEngine.send
places them for the curtain (view.to_curtain).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from .choreography import picture_at
from .color import RAINBOW, parse_color
from .clock import REAL_TIME, TimeSource
from .const import DOMAIN, HEIGHT, MOVEMENTS, OFF, PIXELS, WIDTH
from .effects import make_effect, simulate_movement
from .ground import CHANGE_S, FRAME_S, Ground
from .home import home_source, preview_home, render_screen, validate_home
from .prelude import Prelude, validate as validate_prelude
from .prelude_rgb import FRAME_S as RGB_FRAME_S, Board, PreludeRGB
from .render import (
    CLOCK_STYLES,
    SECONDS_MODES,
    Frame,
    clock_frame,
    clock_ticks_every_second,
    parse_target,
    render_marquee,
    render_static,
    validate_frame,
)
from .view import FULL, CurtainView, merge_place, to_curtain, validate_place

if TYPE_CHECKING:
    from .library import Library

ACTION_TYPES = (
    "picture", "animation", "text", "clock", "live", "effect", "gallery",
    "scene", "music", "item", "playlist", "off", "home", "ground", "prelude", "choreography",
)
MAX_ANIMATION_FRAMES = 300
LIVE_FADE_S = 1.2  # between a scene and the pictures that are drawn while its song plays


class Show(NamedTuple):
    frame: Frame
    hold: float | None
    movement: str = "still"
    speed: int = 40
    # Set by the source when it wants to redraw before `hold` ends (e.g. a sensor changed).
    wake: asyncio.Event | None = None
    # The picture's width and height: 20×20, or the canvas a text was drawn on (docs/adr/009).
    size: tuple[int, int] = (WIDTH, HEIGHT)
    # Where it goes on the curtain (view.py); CurtainEngine.source sets it.
    place: dict[str, Any] | None = None
    # By wire: how long the last picture takes to fade into this one. None: a fade that is under way goes on.
    fade: float | None = None


def _color(value: Any, default: int | str) -> int | str:
    return parse_color(value, default)


def _bg(value: Any) -> int:
    c = parse_color(value, OFF)
    if c == RAINBOW:
        raise ValueError("background cannot be rainbow")
    return int(c)


def _movement(value: Any) -> str:
    return value if value in MOVEMENTS else "still"


def _speed(value: Any) -> int:
    try:
        return max(0, min(100, int(value)))
    except (TypeError, ValueError):
        return 40


def library(hass: HomeAssistant) -> Library:
    return hass.data[DOMAIN]["library"]


def validate_action(hass: HomeAssistant | None, action: Any) -> dict[str, Any]:
    """Check an action enough to fail early with a readable message."""
    if not isinstance(action, dict) or action.get("type") not in ACTION_TYPES:
        raise ValueError(f"action needs a type: one of {', '.join(ACTION_TYPES)}")
    if "place" in action:
        # A checked copy: the caller's dict stays as it was.
        place = validate_place(action["place"])
        action = {k: v for k, v in action.items() if k != "place"} | ({"place": place} if place else {})
    t = action["type"]
    if t == "picture":
        validate_frame(action.get("frame") or [])
    elif t == "animation":
        frames = action.get("frames") or []
        if not frames or len(frames) > MAX_ANIMATION_FRAMES:
            raise ValueError(f"an animation needs 1 to {MAX_ANIMATION_FRAMES} frames")
        for f in frames:
            validate_frame(f)
        durations = action.get("durations")
        if durations is not None and (not isinstance(durations, list) or len(durations) != len(frames)):
            raise ValueError("durations must have one entry (ms) per frame")
    elif t == "text":
        if not str(action.get("text", "")).strip():
            raise ValueError("text is empty")
        _color(action.get("color"), 255)
        _bg(action.get("background"))
    elif t == "live":
        if not str(action.get("template", "")).strip():
            raise ValueError("template is empty")
    elif t == "clock":
        if action.get("style", "big") not in CLOCK_STYLES:
            raise ValueError(f"clock style must be one of {', '.join(CLOCK_STYLES)}")
        if action.get("seconds", "off") not in SECONDS_MODES:
            raise ValueError(f"seconds must be one of {', '.join(SECONDS_MODES)}")
        if action.get("style") == "countdown":
            if parse_target(action.get("target", ""), dt_util.now()) is None:
                raise ValueError("countdown needs a target: 2026-12-24, 2026-12-24 18:00, 12-24, 24.12 or 18:30")
    elif t == "home":
        validate_home(action)
    elif t == "effect":
        make_effect(action.get("effect", ""), action.get("params") or {})
    elif t == "gallery":
        from .gallery import get_entry  # noqa: PLC0415

        get_entry(action.get("id", ""))
    elif t == "prelude":
        validate_prelude(action)
    elif t == "choreography":
        validate_prelude(action)  # the scene that a curtain on Bluetooth shows instead
        if hass is not None and not hass.data[DOMAIN]["choreographies"].has(str(action.get("id") or "")):
            raise ValueError("this song has no choreography")
    elif t == "ground":
        Ground.from_dict(action)
    elif t == "scene":
        if not 1 <= int(action.get("scene", 0)) <= 106:
            raise ValueError("scene must be 1-106")
    elif t == "music":
        if not 1 <= int(action.get("mode", 1)) <= 4:
            raise ValueError("music mode must be 1-4")
    elif t in ("item", "playlist") and hass is not None:
        lib = library(hass)
        if t == "item":
            lib.item(action.get("id", ""))
        else:
            lib.playlist(action.get("id", ""))
    return action


async def action_source(
    hass: HomeAssistant,
    action: dict[str, Any],
    *,
    repeat: bool = False,
    canvas: tuple[int, int] | None = None,
    time_source: TimeSource = REAL_TIME,
    shown: Frame | None = None,
    position: Callable[[], float] | None = None,
    palette: Callable[[], list[str] | None] | None = None,
    beats: Callable[[], tuple[list[float], list[float]] | None] | None = None,
    goes_on: bool = False,
    live: Callable[[float], bytes | None] | None = None,
    pictures: Callable[[], bytes] | None = None,
    rgb: Board | None = None,
) -> AsyncIterator[Show]:
    """Yield the steps of one action. repeat=True loops finite content forever
    (used inside playlists and schedules, where time decides when it ends).

    `canvas` is the size text should be drawn at (a curtain's visible area); pictures stay 20×20. `shown` is the
    picture on the curtain now, for a look that grows out of it.

    For a song's scene: `position` is where the song is, `palette` its colours now (they can arrive after the scene has
    started), `beats` the beats heard so far and the next ones (all of them, and the bar starts), and `goes_on` says that the curtain shows this same scene already. `live` gives the picture that somebody else has drawn
    for a moment of the song (live_drawing.py): by wire, the scene fades to such pictures and comes back when there are none. While it gives an
    empty one, the first is still to come, and the curtain stays dark so that no scene comes before it (docs/adr/026). `pictures` gives a choreography's pictures, which can change during the song (moods.py).
    `rgb` is the board
    of a curtain by wire: the scene is drawn in full colour for it."""
    t = action.get("type")
    if t == "picture":
        yield Show(validate_frame(action["frame"]), None, _movement(action.get("movement")), _speed(action.get("speed")))
        return

    if t == "animation":
        frames = [validate_frame(f) for f in action["frames"]]
        if len(frames) == 1:
            yield Show(frames[0], None, _movement(action.get("movement")), _speed(action.get("speed")))
            return
        durations = action.get("durations") or [500] * len(frames)
        loops = 0 if repeat else int(action.get("loops", 0) or 0)
        cycle = 0
        while True:
            for frame, ms in zip(frames, durations):
                yield Show(frame, max(0.0, float(ms) / 1000.0))
            cycle += 1
            if loops and cycle >= loops:
                return

    if t == "text":
        async for step in _text_source(action, repeat, canvas or FULL):
            yield step
        return

    if t in ("clock", "home"):
        # These hold state listeners: close them as soon as the job ends.
        inner = _clock_source(hass, action) if t == "clock" else home_source(hass, action)
        try:
            async for step in inner:
                yield step
        finally:
            await inner.aclose()
        return

    if t == "live":
        async for step in _live_source(hass, action, canvas or FULL):
            yield step
        return

    if t == "effect":
        effect = make_effect(action["effect"], action.get("params") or {})
        if effect.kind == "smooth":
            yield Show(effect.next(), None, effect.movement, effect.native_speed)
            return
        if effect.full_colour and rgb is not None:
            began = time_source.now()
            while True:
                yield Show(await time_source.work(effect.light, time_source.now() - began), RGB_FRAME_S)
        while True:
            yield Show(effect.next(), effect.interval)

    if t == "choreography" and rgb is not None:
        if pictures is None:
            usual = await hass.data[DOMAIN]["choreographies"].pictures(action["id"])
            pictures = lambda: usual  # noqa: E731
        began, rate = time_source.now(), action.get("rate", 1)
        while True:
            yield Show(picture_at(pictures(), (position() if position is not None else time_source.now() - began) * rate), RGB_FRAME_S)

    if t in ("prelude", "choreography"):
        if palette is not None:
            action = {**action, "palette": palette()}
        scene = Prelude(action) if rgb is None else PreludeRGB(action, rgb)
        began = time_source.now()
        if rgb is None and shown is not None and not goes_on:
            scene.arrive(began)
        share, drawn, before = 1.0 if goes_on else 0.0, None, began  # how much of the picture is the one that somebody else has drawn
        lit = None  # and how much of the scene shows beside it
        while True:
            now = time_source.now()
            at = position() if position is not None else now - began
            if palette is not None:
                scene.wear(palette(), now)
            if beats is not None and (heard := beats()) is not None:
                scene.hear(*heard)
            if rgb is None:
                shown = scene.frame(at, shown, now)
                yield Show(shown, FRAME_S)
            else:
                came = live(at) if live is not None else None
                drawn = came or drawn
                step, before = (now - before) / LIVE_FADE_S, now
                share = min(1.0, max(0.0, share + step * (1 if came else -1))) if drawn else 0.0
                waits = came == b""
                if lit is None:
                    lit = 0.0 if waits and not goes_on else 1.0
                elif waits or (came and lit < 1):  # beside a drawing that came out of the dark, the scene stays away
                    lit = max(0.0, lit - step)
                else:
                    lit = min(1.0, lit + step)
                if share == 1:
                    yield Show(list(drawn), RGB_FRAME_S)
                    continue
                frame = await time_source.work(scene.frame, at, now) if lit else [0] * (3 * PIXELS)
                if 0 < lit < 1:
                    frame = [round(light * lit) for light in frame]
                yield Show(frame if share == 0 else [round(a + (b - a) * share) for a, b in zip(frame, drawn, strict=True)], RGB_FRAME_S)

    if t == "ground":
        # Drawn for the moment it is shown, so the colours flow equally fast on a slow connection.
        ground = Ground.from_dict(action)
        at = time_source.now()
        begun, turn = at, 0 if shown is None else ground.turn(shown, at)
        frame = ground.frame(at) if shown is None else ground.follow(shown, at, FRAME_S, turn)
        while True:
            yield Show(frame, FRAME_S)
            before, at = at, time_source.now()
            frame = ground.follow(frame, at, at - before, turn if at - begun < CHANGE_S else 0)

    if t == "gallery":
        from .gallery import get_entry  # noqa: PLC0415

        entry = get_entry(action["id"])
        frames = entry["frames"]
        if len(frames) == 1:
            yield Show(frames[0], None, _movement(action.get("movement", entry.get("movement"))), _speed(action.get("speed", entry.get("speed"))))
            return
        sub = {"type": "animation", "frames": frames, "durations": entry["durations"], "loops": action.get("loops", 0)}
        async for step in action_source(hass, sub, repeat=repeat):
            yield step
        return

    if t == "item":
        item = library(hass).item(action["id"])
        async for step in action_source(
            hass, item["action"], repeat=repeat, canvas=canvas, time_source=time_source, shown=shown, position=position, rgb=rgb
        ):
            yield step
        return

    raise ValueError(f"cannot play an action of type {t!r} here")


async def _text_source(a: dict[str, Any], repeat: bool, canvas: tuple[int, int]) -> AsyncIterator[Show]:
    text = str(a.get("text", ""))
    font = a.get("font", "normal")
    color = _color(a.get("color"), 255)
    bg = _bg(a.get("background"))
    scale = int(a.get("scale", 1) or 1)
    width, height = canvas
    pages = render_static(text, font=font, color=color, bg=bg, scale=scale, width=width, height=height)
    mode = a.get("mode", "auto")
    if mode == "auto":
        mode = "static" if len(pages) == 1 else "scroll"
    loops = 0 if repeat else int(a.get("loops", 1) or 0)
    if mode == "native":
        yield Show(pages[0], None, _movement(a.get("movement", "loop_left")), _speed(a.get("speed", 40)), size=canvas)
        return
    if mode == "static":
        if len(pages) == 1:
            yield Show(pages[0], None, size=canvas)
            return
        hold = float(a.get("hold", 3) or 0)
        steps = [Show(p, hold, size=canvas) for p in pages]
    else:
        interval = float(a.get("frame_interval", 0) or 0)
        frames = render_marquee(
            text, font=font, color=color, bg=bg, scale=scale, step=int(a.get("step", 1) or 1), width=width, height=height
        )
        steps = [Show(f, interval, size=canvas) for f in frames]
    cycle = 0
    while True:
        for s in steps:
            yield s
        cycle += 1
        if loops and cycle >= loops:
            return


def _clock_options(hass: HomeAssistant | None, a: dict[str, Any]) -> dict[str, Any]:
    accent = _color(a.get("accent_color"), 90)
    lang = a.get("lang") or "auto"
    if lang == "auto":
        lang = "pl" if hass is not None and str(hass.config.language or "").startswith("pl") else "en"
    return {
        "style": a.get("style", "big"),
        "hours_color": _color(a.get("hours_color"), 255),
        "minutes_color": _color(a.get("minutes_color"), 30),
        "accent_color": accent if isinstance(accent, int) else 90,
        "bg": _bg(a.get("background")),
        "seconds": a.get("seconds", "off"),
        "lang": lang,
        "label": str(a.get("label", "") or ""),
    }


def clock_weather(hass: HomeAssistant | None, a: dict[str, Any]) -> dict[str, Any] | None:
    """Condition and temperature for the weather clock (weather entity and/or a temperature sensor)."""
    if hass is None:
        return None
    out: dict[str, Any] = {}
    w = hass.states.get(a.get("weather_entity") or "")
    if w is not None:
        if w.entity_id.startswith("weather."):
            out["condition"] = w.state
            out["temperature"] = w.attributes.get("temperature")
        else:
            out["temperature"] = w.state
    t = hass.states.get(a.get("temperature_entity") or "")
    if t is not None:
        out["temperature"] = t.state
    if out.get("temperature") in ("unknown", "unavailable", None, ""):
        out.pop("temperature", None)
    return out


def clock_now_frame(hass: HomeAssistant | None, a: dict[str, Any], now: Any) -> Frame:
    opts = _clock_options(hass, a)
    target = parse_target(a.get("target", ""), now) if opts["style"] == "countdown" else None
    weather = clock_weather(hass, a) if opts["style"] == "weather" else None
    return clock_frame(now, target=target, weather=weather, **opts)


async def _clock_source(hass: HomeAssistant, a: dict[str, Any]) -> AsyncIterator[Show]:
    """Redraw on the minute, or every second when seconds are shown; the engine sends only changed LEDs."""
    from homeassistant.helpers.event import async_track_state_change_event  # noqa: PLC0415

    wake: asyncio.Event | None = None
    unsub = None
    watch = [e for e in (a.get("weather_entity"), a.get("temperature_entity")) if e]
    if a.get("style") == "weather" and watch:
        wake = asyncio.Event()

        @callback
        def changed(_event: Any) -> None:
            wake.set()

        unsub = async_track_state_change_event(hass, watch, changed)
    try:
        while True:
            now = dt_util.now()
            frame = clock_now_frame(hass, a, now)
            target = parse_target(a.get("target", ""), now) if a.get("style") == "countdown" else None
            if wake is not None:
                wake.clear()
            now = dt_util.now()
            if clock_ticks_every_second(a.get("style", "big"), a.get("seconds", "off"), now, target):
                hold = 1.02 - now.microsecond / 1e6
            else:
                hold = 60.3 - now.second - now.microsecond / 1e6
            yield Show(frame, hold, wake=wake)
    finally:
        if unsub is not None:
            unsub()


async def _live_source(hass: HomeAssistant, a: dict[str, Any], canvas: tuple[int, int]) -> AsyncIterator[Show]:
    tpl = Template(str(a["template"]), hass)
    font = a.get("font", "normal")
    color = _color(a.get("color"), 255)
    bg = _bg(a.get("background"))
    mode = a.get("mode", "auto")
    interval = max(1.0, float(a.get("interval", 30) or 30))
    step = int(a.get("step", 1) or 1)
    width, height = canvas
    while True:
        text = str(tpl.async_render(parse_result=False)).strip()
        pages = render_static(text, font=font, color=color, bg=bg, width=width, height=height)
        if mode == "scroll" or (mode == "auto" and len(pages) > 1):
            frames = render_marquee(text, font=font, color=color, bg=bg, step=step, width=width, height=height)
            for i, f in enumerate(frames):
                yield Show(f, 0.5 if i == len(frames) - 1 else 0, size=canvas)
            continue
        # Static: the engine skips unchanged frames cheaply (delta with no changes).
        yield Show(pages[0], interval, size=canvas)


def thumbnail(hass: HomeAssistant | None, action: dict[str, Any]) -> Frame:
    """One representative frame for library cards and schedule views."""
    t = action.get("type")
    try:
        if t == "picture":
            return validate_frame(action["frame"])
        if t == "animation":
            return validate_frame(action["frames"][0])
        if t == "text":
            return render_static(
                str(action.get("text", "")),
                font=action.get("font", "normal"),
                color=_color(action.get("color"), 255),
                bg=_bg(action.get("background")),
                scale=int(action.get("scale", 1) or 1),
            )[0]
        if t == "clock":
            return clock_now_frame(hass, action, dt_util.now())
        if t == "home":
            return render_screen(hass, action["screens"][0], bg=_bg(action.get("background")))
        if t == "effect":
            effect = make_effect(action["effect"], action.get("params") or {}, seed=7)
            effect.t = effect.preview_from
            frame = effect.next()
            for _ in range(8 if effect.kind == "live" else 0):
                frame = effect.next()
            return frame
        if t in ("prelude", "choreography"):
            return Prelude(action).frame(0)
        if t == "ground":
            return Ground.from_dict(action).frame(0)
        if t == "gallery":
            from .gallery import get_entry  # noqa: PLC0415

            return list(get_entry(action["id"])["frames"][0])
        if t == "item" and hass is not None:
            return list(library(hass).item(action["id"]).get("thumb") or [OFF] * 400)
        if t == "live":
            return render_static("{ }", color=_color(action.get("color"), 255))[0]
    except Exception:  # noqa: BLE001 - a thumbnail must never break saving
        pass
    return [OFF] * 400


NATIVE_TYPES = ("scene", "music", "playlist", "off")


def own_place(hass: HomeAssistant | None, action: dict[str, Any]) -> dict[str, Any] | None:
    """The placement an action carries; for a library item, the item's own with the reference's over it."""
    if action.get("type") == "item" and hass is not None:
        try:
            inner = library(hass).item(action["id"])["action"]
        except ValueError:
            return action.get("place")
        return merge_place(inner.get("place"), action.get("place"))
    return action.get("place")


async def preview_action(
    hass: HomeAssistant,
    action: dict[str, Any],
    count: int = 60,
    *,
    view: CurtainView | None = None,
    place: dict[str, Any] | None = None,
    rgb: Board | None = None,
) -> dict[str, Any]:
    """Frames + durations (ms) that show roughly what an action looks like.

    With a curtain's `view` the frames are what its LEDs would get (view.to_curtain), with `place`
    over the action's own placement; without one they are the action's own pictures. With `rgb`, the board of a
    curtain by wire, a song's scene comes in full colour. The curtain's own
    scenes and music cannot be previewed (native: True).
    """
    action = validate_action(hass, action)
    merged = merge_place(own_place(hass, action), validate_place(place))
    t = action["type"]
    if t == "item":
        action = library(hass).item(action["id"])["action"]
        t = action["type"]
    placed = view is not None
    canvas = view.canvas(merged) if view is not None else None

    def put(frame: Frame, movement: str = "still", size: tuple[int, int] = FULL) -> tuple[Frame, str]:
        if view is None:
            return frame, movement
        return to_curtain(frame, movement, view, merged, size=size)

    if t in NATIVE_TYPES:
        return {"frames": [], "durations": [], "native": True, "streamed": False, "type": t, "placed": placed}
    if t == "effect":
        effect = make_effect(action["effect"], action.get("params") or {}, seed=11)
        if effect.kind == "smooth":
            frame, movement = put(effect.next(), effect.movement)
            frames = simulate_movement(frame, movement)
        elif effect.full_colour and rgb is not None:
            start = effect.preview_from * effect.interval
            frames = await REAL_TIME.work(lambda: [put(effect.light(start + k * RGB_FRAME_S))[0] for k in range(count)])
            return {"frames": frames, "durations": [round(RGB_FRAME_S * 1000)] * count, "native": False, "streamed": True, "type": t, "placed": placed}
        else:
            effect.t = effect.preview_from
            frames = [put(effect.next())[0] for _ in range(count)]
        ms = int(effect.interval * 1000) if effect.kind == "live" else 140
        if effect.kind == "smooth" and effect.movement == "blink":
            ms = 500
        return {
            "frames": frames,
            "durations": [max(80, ms)] * len(frames),
            "native": False,
            "streamed": effect.kind == "live",
            "type": t,
            "placed": placed,
        }
    if t == "choreography":
        store = hass.data[DOMAIN]["choreographies"]
        pictures, start = await store.pictures(action["id"]), store.strongest(action["id"])
        # Every second picture, so that the few pictures of a preview show more of the song.
        frames = await REAL_TIME.work(lambda: [put(picture_at(pictures, start + 2 * k * RGB_FRAME_S))[0] for k in range(count)])
        return {"frames": frames, "durations": [round(2 * RGB_FRAME_S * 1000)] * count, "native": False, "streamed": True, "type": t, "placed": placed}
    if t == "prelude" and rgb is not None:

        def scenes() -> list[Frame]:
            scene = PreludeRGB(action, rgb)
            return [put(scene.frame(k * RGB_FRAME_S))[0] for k in range(count)]

        frames = await REAL_TIME.work(scenes)
        return {"frames": frames, "durations": [round(RGB_FRAME_S * 1000)] * count, "native": False, "streamed": True, "type": t, "placed": placed}
    if t == "prelude":
        scene = Prelude(action)
        previous = None
        frames = []
        for k in range(count):
            previous = scene.frame(k * FRAME_S, previous)
            frames.append(put(previous)[0])
        return {"frames": frames, "durations": [int(FRAME_S * 1000)] * count, "native": False, "streamed": True, "type": t, "placed": placed}
    if t == "ground":
        ground = Ground.from_dict(action)
        frames = [put(ground.frame(k * FRAME_S))[0] for k in range(count)]
        return {"frames": frames, "durations": [int(FRAME_S * 1000)] * count, "native": False, "streamed": True, "type": t, "placed": placed}
    if t == "home":
        frames = [put(f)[0] for f in await preview_home(hass, action)]
        return {"frames": frames, "durations": [2500] * len(frames), "native": False, "streamed": False, "type": t, "placed": placed}
    if t == "clock":
        from datetime import timedelta  # noqa: PLC0415

        now = dt_util.now()
        target = parse_target(action.get("target", ""), now) if action.get("style") == "countdown" else None
        if clock_ticks_every_second(action.get("style", "big"), action.get("seconds", "off"), now, target):
            frames = [put(clock_now_frame(hass, action, now + timedelta(seconds=k)))[0] for k in range(12)]
            return {"frames": frames, "durations": [1000] * len(frames), "native": False, "streamed": True, "type": t, "placed": placed}
        frame = put(clock_now_frame(hass, action, now))[0]
        return {"frames": [frame], "durations": [1000], "native": False, "streamed": False, "type": t, "placed": placed}
    frames: list[Frame] = []
    durations: list[int] = []
    total = 0.0
    streamed = False
    async for step in action_source(hass, action, repeat=False, canvas=canvas):
        frame, movement = put(step.frame, step.movement, step.size)
        if step.hold is None:
            moved = simulate_movement(frame, movement) if movement != "still" else [frame]
            ms = 500 if movement == "blink" else 160 if movement in ("breathe",) else 140
            frames += moved
            durations += [ms if len(moved) > 1 else 1000] * len(moved)
            break
        streamed = True
        frames.append(frame)
        durations.append(max(120, int(step.hold * 1000)) if step.hold else 150)
        total += step.hold or 0.15
        if len(frames) >= count or total > 30 or t in ("clock", "live"):
            break
    return {"frames": frames, "durations": durations, "native": False, "streamed": streamed, "type": t, "placed": placed}
