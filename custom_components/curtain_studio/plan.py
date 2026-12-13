"""The show-plan compiler: a plan's scenes and moments become the lanes the runner plays (docs/adr/008).

`compile_plan(show, dossier)` is deterministic and does no I/O. `compile_show` adds what the fixtures
allow: it reads each lane's facts from the fixtures, compiles, validates the result and fits it into the
budgets the way the rule-based draft always has (`fit_budgets`). Every change the compiler makes goes into
the report as {"kind", "t", "lane", "message"}:

- **dropped**: an anchor the compiler cannot place. `line`, `word` and `hit` need the song dossier; an index
  can be out of range; a line whose confidence is below 0.2, or whose first word is below 0.05, is not tied
  to (the slice 0 spike, docs/plans/custom-shows-2026-12-13.md). A word anchor also needs the word itself
  at 0.05 or more: the same threshold, applied to the word the moment lands on. A moment is dropped where its
  lane cannot dim the look, or, for a blackout, where no scene set the lane's brightness yet.
- **snapped**: a `t` anchor moved onto the nearest downbeat within half a beat. `section` and `bar`
  anchors already sit on downbeats (an analysis section snaps to its nearest downbeat, as the draft always
  did); `beat`, `line`, `word` and `hit` stay exact, since timing to the words is the point. The song's
  start (0 s) never moves: the opening look is up when the song begins.
- **merged**: two scenes at the same moment; the later one in the plan wins for every setting it gives.
- **transition**: a fade or a slide that became a cut, and why.
- **accents**: scene accents left out because the lane cannot dim its look.
- **moment**: scene accents paused around a flash or a strobe and through a blackout, so the moment shows.
- **budget**: accents thinned to stay within a fixture's budget or flash cap.

With a dossier, `compile_show` also puts the dossier's beats and bars into the show's `analysis`
(`beat_source` "dossier"), because the runner and the budget checker time accents from the analysis.
Without a dossier, `section`, `bar`, `beat` and `t` resolve against the show's `analysis` (showmodel's
`beat_grid` and `downbeats`, as draft.py reads them).

Compiling, lane by lane:

- A scene lasts until the next one; the last until the song ends. A setting a scene leaves out keeps its
  value from the scene before. A scene that gives a look cues it; one that leaves the look out keeps the
  picture without a new upload. A lane the plan never names keeps its own cues, accents and brightness.
- `brightness: [from, to]`: the scene starts at `from` and moves to `to` by its end.
- `cut`: a plain cue. The look lands on its moment, and a brightness the scene sets starts there at once.
- `glide`: like a cut, but a lower brightness glides down to the new level over two bars (at most 4 s) where
  the lane can dim the look without an upload. A higher brightness jumps on the moment, so a rise lands with
  the music. This is the rule-based draft's rule (ADR 006); the draft emits `glide` on its curtain scenes.
- `fade`: the brightness goes down to 0 before the change and back up after it. Each half takes the
  shorter of one bar and half the scene on its side. A fade needs both looks to dim without an upload
  (a scene, a colour, a light, or a picture after the curtain's Brightness test) and a known level;
  otherwise it is a cut.
- `slide:<movement>`: the new picture moves in with one of the curtain's own movements, sent in its show
  packet (`movement` on the look). The names are const.MOVEMENTS that move a picture: up, down, left, right,
  loop_up, loop_down, loop_left, loop_right; plain "slide" is "slide:down". Only still pictures (`picture`,
  `gallery`) take a movement. Effects bring their own, scenes are the curtain's, and lights have none, so
  those cut.
- Accents run from the scene's start (just after it when the scene cues a look, which marks that beat) to
  its end. On a curtain they stop a bar before the next picture, while it uploads.
- Moments: a `flash` is one flash (its length is not used); a `strobe` flashes at the lane's flash cap
  (3/s unless the owner raised it) for `length` seconds; both are accents, so the strobe cap and the
  budgets apply to them. A `blackout` takes the brightness to 0 for `length` seconds and back to where the
  brightness track would have been. On a curtain 0 is its lowest level, 1 %. A moment without lanes reaches
  every lane.
- `by` and `palette` are kept and not enforced.
"""

from __future__ import annotations

import bisect
import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

from .budget import is_native
from .showmodel import KIND_CURTAIN, SAFE_STROBE_HZ, beat_grid, downbeats, level_at, normalize_show

if TYPE_CHECKING:
    from .runner import ShowManager

