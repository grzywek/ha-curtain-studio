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

Choices that vary between songs (which look, which colour) come from a checksum of the
song, so a song gets the same draft every time. The draft then goes through the budget
checker (budget.py); accents it would drop make the lane fall back from beats to bars,
and whatever is still dropped is listed in the show's notes.
"""

from __future__ import annotations

import copy
import zlib
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

from .budget import FixtureProfile, is_native
from .showmodel import KIND_CURTAIN, downbeats, normalize_show

if TYPE_CHECKING:
    from .fixtures import CurtainFixture, LightFixture
    from .runner import ShowManager

RULES_LABEL = "Rule-based draft"
CALIBRATION_LABEL = "Calibration"
FALLBACK_LABEL = "Fallback look"

LEVELS = ("low", "mid", "high")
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
FADE_DOWN_BARS = 2
MAX_FADE_S = 4.0
ACCENT_AFTER_CUE_S = 0.05  # accents skip the beat the cue lands on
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
) -> tuple[dict[str, Any], list[str]]:
    profile = fixture.profile()
    flicker = bool(fixture.settings.get("brightness_flicker"))
    pictures_dim = profile.brightness_packet and not flicker
    bar = bar_seconds(analysis)
    rotation = _Rotation(seed)
    lane: dict[str, Any] = {"id": lane_id, "name": profile.name, "fixtures": [profile.id], "cues": [], "accents": [], "brightness": []}
    notes: list[str] = []
    skipped = False
    previous_level: float | None = None
    for cue in cues:
        looks = CURTAIN_LOOKS[cue["level"]]
        look = copy.deepcopy(looks[rotation.next(cue["level"]) % len(looks)])
        native = is_native(hass, look)
        can_dim = native or pictures_dim
        pattern = accent_pattern(analysis, profile, cue["level"])
        if pattern and not can_dim:
            skipped, pattern = True, None
        level = ACCENT_BASE[cue["level"]] if pattern else CURTAIN_LEVEL[cue["level"]]
        lane["cues"].append({"t": cue["t"], "look": look})
        lane["brightness"].append({"t": cue["t"], "level": level, "fade": _fade(previous_level, level, bar, can_dim)})
        start, end = cue["t"] + ACCENT_AFTER_CUE_S, cue["end"] - (bar or 0.0)
        if pattern and end > start:
            lane["accents"].append({"start": round(start, 4), "end": round(end, 4), "pattern": pattern, "intensity": ACCENT_INTENSITY[cue["level"]]})
        previous_level = level
    if skipped:
        why = "its Brightness test detected flicker" if profile.brightness_packet else "its Brightness test has not passed"
        notes.append(f"{profile.name}: no accents on pictures, because {why} (Settings → Brightness test). Scenes still pulse.")
    return lane, notes


def light_lane(
    lane_id: str, fixture: LightFixture, cues: list[dict[str, Any]], analysis: dict[str, Any], seed: int
) -> tuple[dict[str, Any], list[str]]:
    profile = fixture.profile()
    caps = profile.capabilities
    bar = bar_seconds(analysis)
    rotation = _Rotation(seed ^ zlib.crc32(profile.id.encode()))
    lane: dict[str, Any] = {"id": lane_id, "name": profile.name, "fixtures": [profile.id], "cues": [], "accents": [], "brightness": []}
    notes: list[str] = []
    dims = "brightness" in caps and not profile.relay
    if not dims:
        notes.append(f"{profile.name}: {'uses a relay' if profile.relay else 'cannot dim'}, so it is on during loud parts and off the rest of the time.")
    previous_level: float | None = None
    for cue in cues:
        variant = rotation.next(cue["level"])
        if not dims:
            look = {"type": "light"} if cue["level"] == "high" else {"type": "off"}
            if not lane["cues"] or lane["cues"][-1]["look"] != look:
                lane["cues"].append({"t": cue["t"], "look": look})
            continue
        pattern = accent_pattern(analysis, profile, cue["level"])
        level = ACCENT_BASE[cue["level"]] if pattern else LIGHT_LEVEL[cue["level"]]
        look: dict[str, Any] = {"type": "light", "brightness": level}
        if "color" in caps:
            colors = LIGHT_COLORS[cue["level"]]
            look["color"] = colors[variant % len(colors)]
        elif "color_temp" in caps:
            look["kelvin"] = LIGHT_KELVIN[cue["level"]]
        fade = _fade(previous_level, level, bar, True)
        if fade:
            look["transition"] = fade
        lane["cues"].append({"t": cue["t"], "look": look})
        if pattern:
            start = round(cue["t"] + ACCENT_AFTER_CUE_S, 4)
            lane["accents"].append({"start": start, "end": max(start, cue["end"]), "pattern": pattern, "intensity": ACCENT_INTENSITY[cue["level"]]})
        previous_level = level
    return lane, notes


def build_draft(
    song: dict[str, Any], analysis: dict[str, Any], fixtures: list[CurtainFixture | LightFixture], hass: HomeAssistant | None = None
) -> tuple[dict[str, Any], list[str]]:
    """The rule-based show (not yet validated) and the notes on what it left out."""
    duration = song.get("duration") or analysis.get("duration") or 0.0
    if not duration:
        raise ValueError("a draft needs the song's duration")
    if not fixtures:
        raise ValueError("a draft needs at least one curtain or light")
    seed = song_seed(song)
    cues = plan_cues(analysis, duration)
    notes: list[str] = []
    lanes = []
    for i, fx in enumerate(fixtures, start=1):
        if fx.kind == KIND_CURTAIN:
            lane, more = curtain_lane(f"curtain-{i}", fx, cues, analysis, seed, hass)
        else:
            lane, more = light_lane(f"light-{i}", fx, cues, analysis, seed)
        if lane["cues"]:
            lanes.append(lane)
        notes += more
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
    }
    return show, notes


async def make_draft(
    hass: HomeAssistant, manager: ShowManager, song: dict[str, Any], analysis: dict[str, Any], fixtures: list[CurtainFixture | LightFixture]
) -> dict[str, Any]:
    """The draft, validated and checked against the fixtures' budgets: {"show", "issues", "notes"}."""
    raw, notes = build_draft(song, analysis, fixtures, hass)
    show = normalize_show(hass, raw)
    issues = await manager.check(show)
    crowded = {i["lane"] for i in issues if i["kind"] in ("budget", "strobe_cap")}
    if crowded:
        for lane in raw["lanes"]:
            if lane["id"] in crowded:
                for accent in lane["accents"]:
                    accent["pattern"] = "bar" if accent["pattern"] == "beat" else accent["pattern"]
                notes.append(f"{lane['name']}: accents on every bar instead of every beat, to stay within its budget.")
        show = normalize_show(hass, raw)
        issues = await manager.check(show)
    notes += [i["message"] for i in issues]
    show["origin"]["notes"] = [n[:300] for n in notes][:50]
    return {"show": show, "issues": issues, "notes": notes}


