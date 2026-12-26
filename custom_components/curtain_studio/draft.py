"""The rule-based draft: a show for a song from its analysis, without AI (plan, *AI drafts*, last point).

Rules, per section of the song (analysis.py splits it where the energy changes):

- **Looks.** Low sections get calm looks, mid sections moving ones, high sections lively
  ones. Curtain looks are smooth effects (the curtain moves the picture itself after one
  upload) and built-in scenes. Live effects are left out on purpose: they upload a
  picture every few hundred milliseconds, and the Bluetooth link would then have no room
  for beat accents. The same level keeps its look through the song (a chorus looks like
  the last chorus); two sections of the same level in a row, and every 16 bars of a long
  section, take the next look.
- **Cues** start each section on its first bar; the first look starts with the song.
- **Brightness track.** One keyframe per cue: low 35 %, mid 60 %, high 100 %. Sections with
  accents rest lower (mid 50 %, high 60 %) so a pulse has room to rise. Going down fades
  over two bars (at most 4 s); going up jumps on the downbeat. Fades only where the
  curtain can dim without an upload (Brightness test passed, or a scene).
- **Accents.** High sections pulse on every beat when the fixture's budget and flash cap
  allow two commands per beat; otherwise on every bar. Mid sections pulse on every bar,
  softer. Low sections have none. Accents start after the section's first beat, which
  the cue itself marks (a pulse at the cue's moment would collide with it). On a curtain
  they stop a bar before the next cue, while the next picture uploads. Curtain accents
  only where the curtain can dim the look without an upload, and not when the
  Brightness test saw a flicker.
- **Lights** follow the same sections: dim warm light in low sections, colour by level
  (or colour temperature), pulses like the curtain. Relay lights and lights that cannot
  dim only switch: on in high sections, off otherwise.

The rules write a show plan (plan.py, docs/adr/008): one scene per look change (each section's first
bar, and every 16 bars of a long section), anchored on its bar, with each lane's look, accent and
brightness. plan.py compiles it into cues, accents and brightness, so the draft and designed shows share
one compiler; the result is the same as the draft made before plans existed.

Choices that vary between songs (which look, which colour) come from a checksum of the
song, so a song gets the same draft every time. The draft then goes through the budget
checker (budget.py); accents it would drop make the lane fall back from beats to bars,
and whatever is still dropped is listed in the show's notes.
"""

from __future__ import annotations

import colorsys
import copy
import zlib
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

from .budget import FixtureProfile, is_native
from .color import NAMED
from .plan import ACCENT_AFTER_CUE_S, GLIDE_BARS, MAX_GLIDE_S, LaneFacts, compile_plan, fit_budgets
from .showmodel import KIND_CURTAIN, MAX_BEATS, beat_grid, downbeats, normalize_show

if TYPE_CHECKING:
    from .fixtures import CurtainFixture, LightFixture
    from .runner import ShowManager

RULES_LABEL = "Rule-based draft"
CALIBRATION_LABEL = "Calibration"
FALLBACK_LABEL = "Fallback look"

LEVELS = ("low", "mid", "high")
SCENE_LABELS = {"low": "Calm", "mid": "Moving", "high": "Lively"}
CURTAIN_LOOKS: dict[str, list[dict[str, Any]]] = {
    "low": [
        {"type": "effect", "effect": "glow", "params": {"color": "warm", "pattern": "gradient", "speed": 25}},
        {"type": "effect", "effect": "star_drift", "params": {"color": "ice", "density": 2, "speed": 20}},
        {"type": "scene", "scene": 41, "speed": 30},
    ],
    "mid": [
        {"type": "effect", "effect": "rainbow_scroll", "params": {"direction": "left", "speed": 35}},
        {"type": "effect", "effect": "bubbles", "params": {"color": "cool", "count": 4, "speed": 45}},
        {"type": "scene", "scene": 8, "speed": 50},
    ],
    "high": [
        {"type": "effect", "effect": "rain_drift", "params": {"color": "party", "density": 5, "speed": 75}},
        {"type": "scene", "scene": 57, "speed": 80},
        {"type": "effect", "effect": "bubbles", "params": {"color": "party", "count": 7, "speed": 75}},
        {"type": "scene", "scene": 17, "speed": 70},
    ],
}
LIGHT_COLORS: dict[str, list[str]] = {
    "low": ["orange", "goldenrod", "coral"],
    "mid": ["deepskyblue", "mediumpurple", "turquoise", "orchid"],
    "high": ["magenta", "red", "blue", "lime", "gold"],
}
LIGHT_KELVIN = {"low": 2700, "mid": 3500, "high": 5000}
CURTAIN_LEVEL = {"low": 35.0, "mid": 60.0, "high": 100.0}
LIGHT_LEVEL = {"low": 25.0, "mid": 60.0, "high": 100.0}
ACCENT_BASE = {"mid": 50.0, "high": 60.0}  # rest level when the section has accents
ACCENT_INTENSITY = {"mid": 0.6, "high": 1.0}
FADE_DOWN_BARS = GLIDE_BARS  # a light's look glides down like the compiler's cut does on a brightness track
MAX_FADE_S = MAX_GLIDE_S
REFRESH_EVERY_BARS = 16
REFRESH_MIN_BARS = 24
CALIBRATION_REST = 15.0
WHITE_PICTURE = {"type": "picture", "frame": [255] * 400}


