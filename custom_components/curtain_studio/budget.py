"""The cost model shows are planned with, and the budget checker built on it.

The runner and the budget checker use the same functions, so the editor's warnings
(phase 4) and the AI-draft compiler (phase 5) see what the runner will do:

- UploadModel: how long a picture upload takes. The prior comes from the speed
  profile's pacing and the number of pixel messages; every real upload the engine
  makes corrects it (a running ratio of measured to predicted time).
- accent_hits: the moments an accent range flashes or pulses, from the beat grid.
- cap_flashes: at most `strobe_max_hz` accents a second on one fixture (WCAG 2.3.1;
  3/s unless the owner raised it knowingly).
- fit_units: keeps commands at least 1/budget apart; cues always stay, accents and
  brightness steps that do not fit are dropped and counted.
- check_show: the issues of a show, each with the reason ("needs 1.1 s, the gap
  is 0.6 s").
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .const import PIXELS, PROFILES
from .protocol import PIXELS_PER_MESSAGE
from .render import Frame
from .showmodel import KIND_CURTAIN, KIND_LIGHT, beat_grid, downbeats

FULL_MESSAGES = math.ceil(PIXELS / PIXELS_PER_MESSAGE)  # a full upload re-sends all 400 pixels
WRITE_S = 0.008  # one Bluetooth write, on top of the profile's pauses (prior; measurements correct it)
NATIVE_S = 0.15  # an acknowledged single command (scene, colour, music, power)
PACKET_S = 0.03  # one show packet (D0), not acknowledged
MARGIN_SHARE = 0.10
MARGIN_S = 0.05
PULSE_RETURN_S = 0.15  # a pulse falls back no sooner than this
PULSE_OFFBEAT_SHARE = 0.6  # "pulse" accents: beats between downbeats rise this share as high
NATIVE_LOOKS = ("scene", "music", "color", "off")


# ------------------------------------------------------------------ uploads
def upload_messages(frame: Frame, previous: Frame | None, *, full: bool) -> int:
    """Pixel messages one upload needs: changed pixels for a delta, all 400 for a full one."""
    if full or previous is None or len(previous) != PIXELS:
        return FULL_MESSAGES
    changed = sum(1 for a, b in zip(frame, previous, strict=False) if a != b)
    return math.ceil(changed / PIXELS_PER_MESSAGE)


class UploadModel:
    """Predicts picture uploads from the pacing profile, corrected by measured uploads."""

    def __init__(self) -> None:
        self.factor = 1.0
        self.samples = 0

    @staticmethod
    def prior(messages: int, clear: bool, profile: str) -> float:
        if messages <= 0:
            return 0.0
        pace = PROFILES.get(profile, PROFILES["safe"])
        seconds = pace["draw"] + (messages - 1) * pace["packet"] + pace["process"] + pace["commit"] + pace["show"]
        writes = messages + 3  # draw, commit and show packets
        if clear:
            seconds += pace["init"]
            writes += 1
        return seconds + writes * WRITE_S

    def estimate(self, messages: int, clear: bool, profile: str) -> float:
        return self.prior(messages, clear, profile) * self.factor

    def observe(self, messages: int, clear: bool, profile: str, seconds: float) -> None:
        prior = self.prior(messages, clear, profile)
        if prior <= 0 or seconds <= 0:
            return
        ratio = max(0.5, min(4.0, seconds / prior))
        self.factor = ratio if self.samples == 0 else self.factor * 0.7 + ratio * 0.3
        self.samples += 1

    def snapshot(self) -> dict[str, Any]:
        return {"factor": round(self.factor, 3), "samples": self.samples}


def margin(seconds: float) -> float:
    """Head room added to an estimate before a cue, so it lands on time, not just in time."""
    return seconds * MARGIN_SHARE + MARGIN_S


# ------------------------------------------------------------------ fixtures
@dataclass
class FixtureProfile:
    """What the cost model knows about one fixture."""

    id: str
    name: str
    kind: str
    budget: float = 4.0
    relay: bool = False
    strobe_max_hz: float = 3.0
    offset_ms: int = 0
    brightness_packet: bool = False  # curtains: hardware check 3 confirmed by the owner
    capabilities: frozenset[str] = frozenset()  # lights: brightness, color, color_temp, effect
    upload: UploadModel = field(default_factory=UploadModel)
    profile: str = "safe"
    scenes: bool = True  # curtains: whether they have built-in scenes and microphone music (not by wire)

    @property
    def interval(self) -> float:
        return 1.0 / self.budget

    @property
    def accents_allowed(self) -> bool:
        return not self.relay


# ------------------------------------------------------------------- accents
@dataclass(frozen=True)
class Hit:
    """One accent moment: a pulse on the beat or a strobe flash."""

    t: float
    kind: str  # "pulse" or "flash"
    intensity: float
    accent: int  # index of the accent in its lane


def accent_hits(lane: dict[str, Any], analysis: dict[str, Any]) -> tuple[list[Hit], list[int]]:
    """Every accent moment of a lane, in time order, and the accents that have no beat grid."""
    hits: list[Hit] = []
    no_grid: list[int] = []
    for index, a in enumerate(lane["accents"]):
        start, end, pattern = a["start"], a["end"], a["pattern"]
        if pattern == "strobe":
            period = 1.0 / a["rate"]
            count = int(math.floor((end - start) / period - 1e-9)) + 1 if end > start else 0
            hits += [Hit(round(start + k * period, 6), "flash", a["intensity"], index) for k in range(count)]
            continue
        if pattern == "bar":
            times = downbeats(analysis, start, end)
        elif pattern == "pulse":
            # Every beat; the downbeats at the accent's intensity, the other beats at PULSE_OFFBEAT_SHARE of it.
            beats = [b for b in beat_grid(analysis, start, end + 60.0) if b < end]
            downs = {round(t, 3) for t in downbeats(analysis, start, end)}
            if not beats and not analysis.get("beats") and not analysis.get("bpm"):
                no_grid.append(index)
            hits += [Hit(round(t, 6), "pulse", a["intensity"] if round(t, 3) in downs else a["intensity"] * PULSE_OFFBEAT_SHARE, index)
                     for t in beats]
            continue
        else:
            beats = beat_grid(analysis, start, end + 60.0)
            if pattern == "beat":
                times = [b for b in beats if b < end]
            else:
                halves = [(x + y) / 2 for x, y in zip(beats, beats[1:], strict=False)]
                if pattern == "offbeat":
                    times = [h for h in halves if start <= h < end]
                else:  # half
                    times = sorted([b for b in beats if b < end] + [h for h in halves if start <= h < end])
        if not times:
            if not analysis.get("beats") and not analysis.get("bpm"):
                no_grid.append(index)
            continue
        hits += [Hit(round(t, 6), "pulse", a["intensity"], index) for t in times]
    hits.sort(key=lambda h: h.t)
    return hits, no_grid


def cap_flashes(hits: list[Hit], max_hz: float) -> tuple[list[Hit], list[Hit]]:
    """At most `max_hz` accents a second: onsets at least 1/max_hz apart, the earlier one wins."""
    spacing = 1.0 / max_hz
    kept: list[Hit] = []
    dropped: list[Hit] = []
    for hit in hits:
        if kept and hit.t - kept[-1].t < spacing - 1e-6:
            dropped.append(hit)
        else:
            kept.append(hit)
    return kept, dropped


def hit_times(hit: Hit, interval: float) -> list[float]:
    """When the commands of one accent go out: the accent, then its fall back."""
    return [hit.t, hit.t + max(PULSE_RETURN_S, interval)]


def fit_units(fixed: Iterable[float], units: list[list[float]], interval: float) -> tuple[list[int], list[int]]:
    """Keep the units (groups of command times) that stay `interval` away from every kept command.

    `fixed` times (cues) are always kept. Units are tried in order; a unit is kept
    whole or dropped whole. Returns the indexes kept and dropped."""
    taken = sorted(fixed)
    kept: list[int] = []
    dropped: list[int] = []
    for index, times in enumerate(units):
        if all(_free(taken, t, interval) for t in times):
            for t in times:
                bisect.insort(taken, t)
            kept.append(index)
        else:
            dropped.append(index)
    return kept, dropped


def _free(taken: list[float], t: float, interval: float) -> bool:
    i = bisect.bisect_left(taken, t)
    if i < len(taken) and taken[i] - t < interval - 1e-6:
        return False
    return not (i > 0 and t - taken[i - 1] < interval - 1e-6)


def light_plan(lane: dict[str, Any], analysis: dict[str, Any], profile: FixtureProfile) -> dict[str, Any]:
    """Which brightness keyframes and accents a light lane keeps within the light's limits."""
    fixed = [c["t"] for c in lane["cues"]]
    keyframes = lane["brightness"] if "brightness" in profile.capabilities and not profile.relay else []
    hits: list[Hit] = []
    capped: list[Hit] = []
    no_grid: list[int] = []
    if profile.accents_allowed and lane["accents"]:
        hits, no_grid = accent_hits(lane, analysis)
        if "brightness" not in profile.capabilities:
            # On/off lights can flash but not pulse.
            hits = [h for h in hits if h.kind == "flash"]
        hits, capped = cap_flashes(hits, profile.strobe_max_hz)
    units = [[k["t"]] for k in keyframes] + [hit_times(h, profile.interval) for h in hits]
    kept, dropped = fit_units(fixed, units, profile.interval)
    n_key = len(keyframes)
    return {
        "keyframes": [keyframes[i] for i in kept if i < n_key],
        "hits": [hits[i - n_key] for i in kept if i >= n_key],
        "dropped_keyframes": [keyframes[i] for i in dropped if i < n_key],
        "dropped_hits": [hits[i - n_key] for i in dropped if i >= n_key],
        "capped_hits": capped,
        "no_grid": no_grid,
    }