LINE_MIN_CONFIDENCE = 0.2
WORD_MIN_CONFIDENCE = 0.05
ACCENT_AFTER_CUE_S = 0.05  # accents skip the beat the cue lands on
GLIDE_BARS = 2
MAX_GLIDE_S = 4.0
FLASH_S = 0.01  # a flash moment: a strobe accent this long holds exactly one flash
SLIDE_LOOKS = ("picture", "gallery")
EPS = 1e-6


@dataclass
class LaneFacts:
    """What the compiler needs to know about a lane's fixtures."""

    pictures_dim: bool = False  # every curtain of the lane dims a picture without an upload
    strobe_hz: float = SAFE_STROBE_HZ  # the lowest flash cap of its fixtures


def _r(t: float) -> float:
    return round(t, 4)


def _entry(kind: str, message: str, t: float | None = None, lane: str | None = None) -> dict[str, Any]:
    return {"kind": kind, "t": None if t is None else _r(t), "lane": lane, "message": message}


def _spacing(times: list[float], t: float) -> float | None:
    """The gap between the two entries of a sorted list around t."""
    if len(times) < 2:
        return None
    i = min(max(bisect.bisect_right(times, t) - 1, 0), len(times) - 2)
    return times[i + 1] - times[i]


class Timeline:
    """Where anchors land: in the song dossier, or else in the show's analysis."""

    def __init__(self, show: dict[str, Any], dossier: dict[str, Any] | None) -> None:
        analysis = show["analysis"]
        self.dossier = dossier
        self.analysis = analysis
        song = (dossier or {}).get("song") or {}
        self.duration = show["song"].get("duration") or analysis.get("duration") or song.get("duration") or 0.0
        if dossier is not None:
            if not isinstance(dossier, dict) or dossier.get("version") != 1:
                raise ValueError("the song dossier must be format version 1")
            tempo = dossier.get("tempo") or {}
            self.beats = [float(b["t"]) for b in tempo.get("beats") or []]
            bars = tempo.get("bars") or []
            self.downs = [float(b["start"]) for b in bars] or [float(b["t"]) for b in tempo.get("beats") or [] if b.get("downbeat")]
            self.sections = [float(s["start"]) for s in dossier.get("sections") or []]
            lyrics = dossier.get("lyrics") or {}
            self.lines = lyrics.get("lines") or []
            self.hits = [float(h["t"]) for h in dossier.get("hits") or []]
        else:
            end = self.duration + 1.0
            self.beats = beat_grid(analysis, 0.0, end)
            self.downs = downbeats(analysis, 0.0, end)
            self.sections = [s["start"] for s in analysis.get("sections") or []]
            self.lines, self.hits = [], []

    # ------------------------------------------------------------ lengths
    def bar_len(self, t: float) -> float | None:
        """One bar's length at t: from the BPM for an analysis (as the draft counts), else from the bars."""
        if self.dossier is None:
            bpm = self.analysis.get("bpm")
            return (self.analysis.get("beats_per_bar") or 4) * 60.0 / bpm if bpm else None
        return _spacing(self.downs, t)

    def beat_len(self, t: float) -> float | None:
        if self.dossier is None and self.analysis.get("bpm"):
            return 60.0 / self.analysis["bpm"]
        return _spacing(self.beats, t)

    # ------------------------------------------------------------ anchors
    def _on_downbeat(self, t: float, within: float | None) -> float:
        if t <= 0 or not self.downs:
            return max(t, 0.0)
        nearest = min(self.downs, key=lambda d: abs(d - t))
        if within is None or abs(nearest - t) <= within + EPS:
            return nearest
        return t

    def resolve(self, anchor: dict[str, Any]) -> tuple[float | None, str | None]:
        """(time, None), or (None, why it was dropped)."""
        kind, value = next(iter(anchor.items()))
        if kind == "t":
            beat = self.beat_len(value)
            return _r(self._on_downbeat(value, beat / 2 if beat else 0.0)), None
        if kind in ("line", "word", "hit") and self.dossier is None:
            return None, f"{kind} anchors need the song dossier, and the song has none yet"
        if kind == "word":
            return self._word(value)
        found = {
            "beat": (self.beats, "the song has {n} beats"),
            "bar": (self.downs, "the song has {n} bars"),
            "section": (self.sections, "the song has {n} sections"),
            "hit": (self.hits, "the dossier has {n} hits"),
            "line": ([float(line["start"]) for line in self.lines], "the lyrics have {n} lines"),
        }[kind]
        times, size = found
        if value >= len(times):
            return None, f"{kind} {value} is out of range ({size.format(n=len(times))})"
        if kind == "line":
            why = self._unsure_line(value)
            if why:
                return None, why
        t = times[value]
        if kind == "section" and self.dossier is None:
            t = self._on_downbeat(t, None)  # an analysis section starts on its nearest downbeat, as the draft's cues do
        return _r(t), None

    def _unsure_line(self, index: int) -> str | None:
        line = self.lines[index]
        confidence = float(line.get("confidence", 0.0))
        if confidence < LINE_MIN_CONFIDENCE:
            return f"line {index}'s confidence {confidence:.2f} is below {LINE_MIN_CONFIDENCE:g}"
        first = float(line.get("first_word_confidence", 0.0))
        if first < WORD_MIN_CONFIDENCE:
            return f"line {index}'s first word has a confidence of {first:.2f}, below {WORD_MIN_CONFIDENCE:g}"
        return None

    def _word(self, n: int) -> tuple[float | None, str | None]:
        total = 0
        for i, line in enumerate(self.lines):
            words = line.get("words") or []
            first = int(line.get("first_word", total))
            total = max(total, first + len(words))
            if first <= n < first + len(words):
                why = self._unsure_line(i)
                if why:
                    return None, f"word {n} is on {why}"
                word = words[n - first]
                confidence = float(word.get("confidence", 0.0))
                if confidence < WORD_MIN_CONFIDENCE:
                    return None, f"word {n}'s confidence {confidence:.2f} is below {WORD_MIN_CONFIDENCE:g}"
                return _r(float(word["start"])), None
        return None, f"word {n} is out of range (the lyrics have {total} words)"