def song_seed(song: dict[str, Any]) -> int:
    key = "|".join([song.get("title") or "", song.get("artist") or "", *(song.get("uris") or [])[:1]])
    return zlib.crc32(key.casefold().encode())


def section_level(section: dict[str, Any]) -> str:
    if section.get("level") in LEVELS:
        return section["level"]
    energy = section.get("energy")
    if energy is None:
        return "mid"
    return "low" if energy < 0.33 else "high" if energy > 0.66 else "mid"


def bar_seconds(analysis: dict[str, Any]) -> float | None:
    bpm = analysis.get("bpm")
    return (analysis.get("beats_per_bar") or 4) * 60.0 / bpm if bpm else None


def plan_cues(analysis: dict[str, Any], duration: float) -> list[dict[str, Any]]:
    """Cue moments: each section's first bar (the first cue at 0), and every 16 bars of a long section.

    Each entry: {"t", "end", "level", "refresh"} where refresh counts the cues inside one section."""
    sections = analysis.get("sections") or [{"start": 0.0, "end": duration, "energy": None}]
    bars = downbeats(analysis, 0.0, duration + 1.0)
    bar = bar_seconds(analysis)
    out: list[dict[str, Any]] = []
    for s in sections:
        start = s["start"]
        if out and bars:
            start = min(bars, key=lambda b: abs(b - start))
        if not out:
            start = 0.0
        elif start <= out[-1]["t"] + (bar or 1.0) - 1e-6:
            continue  # snapped onto the previous cue: one section too short for its own look
        level = section_level(s)
        end = s["end"]
        out.append({"t": round(start, 4), "end": end, "level": level, "refresh": 0})
        own = [b for b in bars if start - 1e-6 <= b < end - 1e-6]  # the section's bars, from its first one
        if bar and len(own) >= REFRESH_MIN_BARS:
            k, n = REFRESH_EVERY_BARS, 1
            while k < len(own) and own[k] < end - 8 * bar:
                out.append({"t": round(own[k], 4), "end": end, "level": level, "refresh": n})
                k += REFRESH_EVERY_BARS
                n += 1
    for a, b in zip(out, out[1:], strict=False):
        a["end"] = b["t"]
    if out:
        out[-1]["end"] = max(out[-1]["end"], duration)
    return out


def accent_pattern(analysis: dict[str, Any], profile: FixtureProfile, level: str) -> str | None:
    """Beats when two commands per beat fit the budget and the flash cap; else bars; none for low."""
    bpm = analysis.get("bpm")
    if level == "low" or not bpm or level not in ACCENT_INTENSITY:
        return None
    beat = 60.0 / bpm
    bar = beat * (analysis.get("beats_per_bar") or 4)
    if level == "high" and beat >= 2 * profile.interval - 1e-6 and 1.0 / beat <= profile.strobe_max_hz + 1e-6:
        return "beat"
    if bar >= 2 * profile.interval - 1e-6 and 1.0 / bar <= profile.strobe_max_hz + 1e-6:
        return "bar"
    return None