def curtain_hits(lane: dict[str, Any], analysis: dict[str, Any], profile: FixtureProfile) -> dict[str, Any]:
    """Accent moments a curtain lane may try, after the strobe cap and the packet budget."""
    if not lane["accents"]:
        return {"hits": [], "capped_hits": [], "dropped_hits": [], "no_grid": []}
    hits, no_grid = accent_hits(lane, analysis)
    hits, capped = cap_flashes(hits, profile.strobe_max_hz)
    kept, dropped = fit_units([], [hit_times(h, profile.interval) for h in hits], profile.interval)
    return {
        "hits": [hits[i] for i in kept],
        "capped_hits": capped,
        "dropped_hits": [hits[i] for i in dropped],
        "no_grid": no_grid,
    }


# -------------------------------------------------------------------- checker
def issue(lane: dict[str, Any], fixture: FixtureProfile, t: float | None, kind: str, message: str) -> dict[str, Any]:
    return {"lane": lane["id"], "fixture": fixture.id, "t": t, "kind": kind, "message": f"{fixture.name}: {message}"}


async def first_step(hass: HomeAssistant, look: dict[str, Any]) -> tuple[Frame, str, int, bool] | None:
    """The first picture of a frame-based look: (frame, movement, speed, still?). None for native looks."""
    from .sources import action_source  # noqa: PLC0415

    if look.get("type") in NATIVE_LOOKS:
        return None
    if look.get("type") == "item":
        from .sources import library  # noqa: PLC0415

        inner = library(hass).item(look["id"])["action"]
        if inner.get("type") in NATIVE_LOOKS or inner.get("type") == "playlist":
            return None
    source = action_source(hass, look, repeat=True)
    try:
        async for step in source:
            return list(step.frame), step.movement, step.speed, step.hold is None and step.movement == "still"
    finally:
        await source.aclose()
    return None


