"""Shows: the stored model, its validation, and per-player and per-fixture settings.

A show (docs/plans/music-shows-2026-12-11.md, *Show model*) is a timeline for one
song, kept in `.storage/curtain_studio.shows`:

  {"id", "name",
   "origin":   {"kind", "label", "notes": [...]},
   "song":     {"title", "artist", "album", "duration", "uris": [...], "match": [...]},
   "analysis": {"source", "bpm", "bpm_reported", "beats", "phase", "first_downbeat",
                "beats_per_bar", "bars", "confidence", "duration", "duration_reported",
                "sections", "energy", "energy_rate", "lyrics"},
   "lanes":    [{"id", "name", "fixtures": [...],
                 "cues":       [{"t", "look"}],
                 "accents":    [{"start", "end", "pattern", "intensity", "rate"}],
                 "brightness": [{"t", "level", "fade"}]}],
   "plan":     None | {"palette", "scenes", "moments"}}

`origin` says who made the show: "manual", "rules" (the rule-based draft, draft.py),
"ai" (phase 5), "fallback", "calibration" or "backdrop" (another app's colours, backdrop.py). Drafts carry a label and notes (what
the draft left out and why).

Times are seconds into the song. A lane drives one fixture or several of the same
kind: curtains (an address, device id or curtain entity) or Home Assistant lights
(`light.*`). A curtain look is any action of sources.py or {"type": "color"}; a
light look is {"type": "light", ...} or {"type": "off"}. A brightness keyframe
fades from the level before it to `level` (0-100 %) over `fade` seconds.

`plan` (docs/plans/custom-shows-2026-12-13.md, *Show plan*; docs/adr/008) is the design the
lanes were compiled from, or None for a show made without one (every show before 2.10):

  {"palette": ["#rrggbb", ...],
   "scenes":  [{"at": anchor, "label", "by",
                "lanes": {lane id: {"look", "accent", "intensity", "brightness": [from, to], "transition"}}}],
   "moments": [{"at": anchor, "lanes": [lane id, ...], "kind", "length", "by"}]}
  anchor: {"section": n} | {"bar": n} | {"beat": n} | {"line": n} | {"word": n} | {"hit": n} | {"t": seconds}

A lane setting that is None was left out: the lane keeps it from the scene before. `accent` is an
accent pattern or "none"; `transition` is "cut", "glide", "fade" or "slide:<movement>" ("slide" alone
means "slide:down"). A moment without lanes reaches every lane; `length` is in seconds. plan.py compiles
the plan into the lanes; `by` and `palette` are kept and not enforced.

`analysis` comes from Music Assistant (ma.py, analysis.py) or, later, from a local
file or the owner. It may hold only a BPM, or nothing. Bars start at `bars`, else at
`first_downbeat` every `beats_per_bar` beats, else at the first beat.

Settings, next to the shows:
  players:  {media_player: {"offset_ms", "live_delay_ms"}}   how much later than its reported position a song is heard on the
            speaker: the show runs that much later. live_delay_ms is for songs from a live source such as Spotify Connect,
            None until it is set; then measured_delay_ms holds, which Curtain Studio finds by itself with a listener (docs/adr/024),
            or else offset_ms (docs/adr/022)
  fixtures: {fixture id: {"offset_ms", "budget", "relay", "strobe_max_hz",
                          "strobe_warning_accepted", "brightness_packet", ...}}
            offset_ms is the fixture's reaction time: its commands go that much earlier.
  auto:     {media_player: {"enabled", "fixtures": [...], "draft", "fallback"}}
            auto shows (autoshow.py): what happens when a song starts on that player.
"""

from __future__ import annotations

import copy
import fnmatch
import math
from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.color import color_name_to_rgb
from yarl import URL

from .clock import Track
from .color import RAINBOW, parse_color
from .const import DOMAIN, MOVEMENTS
from .prelude import CHOICES, RETIRED, current
from .recording import USUAL_DELAY_S
from .scene_colors import COVER_SHARE, OWN, STRENGTHS
from .sources import validate_action

SIGNAL_SHOWS = f"{DOMAIN}_shows"
STORE_VERSION = 1

MAX_SHOWS = 200
MAX_LANES = 16
MAX_CUES = 2000
MAX_ACCENTS = 500
MAX_KEYFRAMES = 2000
MAX_BEATS = 10000
MAX_ENERGY = 4000
MAX_LYRICS = 2000
MAX_SONG_S = 3 * 3600

ANALYSIS_SOURCES = (None, "music_assistant", "file", "tap")
# fitted: from BPM and energy; milkdrop: Music Assistant's exact beats; click: the sync click track;
# dossier: the song dossier's beats (plan.py); app: sent by the app that plays the song (backdrop.py)
BEAT_SOURCES = (None, "fitted", "milkdrop", "tap", "click", "dossier", "app")
SECTION_LEVELS = ("", "low", "mid", "high")
ORIGIN_KINDS = ("manual", "rules", "ai", "fallback", "calibration", "backdrop")
MAX_NOTES = 50
ACCENT_PATTERNS = ("beat", "half", "bar", "offbeat", "strobe", "pulse")  # pulse: every beat, downbeats strongest
LIGHT_LOOK_KEYS = ("brightness", "color", "kelvin", "effect", "transition")

