"""The rule-based draft (draft.py): looks by section energy, cues on bars, brightness, accents within budgets."""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.analysis import analyse_music_assistant
from custom_components.curtain_studio.budget import FixtureProfile, is_native
from custom_components.curtain_studio.draft import (
    CURTAIN_LOOKS,
    LIGHT_COLORS,
    RULES_LABEL,
    accent_pattern,
    build_draft,
    calibration_show,
    make_draft,
    plan_cues,
)
from custom_components.curtain_studio.showmodel import downbeats, normalize_show

from .conftest import HOME
from .test_analysis import synth_energy
from .test_runner import CABINET, rig, run_out  # noqa: F401 - rig is a fixture

SECTIONS = [(0.0, 0.35), (40.23, 1.0), (100.23, 0.4), (140.23, 1.0)]
LEVELS = ["low", "high", "high", "low", "high", "high"]  # four sections; the two long loud ones change look 16 bars in
SONG = {"title": "Neon Harbour", "artist": "The Fake Lanterns", "album": "", "duration": 200.0, "uris": ["library://track/412"], "match": []}


@functools.cache
def _analysis(bpm: float = 120.0) -> tuple:
    energy = synth_energy(bpm, 0.23, 200.0, sections=SECTIONS)
    return tuple(sorted(analyse_music_assistant(bpm, energy, 200.0).items()))


def analysis(bpm: float = 120.0) -> dict[str, Any]:
    out = dict(_analysis(bpm))
    out["lyrics"] = []
    return out


async def fixtures(rig, *refs: str):
    found, missing = rig.manager.resolve_fixtures(list(refs) or None)
    assert missing == []
    return found


async def draft(hass: HomeAssistant, rig, *refs: str, bpm: float = 120.0) -> dict[str, Any]:
    return await make_draft(hass, rig.manager, dict(SONG), analysis(bpm), await fixtures(rig, *refs))


def lane_of(show: dict[str, Any], fixture: str) -> dict[str, Any]:
    return next(lane for lane in show["lanes"] if lane["fixtures"] == [fixture])


# ------------------------------------------------------------------- curtains
async def test_cues_start_the_sections_on_bars(hass: HomeAssistant, rig) -> None:
    a = analysis()
    bars = downbeats(a, 0, 200)
    cues = plan_cues(a, 200.0)
    assert cues[0]["t"] == 0.0
    starts = [c for c in cues if c["refresh"] == 0]
    assert [c["level"] for c in starts] == ["low", "high", "low", "high"]
    for cue, section in zip(starts[1:], a["sections"][1:], strict=True):
        assert min(abs(cue["t"] - b) for b in bars) < 1e-3  # on a downbeat
        assert abs(cue["t"] - section["start"]) < 2.0  # within a bar of the section start
    # The two 30-bar loud sections change look once, 16 bars in.
    assert [c["level"] for c in cues] == ["low", "high", "high", "low", "high", "high"]
    assert cues[2]["t"] == pytest.approx(cues[1]["t"] + 32.0, abs=1e-3)


async def test_a_draft_maps_energy_to_looks_brightness_and_accents(hass: HomeAssistant, rig) -> None:
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    result = await draft(hass, rig, HOME)
    show = result["show"]
    assert show["origin"]["kind"] == "rules" and show["origin"]["label"] == RULES_LABEL
    lane = lane_of(show, HOME)
    for cue, level in zip(lane["cues"], LEVELS, strict=True):
        assert cue["look"] in CURTAIN_LOOKS[level]
    assert lane["cues"][1]["look"] != lane["cues"][2]["look"]  # 16 bars into a section: the next look
    assert [k["level"] for k in lane["brightness"]] == [35.0, 60.0, 60.0, 35.0, 60.0, 60.0]  # loud parts rest lower so pulses rise
    assert [k["fade"] for k in lane["brightness"]] == [0.0, 0.0, 0.0, 4.0, 0.0, 0.0]  # down fades over two bars, up jumps
    assert [a["pattern"] for a in lane["accents"]] == ["beat"] * 4  # only the loud parts pulse
    first_high = lane["cues"][1]["t"]
    assert lane["accents"][0]["start"] > first_high  # the cue marks the section's first beat
    assert lane["accents"][0]["end"] <= lane["cues"][2]["t"] - 2.0 + 1e-6  # stops a bar before the next upload
    assert result["issues"] == []  # within the budget checker's limits