async def cue_costs(hass: HomeAssistant, lane: dict[str, Any], profile: FixtureProfile) -> list[float]:
    """Seconds each cue of a curtain lane needs before its moment, looking at the cue before it."""
    costs: list[float] = []
    previous: tuple[Frame, str, int, bool] | None = None
    previous_native = True
    for cue in lane["cues"]:
        step = await first_step(hass, cue["look"])
        if step is None:
            costs.append(NATIVE_S)
            previous, previous_native = None, True
            continue
        frame, movement, _speed, still = step
        full = previous_native or previous is None or not previous[3] or movement != "still"
        messages = upload_messages(frame, previous[0] if previous else None, full=full)
        clear = previous_native or movement != "still" or (previous is not None and previous[1] != "still")
        seconds = profile.upload.estimate(messages, clear, profile.profile)
        costs.append(seconds + margin(seconds))
        previous, previous_native = step, False
    return costs


async def check_show(
    hass: HomeAssistant, show: dict[str, Any], lane_fixtures: dict[str, list[FixtureProfile]]
) -> list[dict[str, Any]]:
    """Everything in a show that a fixture cannot do on time or within its limits.

    `lane_fixtures` gives each lane's fixtures (by lane id) as they are set up now."""
    issues: list[dict[str, Any]] = []
    analysis = show["analysis"]
    for lane in show["lanes"]:
        profiles = lane_fixtures.get(lane["id"]) or []
        if not profiles:
            issues.append({"lane": lane["id"], "fixture": None, "t": None, "kind": "missing",
                           "message": f"{lane['name']}: none of its fixtures is set up"})
        for profile in profiles:
            if profile.kind == KIND_CURTAIN:
                issues += await _check_curtain(hass, lane, analysis, profile)
            elif profile.kind == KIND_LIGHT:
                issues += _check_light(lane, analysis, profile)
    return issues