# Show plans (plan.py).
MAX_SCENES = 500
MAX_MOMENTS = 1000
MAX_PALETTE = 12
MAX_ANCHOR_INDEX = 100000
ANCHOR_KINDS = ("section", "bar", "beat", "line", "word", "hit", "t")
PLAN_AUTHORS = ("ai", "owner", "rules")  # rules: the rule-based draft (draft.py)
PLAN_ACCENTS = (*ACCENT_PATTERNS, "none")
TRANSITIONS = ("cut", "glide", "fade")  # and "slide:<movement>"
# A slide moves the new picture in, so only the curtain's movements that move it (not still, blink or breathe).
SLIDE_MOVEMENTS = tuple(m for m in MOVEMENTS if m not in ("still", "blink", "breathe"))
DEFAULT_SLIDE = "down"
MOMENT_KINDS = ("flash", "blackout", "strobe")
# Moment lengths in seconds: (shortest, longest, default). A flash is one flash, so its length is not used.
# A blackout lasts at least half a second, so a fixture at the default budget can come back from it.
MOMENT_LENGTHS = {"flash": (0.0, 60.0, 0.0), "blackout": (0.5, 60.0, 1.0), "strobe": (0.5, 30.0, 2.0)}

# Fixture defaults (plan, *Fixtures* and *Constraints*).
DEFAULT_BUDGET = 4.0  # commands per second
DEFAULT_STROBE_HZ = 3.0  # WCAG 2.3.1: more than three flashes a second can trigger seizures
SAFE_STROBE_HZ = 3.0
MAX_STROBE_HZ = 10.0
MAX_OFFSET_MS = 5000
MEASURED_STEP_MS = 20

KIND_CURTAIN = "curtain"
KIND_LIGHT = "light"


def fixture_kind(ref: str, hass: HomeAssistant | None = None) -> str:
    """Curtain or light. A curtain's own light entity (light.<curtain>) counts as the curtain."""
    if not str(ref).startswith("light."):
        return KIND_CURTAIN
    if hass is not None:
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

        entry = er.async_get(hass).async_get(ref)
        if entry is not None and entry.platform == DOMAIN:
            return KIND_CURTAIN
    return KIND_LIGHT