def calibration_show(
    song: dict[str, Any], analysis: dict[str, Any], fixtures: list[CurtainFixture | LightFixture]
) -> tuple[dict[str, Any], list[str]]:
    """A test show that flashes every fixture on every fitted beat of the playing song.

    The owner listens and nudges the speaker delay until the flashes land on the beat.
    Beats when the budget and the flash cap allow two commands a beat, else bars."""
    duration = song.get("duration") or analysis.get("duration") or 0.0
    lanes: list[dict[str, Any]] = []
    notes: list[str] = []
    for i, fx in enumerate(fixtures, start=1):
        profile = fx.profile()
        pattern = accent_pattern(analysis, profile, "high")
        if fx.kind == KIND_CURTAIN:
            look = WHITE_PICTURE if profile.brightness_packet else {"type": "color", "color": "white"}
            lane = {"id": f"curtain-{i}", "name": profile.name, "fixtures": [profile.id],
                    "cues": [{"t": 0.0, "look": copy.deepcopy(look)}],
                    "brightness": [{"t": 0.0, "level": CALIBRATION_REST, "fade": 0}]}
        else:
            if profile.relay or "brightness" not in profile.capabilities:
                notes.append(f"{profile.name}: left out because it cannot pulse ({'relay' if profile.relay else 'no dimming'}).")
                continue
            look = {"type": "light", "brightness": CALIBRATION_REST}
            if "color" in profile.capabilities:
                look["color"] = "white"
            lane = {"id": f"light-{i}", "name": profile.name, "fixtures": [profile.id], "cues": [{"t": 0.0, "look": look}], "brightness": []}
        if pattern is None:
            notes.append(f"{profile.name}: left out because its budget is too small for two commands per bar.")
            continue
        if pattern == "bar":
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


def fallback_show(song: dict[str, Any], look: dict[str, Any], curtains: list[CurtainFixture], why: str) -> dict[str, Any]:
    """The auto shows' fallback: one look on the curtains while the song plays."""
    return {
        "name": f"{FALLBACK_LABEL}: {song.get('title') or 'song'}"[:80],
        "origin": {"kind": "fallback", "label": FALLBACK_LABEL, "notes": [why[:300]]},
        "song": song,
        "analysis": {},
        "lanes": [
            {"id": f"curtain-{i}", "name": fx.name, "fixtures": [fx.id], "cues": [{"t": 0.0, "look": copy.deepcopy(look)}]}
            for i, fx in enumerate(curtains, start=1)
        ],
    }