class _Rotation:
    """Which variant of a level's looks a cue takes: the same per level, the next one in a row."""

    def __init__(self, seed: int) -> None:
        self.base = {level: (seed >> (8 * i)) & 0xFF for i, level in enumerate(LEVELS)}
        self.previous: tuple[str, int] | None = None

    def next(self, level: str) -> int:
        """A cue right after one of the same level (the next section, or 16 bars on) takes the next look."""
        variant = self.previous[1] + 1 if self.previous is not None and self.previous[0] == level else 0
        self.previous = (level, variant)
        return self.base[level] + variant


def _fade(previous: float | None, level: float, bar: float | None, can_fade: bool) -> float:
    if not can_fade or previous is None or level >= previous or not bar:
        return 0.0
    return round(min(MAX_FADE_S, FADE_DOWN_BARS * bar), 3)


def curtain_lane(
    lane_id: str, fixture: CurtainFixture, cues: list[dict[str, Any]], analysis: dict[str, Any], seed: int, hass: HomeAssistant | None
) -> tuple[dict[str, Any], list[dict[str, Any]], LaneFacts, list[str]]:
    """A curtain's lane (without a timeline yet), its settings for each cue's scene, its facts and notes."""
    profile = fixture.profile()
    flicker = bool(fixture.settings.get("brightness_flicker"))
    pictures_dim = profile.brightness_packet and not flicker
    rotation = _Rotation(seed)
    lane: dict[str, Any] = {"id": lane_id, "name": profile.name, "fixtures": [profile.id], "cues": [], "accents": [], "brightness": []}
    settings: list[dict[str, Any]] = []
    notes: list[str] = []
    skipped = False
    for cue in cues:
        looks = [look for look in CURTAIN_LOOKS[cue["level"]] if profile.scenes or look["type"] != "scene"]
        look = copy.deepcopy(looks[rotation.next(cue["level"]) % len(looks)])
        can_dim = is_native(hass, look) or pictures_dim
        pattern = accent_pattern(analysis, profile, cue["level"])
        if pattern and not can_dim:
            skipped, pattern = True, None
        level = ACCENT_BASE[cue["level"]] if pattern else CURTAIN_LEVEL[cue["level"]]
        # A lower level glides down over two bars where the look dims without an upload; a higher one jumps (plan.py, glide).
        settings.append({"look": look, "accent": pattern or "none", "intensity": ACCENT_INTENSITY[cue["level"]] if pattern else None,
                         "brightness": [level, level], "transition": "glide"})
    if skipped:
        why = "its Brightness test detected flicker" if profile.brightness_packet else "its Brightness test has not passed"
        notes.append(f"{profile.name}: no accents on pictures, because {why} (Settings → Brightness test). Scenes still pulse.")
    return lane, settings, LaneFacts(pictures_dim=pictures_dim, strobe_hz=profile.strobe_max_hz), notes


def light_lane(
    lane_id: str, fixture: LightFixture, cues: list[dict[str, Any]], analysis: dict[str, Any], seed: int
) -> tuple[dict[str, Any], list[dict[str, Any]], LaneFacts, list[str]]:
    """A light's lane (without a timeline yet), its settings for each cue's scene, its facts and notes."""
    profile = fixture.profile()
    caps = profile.capabilities
    bar = bar_seconds(analysis)
    rotation = _Rotation(seed ^ zlib.crc32(profile.id.encode()))
    lane: dict[str, Any] = {"id": lane_id, "name": profile.name, "fixtures": [profile.id], "cues": [], "accents": [], "brightness": []}
    settings: list[dict[str, Any]] = []
    notes: list[str] = []
    dims = "brightness" in caps and not profile.relay
    if not dims:
        notes.append(f"{profile.name}: {'uses a relay' if profile.relay else 'cannot dim'}, so it is on during loud parts and off the rest of the time.")
    previous_level: float | None = None
    current: dict[str, Any] | None = None
    for cue in cues:
        variant = rotation.next(cue["level"])
        if not dims:
            look = {"type": "light"} if cue["level"] == "high" else {"type": "off"}
            settings.append({"look": None if look == current else look, "accent": "none", "transition": "cut"})  # one cue per change
            current = look
            continue
        pattern = accent_pattern(analysis, profile, cue["level"])
        level = ACCENT_BASE[cue["level"]] if pattern else LIGHT_LEVEL[cue["level"]]
        look = {"type": "light", "brightness": level}
        if "color" in caps:
            colors = LIGHT_COLORS[cue["level"]]
            look["color"] = colors[variant % len(colors)]
        elif "color_temp" in caps:
            look["kelvin"] = LIGHT_KELVIN[cue["level"]]
        fade = _fade(previous_level, level, bar, True)
        if fade:
            look["transition"] = fade
        settings.append({"look": look, "accent": pattern or "none", "intensity": ACCENT_INTENSITY[cue["level"]] if pattern else None,
                         "transition": "cut"})
        previous_level = level
    return lane, settings, LaneFacts(strobe_hz=profile.strobe_max_hz), notes