def _num(value: Any, what: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as err:
        raise ValueError(f"{what} must be a number") from err
    if math.isnan(number) or not low <= number <= high:
        raise ValueError(f"{what} must be between {low:g} and {high:g}")
    return number


def _opt_num(value: Any, what: str, low: float, high: float) -> float | None:
    return None if value is None or value == "" else _num(value, what, low, high)


def _text(value: Any, what: str, limit: int = 200, *, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ValueError(f"{what} is empty")
    if len(text) > limit:
        raise ValueError(f"{what} is longer than {limit} characters")
    return text


def _times(values: Any, what: str, limit: int) -> list[float]:
    if values in (None, ""):
        return []
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} times")
    return sorted(_num(v, what, 0, MAX_SONG_S) for v in values)


# ------------------------------------------------------------------ validation
def normalize_song(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    uris = raw.get("uris") or []
    match = raw.get("match") or []
    if isinstance(uris, str):
        uris = [uris]
    if isinstance(match, str):
        match = [match]
    if not isinstance(uris, list) or not isinstance(match, list) or len(uris) > 10 or len(match) > 10:
        raise ValueError("song uris and match take at most 10 entries each")
    return {
        "title": _text(raw.get("title"), "song title"),
        "artist": _text(raw.get("artist"), "song artist"),
        "album": _text(raw.get("album"), "song album"),
        "duration": _opt_num(raw.get("duration"), "song duration", 0, MAX_SONG_S),
        "uris": [_text(u, "song uri", 500, required=True) for u in uris],
        "match": [_text(m, "match pattern", 500, required=True) for m in match],
    }


def normalize_analysis(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    source = raw.get("source")
    if source not in ANALYSIS_SOURCES:
        raise ValueError(f"analysis source must be one of {', '.join(s for s in ANALYSIS_SOURCES if s)}")
    sections = []
    for s in raw.get("sections") or []:
        if not isinstance(s, dict):
            raise ValueError("each section must be an object")
        start = _num(s.get("start"), "section start", 0, MAX_SONG_S)
        end = _num(s.get("end"), "section end", start, MAX_SONG_S)
        level = s.get("level") or ""
        if level not in SECTION_LEVELS:
            raise ValueError("section level must be low, mid or high")
        sections.append(
            {
                "start": start,
                "end": end,
                "energy": _opt_num(s.get("energy"), "section energy", 0, 1),
                "level": level,
                "label": _text(s.get("label"), "section label", 40),
            }
        )
    energy = raw.get("energy") or []
    if not isinstance(energy, list) or len(energy) > MAX_ENERGY:
        raise ValueError(f"the energy curve takes at most {MAX_ENERGY} values")
    lyrics = []
    for line in raw.get("lyrics") or []:
        if not isinstance(line, dict):
            raise ValueError("each lyric line must be an object")
        lyrics.append({"t": _num(line.get("t"), "lyric time", 0, MAX_SONG_S), "text": _text(line.get("text"), "lyric", 300)})
    if len(lyrics) > MAX_LYRICS:
        raise ValueError(f"at most {MAX_LYRICS} lyric lines")
    beat_source = raw.get("beat_source")
    if beat_source not in BEAT_SOURCES:
        raise ValueError(f"beat source must be one of {', '.join(s for s in BEAT_SOURCES if s)}")
    return {
        "source": source,
        "beat_source": beat_source,
        "bpm": _opt_num(raw.get("bpm"), "BPM", 20, 300),
        "bpm_reported": _opt_num(raw.get("bpm_reported"), "reported BPM", 1, 1000),
        "beats": _times(raw.get("beats"), "beat", MAX_BEATS),
        "phase": _opt_num(raw.get("phase"), "beat phase", 0, MAX_SONG_S),
        "first_downbeat": _opt_num(raw.get("first_downbeat"), "first downbeat", 0, MAX_SONG_S),
        "beats_per_bar": int(_num(raw.get("beats_per_bar", 4), "beats per bar", 1, 12)),
        "bars": _times(raw.get("bars"), "bar", MAX_BEATS),
        "confidence": _opt_num(raw.get("confidence"), "grid confidence", 0, 1),
        "duration": _opt_num(raw.get("duration"), "analysed duration", 0, MAX_SONG_S),
        "duration_reported": _opt_num(raw.get("duration_reported"), "reported duration", 0, MAX_SONG_S),
        "sections": sorted(sections, key=lambda s: s["start"]),
        "energy": [_num(v, "energy value", 0, 1) for v in energy],
        "energy_rate": _opt_num(raw.get("energy_rate"), "energy rate", 0, 1000),
        "lyrics": sorted(lyrics, key=lambda line: line["t"]),
    }


def normalize_origin(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    kind = raw.get("kind") or "manual"
    if kind not in ORIGIN_KINDS:
        raise ValueError(f"show origin must be one of {', '.join(ORIGIN_KINDS)}")
    notes = raw.get("notes") or []
    if not isinstance(notes, list) or len(notes) > MAX_NOTES:
        raise ValueError(f"a show takes at most {MAX_NOTES} notes")
    return {
        "kind": kind,
        "label": _text(raw.get("label"), "origin label", 80),
        "notes": [_text(n, "note", 300) for n in notes],
    }


def _light_color(value: Any) -> str | list[int]:
    """A light colour: a CSS colour name, #rrggbb, or [r, g, b]."""
    if isinstance(value, list | tuple):
        if len(value) != 3:
            raise ValueError("a light colour list needs three numbers (r, g, b)")
        return [int(_num(v, "colour channel", 0, 255)) for v in value]
    text = str(value or "").strip().lower()
    if text.startswith("#") and len(text) == 7:
        try:
            int(text[1:], 16)
        except ValueError as err:
            raise ValueError(f"{value!r} is not a colour") from err
        return text
    try:
        color_name_to_rgb(text)
    except ValueError as err:
        raise ValueError(f"{value!r} is not a colour name or #rrggbb") from err
    return text


def normalize_look(hass: HomeAssistant | None, look: Any, kind: str) -> dict[str, Any]:
    if not isinstance(look, dict) or not look.get("type"):
        raise ValueError("a cue needs a look with a type")
    t = look["type"]
    if kind == KIND_LIGHT:
        if t == "off":
            return {"type": "off"}
        if t != "light":
            raise ValueError("a light lane's looks are {type: light, ...} or {type: off}")
        out: dict[str, Any] = {"type": "light"}
        if look.get("brightness") is not None:
            out["brightness"] = _num(look["brightness"], "light brightness", 0, 100)
        if look.get("color") is not None:
            out["color"] = _light_color(look["color"])
        if look.get("kelvin") is not None:
            out["kelvin"] = int(_num(look["kelvin"], "colour temperature", 1000, 12000))
        if look.get("effect"):
            out["effect"] = _text(look["effect"], "light effect", 60)
        if look.get("transition") is not None:
            out["transition"] = _num(look["transition"], "transition", 0, 60)
        return out
    if t == "color":
        color = parse_color(look.get("color"), 255)
        if color == RAINBOW or color == 254:
            raise ValueError("a colour look needs a colour (not rainbow or off)")
        return {"type": "color", "color": look.get("color")}
    if t == "playlist":
        raise ValueError("a playlist cannot be a show look")
    return copy.deepcopy(validate_action(hass, look))


def normalize_lane(hass: HomeAssistant | None, raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("each lane must be an object")
    name = _text(raw.get("name"), "lane name", 80) or f"Lane {index + 1}"
    fixtures = raw.get("fixtures") or []
    if isinstance(fixtures, str):
        fixtures = [fixtures]
    fixtures = [str(f).strip() for f in fixtures if str(f).strip()]
    if not fixtures:
        raise ValueError(f"{name}: pick at least one fixture")
    kinds = {fixture_kind(f, hass) for f in fixtures}
    if len(kinds) > 1:
        raise ValueError(f"{name}: one lane drives either curtains or lights, not both")
    kind = kinds.pop()
    fixtures = [f if kind == KIND_LIGHT else (f.upper() if _is_address(f) else f) for f in fixtures]

    cues = []
    for cue in raw.get("cues") or []:
        if not isinstance(cue, dict):
            raise ValueError(f"{name}: each cue must be an object")
        cues.append({"t": _num(cue.get("t"), f"{name}: cue time", 0, MAX_SONG_S), "look": normalize_look(hass, cue.get("look"), kind)})
    if len(cues) > MAX_CUES:
        raise ValueError(f"{name}: at most {MAX_CUES} cues")

    accents = []
    for a in raw.get("accents") or []:
        if not isinstance(a, dict):
            raise ValueError(f"{name}: each accent must be an object")
        start = _num(a.get("start"), f"{name}: accent start", 0, MAX_SONG_S)
        end = _num(a.get("end"), f"{name}: accent end", start, MAX_SONG_S)
        pattern = a.get("pattern", "beat")
        if pattern not in ACCENT_PATTERNS:
            raise ValueError(f"{name}: accent pattern must be one of {', '.join(ACCENT_PATTERNS)}")
        accent = {"start": start, "end": end, "pattern": pattern, "intensity": _num(a.get("intensity", 1), "accent intensity", 0, 1)}
        if pattern == "strobe":
            accent["rate"] = _num(a.get("rate", DEFAULT_STROBE_HZ), "strobe rate", 0.1, 30)
        accents.append(accent)
    if len(accents) > MAX_ACCENTS:
        raise ValueError(f"{name}: at most {MAX_ACCENTS} accents")

    keyframes = []
    for k in raw.get("brightness") or []:
        if not isinstance(k, dict):
            raise ValueError(f"{name}: each brightness keyframe must be an object")
        keyframes.append(
            {
                "t": _num(k.get("t"), f"{name}: brightness time", 0, MAX_SONG_S),
                "level": _num(k.get("level"), f"{name}: brightness level", 0, 100),
                "fade": _num(k.get("fade", 0), f"{name}: fade", 0, 600),
            }
        )
    if len(keyframes) > MAX_KEYFRAMES:
        raise ValueError(f"{name}: at most {MAX_KEYFRAMES} brightness keyframes")

    return {
        "id": _text(raw.get("id"), "lane id", 40) or uuid4().hex[:8],
        "name": name,
        "kind": kind,
        "fixtures": list(dict.fromkeys(fixtures)),
        "cues": sorted(cues, key=lambda c: c["t"]),
        "accents": sorted(accents, key=lambda a: a["start"]),
        "brightness": sorted(keyframes, key=lambda k: k["t"]),
    }


def _is_address(value: str) -> bool:
    parts = value.split(":")
    return len(parts) == 6 and all(len(p) == 2 for p in parts)


def normalize_anchor(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or len(raw) != 1 or next(iter(raw)) not in ANCHOR_KINDS:
        raise ValueError(f"a scene or moment needs one anchor: {', '.join(ANCHOR_KINDS)}")
    kind, value = next(iter(raw.items()))
    if kind == "t":
        return {"t": _num(value, "anchor time", 0, MAX_SONG_S)}
    if isinstance(value, bool) or not isinstance(value, int | float) or value != int(value):
        raise ValueError(f"a {kind} anchor needs a whole number")
    return {kind: int(_num(value, f"{kind} anchor", 0, MAX_ANCHOR_INDEX))}


def _transition(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text == "slide":
        return f"slide:{DEFAULT_SLIDE}"
    if text in TRANSITIONS or (text.startswith("slide:") and text[6:] in SLIDE_MOVEMENTS):
        return text
    raise ValueError(f"transition must be cut, glide, fade, slide or slide:<movement> ({', '.join(SLIDE_MOVEMENTS)})")


def _plan_lane(hass: HomeAssistant | None, raw: Any, lane: dict[str, Any]) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    name = lane["name"]
    accent = raw.get("accent")
    if accent is not None and accent not in PLAN_ACCENTS:
        raise ValueError(f"{name}: accent must be one of {', '.join(PLAN_ACCENTS)}")
    brightness = raw.get("brightness")
    if brightness is not None:
        if not isinstance(brightness, list | tuple) or len(brightness) != 2:
            raise ValueError(f"{name}: brightness must be [from, to]")
        brightness = [_num(b, f"{name}: brightness", 0, 100) for b in brightness]
    return {
        "look": None if raw.get("look") is None else normalize_look(hass, raw["look"], lane["kind"]),
        "accent": accent,
        "intensity": _opt_num(raw.get("intensity"), f"{name}: accent intensity", 0, 1),
        "brightness": brightness,
        "transition": _transition(raw.get("transition")),
    }


def _author(value: Any) -> str:
    by = value or "owner"
    if by not in PLAN_AUTHORS:
        raise ValueError(f"by must be one of {', '.join(PLAN_AUTHORS)}")
    return by


def normalize_plan(hass: HomeAssistant | None, raw: Any, lanes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A show plan, checked against the show's lanes; None when the show has none."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("a plan must be an object")
    by_id = {lane["id"]: lane for lane in lanes}
    palette = raw.get("palette") or []
    if not isinstance(palette, list) or len(palette) > MAX_PALETTE:
        raise ValueError(f"a plan's palette takes at most {MAX_PALETTE} colours")
    colours = []
    for colour in palette:
        text = str(colour).strip().lower()
        if len(text) != 7 or text[0] != "#" or any(c not in "0123456789abcdef" for c in text[1:]):
            raise ValueError(f"palette colour {colour!r} is not #rrggbb")
        colours.append(text)
    scenes_in = raw.get("scenes") or []
    moments_in = raw.get("moments") or []
    if not isinstance(scenes_in, list) or len(scenes_in) > MAX_SCENES:
        raise ValueError(f"a plan takes at most {MAX_SCENES} scenes")
    if not isinstance(moments_in, list) or len(moments_in) > MAX_MOMENTS:
        raise ValueError(f"a plan takes at most {MAX_MOMENTS} moments")
    scenes = []
    for scene in scenes_in:
        if not isinstance(scene, dict):
            raise ValueError("each scene must be an object")
        lane_settings = scene.get("lanes") or {}
        if not isinstance(lane_settings, dict):
            raise ValueError("a scene's lanes must be an object keyed by lane id")
        unknown = [str(k) for k in lane_settings if k not in by_id]
        if unknown:
            raise ValueError(f"the show has no lane {', '.join(unknown)}")
        scenes.append({
            "at": normalize_anchor(scene.get("at")),
            "label": _text(scene.get("label"), "scene label", 80),
            "by": _author(scene.get("by")),
            "lanes": {lane_id: _plan_lane(hass, value, by_id[lane_id]) for lane_id, value in lane_settings.items()},
        })
    moments = []
    for moment in moments_in:
        if not isinstance(moment, dict):
            raise ValueError("each moment must be an object")
        kind = moment.get("kind")
        if kind not in MOMENT_KINDS:
            raise ValueError(f"a moment's kind must be one of {', '.join(MOMENT_KINDS)}")
        targets = moment.get("lanes") or []
        if not isinstance(targets, list):
            raise ValueError("a moment's lanes must be a list of lane ids")
        unknown = [str(t) for t in targets if t not in by_id]
        if unknown:
            raise ValueError(f"the show has no lane {', '.join(unknown)}")
        low, high, default = MOMENT_LENGTHS[kind]
        moments.append({
            "at": normalize_anchor(moment.get("at")),
            "lanes": list(dict.fromkeys(targets)),
            "kind": kind,
            "length": _num(moment.get("length", default), f"{kind} length", low, high),
            "by": _author(moment.get("by")),
        })
    return {"palette": colours, "scenes": scenes, "moments": moments}


def normalize_show(hass: HomeAssistant | None, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("a show must be an object")
    name = _text(raw.get("name"), "show name", 80, required=True)
    lanes_in = raw.get("lanes") or []
    if not isinstance(lanes_in, list) or not 1 <= len(lanes_in) <= MAX_LANES:
        raise ValueError(f"a show needs 1 to {MAX_LANES} lanes")
    lanes = [normalize_lane(hass, lane, i) for i, lane in enumerate(lanes_in)]
    ids = [lane["id"] for lane in lanes]
    if len(set(ids)) != len(ids):
        raise ValueError("lane ids must be unique")
    return {
        "id": _text(raw.get("id"), "show id", 40) or uuid4().hex,
        "name": name,
        "origin": normalize_origin(raw.get("origin")),
        "song": normalize_song(raw.get("song")),
        "analysis": normalize_analysis(raw.get("analysis")),
        "lanes": lanes,
        "plan": normalize_plan(hass, raw.get("plan"), lanes),
    }


# ------------------------------------------------------------------- timelines
def beat_grid(analysis: dict[str, Any], start: float, end: float) -> list[float]:
    """Beat times in [start, end): the stored beats, else BPM + phase. Empty without either."""
    beats = analysis.get("beats") or []
    if beats:
        return [b for b in beats if start <= b < end]
    bpm = analysis.get("bpm")
    if not bpm:
        return []
    period = 60.0 / bpm
    phase = analysis.get("phase") or 0.0
    k = math.ceil((start - phase) / period - 1e-9)
    out = []
    t = phase + k * period
    while t < end - 1e-9:
        if t >= start - 1e-9:
            out.append(round(t, 6))
        k += 1
        t = phase + k * period
    return out


def downbeats(analysis: dict[str, Any], start: float, end: float) -> list[float]:
    bars = analysis.get("bars") or []
    if bars:
        return [b for b in bars if start <= b < end]
    per_bar = int(analysis.get("beats_per_bar") or 4)
    every = beat_grid(analysis, 0.0, end)
    first = analysis.get("first_downbeat")
    if first is None or not every:
        # Bars count from the first beat of the song.
        return [t for i, t in enumerate(every) if i % per_bar == 0 and t >= start]
    # Bars count from the beat nearest the first downbeat; beats before it are a pickup.
    anchor = min(range(len(every)), key=lambda i: abs(every[i] - first))
    return [t for i, t in enumerate(every) if i >= anchor and (i - anchor) % per_bar == 0 and t >= start]


def level_at(keyframes: list[dict[str, Any]], t: float, default: float) -> float:
    """The brightness track's level at time t: keyframes fade from the level before them."""
    level = default
    for k in keyframes:
        if k["t"] > t:
            break
        if k["fade"] > 0 and t < k["t"] + k["fade"]:
            share = (t - k["t"]) / k["fade"]
            return level + (k["level"] - level) * share
        level = k["level"]
    return level


def show_end(show: dict[str, Any]) -> float:
    """The last moment anything happens in the show, or the song's end if later."""
    last = show["song"].get("duration") or 0.0
    for lane in show["lanes"]:
        for cue in lane["cues"]:
            last = max(last, cue["t"])
        for accent in lane["accents"]:
            last = max(last, accent["end"])
        for k in lane["brightness"]:
            last = max(last, k["t"] + k["fade"])
    return last


def track_matches(show: dict[str, Any], track: Track | None) -> bool:
    """Whether a player's track is this show's song.

    `match` patterns (shell-style, case-insensitive) are tried on the content id,
    then the song's URIs, then title and artist. A show without any song identity
    follows whatever plays."""
    if track is None:
        return False
    song = show["song"]
    content = track.content_id.casefold()
    if song["match"]:
        return any(fnmatch.fnmatchcase(content, p.casefold()) for p in song["match"])
    if track.has_uri(song["uris"]):
        return True
    if song["title"]:
        if track.source:
            return track.called(song["title"], song["artist"])
        if track.title.casefold() != song["title"].casefold():
            return False
        return not song["artist"] or song["artist"].casefold() in track.artist.casefold()
    return not song["uris"]


# --------------------------------------------------------------------- settings
def normalize_player_settings(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    offset = int(_num(raw.get("offset_ms", 0), "player offset", -MAX_OFFSET_MS, MAX_OFFSET_MS))
    live = raw.get("live_delay_ms")
    if live is None and raw.get("live_offset_ms"):
        # 2.20.0 kept what came on top of the speaker's delay.
        live = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, offset + int(_num(raw["live_offset_ms"], "Spotify Connect offset", -MAX_OFFSET_MS, MAX_OFFSET_MS))))
    listener = normalize_listener(raw.get("listener"))
    measured = raw.get("measured_delay_ms")
    return {
        "offset_ms": offset,
        "live_delay_ms": None if live is None else int(_num(live, "Spotify Connect delay", -MAX_OFFSET_MS, MAX_OFFSET_MS)),
        **({"listener": listener} if listener else {}),
        **({"measured_delay_ms": int(_num(measured, "measured delay", -MAX_OFFSET_MS, MAX_OFFSET_MS))} if measured is not None else {}),
    }


def normalize_listener(raw: Any) -> dict[str, Any] | None:
    """The program that finds the beats while this player plays (listening.py): its address, and the silent speaker to put in the group."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise ValueError("a listener has an address")
    address = str(raw.get("address") or "").strip()
    if not address:
        return None
    if "://" not in address:
        address = f"http://{address}"
    try:
        url = URL(address)
        good = url.scheme in ("http", "https") and bool(url.host) and not url.user and not url.query_string and not url.fragment
    except ValueError:
        good = False
    if not good or len(address) > 200:
        raise ValueError("Enter the listener's address like this: http://192.0.2.10:8791")
    speaker = str(raw.get("speaker") or "").strip() or None
    if speaker is not None and not speaker.startswith("media_player."):
        raise ValueError(f"{speaker} is not a media player")
    return {"address": address.rstrip("/"), "speaker": speaker}


MAX_AUTO_FIXTURES = 16


def normalize_auto_settings(hass: HomeAssistant | None, raw: Any) -> dict[str, Any]:
    """Auto shows for one media player.

    enabled:  react when a song starts on the player
    fixtures: curtains (address, device id, curtain entity) and lights for drafts and the
              fallback; empty means every curtain. A saved show keeps its own lanes, limited
              to these fixtures when some are given.
    draft:    draft a show from Music Assistant's analysis when no saved show matches
    fallback: a curtain look while a song without a show plays, or None (see cover)
    cover:    with no fallback look: the album cover's colours until a show is ready, and for songs without one;
              False keeps whatever is showing
    """
    raw = raw if isinstance(raw, dict) else {}
    fixtures = raw.get("fixtures") or []
    if isinstance(fixtures, str):
        fixtures = [fixtures]
    if not isinstance(fixtures, list) or len(fixtures) > MAX_AUTO_FIXTURES:
        raise ValueError(f"auto shows take at most {MAX_AUTO_FIXTURES} fixtures")
    fixtures = [str(f).strip() for f in fixtures if str(f).strip()]
    fixtures = [f.upper() if _is_address(f) else f for f in fixtures]
    fallback = raw.get("fallback")
    return {
        "enabled": bool(raw.get("enabled", False)),
        "fixtures": list(dict.fromkeys(fixtures)),
        "draft": bool(raw.get("draft", True)),
        "fallback": None if not fallback else normalize_look(hass, fallback, KIND_CURTAIN),
        "cover": bool(raw.get("cover", True)),
    }


def normalize_fixture_settings(raw: Any, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    previous = previous or {}
    out = {
        "offset_ms": int(_num(raw.get("offset_ms", 0), "fixture offset", -MAX_OFFSET_MS, MAX_OFFSET_MS)),
        "budget": _num(raw.get("budget", DEFAULT_BUDGET), "command budget", 0.1, 50),
        "relay": bool(raw.get("relay", False)),
        "strobe_max_hz": _num(raw.get("strobe_max_hz", DEFAULT_STROBE_HZ), "strobe cap", 0.1, MAX_STROBE_HZ),
        "strobe_warning_accepted": bool(raw.get("strobe_warning_accepted", False)),
    }
    if out["strobe_max_hz"] > SAFE_STROBE_HZ and not out["strobe_warning_accepted"]:
        raise ValueError(
            "More than 3 flashes per second can trigger seizures (WCAG 2.3.1). "
            "To raise the strobe cap, also set strobe_warning_accepted."
        )
    # The brightness test's answer is kept by the test, never by a settings save.
    for key in ("brightness_packet", "brightness_flicker", "brightness_tested"):
        if key in previous:
            out[key] = previous[key]
    return out


class ShowStore:
    """Shows and their settings in `.storage/curtain_studio.shows`."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}.shows")
        self.data: dict[str, Any] = {"shows": [], "settings": {"players": {}, "fixtures": {}, "auto": {}}}

    async def async_load(self) -> None:
        stored = await self.store.async_load()
        if not isinstance(stored, dict):
            return
        self.data["shows"] = [s for s in stored.get("shows", []) if isinstance(s, dict) and s.get("id")]
        for show in self.data["shows"]:
            # Shows saved before 2.6 have no origin: they were made by hand.
            show.setdefault("origin", {"kind": "manual", "label": "", "notes": []})
        settings = stored.get("settings")
        if isinstance(settings, dict):
            self.data["settings"] = {
                # Those of 2.20.0 have `live_offset_ms`, which normalize_player_settings turns into live_delay_ms.
                "players": {p: normalize_player_settings(v) if isinstance(v, dict) and "live_offset_ms" in v else v
                            for p, v in (settings.get("players") or {}).items()},
                "fixtures": dict(settings.get("fixtures") or {}),
                "auto": {p: {**v, "fallback": current(v["fallback"])} if isinstance(v, dict) and "fallback" in v else v
                         for p, v in (settings.get("auto") or {}).items()},
                "music_list": dict(settings["music_list"]) if isinstance(settings.get("music_list"), dict) else {},
                "wokal_scene": scene if (scene := settings.get("wokal_scene")) in CHOICES else "auto" if scene in RETIRED else "ground",
                "scene_colours": settings.get("scene_colours") if settings.get("scene_colours") in STRENGTHS else OWN,
                "beat_light": settings.get("beat_light") is True,
                "light_with_music": settings.get("light_with_music") is not False,
            }

    async def _save(self) -> None:
        await self.store.async_save(self.data)
        self._notify()

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_SHOWS)

    # ----------------------------------------------------------------- shows
    def show(self, show_id: str) -> dict[str, Any]:
        for show in self.data["shows"]:
            if show["id"] == show_id:
                return show
        for show in self.data["shows"]:
            if show["name"].casefold() == str(show_id).casefold():
                return show
        raise ValueError(f"show {show_id!r} not found")

    def summary(self) -> list[dict[str, Any]]:
        return [
            {
                "id": s["id"],
                "name": s["name"],
                "origin": copy.deepcopy(s.get("origin") or {"kind": "manual", "label": "", "notes": []}),
                "song": copy.deepcopy(s["song"]),
                "lanes": [{"id": lane["id"], "name": lane["name"], "fixtures": list(lane["fixtures"])} for lane in s["lanes"]],
                "analysis_source": s["analysis"]["source"],
                "updated": s.get("updated"),
            }
            for s in self.data["shows"]
        ]

    async def save_show(self, raw: dict[str, Any]) -> dict[str, Any]:
        show = normalize_show(self.hass, raw)
        now = dt_util.utcnow().isoformat()
        for i, old in enumerate(self.data["shows"]):
            if old["id"] == show["id"]:
                show["created"] = old.get("created", now)
                show["updated"] = now
                self.data["shows"][i] = show
                break
        else:
            if len(self.data["shows"]) >= MAX_SHOWS:
                raise ValueError(f"at most {MAX_SHOWS} shows")
            show["created"] = show["updated"] = now
            self.data["shows"].append(show)
        await self._save()
        return copy.deepcopy(show)

    async def delete_show(self, show_id: str) -> None:
        show = self.show(show_id)
        self.data["shows"] = [s for s in self.data["shows"] if s["id"] != show["id"]]
        await self._save()

    # -------------------------------------------------------------- settings
    def settings(self) -> dict[str, Any]:
        return copy.deepcopy(self.data["settings"])

    @property
    def cover_share(self) -> float:
        """How much of a universal choreography's colours comes from the album cover, by the owner's setting for the scenes' colours."""
        return COVER_SHARE[self.data["settings"].get("scene_colours", OWN)]

    def player_offset(self, entity_id: str) -> float:
        return self.data["settings"]["players"].get(entity_id, {}).get("offset_ms", 0) / 1000.0

    def live_delay(self, entity_id: str) -> float | None:
        """The speaker's delay for the songs of a live source, whose position is where the source is: the owner's, or else the one measured
        from the sound (recording.py), or the usual one. None: there is no listener either, so the delay of the player's other songs holds."""
        player = self.data["settings"]["players"].get(entity_id, {})
        if (ms := player.get("live_delay_ms")) is not None:
            return ms / 1000.0
        return self.usual_delay(entity_id) if player.get("listener") or player.get("measured_delay_ms") is not None else None

    def usual_delay(self, entity_id: str) -> float:
        """How late this player plays a song of a live source after a whole one, whatever its owner has set."""
        measured = self.measured_delay(entity_id)
        return USUAL_DELAY_S if measured is None else measured

    def measured_delay(self, entity_id: str) -> float | None:
        """The delay of live sources that recording.py measured on this player."""
        ms = self.data["settings"]["players"].get(entity_id, {}).get("measured_delay_ms")
        return None if ms is None else ms / 1000.0

    def delay_is_measured(self, entity_id: str) -> bool:
        """Whether live_delay is the measured one: the owner has set none."""
        return self.measured_delay(entity_id) is not None and self.data["settings"]["players"][entity_id].get("live_delay_ms") is None

    async def keep_measured_delay(self, entity_id: str, seconds: float) -> None:
        """What recording.py found. Small differences are left alone, so that the lights don't move with every song."""
        ms, before = round(seconds * 1000), self.measured_delay(entity_id)
        if abs(ms) <= MAX_OFFSET_MS and (before is None or abs(ms - before * 1000) >= MEASURED_STEP_MS):
            await self.save_settings({"players": {entity_id: {"measured_delay_ms": ms}}})

    def listeners(self) -> dict[str, dict[str, Any]]:
        """By media player: the programs that find the beats while it plays."""
        return {p: s["listener"] for p, s in self.data["settings"]["players"].items() if s.get("listener")}

    def fixture_settings(self, fixture_id: str) -> dict[str, Any]:
        stored = self.data["settings"]["fixtures"].get(fixture_id, {})
        return normalize_fixture_settings(stored, stored)

    def auto_settings(self) -> dict[str, dict[str, Any]]:
        """Auto shows by media player, validated (a look that no longer exists drops out)."""
        out: dict[str, dict[str, Any]] = {}
        for entity_id, value in self.data["settings"].get("auto", {}).items():
            try:
                out[entity_id] = normalize_auto_settings(self.hass, value)
            except ValueError:
                out[entity_id] = normalize_auto_settings(self.hass, {**value, "fallback": None})
                out[entity_id]["fallback_error"] = "the fallback look no longer exists"
        return out

    async def save_settings(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Merge player, fixture and auto-show settings into the stored ones.

        An auto-show entry set to None removes it."""
        players = raw.get("players") or {}
        fixtures = raw.get("fixtures") or {}
        auto = raw.get("auto") or {}
        if not isinstance(players, dict) or not isinstance(fixtures, dict) or not isinstance(auto, dict):
            raise ValueError("players, fixtures and auto must be objects keyed by entity or fixture id")
        new_auto = dict(self.data["settings"].get("auto", {}))
        for entity_id, value in auto.items():
            if not str(entity_id).startswith("media_player."):
                raise ValueError(f"{entity_id} is not a media player")
            if value is None:
                new_auto.pop(entity_id, None)
            else:
                new_auto[entity_id] = normalize_auto_settings(self.hass, {**new_auto.get(entity_id, {}), **value})
        new_players = dict(self.data["settings"]["players"])
        for entity_id, value in players.items():
            if not str(entity_id).startswith("media_player."):
                raise ValueError(f"{entity_id} is not a media player")
            new_players[entity_id] = normalize_player_settings({**new_players.get(entity_id, {}), **(value or {})})
        new_fixtures = dict(self.data["settings"]["fixtures"])
        for fixture_id, value in fixtures.items():
            key = str(fixture_id).strip()
            key = key.upper() if _is_address(key) else key
            previous = new_fixtures.get(key, {})
            new_fixtures[key] = normalize_fixture_settings({**previous, **(value or {})}, previous)
        scene = raw.get("wokal_scene", self.data["settings"].get("wokal_scene", "ground"))
        if scene not in ("ground", *CHOICES):
            raise ValueError("Unknown Wokal scene")
        selection = raw.get("music_list", self.data["settings"].get("music_list", {}))
        colours = raw.get("scene_colours", self.data["settings"].get("scene_colours", OWN))
        if colours not in STRENGTHS:
            raise ValueError(f"scene colours must be one of {', '.join(STRENGTHS)}")
        beat_light = raw.get("beat_light", self.data["settings"].get("beat_light", False))
        if not isinstance(beat_light, bool):
            raise ValueError("the beat light is on or off")
        with_music = raw.get("light_with_music", self.light_with_music)
        if not isinstance(with_music, bool):
            raise ValueError("light with music is on or off")
        self.data["settings"] = {
            "music_list": selection, "players": new_players, "fixtures": new_fixtures, "auto": new_auto, "wokal_scene": scene,
            "scene_colours": colours, "beat_light": beat_light, "light_with_music": with_music,
        }
        await self._save()
        return self.settings()

    @property
    def light_with_music(self) -> bool:
        """Whether songs get their lights by themselves (docs/adr/045)."""
        return self.data["settings"].get("light_with_music", True)

    def brightness_packet(self, address: str) -> bool:
        """Whether the owner confirmed that one D0 packet dims a shown picture (hardware check 3)."""
        return self.data["settings"]["fixtures"].get(address.upper(), {}).get("brightness_packet") is True

    async def record_brightness_test(self, address: str, *, works: bool, flicker: bool) -> dict[str, Any]:
        key = address.upper()
        fixtures = dict(self.data["settings"]["fixtures"])
        entry = dict(fixtures.get(key, {}))
        entry.update(brightness_packet=bool(works), brightness_flicker=bool(flicker), brightness_tested=dt_util.utcnow().isoformat())
        fixtures[key] = entry
        self.data["settings"] = {**self.data["settings"], "fixtures": fixtures}
        await self._save()
        return dict(entry)
