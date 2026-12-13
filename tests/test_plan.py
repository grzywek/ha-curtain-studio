"""Show plans and their compiler (plan.py, docs/plans/custom-shows-2026-12-13.md, *Show plan*).

The dossier is the invented example of the plan's contract (tests/fixtures/dossier/example.json): 120 BPM,
beats every 0.5 s from 1.0 s, bars every 2 s from 1.0 s, sections at 0, 5, 9 and 13 s, two lines of three words
(5.0-6.8 s and 9.0-10.9 s; the last word, at 10.2 s, has a confidence of 0.04), hits at 9 and 13 s, 18 s long."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.plan import LaneFacts, compile_plan, compile_show
from custom_components.curtain_studio.showmodel import normalize_show

from .conftest import HOME
from .fakes import picture
from .test_runner import CABINET, rig  # noqa: F401 - rig is a fixture

DOSSIER: dict[str, Any] = json.loads((Path(__file__).parent / "fixtures" / "dossier" / "example.json").read_text())
SONG = {"title": "Test Song", "artist": "Test Artist", "duration": 18.0, "uris": ["spotify://track/0000000000000000000000"]}
LANES = [{"id": "home", "name": "Home", "fixtures": [HOME]}, {"id": "cab", "name": "Cabinet", "fixtures": [CABINET]}]
P1, P2, P3 = picture(30), picture(90), picture(150)
SCENE = {"type": "scene", "scene": 18}
EFFECT = {"type": "effect", "effect": "glow", "params": {"color": "warm", "pattern": "gradient", "speed": 25}}
RED = {"type": "light", "brightness": 60, "color": "red"}
BLUE = {"type": "light", "brightness": 60, "color": "blue"}
DIMS = {"home": LaneFacts(pictures_dim=True)}
# 120 BPM from 0, bars from 1.0 s: the analysis Music Assistant would give for the same song.
ANALYSIS = {"source": "tap", "bpm": 120.0, "phase": 1.0, "first_downbeat": 1.0, "duration": 18.0,
            "sections": [{"start": 0.0, "end": 5.1}, {"start": 5.1, "end": 18.0}]}


def show(scenes: list[dict[str, Any]], moments: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    raw = {"name": "Plan test", "song": dict(SONG), "lanes": copy.deepcopy(LANES),
           "plan": {"palette": ["#1d3557", "#e63946"], "scenes": scenes, "moments": moments or []}}
    raw.update(extra)
    return normalize_show(None, raw)


def compiled(scenes, moments=None, dossier=DOSSIER, facts=None, **extra):
    lanes, report = compile_plan(show(scenes, moments, **extra), dossier, facts=facts)
    return {lane["id"]: lane for lane in lanes}, report


def second_cue(anchor: dict[str, Any], dossier: dict[str, Any] | None = DOSSIER, **extra: Any) -> tuple[list[float], list[dict]]:
    lanes, report = compiled([{"at": {"t": 0}, "lanes": {"home": {"look": P1}}}, {"at": anchor, "lanes": {"home": {"look": P2}}}],
                             dossier=dossier, **extra)
    return [c["t"] for c in lanes["home"]["cues"]], report


# ------------------------------------------------------------------- the model
def test_a_plan_is_validated_with_explicit_defaults() -> None:
    out = show([{"at": {"bar": 2}, "lanes": {"home": {"look": P1, "transition": "slide"}, "cab": {"accent": "bar"}}}],
               [{"at": {"word": 1}, "kind": "strobe"}])
    plan = out["plan"]
    assert plan["palette"] == ["#1d3557", "#e63946"]
    scene = plan["scenes"][0]
    assert scene["at"] == {"bar": 2} and scene["label"] == "" and scene["by"] == "owner"
    assert scene["lanes"]["home"] == {"look": P1, "accent": None, "intensity": None, "brightness": None, "transition": "slide:down"}
    assert scene["lanes"]["cab"]["accent"] == "bar" and scene["lanes"]["cab"]["look"] is None
    assert plan["moments"] == [{"at": {"word": 1}, "lanes": [], "kind": "strobe", "length": 2.0, "by": "owner"}]


@pytest.mark.parametrize(
    ("scene", "message"),
    [
        ({"at": {"bar": 1, "beat": 2}}, "one anchor"),
        ({"at": {"chorus": 1}}, "anchor"),
        ({"at": {"bar": -1}}, "bar"),
        ({"at": {"t": 20000}}, "anchor time"),
        ({"at": {"t": 0}, "lanes": {"garage": {"look": P1}}}, "no lane garage"),
        ({"at": {"t": 0}, "lanes": {"home": {"transition": "slide:blink"}}}, "transition"),
        ({"at": {"t": 0}, "lanes": {"home": {"transition": "wipe"}}}, "transition"),
        ({"at": {"t": 0}, "lanes": {"home": {"transition": "glide:down"}}}, "transition"),
        ({"at": {"t": 0}, "lanes": {"home": {"accent": "sparkle"}}}, "accent"),
        ({"at": {"t": 0}, "lanes": {"home": {"brightness": [10, 120]}}}, "brightness"),
        ({"at": {"t": 0}, "lanes": {"home": {"brightness": 50}}}, "brightness"),
        ({"at": {"t": 0}, "lanes": {"cab": {"look": P1}}}, "light"),
        ({"at": {"t": 0}, "by": "robot"}, "by"),
    ],
)
def test_a_wrong_plan_is_refused(scene: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        show([scene])


def test_wrong_moments_are_refused() -> None:
    with pytest.raises(ValueError, match="kind"):
        show([], [{"at": {"t": 1}, "kind": "sparkle"}])
    with pytest.raises(ValueError, match="length"):
        show([], [{"at": {"t": 1}, "kind": "blackout", "length": 0.1}])  # shorter than a fixture can come back
    with pytest.raises(ValueError, match="no lane"):
        show([], [{"at": {"t": 1}, "kind": "flash", "lanes": ["garage"]}])


def test_a_show_without_a_plan_has_none() -> None:
    out = normalize_show(None, {"name": "Old", "lanes": [{"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": P1}]}]})
    assert out["plan"] is None
    lanes, report = compile_plan(out, DOSSIER)
    assert lanes == out["lanes"] and report == []


# ------------------------------------------------------------- anchors
@pytest.mark.parametrize(
    ("anchor", "t"),
    [({"section": 2}, 9.0), ({"bar": 3}, 7.0), ({"beat": 5}, 3.5), ({"line": 1}, 9.0), ({"word": 1}, 5.5),
     ({"word": 4}, 9.5), ({"hit": 1}, 13.0), ({"t": 11.6}, 11.6)],
)
def test_anchors_resolve_against_the_dossier(anchor: dict[str, Any], t: float) -> None:
    times, report = second_cue(anchor)
    assert times == [0.0, t]
    assert [r for r in report if r["kind"] == "dropped"] == []


@pytest.mark.parametrize(("anchor", "t"), [({"section": 1}, 5.0), ({"bar": 2}, 5.0), ({"beat": 3}, 1.5), ({"t": 2.9}, 3.0)])
def test_without_a_dossier_anchors_resolve_against_the_analysis(anchor: dict[str, Any], t: float) -> None:
    times, _report = second_cue(anchor, dossier=None, analysis=ANALYSIS)
    assert times == [0.0, t]  # the analysis' section at 5.1 s starts on its downbeat


@pytest.mark.parametrize("anchor", [{"line": 0}, {"word": 1}, {"hit": 0}])
def test_lyrics_and_hits_need_the_dossier(anchor: dict[str, Any]) -> None:
    times, report = second_cue(anchor, dossier=None, analysis=ANALYSIS)
    assert times == [0.0]
    assert [r["kind"] for r in report] == ["dropped"] and "dossier" in report[0]["message"]


@pytest.mark.parametrize("anchor", [{"bar": 8}, {"beat": 32}, {"section": 4}, {"line": 2}, {"word": 6}, {"hit": 2}])
def test_an_index_out_of_range_is_dropped(anchor: dict[str, Any]) -> None:
    times, report = second_cue(anchor)
    assert times == [0.0]
    assert report[0]["kind"] == "dropped" and "out of range" in report[0]["message"]


def test_unsure_lyrics_are_dropped() -> None:
    unsure = copy.deepcopy(DOSSIER)
    unsure["lyrics"]["lines"][0]["confidence"] = 0.15
    unsure["lyrics"]["lines"][1]["first_word_confidence"] = 0.03
    for anchor, why in [({"line": 0}, "confidence 0.15"), ({"word": 2}, "confidence 0.15"), ({"line": 1}, "first word"),
                        ({"word": 4}, "first word")]:
        times, report = second_cue(anchor, dossier=unsure)
        assert times == [0.0], anchor
        assert report[0]["kind"] == "dropped" and why in report[0]["message"], report
    # A word the alignment is not sure of is dropped too (0.04, the example's last word).
    times, report = second_cue({"word": 5})
    assert times == [0.0] and "confidence 0.04" in report[0]["message"]


def test_a_time_snaps_to_a_downbeat_within_half_a_beat() -> None:
    assert second_cue({"t": 6.8})[0] == [0.0, 7.0]  # 0.2 s from the downbeat: snapped
    times, report = second_cue({"t": 6.7})
    assert times == [0.0, 6.7]  # 0.3 s away: more than half a beat, stays
    snapped = second_cue({"t": 6.8})[1]
    assert snapped[0]["kind"] == "snapped" and "7.00 s" in snapped[0]["message"]
    assert report == []


def test_beats_words_and_hits_stay_exact() -> None:
    assert second_cue({"beat": 9})[0] == [0.0, 5.5]  # 0.5 s after a downbeat, not moved
    assert second_cue({"word": 1})[0] == [0.0, 5.5]
    assert second_cue({"t": 0})[0] == [0.0]  # the song's start stays at 0: same moment as the first scene


def test_the_song_start_is_not_snapped() -> None:
    lanes, _report = compiled([{"at": {"t": 0}, "lanes": {"home": {"look": P1}}}], dossier=None,
                              analysis={**ANALYSIS, "phase": 0.2, "first_downbeat": 0.2})
    assert lanes["home"]["cues"][0]["t"] == 0.0  # the downbeat at 0.2 s is within half a beat, but the opening look starts with the song


# ------------------------------------------------------- lasting and inheriting
def test_a_scene_lasts_until_the_next_and_left_out_settings_carry_on() -> None:
    lanes, report = compiled(
        [
            {"at": {"t": 0}, "lanes": {"home": {"look": P1, "accent": "beat", "intensity": 0.5, "brightness": [80, 80]},
                                       "cab": {"look": RED, "accent": "bar"}}},
            {"at": {"section": 2}, "lanes": {"home": {"brightness": [40, 40], "transition": "glide"}}},  # the cabinet is left out
            {"at": {"section": 3}, "lanes": {"home": {"accent": "none"}, "cab": {"look": BLUE}}},
        ],
        facts=DIMS,
    )
    home, cab = lanes["home"], lanes["cab"]
    assert [c["t"] for c in home["cues"]] == [0.0]  # no new look: no new upload
    assert home["brightness"] == [{"t": 0.0, "level": 80.0, "fade": 0.0}, {"t": 9.0, "level": 40.0, "fade": 4.0}]  # down glides 2 bars
    # The glide carries on into the next scene, but that scene sets no brightness, so nothing more glides.
    assert home["accents"] == [
        {"start": 0.05, "end": 9.0, "pattern": "beat", "intensity": 0.5},
        {"start": 9.0, "end": 13.0, "pattern": "beat", "intensity": 0.5},
    ]
    assert [(c["t"], c["look"]["color"]) for c in cab["cues"]] == [(0.0, "red"), (13.0, "blue")]
    assert cab["accents"] == [
        {"start": 0.05, "end": 9.0, "pattern": "bar", "intensity": 1.0},
        {"start": 9.0, "end": 13.0, "pattern": "bar", "intensity": 1.0},
        {"start": 13.05, "end": 18.0, "pattern": "bar", "intensity": 1.0},
    ]
    assert report == []


def test_a_cut_is_a_plain_cue() -> None:
    lanes, report = compiled(
        [
            {"at": {"t": 0}, "lanes": {"home": {"look": SCENE, "brightness": [80, 80]}}},
            {"at": {"bar": 2}, "lanes": {"home": {"look": P1}}},  # a cut without a brightness: no keyframe at all
            {"at": {"bar": 4}, "lanes": {"home": {"look": SCENE, "brightness": [40, 40], "transition": "cut"}}},
        ],
        facts=DIMS,
    )
    assert [c["t"] for c in lanes["home"]["cues"]] == [0.0, 5.0, 9.0]
    # The only keyframes are the levels the scenes set, each a step on its moment: a cut adds no fade of its own.
    assert lanes["home"]["brightness"] == [{"t": 0.0, "level": 80.0, "fade": 0.0}, {"t": 9.0, "level": 40.0, "fade": 0.0}]
    assert report == []


def test_a_glide_eases_down_and_jumps_up() -> None:
    lanes, _report = compiled(
        [
            {"at": {"t": 0}, "lanes": {"home": {"look": SCENE, "brightness": [80, 80], "transition": "glide"}}},
            {"at": {"bar": 2}, "lanes": {"home": {"look": P1, "brightness": [30, 30]}}},  # down: over two bars (4 s)
            {"at": {"bar": 4}, "lanes": {"home": {"look": P2, "brightness": [90, 90]}}},  # up: on the moment
            {"at": {"bar": 6}, "lanes": {"home": {"look": P3, "brightness": [20, 20]}}},  # a picture that cannot dim: a step
        ],
        facts={"home": LaneFacts(pictures_dim=False)},
    )
    assert lanes["home"]["brightness"] == [
        {"t": 0.0, "level": 80.0, "fade": 0.0},
        {"t": 5.0, "level": 30.0, "fade": 0.0},  # P1 cannot dim without an upload either
        {"t": 9.0, "level": 90.0, "fade": 0.0},
        {"t": 13.0, "level": 20.0, "fade": 0.0},
    ]
    lanes, _report = compiled(
        [
            {"at": {"t": 0}, "lanes": {"home": {"look": SCENE, "brightness": [80, 80], "transition": "glide"}}},
            {"at": {"bar": 2}, "lanes": {"home": {"look": P1, "brightness": [30, 30]}}},
            {"at": {"bar": 4}, "lanes": {"home": {"look": P2, "brightness": [90, 90]}}},
        ],
        facts=DIMS,
    )
    assert lanes["home"]["brightness"] == [
        {"t": 0.0, "level": 80.0, "fade": 0.0},
        {"t": 5.0, "level": 30.0, "fade": 4.0},
        {"t": 9.0, "level": 90.0, "fade": 0.0},
    ]


def test_curtain_accents_stop_a_bar_before_the_next_picture() -> None:
    lanes, _report = compiled(
        [{"at": {"t": 0}, "lanes": {"home": {"look": P1, "accent": "beat"}}}, {"at": {"section": 2}, "lanes": {"home": {"look": P2}}}],
        facts=DIMS,
    )
    assert [(a["start"], a["end"]) for a in lanes["home"]["accents"]] == [(0.05, 7.0), (9.05, 16.0)]


def test_scenes_at_the_same_moment_are_merged() -> None:
    lanes, report = compiled([
        {"at": {"t": 0}, "lanes": {"home": {"look": P1}}},
        {"at": {"section": 2}, "lanes": {"home": {"look": P2}}},
        {"at": {"hit": 0}, "lanes": {"home": {"look": P3}}},  # 9.0 s as well: the later scene wins
    ])
    assert [(c["t"], c["look"]) for c in lanes["home"]["cues"]] == [(0.0, P1), (9.0, P3)]
    assert [r["kind"] for r in report] == ["merged"]


# ------------------------------------------------------------- transitions
def test_a_fade_dims_to_dark_before_the_change_and_back_after() -> None:
    lanes, report = compiled(
        [
            {"at": {"t": 0}, "lanes": {"home": {"look": P1, "brightness": [100, 100]}}},
            {"at": {"bar": 2}, "lanes": {"home": {"look": P2, "brightness": [60, 60], "transition": "fade"}}},
            {"at": {"beat": 11}, "lanes": {"home": {"look": P3}}},  # 1.5 s later; the fade carries on
        ],
        facts=DIMS,
    )
    # Down over the shorter of a bar (2 s) and half the scene before; up over the shorter of a bar and half the scene after.
    assert lanes["home"]["brightness"] == [
        {"t": 0.0, "level": 100.0, "fade": 0.0},
        {"t": 3.0, "level": 0.0, "fade": 2.0},
        {"t": 5.0, "level": 60.0, "fade": 0.75},
        {"t": 5.75, "level": 0.0, "fade": 0.75},
        {"t": 6.5, "level": 60.0, "fade": 2.0},
    ]
    assert report == []


def test_a_fade_on_a_picture_that_cannot_dim_is_a_cut() -> None:
    lanes, report = compiled([
        {"at": {"t": 0}, "lanes": {"home": {"look": P1, "brightness": [100, 100]}}},
        {"at": {"bar": 2}, "lanes": {"home": {"look": P2, "brightness": [60, 60], "transition": "fade"}}},
    ])
    assert lanes["home"]["brightness"] == [{"t": 0.0, "level": 100.0, "fade": 0.0}, {"t": 5.0, "level": 60.0, "fade": 0.0}]
    assert report[0]["kind"] == "transition" and "Brightness test" in report[0]["message"]


def test_a_slide_moves_the_new_picture_in() -> None:
    lanes, report = compiled([
        {"at": {"t": 0}, "lanes": {"home": {"look": P1}, "cab": {"look": RED}}},
        {"at": {"bar": 2}, "lanes": {"home": {"look": P2, "transition": "slide"}}},
        {"at": {"bar": 4}, "lanes": {"home": {"look": P3, "transition": "slide:loop_left"}}},
        {"at": {"bar": 6}, "lanes": {"home": {"look": EFFECT, "transition": "slide"}, "cab": {"look": BLUE, "transition": "slide"}}},
    ])
    cues = lanes["home"]["cues"]
    assert "movement" not in cues[0]["look"]
    assert cues[1]["look"]["movement"] == "down" and cues[2]["look"]["movement"] == "loop_left"
    assert cues[3]["look"] == EFFECT  # an effect moves by itself
    assert "movement" not in lanes["cab"]["cues"][1]["look"]
    assert [(r["kind"], r["lane"], r["t"]) for r in report] == [("transition", "home", 13.0), ("transition", "cab", 13.0)]


# ----------------------------------------------------------------- moments
def test_moments_become_flashes_strobes_and_blackouts() -> None:
    lanes, report = compiled(
        [{"at": {"t": 0}, "lanes": {"home": {"look": SCENE, "brightness": [70, 70], "accent": "beat"},
                                    "cab": {"look": RED, "brightness": [50, 50]}}}],
        [
            {"at": {"word": 1}, "kind": "flash", "lanes": ["home"]},
            {"at": {"hit": 0}, "kind": "strobe", "length": 1.0, "lanes": ["home"]},
            {"at": {"bar": 6}, "kind": "blackout", "length": 1.0},
        ],
        facts={"home": LaneFacts(strobe_hz=2.0)},
    )
    home, cab = lanes["home"], lanes["cab"]
    flashes = [a for a in home["accents"] if a["pattern"] == "strobe"]
    assert flashes == [
        {"start": 5.5, "end": 5.51, "pattern": "strobe", "intensity": 1.0, "rate": 2.0},  # one flash
        {"start": 9.0, "end": 10.0, "pattern": "strobe", "intensity": 1.0, "rate": 2.0},  # at the fixture's cap
    ]
    # The beat pulses pause around each flash and through the blackout.
    beats = [(a["start"], a["end"]) for a in home["accents"] if a["pattern"] == "beat"]
    assert beats == [(0.05, 5.0), (6.0, 8.5), (10.5, 13.0), (14.0, 16.0)]
    assert home["brightness"] == [{"t": 0.0, "level": 70.0, "fade": 0.0}, {"t": 13.0, "level": 0.0, "fade": 0.0},
                                  {"t": 14.0, "level": 70.0, "fade": 0.0}]
    assert cab["brightness"] == [{"t": 0.0, "level": 50.0, "fade": 0.0}, {"t": 13.0, "level": 0.0, "fade": 0.0},
                                 {"t": 14.0, "level": 50.0, "fade": 0.0}]
    assert [r["kind"] for r in report] == ["moment", "moment", "moment"]  # each pause of the pulses is reported


def test_a_blackout_inside_a_fade_comes_back_to_the_fade() -> None:
    lanes, _report = compiled(
        [{"at": {"t": 0}, "lanes": {"home": {"look": SCENE, "brightness": [0, 100]}}}],  # 0 to 100 % over the song
        [{"at": {"t": 9.0}, "kind": "blackout", "length": 1.0, "lanes": ["home"]}],
    )
    assert lanes["home"]["brightness"] == [
        {"t": 0.0, "level": 0.0, "fade": 0.0},
        {"t": 0.0, "level": 50.0, "fade": 9.0},  # the ramp, cut where the blackout starts
        {"t": 9.0, "level": 0.0, "fade": 0.0},
        {"t": 10.0, "level": 55.5556, "fade": 0.0},
        {"t": 10.0, "level": 100.0, "fade": 8.0},  # and on from where it would have been
    ]


def test_moments_need_a_look_that_can_dim_and_a_known_level() -> None:
    lanes, report = compiled(
        [{"at": {"t": 0}, "lanes": {"home": {"look": P1, "brightness": [80, 80]}, "cab": {"look": RED}}}],
        [{"at": {"t": 4}, "kind": "flash", "lanes": ["home"]}, {"at": {"t": 6}, "kind": "blackout", "lanes": ["cab"]}],
    )
    assert lanes["home"]["accents"] == [] and lanes["cab"]["brightness"] == []
    assert [r["kind"] for r in report] == ["dropped", "dropped"]
    assert "Brightness test" in report[0]["message"] and "brightness" in report[1]["message"]


def test_by_and_the_palette_are_kept() -> None:
    out = show([{"at": {"t": 0}, "by": "ai", "label": "Intro", "lanes": {"home": {"look": P1}}}])
    assert out["plan"]["scenes"][0]["by"] == "ai" and out["plan"]["palette"] == ["#1d3557", "#e63946"]
    lanes, _report = compile_plan(out, DOSSIER)
    assert lanes[0]["cues"][0]["look"] == P1  # the palette does not change a look


def test_a_lane_the_plan_leaves_out_keeps_its_own_timeline() -> None:
    raw_lanes = copy.deepcopy(LANES)
    raw_lanes[1]["cues"] = [{"t": 2.0, "look": RED}]
    lanes, _report = compiled([{"at": {"t": 0}, "lanes": {"home": {"look": P1}}}], lanes=raw_lanes)
    assert [c["t"] for c in lanes["cab"]["cues"]] == [2.0]


def test_a_plan_needs_the_song_duration() -> None:
    with pytest.raises(ValueError, match="duration"):
        compile_plan(show([{"at": {"t": 0}, "lanes": {"home": {"look": P1}}}], song={"title": "x"}), None)


# ----------------------------------------------------------------- budgets
async def test_compiling_fits_the_budgets_and_reports_every_change(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 2.0}}})  # 2 commands/s: a pulse every 0.5 s does not fit
    raw = show([{"at": {"t": 0}, "lanes": {"home": {"look": SCENE, "brightness": [60, 60]},
                                           "cab": {"look": RED, "accent": "beat"}}},
                {"at": {"t": 6.8}, "lanes": {"cab": {"look": BLUE}}}])
    result = await compile_show(hass, rig.manager, raw, DOSSIER)
    cab = next(lane for lane in result["show"]["lanes"] if lane["id"] == "cab")
    assert {a["pattern"] for a in cab["accents"]} == {"bar"}
    assert result["lanes"] == result["show"]["lanes"]
    kinds = [r["kind"] for r in result["report"]]
    assert kinds == ["snapped", "budget"]
    assert "every bar instead of every beat" in result["report"][1]["message"]
    assert [i for i in result["issues"] if i["kind"] in ("budget", "strobe_cap", "no_grid")] == []
    # Accents follow the dossier's beats, so the show carries them.
    assert result["show"]["analysis"]["beats"][:2] == [1.0, 1.5] and result["show"]["analysis"]["beat_source"] == "dossier"


async def test_lane_facts_come_from_the_fixtures(hass: HomeAssistant, rig) -> None:
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    raw = show([{"at": {"t": 0}, "lanes": {"home": {"look": P1, "accent": "bar"}}}])
    result = await compile_show(hass, rig.manager, raw, DOSSIER)
    home = next(lane for lane in result["show"]["lanes"] if lane["id"] == "home")
    assert home["accents"] and result["report"] == []  # pictures pulse once the Brightness test passed


# ---------------------------------------------------------- old shows play on
async def test_an_old_show_without_a_plan_still_plays(hass: HomeAssistant, hass_storage, rig) -> None:
    """A show stored before plans existed (no plan, no origin) loads and plays as before."""
    from custom_components.curtain_studio.const import DOMAIN
    from custom_components.curtain_studio.showmodel import ShowStore

    from .fakes import PLAYER, set_player
    from .fakes import SONG as XMAS

    hass_storage[f"{DOMAIN}.shows"] = {"version": 1, "minor_version": 1, "key": f"{DOMAIN}.shows", "data": {"shows": [
        {"id": "old", "name": "Old show", "song": {**XMAS, "album": "", "match": []},
         "analysis": normalize_show(None, {"name": "x", "lanes": [{"name": "x", "fixtures": [HOME]}]})["analysis"],
         "lanes": [{"id": "l1", "name": "Home", "kind": "curtain", "fixtures": [HOME],
                    "cues": [{"t": 0.0, "look": P1}, {"t": 10.0, "look": P2}], "accents": [], "brightness": []}]},
    ]}}
    store = ShowStore(hass)
    await store.async_load()
    rig.manager.store = store
    assert "plan" not in store.show("old")
    set_player(hass, rig.time, position=0.0)
    await rig.manager.play("old", PLAYER, start="follow")
    await rig.time.advance(12)
    assert len([u for u in rig.link.uploads() if u["kind"] == "upload"]) == 2
    runner = next(iter(rig.manager.runners.values()))
    assert runner.late == []


async def test_compiling_a_show_without_a_plan_changes_nothing(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 2.0}}})
    old = normalize_show(None, {"name": "Old", "song": dict(SONG), "analysis": ANALYSIS, "lanes": [
        {"id": "cab", "name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 0, "look": RED}],
         "accents": [{"start": 0.05, "end": 18.0, "pattern": "beat", "intensity": 1.0}]}]})
    result = await compile_show(hass, rig.manager, old, DOSSIER)
    assert result["lanes"] == old["lanes"] and result["report"] == []
    assert any(i["kind"] == "budget" for i in result["issues"])  # crowded, and said so, but not thinned