async def test_without_the_brightness_test_pictures_do_not_pulse(hass: HomeAssistant, rig) -> None:
    result = await draft(hass, rig, HOME)
    lane = lane_of(result["show"], HOME)
    for cue in lane["cues"]:
        native = is_native(hass, cue["look"])
        has = any(abs(a["start"] - cue["t"]) < 0.1 for a in lane["accents"])
        if not native:
            assert not has
    pictures_in_loud = [c for c, lvl in zip(lane["cues"], LEVELS, strict=True) if lvl == "high" and not is_native(hass, c["look"])]
    assert bool(pictures_in_loud) == any("Brightness test" in n for n in result["notes"])
    assert [i for i in result["issues"] if i["kind"] == "brightness_untested"] == []
    assert all(k["fade"] == 0 or is_native(hass, c["look"]) for k, c in zip(lane["brightness"], lane["cues"], strict=True))


async def test_a_flicker_keeps_accents_off_pictures(hass: HomeAssistant, rig) -> None:
    await rig.store.record_brightness_test(HOME, works=True, flicker=True)
    result = await draft(hass, rig, HOME)
    lane = lane_of(result["show"], HOME)
    for accent in lane["accents"]:
        cue = max((c for c in lane["cues"] if c["t"] <= accent["start"]), key=lambda c: c["t"])
        assert is_native(hass, cue["look"])


def test_fast_songs_pulse_on_bars() -> None:
    profile = FixtureProfile(id="x", name="x", kind="curtain", budget=4.0, strobe_max_hz=3.0)
    assert accent_pattern({"bpm": 120.0, "beats_per_bar": 4}, profile, "high") == "beat"  # 2 commands per 0.5 s beat fit 4/s
    assert accent_pattern({"bpm": 140.0, "beats_per_bar": 4}, profile, "high") == "bar"  # a 0.43 s beat does not
    assert accent_pattern({"bpm": 120.0, "beats_per_bar": 4}, profile, "mid") == "bar"
    assert accent_pattern({"bpm": 120.0, "beats_per_bar": 4}, profile, "low") is None
    assert accent_pattern({"bpm": None}, profile, "high") is None
    slow = FixtureProfile(id="x", name="x", kind="light", budget=8.0, strobe_max_hz=1.5)
    assert accent_pattern({"bpm": 120.0, "beats_per_bar": 4}, slow, "high") == "bar"  # 2 flashes/s exceed its cap


async def test_long_sections_change_look_every_16_bars(hass: HomeAssistant, rig) -> None:
    a = analysis()
    a["sections"] = [{"start": 0.0, "end": 200.0, "energy": 1.0, "level": "high"}]
    cues = plan_cues(a, 200.0)
    bars = downbeats(a, 0, 200)
    # Every 16 bars from the section's first bar, until 8 bars before its end.
    assert [c["t"] for c in cues] == [0.0, *(round(bars[k], 4) for k in (16, 32, 48, 64, 80))]
    raw, _notes = build_draft(dict(SONG), a, await fixtures(rig, HOME), hass)
    looks = [c["look"] for c in raw["lanes"][0]["cues"]]
    assert all(x != y for x, y in zip(looks, looks[1:], strict=False))


async def test_the_same_song_gets_the_same_draft(hass: HomeAssistant, rig) -> None:
    one, _ = build_draft(dict(SONG), analysis(), await fixtures(rig, HOME, CABINET), hass)
    two, _ = build_draft(dict(SONG), analysis(), await fixtures(rig, HOME, CABINET), hass)
    assert one == two


async def test_a_draft_needs_fixtures_and_a_duration(hass: HomeAssistant, rig) -> None:
    with pytest.raises(ValueError, match="curtain or light"):
        build_draft(dict(SONG), analysis(), [], hass)
    with pytest.raises(ValueError, match="duration"):
        build_draft({**SONG, "duration": None}, {**analysis(), "duration": None}, await fixtures(rig, HOME), hass)