async def _check_curtain(
    hass: HomeAssistant, lane: dict[str, Any], analysis: dict[str, Any], profile: FixtureProfile
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    costs = await cue_costs(hass, lane, profile)
    cues = lane["cues"]
    for i in range(1, len(cues)):
        gap = cues[i]["t"] - cues[i - 1]["t"]
        if costs[i] > gap:
            out.append(issue(lane, profile, cues[i]["t"], "late_cue", f"needs {costs[i]:.1f} s, the gap is {gap:.1f} s"))
    if not profile.scenes:
        own = [c for c in cues if native_type(hass, c["look"]) in ("scene", "music")]
        if own:
            out.append(
                issue(lane, profile, own[0]["t"], "capability",
                      "is connected by wire, without built-in scenes and microphone music; the show skips those cues")
            )
    # Scenes, music and colours dim with their own command; pictures need the Brightness test.
    spans = [] if profile.brightness_packet else picture_spans(hass, lane)
    if lane["accents"]:
        on_pictures = [a for a in lane["accents"] if _overlaps(spans, a["start"], a["end"])]
        if on_pictures:
            out.append(
                issue(lane, profile, on_pictures[0]["start"], "brightness_untested",
                      "accents on pictures need the Brightness test in Settings; until it passes they are skipped")
            )
        plan = curtain_hits(lane, analysis, profile)
        out += _accent_issues(lane, profile, plan)
    fades = [k for k in lane["brightness"] if k["fade"] > 0 and _overlaps(spans, k["t"], k["t"] + k["fade"])]
    if fades:
        out.append(
            issue(lane, profile, fades[0]["t"], "brightness_untested",
                  "fades on pictures need the Brightness test in Settings; until then brightness changes only at cues")
        )
    return out


def native_type(hass: HomeAssistant | None, look: dict[str, Any]) -> str | None:
    """Which of the curtain's own modes (scene, music, colour, off) a look runs on, or None for pictures."""
    if look.get("type") == "item" and hass is not None:
        from .sources import library  # noqa: PLC0415

        look = library(hass).item(look["id"])["action"]
    return look.get("type") if look.get("type") in NATIVE_LOOKS else None


def is_native(hass: HomeAssistant | None, look: dict[str, Any]) -> bool:
    """Whether a curtain look runs on the curtain's own modes (scene, music, colour, off)."""
    return native_type(hass, look) is not None


def picture_spans(hass: HomeAssistant | None, lane: dict[str, Any]) -> list[tuple[float, float]]:
    """The stretches of a curtain lane that show pictures: from a picture cue to the next cue."""
    cues = lane["cues"]
    spans = []
    for i, cue in enumerate(cues):
        if not is_native(hass, cue["look"]):
            spans.append((cue["t"], cues[i + 1]["t"] if i + 1 < len(cues) else math.inf))
    return spans


def _overlaps(spans: list[tuple[float, float]], start: float, end: float) -> bool:
    end = max(end, start + 1e-6)
    return any(a < end and start < b for a, b in spans)


def _check_light(lane: dict[str, Any], analysis: dict[str, Any], profile: FixtureProfile) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    caps = profile.capabilities
    for a, b in zip(lane["cues"], lane["cues"][1:], strict=False):
        if b["t"] - a["t"] < profile.interval - 1e-6:
            out.append(
                issue(lane, profile, b["t"], "cue_budget",
                      f"cues {b['t'] - a['t']:.2f} s apart; it takes {profile.budget:g} commands/s, so this cue comes late")
            )
    for cue in lane["cues"]:
        look = cue["look"]
        if look.get("color") is not None and "color" not in caps:
            out.append(issue(lane, profile, cue["t"], "capability", "has no colour; the cue sets only on/off and brightness"))
        if look.get("kelvin") is not None and "color_temp" not in caps:
            out.append(issue(lane, profile, cue["t"], "capability", "has no colour temperature; the cue ignores it"))
        if look.get("brightness") is not None and "brightness" not in caps:
            out.append(issue(lane, profile, cue["t"], "capability", "cannot dim; the cue switches it on at full"))
    if profile.relay and (lane["accents"] or lane["brightness"]):
        out.append(issue(lane, profile, None, "relay", "is switched by a relay: accents and fades are off to spare it"))
        return out
    if lane["brightness"] and "brightness" not in caps:
        out.append(issue(lane, profile, lane["brightness"][0]["t"], "capability", "cannot dim; the brightness track is skipped"))
    plan = light_plan(lane, analysis, profile)
    for k in plan["dropped_keyframes"]:
        out.append(issue(lane, profile, k["t"], "budget", f"brightness step dropped: it takes {profile.budget:g} commands/s"))
    out += _accent_issues(lane, profile, plan)
    return out


def _accent_issues(lane: dict[str, Any], profile: FixtureProfile, plan: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index in plan["no_grid"]:
        accent = lane["accents"][index]
        out.append(issue(lane, profile, accent["start"], "no_grid", "accents need a beat grid (BPM); the song has none yet"))
    if plan["capped_hits"]:
        first = plan["capped_hits"][0]
        out.append(
            issue(lane, profile, first.t, "strobe_cap",
                  f"{len(plan['capped_hits'])} accents dropped to stay at {profile.strobe_max_hz:g} flashes/s or fewer")
        )
    if plan["dropped_hits"]:
        first = plan["dropped_hits"][0]
        out.append(
            issue(lane, profile, first.t, "budget",
                  f"{len(plan['dropped_hits'])} accents dropped: each takes 2 commands and it takes {profile.budget:g}/s")
        )
    return out