# ---------------------------------------------------------------- brightness
def settle(keyframes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keyframes in time order, each fade cut where the next keyframe starts (at the level it reached)."""
    keys = sorted((dict(k) for k in keyframes), key=lambda k: k["t"])
    level: float | None = None
    for i, k in enumerate(keys):
        later = next((n for n in keys[i + 1:] if n["t"] > k["t"] + EPS), None)
        if k["fade"] > 0 and later is not None and k["t"] + k["fade"] > later["t"] + EPS:
            start = k["level"] if level is None else level
            share = (later["t"] - k["t"]) / k["fade"]
            k["level"] = start + (k["level"] - start) * share
            k["fade"] = later["t"] - k["t"]
        k["t"], k["level"], k["fade"] = _r(k["t"]), _r(k["level"]), _r(k["fade"])
        level = k["level"]
    return keys


def _dark(keyframes: list[dict[str, Any]], start: float, end: float) -> list[dict[str, Any]]:
    """A blackout from start to end, then back to where the brightness track would have been."""
    keys = settle(keyframes)
    back = level_at(keys, end, 0.0)
    out = [k for k in keys if not start - EPS <= k["t"] < end - EPS]
    out.append({"t": start, "level": 0.0, "fade": 0.0})
    if not any(abs(k["t"] - end) < EPS for k in keys):
        out.append({"t": end, "level": back, "fade": 0.0})
        for k in keys:
            if k["fade"] > 0 and k["t"] < end - EPS < k["t"] + k["fade"]:
                out.append({"t": end, "level": k["level"], "fade": k["t"] + k["fade"] - end})
    return settle(out)


def _carve(accents: list[dict[str, Any]], start: float, end: float) -> tuple[list[dict[str, Any]], bool]:
    """The accents with the stretch from start to end taken out."""
    out: list[dict[str, Any]] = []
    changed = False
    for a in accents:
        if a["end"] <= start + EPS or a["start"] >= end - EPS:
            out.append(a)
            continue
        changed = True
        if a["start"] < start - EPS:
            out.append({**a, "end": _r(start)})
        if a["end"] > end + EPS:
            out.append({**a, "start": _r(end)})
    return out, changed


# ------------------------------------------------------------------ compiler
def compile_plan(
    show: dict[str, Any],
    dossier: dict[str, Any] | None = None,
    *,
    hass: HomeAssistant | None = None,
    facts: dict[str, LaneFacts] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The lanes a validated show's plan compiles into, and the report. A show without a plan keeps its lanes."""
    plan = show.get("plan")
    if not plan:
        return copy.deepcopy(show["lanes"]), []
    timeline = Timeline(show, dossier)
    if not timeline.duration:
        raise ValueError("compiling a plan needs the song's duration")
    facts = facts or {}
    report: list[dict[str, Any]] = []
    scenes = _scenes(plan, timeline, report)
    named = {lane_id for scene in plan["scenes"] for lane_id in scene["lanes"]}
    lanes = []
    for lane in show["lanes"]:
        if lane["id"] in named:
            lanes.append(_lane(lane, scenes, timeline, facts.get(lane["id"]) or LaneFacts(), hass, report))
        else:
            lanes.append(copy.deepcopy(lane))
    _moments(plan, lanes, timeline, facts, hass, report)
    for lane in lanes:
        lane["cues"].sort(key=lambda c: c["t"])
        lane["accents"].sort(key=lambda a: a["start"])
        lane["brightness"] = settle(lane["brightness"])
    return lanes, report


def _name(what: str, index: int, item: dict[str, Any]) -> str:
    label = item.get("label")
    return f"{what} {index + 1}" + (f" ({label})" if label else "")


def _place(anchor: dict[str, Any], what: str, timeline: Timeline, report: list[dict[str, Any]]) -> float | None:
    t, why = timeline.resolve(anchor)
    if t is None:
        report.append(_entry("dropped", f"{what} is left out: {why}."))
        return None
    kind, value = next(iter(anchor.items()))
    if kind == "t" and abs(t - value) > 1e-4:
        report.append(_entry("snapped", f"{what} moved from {value:.2f} s to the downbeat at {t:.2f} s.", t))
    if t >= timeline.duration:
        report.append(_entry("dropped", f"{what} is left out: it starts at {t:.2f} s, after the song ends ({timeline.duration:.2f} s).", t))
        return None
    return t


def _scenes(plan: dict[str, Any], timeline: Timeline, report: list[dict[str, Any]]) -> list[tuple[float, dict[str, dict[str, Any]]]]:
    """Each scene's moment and lane settings, in time order; scenes at the same moment merged."""
    placed = []
    for i, scene in enumerate(plan["scenes"]):
        t = _place(scene["at"], _name("Scene", i, scene), timeline, report)
        if t is not None:
            placed.append((t, i, scene))
    placed.sort(key=lambda p: (p[0], p[1]))
    out: list[tuple[float, dict[str, dict[str, Any]]]] = []
    for t, i, scene in placed:
        if out and abs(out[-1][0] - t) < EPS:
            lanes = out[-1][1]
            for lane_id, settings in scene["lanes"].items():
                base = lanes.get(lane_id) or {}
                lanes[lane_id] = {k: v if v is not None else base.get(k) for k, v in settings.items()}
            report.append(_entry("merged", f"{_name('Scene', i, scene)} starts at the same moment as the scene before; its settings win.", t))
            continue
        out.append((t, copy.deepcopy(scene["lanes"])))
    return out


def _lane(
    lane: dict[str, Any],
    scenes: list[tuple[float, dict[str, dict[str, Any]]]],
    timeline: Timeline,
    facts: LaneFacts,
    hass: HomeAssistant | None,
    report: list[dict[str, Any]],
) -> dict[str, Any]:
    curtain = lane["kind"] == KIND_CURTAIN
    name, lane_id = lane["name"], lane["id"]

    def can_dim(look: dict[str, Any] | None) -> bool:
        return look is not None and (not curtain or facts.pictures_dim or is_native(hass, look))

    cues: list[dict[str, Any]] = []
    accents: list[dict[str, Any]] = []
    keys: list[dict[str, Any]] = []
    look: dict[str, Any] | None = None
    accent, intensity, transition = "none", 1.0, "cut"
    level: float | None = None  # where the brightness track stands, once a scene set it
    warned = False
    for index, (t, by_lane) in enumerate(scenes):
        end = scenes[index + 1][0] if index + 1 < len(scenes) else timeline.duration
        s = by_lane.get(lane_id) or {}
        accent = s.get("accent") or accent
        intensity = s["intensity"] if s.get("intensity") is not None else intensity
        transition = s.get("transition") or transition
        before = look
        cued = s.get("look") is not None
        if cued:
            new = copy.deepcopy(s["look"])
            if transition.startswith("slide:"):
                if curtain and new.get("type") in SLIDE_LOOKS:
                    new["movement"] = transition.split(":", 1)[1]
                else:
                    why = "a light has no movements" if not curtain else f"only a still picture can slide in, and this is a {new.get('type')} look"
                    report.append(_entry("transition", f"{name}: the slide at {t:.2f} s is a cut, because {why}.", t, lane_id))
            cues.append({"t": t, "look": new})
            look = new

        # Brightness.
        pair = s.get("brightness")
        bar = timeline.bar_len(t)
        target: list[float] | None = None
        ramp_from = t
        fade = cued and transition == "fade"
        if fade:
            target = list(pair) if pair is not None else ([level, level] if level is not None else None)
            why = None
            if target is None:
                why = "no scene set the lane's brightness yet"
            elif (before is not None and not can_dim(before)) or not can_dim(look):
                why = "a picture dims without an upload only after the curtain's Brightness test passed (Settings → Brightness test)"
            if why:
                report.append(_entry("transition", f"{name}: the fade at {t:.2f} s is a cut, because {why}.", t, lane_id))
                fade = False
                target = None
        if fade and target is not None:
            up = min(bar, (end - t) / 2) if bar else (end - t) / 2
            if before is not None and index > 0:
                previous = scenes[index - 1][0]
                down = min(bar, (t - previous) / 2) if bar else (t - previous) / 2
                keys.append({"t": t - down, "level": 0.0, "fade": down})
            keys.append({"t": t, "level": target[0], "fade": up})
            ramp_from = t + up
        elif pair is not None:
            target = list(pair)
            glide = 0.0
            if transition == "glide" and level is not None and target[0] < level and can_dim(look) and bar:
                glide = round(min(MAX_GLIDE_S, GLIDE_BARS * bar), 3)
            keys.append({"t": t, "level": target[0], "fade": glide})
            ramp_from = t + glide
        if target is not None:
            if target[1] != target[0]:
                keys.append({"t": ramp_from, "level": target[1], "fade": max(0.0, end - ramp_from)})
            level = target[1]

        # Accents.
        if accent != "none" and look is not None:
            if not can_dim(look):
                if not warned:
                    report.append(_entry("accents", f"{name}: no accents on pictures from {t:.2f} s, because a picture dims without an "
                                                    "upload only after the curtain's Brightness test passed (Settings → Brightness test).",
                                         t, lane_id))
                    warned = True
                continue
            start = t + (ACCENT_AFTER_CUE_S if cued else 0.0)
            uploads_next = index + 1 >= len(scenes) or (scenes[index + 1][1].get(lane_id) or {}).get("look") is not None
            stop = end - ((timeline.bar_len(end) or 0.0) if curtain and uploads_next else 0.0)
            if stop > start:
                entry: dict[str, Any] = {"start": _r(start), "end": _r(stop), "pattern": accent, "intensity": intensity}
                if accent == "strobe":
                    entry["rate"] = facts.strobe_hz
                accents.append(entry)
    return {**copy.deepcopy(lane), "cues": cues, "accents": accents, "brightness": keys}


def _moments(
    plan: dict[str, Any],
    lanes: list[dict[str, Any]],
    timeline: Timeline,
    facts: dict[str, LaneFacts],
    hass: HomeAssistant | None,
    report: list[dict[str, Any]],
) -> None:
    placed = []
    for i, moment in enumerate(plan["moments"]):
        t = _place(moment["at"], _name("Moment", i, moment), timeline, report)
        if t is not None:
            placed.append((t, i, moment))
    placed.sort(key=lambda p: (p[0], p[1]))
    added: dict[str, list[dict[str, Any]]] = {lane["id"]: [] for lane in lanes}
    for t, _i, moment in placed:
        kind, length = moment["kind"], moment["length"]
        for lane in lanes:
            if moment["lanes"] and lane["id"] not in moment["lanes"]:
                continue
            lane_facts = facts.get(lane["id"]) or LaneFacts()
            name, lane_id = lane["name"], lane["id"]
            active = [c for c in lane["cues"] if c["t"] <= t + EPS]
            look = max(active, key=lambda c: c["t"])["look"] if active else None
            why = None
            if look is None:
                why = "the lane shows nothing yet"
            elif lane["kind"] == KIND_CURTAIN and not (lane_facts.pictures_dim or is_native(hass, look)):
                why = "a picture dims without an upload only after the curtain's Brightness test passed (Settings → Brightness test)"
            elif kind == "blackout" and not any(k["t"] <= t + EPS for k in lane["brightness"]):
                why = "no scene set the lane's brightness before it, so there is no level to come back to"
            if why:
                report.append(_entry("dropped", f"{name}: the {kind} at {t:.2f} s is left out, because {why}.", t, lane_id))
                continue
            spacing = 1.0 / lane_facts.strobe_hz
            if kind == "blackout":
                lane["brightness"] = _dark(lane["brightness"], t, t + length)
                window = (t, t + length)
            else:
                stop = t + (FLASH_S if kind == "flash" else length)
                added[lane_id].append({"start": _r(t), "end": _r(stop), "pattern": "strobe", "intensity": 1.0, "rate": lane_facts.strobe_hz})
                window = (t - spacing, (t if kind == "flash" else stop) + spacing)
            lane["accents"], changed = _carve(lane["accents"], *window)
            if changed:
                report.append(_entry("moment", f"{name}: accents pause from {max(window[0], 0):.2f} s to {window[1]:.2f} s for the {kind} at "
                                               f"{t:.2f} s.", t, lane_id))
    for lane in lanes:
        lane["accents"] += added[lane["id"]]


# ------------------------------------------------------------- with fixtures
def lane_facts(manager: ShowManager, show: dict[str, Any]) -> dict[str, LaneFacts]:
    """Each lane's facts from its fixtures as they are set up now."""
    pairs, _missing = manager.lanes(show)
    dims: dict[str, list[bool]] = {}
    caps: dict[str, list[float]] = {}
    for lane, fx in pairs:
        profile = fx.profile()
        caps.setdefault(lane["id"], []).append(profile.strobe_max_hz)
        if fx.kind == KIND_CURTAIN:
            dims.setdefault(lane["id"], []).append(profile.brightness_packet and not fx.settings.get("brightness_flicker"))
    return {
        lane["id"]: LaneFacts(
            pictures_dim=bool(dims.get(lane["id"])) and all(dims[lane["id"]]),
            strobe_hz=min(caps.get(lane["id"]) or [SAFE_STROBE_HZ]),
        )
        for lane in show["lanes"]
    }


async def fit_budgets(
    hass: HomeAssistant, manager: ShowManager, raw: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]], list[tuple[str, str]]]:
    """Validate a show and fit it into the budgets: crowded lanes pulse on bars instead of beats.

    Returns the validated show, the budget checker's issues after the change, and (lane id, message)
    for every lane that changed."""
    show = normalize_show(hass, raw)
    issues = await manager.check(show)
    crowded = {i["lane"] for i in issues if i["kind"] in ("budget", "strobe_cap")}
    changes: list[tuple[str, str]] = []
    if crowded:
        for lane in raw["lanes"]:
            if lane["id"] in crowded:
                for accent in lane["accents"]:
                    accent["pattern"] = "bar" if accent["pattern"] in ("beat", "pulse") else accent["pattern"]
                changes.append((lane["id"], f"{lane['name']}: accents on every bar instead of every beat, to stay within its budget."))
        show = normalize_show(hass, raw)
        issues = await manager.check(show)
    return show, issues, changes