# --------------------------------------------------------------------- lights
async def test_lights_follow_the_sections(hass: HomeAssistant, rig) -> None:
    rig.lights.add("light.white_spot", ["color_temp"])
    rig.lights.add("light.plug", ["onoff"])
    result = await draft(hass, rig, HOME, CABINET, "light.white_spot", "light.plug")
    show = result["show"]
    colour = lane_of(show, CABINET)
    assert all(c["look"]["color"] in LIGHT_COLORS[lvl] for c, lvl in zip(colour["cues"], LEVELS, strict=True))
    assert [c["look"]["brightness"] for c in colour["cues"]] == [25.0, 60.0, 60.0, 25.0, 60.0, 60.0]
    assert colour["cues"][3]["look"]["transition"] == 4.0
    assert [a["pattern"] for a in colour["accents"]] == ["beat"] * 4
    white = lane_of(show, "light.white_spot")
    assert [c["look"]["kelvin"] for c in white["cues"]] == [2700, 5000, 5000, 2700, 5000, 5000]
    plug = lane_of(show, "light.plug")
    assert [c["look"]["type"] for c in plug["cues"]] == ["off", "light", "off", "light"]  # one cue per change
    assert plug["accents"] == []
    assert result["issues"] == []


async def test_relay_lights_only_switch(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"relay": True}}})
    result = await draft(hass, rig, CABINET)
    lane = lane_of(result["show"], CABINET)
    assert lane["accents"] == [] and lane["brightness"] == []
    assert any("relay" in n for n in result["notes"])
    assert result["issues"] == []


# ---------------------------------------------------------------- calibration
async def test_the_calibration_show_flashes_every_beat(hass: HomeAssistant, rig) -> None:
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    raw, notes = calibration_show(dict(SONG), analysis(), await fixtures(rig, HOME, CABINET))
    curtain, light = raw["lanes"]
    assert curtain["cues"][0]["look"]["type"] == "picture"
    assert curtain["accents"] == [{"start": 0.0, "end": 200.0, "pattern": "beat", "intensity": 1.0}]
    assert light["accents"][0]["pattern"] == "beat"
    assert raw["origin"]["kind"] == "calibration" and notes == []


async def test_without_the_brightness_test_calibration_uses_a_colour(hass: HomeAssistant, rig) -> None:
    raw, _notes = calibration_show(dict(SONG), analysis(), await fixtures(rig, HOME))
    assert raw["lanes"][0]["cues"][0]["look"] == {"type": "color", "color": "white"}
    issues = await rig.manager.check(normalize_show(hass, raw))
    assert [i for i in issues if i["kind"] == "brightness_untested"] == []  # a colour dims with its own command


# ------------------------------------------------------------- live beats (first play)
def live_analysis(bpm: float = 120.0) -> dict[str, Any]:
    from custom_components.curtain_studio.analysis import apply_exact_beats

    period = 60.0 / bpm
    beats = [(0.27 + k * period, k % 4 == 0) for k in range(int(190 / period))]
    return apply_exact_beats({"source": "music_assistant", "duration": 200.0, "beats_per_bar": 4}, None, beats)


def test_pulse_accents_hit_downbeats_hardest() -> None:
    from custom_components.curtain_studio.budget import accent_hits

    a = {"bpm": 120.0, "phase": 0.0, "beats_per_bar": 4, "first_downbeat": 0.0, "beats": [], "bars": []}
    lane = {"accents": [{"start": 0.0, "end": 4.0, "pattern": "pulse", "intensity": 1.0}]}
    hits, no_grid = accent_hits(lane, a)
    assert [(h.t, h.intensity) for h in hits] == [(0.0, 1.0), (0.5, 0.6), (1.0, 0.6), (1.5, 0.6), (2.0, 1.0), (2.5, 0.6), (3.0, 0.6), (3.5, 0.6)]
    assert no_grid == []