def _anchor(index: int, t: float, bars: list[float]) -> dict[str, Any]:
    """The song's start, else the cue's bar (cues sit on downbeats), else its time."""
    if index == 0:
        return {"t": 0.0}
    for n, bar in enumerate(bars):
        if abs(round(bar, 4) - t) < 1e-6:
            return {"bar": n}
    return {"t": t}


def _opening_look(opening: dict[str, Any] | None, analysis: dict[str, Any], duration: float) -> dict[str, Any] | None:
    """Keep the original scene and add the measured rhythm when an auto draft is ready."""
    if not opening or opening.get("type") not in ("prelude", "choreography"):
        return None
    return {**opening, "times": beat_grid(analysis, 0, duration)[:MAX_BEATS], "strong": downbeats(analysis, 0, duration)[:MAX_BEATS]}


def build_draft(
    song: dict[str, Any], analysis: dict[str, Any], fixtures: list[CurtainFixture | LightFixture], hass: HomeAssistant | None = None,
    *, opening: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """The rule-based show (not yet validated) and the notes on what it left out.

    The rules make a plan, one scene per look change, which plan.py compiles into the lanes."""
    duration = song.get("duration") or analysis.get("duration") or 0.0
    if not duration:
        raise ValueError("a draft needs the song's duration")
    if not fixtures:
        raise ValueError("a draft needs at least one curtain or light")
    seed = song_seed(song)
    cues = plan_cues(analysis, duration)
    notes: list[str] = []
    lanes: list[dict[str, Any]] = []
    per_lane: dict[str, list[dict[str, Any]]] = {}
    facts: dict[str, LaneFacts] = {}
    scene = _opening_look(opening, analysis, duration)
    for i, fx in enumerate(fixtures, start=1):
        if fx.kind == KIND_CURTAIN and scene:
            lane = {"id": f"curtain-{i}", "name": fx.name, "fixtures": [fx.id], "cues": [], "accents": [], "brightness": []}
            settings = [{"look": scene} if n == 0 else {} for n in range(len(cues))]
            lane_facts, more = LaneFacts(), []
        elif fx.kind == KIND_CURTAIN:
            lane, settings, lane_facts, more = curtain_lane(f"curtain-{i}", fx, cues, analysis, seed, hass)
        else:
            lane, settings, lane_facts, more = light_lane(f"light-{i}", fx, cues, analysis, seed)
        lanes.append(lane)
        per_lane[lane["id"]], facts[lane["id"]] = settings, lane_facts
        notes += more
    bars = downbeats(analysis, 0.0, duration + 1.0)
    scenes = [
        {
            "at": _anchor(n, cue["t"], bars),
            "label": SCENE_LABELS[cue["level"]] + (", next look" if cue["refresh"] else ""),
            "by": "rules",
            "lanes": {lane_id: settings[n] for lane_id, settings in per_lane.items()},
        }
        for n, cue in enumerate(cues)
    ]
    confidence = analysis.get("confidence")
    if confidence is not None and confidence < 0.2:
        notes.insert(0, f"The beat grid does not match the song's energy curve well (confidence {confidence:.2f}), so accents may miss the beat.")
    reported, used = analysis.get("duration_reported"), analysis.get("duration")
    if reported and used and abs(reported - used) > 0.01:
        notes.append(f"Time scale based on Music Assistant's tempo: the song lasts {used:.2f} s, not the reported {reported:g} s.")
    title = " – ".join(x for x in (song.get("artist"), song.get("title")) if x) or "Song"
    show = {
        "name": title[:80],
        "origin": {"kind": "rules", "label": RULES_LABEL, "notes": []},
        "song": song,
        "analysis": analysis,
        "lanes": lanes,
        "plan": {"palette": [], "scenes": scenes, "moments": []},
    }
    planned = normalize_show(hass, show)
    compiled, report = compile_plan(planned, None, hass=hass, facts=facts)
    show["lanes"] = [lane for lane in compiled if lane["cues"]]
    show["plan"] = planned["plan"]
    notes += [entry["message"] for entry in report]
    return show, notes


async def make_draft(
    hass: HomeAssistant, manager: ShowManager, song: dict[str, Any], analysis: dict[str, Any], fixtures: list[CurtainFixture | LightFixture],
    *, opening: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The draft, validated and checked against the fixtures' budgets: {"show", "issues", "notes"}."""
    raw, notes = build_draft(song, analysis, fixtures, hass, opening=opening)
    return await _checked(hass, manager, raw, notes)


async def make_live_draft(
    hass: HomeAssistant,
    manager: ShowManager,
    song: dict[str, Any],
    analysis: dict[str, Any],
    fixtures: list[CurtainFixture | LightFixture],
    palette: dict[str, Any] | None,
    *, opening: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The live-beats draft for a song's first play, validated and checked: {"show", "issues", "notes"}."""
    raw, notes = build_live_draft(song, analysis, fixtures, palette, hass, opening=opening)
    return await _checked(hass, manager, raw, notes)


async def _checked(hass: HomeAssistant, manager: ShowManager, raw: dict[str, Any], notes: list[str]) -> dict[str, Any]:
    """Validate a drafted show and fit it into the budgets: crowded lanes pulse on bars instead of beats."""
    show, issues, changes = await fit_budgets(hass, manager, raw)
    notes += [message for _lane, message in changes]
    notes += [i["message"] for i in issues]
    show["origin"]["notes"] = [n[:300] for n in notes][:50]
    return {"show": show, "issues": issues, "notes": notes}


def calibration_show(
    song: dict[str, Any],
    analysis: dict[str, Any],
    fixtures: list[CurtainFixture | LightFixture],
    *,
    bars_only: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """A test show that flashes every fixture on every fitted beat of the playing song.

    The owner listens and nudges the speaker delay until the flashes land on the beat.
    Beats when the budget and the flash cap allow two commands a beat, else bars. With `bars_only` (the
    click track's guided sync) every fixture flashes once a bar, on the high click."""
    duration = song.get("duration") or analysis.get("duration") or 0.0
    lanes: list[dict[str, Any]] = []
    notes: list[str] = []
    for i, fx in enumerate(fixtures, start=1):
        profile = fx.profile()
        pattern = accent_pattern(analysis, profile, "high")
        if bars_only and pattern == "beat":
            pattern = "bar"
        if fx.kind == KIND_CURTAIN:
            look = WHITE_PICTURE if profile.brightness_packet else {"type": "color", "color": "white"}
            lane = {"id": f"curtain-{i}", "name": profile.name, "fixtures": [profile.id],
                    "cues": [{"t": 0.0, "look": copy.deepcopy(look)}],
                    "brightness": [{"t": 0.0, "level": CALIBRATION_REST, "fade": 0}]}
        else:
            if profile.relay:
                notes.append(f"{profile.name}: skipped. It is switched by a relay, and flashing would wear the relay out.")
                continue
            if "brightness" not in profile.capabilities:
                # It can only switch: off, and on for a moment once a bar (a slow pace within any budget).
                bar = bar_seconds(analysis)
                first = analysis.get("first_downbeat") or 0.0
                if not bar:
                    notes.append(f"{profile.name}: left out, the song has no tempo to blink to.")
                    continue
                lanes.append({"id": f"light-{i}", "name": profile.name, "fixtures": [profile.id],
                              "cues": [{"t": 0.0, "look": {"type": "off"}}], "brightness": [],
                              "accents": [{"start": first, "end": duration, "pattern": "strobe", "rate": round(max(0.1, 1.0 / bar), 6), "intensity": 1.0}]})
                if not bars_only:
                    notes.append(f"{profile.name}: cannot dim, so it switches on briefly on every bar.")
                continue
            look = {"type": "light", "brightness": CALIBRATION_REST}
            if "color" in profile.capabilities:
                look["color"] = "white"
            lane = {"id": f"light-{i}", "name": profile.name, "fixtures": [profile.id], "cues": [{"t": 0.0, "look": look}], "brightness": []}
        if pattern is None:
            notes.append(f"{profile.name}: left out because its budget is too small for two commands per bar.")
            continue
        if pattern == "bar" and not bars_only:
            notes.append(f"{profile.name}: flashes on every bar, because flashing on every beat would exceed its budget or flash cap.")
        lane["accents"] = [{"start": 0.0, "end": duration, "pattern": pattern, "intensity": 1.0}]
        lanes.append(lane)
    show = {
        "name": f"{CALIBRATION_LABEL}: {song.get('title') or 'song'}"[:80],
        "origin": {"kind": "calibration", "label": CALIBRATION_LABEL, "notes": notes[:50]},
        "song": song,
        "analysis": analysis,
        "lanes": lanes,
    }
    return show, notes


def fallback_show(
    song: dict[str, Any], look: dict[str, Any], curtains: list[CurtainFixture], why: str, *, label: str = FALLBACK_LABEL,
) -> dict[str, Any]:
    """One look on the curtains while the song plays: the auto shows' fallback, or the song's own choreography."""
    return {
        "name": f"{label}: {song.get('title') or 'song'}"[:80],
        "origin": {"kind": "fallback", "label": label, "notes": [why[:300]]},
        "song": song,
        "analysis": {},
        "lanes": [
            {"id": f"curtain-{i}", "name": fx.name, "fixtures": [fx.id], "cues": [{"t": 0.0, "look": copy.deepcopy(look)}]}
            for i, fx in enumerate(curtains, start=1)
        ],
    }


# ------------------------------------------------------------------ first play
LIVE_LABEL = "Live beats (first play)"
LIVE_EVERY_BARS = 8
LIVE_LEVEL = 55.0  # rest level with pulses: beats rise to about 82 %, downbeats to 100 %
LIVE_LOOKS: list[dict[str, Any]] = [  # "{color}" takes a curtain colour from the album's palette
    {"type": "effect", "effect": "star_drift", "params": {"color": "{color}", "density": 4, "speed": 45}},
    {"type": "effect", "effect": "bubbles", "params": {"color": "{color}", "count": 5, "speed": 55}},
    {"type": "effect", "effect": "glow", "params": {"color": "{color}", "pattern": "stripes", "speed": 40}},
    {"type": "effect", "effect": "rain_drift", "params": {"color": "{color}", "density": 4, "speed": 60}},
]
LIVE_DEFAULT_COLORS = ["party", "cool", "aurora", "warm"]  # effect palettes when the album has none
PALETTE_FIELDS = ("primary", "accent", "on_dark", "background_light", "on_light", "background_dark")
_HUES = {name: byte * 2 for name, byte in NAMED.items() if isinstance(byte, int) and byte <= 180}


def palette_colors(payload: dict[str, Any] | None) -> list[tuple[str, list[int]]]:
    """The album palette's colours a curtain can show: (curtain colour name, [r, g, b]), most important first.

    The relay sends Music Assistant's palette of the album art (primary, accent, …). A curtain LED shows a
    saturated hue or white, so each colour maps to the nearest named hue; greyish colours become white and
    colours too dark for an LED are left out."""
    out: list[tuple[str, list[int]]] = []
    for name in PALETTE_FIELDS:
        rgb = (payload or {}).get(name)
        if not isinstance(rgb, list | tuple) or len(rgb) != 3:
            continue
        r, g, b = (max(0, min(255, int(v))) for v in rgb)
        hue, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if val < 0.25:
            continue
        if sat < 0.25:
            color = "white"
        else:
            degrees = hue * 360
            color = min(_HUES, key=lambda n: min(abs(_HUES[n] - degrees), 360 - abs(_HUES[n] - degrees)))
        if color not in [c for c, _rgb in out]:
            out.append((color, [r, g, b]))
    return out


def live_segments(analysis: dict[str, Any], duration: float) -> list[tuple[float, float]]:
    """(start, end) of the live draft's looks: from the song's start, then every 8 bars on a downbeat."""
    bars = downbeats(analysis, 0.0, duration)
    starts = [0.0, *(bars[k] for k in range(LIVE_EVERY_BARS, len(bars), LIVE_EVERY_BARS))]
    ends = [*starts[1:], duration]
    return [(round(a, 4), round(b, 4)) for a, b in zip(starts, ends, strict=True) if b > a]


def _live_look(index: int, colors: list[tuple[str, list[int]]]) -> dict[str, Any]:
    look = copy.deepcopy(LIVE_LOOKS[index % len(LIVE_LOOKS)])
    color = colors[index % len(colors)][0] if colors else LIVE_DEFAULT_COLORS[index % len(LIVE_DEFAULT_COLORS)]
    look["params"]["color"] = color
    return look


def build_live_draft(
    song: dict[str, Any],
    analysis: dict[str, Any],
    fixtures: list[CurtainFixture | LightFixture],
    palette: dict[str, Any] | None,
    hass: HomeAssistant | None = None,
    *, opening: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """A show from beats alone, for a song's first play (no energy curve yet).

    The look changes every 8 bars on a downbeat, in the album's colours where a curtain can show them.
    Every beat pulses the brightness, downbeats the most ("pulse" accents), within each fixture's budget:
    where two commands a beat do not fit, only the bars pulse. On a curtain the pulses stop a bar before
    the next look, while it uploads; pictures pulse only after the Brightness test passed without a flicker."""
    duration = song.get("duration") or analysis.get("duration") or 0.0
    if not duration:
        raise ValueError("a draft needs the song's duration")
    if not fixtures:
        raise ValueError("a draft needs at least one curtain or light")
    scene = _opening_look(opening, analysis, duration)
    segments = live_segments(analysis, duration)
    colors = palette_colors(palette)
    bar = bar_seconds(analysis) or 0.0
    lanes: list[dict[str, Any]] = []
    notes: list[str] = []
    if not colors:
        notes.append("The album art has no colour palette, so the looks use Curtain Studio's own colours.")
    for i, fx in enumerate(fixtures, start=1):
        profile = fx.profile()
        pattern = accent_pattern(analysis, profile, "high")
        pattern = "pulse" if pattern == "beat" else pattern
        lane: dict[str, Any] = {"id": f"{fx.kind}-{i}", "name": profile.name, "fixtures": [profile.id], "cues": [], "accents": [], "brightness": []}
        if fx.kind == KIND_CURTAIN and scene:
            lane["cues"].append({"t": 0.0, "look": scene})
        elif fx.kind == KIND_CURTAIN:
            if pattern and not (profile.brightness_packet and not fx.settings.get("brightness_flicker")):
                why = "because its Brightness test detected flicker" if profile.brightness_packet else "until its Brightness test passes"
                notes.append(f"{profile.name}: no pulses {why} (Settings → Brightness test).")
                pattern = None
            for n, (start, end) in enumerate(segments):
                lane["cues"].append({"t": start, "look": _live_look(n, colors)})
                lane["brightness"].append({"t": start, "level": LIVE_LEVEL if pattern else 100.0, "fade": 0})
                if pattern and end - bar > start + ACCENT_AFTER_CUE_S:
                    lane["accents"].append({"start": round(start + ACCENT_AFTER_CUE_S, 4), "end": round(end - bar, 4), "pattern": pattern, "intensity": 1.0})
        else:
            caps = profile.capabilities
            if profile.relay or "brightness" not in caps:
                lane["cues"].append({"t": 0.0, "look": {"type": "light"}})
                notes.append(f"{profile.name}: {'uses a relay' if profile.relay else 'cannot dim'}, so it stays on for the whole song.")
            else:
                for n, (start, end) in enumerate(segments):
                    look: dict[str, Any] = {"type": "light", "brightness": LIVE_LEVEL if pattern else 100.0}
                    if "color" in caps:
                        look["color"] = colors[n % len(colors)][1] if colors else LIGHT_COLORS["high"][n % len(LIGHT_COLORS["high"])]
                    elif "color_temp" in caps:
                        look["kelvin"] = LIGHT_KELVIN["high"]
                    lane["cues"].append({"t": start, "look": look})
                    if pattern:
                        lane["accents"].append({"start": round(start + ACCENT_AFTER_CUE_S, 4), "end": end, "pattern": pattern, "intensity": 1.0})
        if pattern is None and fx.kind != KIND_CURTAIN and not profile.relay and "brightness" in profile.capabilities:
            notes.append(f"{profile.name}: no pulses, because its budget is too small.")
        lanes.append(lane)
    title = " – ".join(x for x in (song.get("artist"), song.get("title")) if x) or "Song"
    show = {
        "name": title[:80],
        "origin": {"kind": "rules", "label": LIVE_LABEL, "notes": []},
        "song": song,
        "analysis": analysis,
        "lanes": lanes,
    }
    return show, notes