def dossier_grid(analysis: dict[str, Any], dossier: dict[str, Any]) -> dict[str, Any]:
    """The analysis with the dossier's beats, bars and tempo, which accents then follow."""
    tempo = dossier.get("tempo") or {}
    beats = [float(b["t"]) for b in tempo.get("beats") or []]
    if not beats:
        return analysis
    bars = tempo.get("bars") or []
    counts = [int(b["beats"]) for b in bars]
    bpms = sorted(float(b["bpm"]) for b in tempo.get("bpm") or [])
    out = dict(analysis)
    out.update(
        beats=beats,
        bars=[float(b["start"]) for b in bars],
        beats_per_bar=max(set(counts), key=counts.count) if counts else analysis.get("beats_per_bar") or 4,
        bpm=round(bpms[len(bpms) // 2], 3) if bpms else analysis.get("bpm"),
        beat_source="dossier",
    )
    return out


async def compile_show(
    hass: HomeAssistant, manager: ShowManager, show: dict[str, Any], dossier: dict[str, Any] | None = None
) -> dict[str, Any]:
    """A validated show compiled from its plan and fitted into the budgets: {"show", "lanes", "issues", "report"}.

    A show without a plan is returned as it is, with its issues."""
    if not show.get("plan"):
        return {"show": show, "lanes": show["lanes"], "issues": await manager.check(show), "report": []}
    lanes, report = compile_plan(show, dossier, hass=hass, facts=lane_facts(manager, show))
    analysis = dossier_grid(show["analysis"], dossier) if dossier is not None else show["analysis"]
    fitted, issues, changes = await fit_budgets(hass, manager, {**show, "analysis": analysis, "lanes": lanes})
    report += [_entry("budget", message, lane=lane_id) for lane_id, message in changes]
    return {"show": fitted, "lanes": fitted["lanes"], "issues": issues, "report": report}