async def test_a_live_draft_changes_look_every_8_bars_in_the_album_colours(hass: HomeAssistant, rig) -> None:
    from custom_components.curtain_studio.draft import LIVE_LABEL, make_live_draft

    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    palette = {"primary": [200, 40, 90], "accent": [20, 120, 220], "background_dark": [10, 10, 10]}
    result = await make_live_draft(hass, rig.manager, dict(SONG), live_analysis(), await fixtures(rig, HOME, CABINET), palette)
    show = result["show"]
    assert show["origin"]["label"] == LIVE_LABEL and show["analysis"]["sections"] == []
    curtain, light = show["lanes"]
    assert [round(c["t"], 2) for c in curtain["cues"][:3]] == [0.0, 16.27, 32.27]
    assert [c["look"]["params"]["color"] for c in curtain["cues"][:3]] == ["rose", "sky", "rose"]
    assert {a["pattern"] for a in curtain["accents"]} == {"pulse"}
    assert curtain["accents"][0]["end"] == round(16.27 - 2.0, 4)  # quiet in the bar before the next upload
    assert [c["look"]["color"] for c in light["cues"][:2]] == [[200, 40, 90], [20, 120, 220]]
    assert result["issues"] == []


async def test_a_fast_song_or_an_untested_curtain_pulses_less(hass: HomeAssistant, rig) -> None:
    from custom_components.curtain_studio.draft import make_live_draft

    fast = await make_live_draft(hass, rig.manager, dict(SONG), live_analysis(150.0), await fixtures(rig, CABINET), None)
    assert {a["pattern"] for a in fast["show"]["lanes"][0]["accents"]} == {"bar"}  # 2 commands a 0.4 s beat do not fit 4/s
    assert any("own colours" in n for n in fast["notes"])
    untested = await make_live_draft(hass, rig.manager, dict(SONG), live_analysis(), await fixtures(rig, HOME), None)
    lane = untested["show"]["lanes"][0]
    assert lane["accents"] == [] and all(k["level"] == 100.0 for k in lane["brightness"])
    assert any("until its Brightness test passes" in n for n in untested["notes"])


# ------------------------------------------------------------------ the plan
BEFORE_PLAN = Path(__file__).parent / "fixtures" / "draft_before_plan.json"


@pytest.mark.parametrize("tested", [False, True])
async def test_the_draft_compiled_from_its_plan_matches_the_draft_before_plans(hass: HomeAssistant, rig, tested: bool) -> None:
    """The rule-based draft now goes through a plan and plan.py. For a fixed analysis it gives the same cue times
    and looks, and the same accents and brightness, as the draft did before plans (2.9.1, recorded in
    tests/fixtures/draft_before_plan.json)."""
    rig.lights.add("light.white_spot", ["color_temp"])
    rig.lights.add("light.plug", ["onoff"])
    if tested:
        await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    raw, _notes = build_draft(dict(SONG), analysis(), await fixtures(rig, HOME, CABINET, "light.white_spot", "light.plug"), hass)
    before = json.loads(BEFORE_PLAN.read_text())["tested" if tested else "untested"]
    lanes = [{k: lane[k] for k in ("id", "cues", "accents", "brightness")} for lane in raw["lanes"]]
    assert [[(c["t"], c["look"]) for c in lane["cues"]] for lane in lanes] == [[(c["t"], c["look"]) for c in lane["cues"]] for lane in before]
    assert lanes == before


async def test_each_look_change_of_the_draft_is_a_scene(hass: HomeAssistant, rig) -> None:
    raw, _notes = build_draft(dict(SONG), analysis(), await fixtures(rig, HOME), hass)
    scenes = raw["plan"]["scenes"]
    cues = plan_cues(analysis(), 200.0)
    assert len(scenes) == len(cues) == 6  # four sections, and the two long loud ones change look 16 bars in
    assert scenes[0]["at"] == {"t": 0.0}
    bars = downbeats(analysis(), 0, 201)
    assert [round(bars[s["at"]["bar"]], 4) for s in scenes[1:]] == [c["t"] for c in cues[1:]]
    assert {s["by"] for s in scenes} == {"rules"}
    assert [s["label"] for s in scenes] == ["Calm", "Lively", "Lively, next look", "Calm", "Lively", "Lively, next look"]
