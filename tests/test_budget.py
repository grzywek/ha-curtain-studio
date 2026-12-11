"""The cost model and budget checker: lead times, command budgets, the strobe cap."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.budget import (
    FULL_MESSAGES,
    FixtureProfile,
    UploadModel,
    accent_hits,
    cap_flashes,
    check_show,
    light_plan,
    upload_messages,
)
from custom_components.curtain_studio.showmodel import normalize_show

from .conftest import HOME
from .fakes import frame_of, picture

GRID = {"source": "tap", "bpm": 240.0, "phase": 0.0}  # four beats a second


def curtain(**kw: Any) -> FixtureProfile:
    return FixtureProfile(id=HOME, name="Home curtain", kind="curtain", profile="fast", **kw)


def light(**kw: Any) -> FixtureProfile:
    kw.setdefault("capabilities", frozenset({"brightness", "color"}))
    return FixtureProfile(id="light.cabinet", name="Cabinet LEDs", kind="light", **kw)


def lane_show(lane: dict[str, Any], analysis: dict[str, Any] | None = None) -> dict[str, Any]:
    return normalize_show(None, {"name": "x", "analysis": analysis or GRID, "lanes": [lane]})


def test_a_full_picture_costs_about_a_second_and_a_quarter_on_fast() -> None:
    """The plan's measured 1–1.3 s for a busy full picture on the fast profile."""
    assert 1.1 < UploadModel.prior(FULL_MESSAGES, True, "fast") < 1.4
    assert UploadModel.prior(1, False, "fast") < 0.8  # a few changed pixels cost a fraction


def test_measured_uploads_correct_the_estimate() -> None:
    model = UploadModel()
    prior = model.estimate(FULL_MESSAGES, False, "fast")
    model.observe(FULL_MESSAGES, False, "fast", prior * 1.5)
    assert model.estimate(FULL_MESSAGES, False, "fast") == pytest.approx(prior * 1.5)
    model.observe(FULL_MESSAGES, False, "fast", prior * 1.5)
    assert model.estimate(3, True, "fast") == pytest.approx(UploadModel.prior(3, True, "fast") * 1.5)


def test_changed_pixels_decide_the_messages() -> None:
    assert upload_messages(frame_of(30), frame_of(30, lit=390), full=False) == 1
    assert upload_messages(frame_of(30), frame_of(60), full=False) == FULL_MESSAGES
    assert upload_messages(frame_of(30), frame_of(30), full=True) == FULL_MESSAGES


def test_strobe_is_capped_at_three_flashes_a_second() -> None:
    lane = lane_show({"fixtures": ["light.a"], "accents": [{"start": 0, "end": 4, "pattern": "strobe", "rate": 10}]})["lanes"][0]
    hits, _ = accent_hits(lane, GRID)
    kept, dropped = cap_flashes(hits, 3.0)
    for second in range(4):
        assert sum(1 for h in kept if second <= h.t < second + 1) <= 3
    assert dropped
    raised, _ = cap_flashes(hits, 5.0)
    assert max(sum(1 for h in raised if s <= h.t < s + 1) for s in range(4)) == 5


def test_accents_follow_the_beat_grid() -> None:
    lane = lane_show(
        {"fixtures": ["light.a"], "accents": [
            {"start": 0, "end": 1, "pattern": "beat"},
            {"start": 2, "end": 3, "pattern": "offbeat"},
            {"start": 4, "end": 6, "pattern": "bar"},
        ]}
    )["lanes"][0]
    hits, no_grid = accent_hits(lane, GRID)
    assert [h.t for h in hits] == pytest.approx([0, 0.25, 0.5, 0.75, 2.125, 2.375, 2.625, 2.875, 4.0, 5.0])
    assert no_grid == []
    _, missing = accent_hits(lane, {"bpm": None, "beats": []})
    assert missing == [0, 1, 2]


def test_light_commands_keep_the_budget() -> None:
    """Pulses on every beat at 240 BPM need 8 commands a second; a 2/s light gets every other one or fewer."""
    lane = lane_show({"fixtures": ["light.a"], "cues": [{"t": 0, "look": {"type": "light"}}],
                      "accents": [{"start": 1, "end": 5, "pattern": "beat"}]})["lanes"][0]
    profile = light(budget=2.0, strobe_max_hz=10.0)
    plan = light_plan(lane, GRID, profile)
    times = sorted([0.0] + [t for h in plan["hits"] for t in (h.t, h.t + 0.5)])
    assert all(b - a >= 0.5 - 1e-6 for a, b in zip(times, times[1:], strict=False))
    assert plan["dropped_hits"]


def test_relay_lights_get_no_accents_or_fades() -> None:
    lane = lane_show({"fixtures": ["light.a"], "cues": [{"t": 0, "look": {"type": "light"}}],
                      "accents": [{"start": 1, "end": 5, "pattern": "beat"}],
                      "brightness": [{"t": 2, "level": 30, "fade": 1}]})["lanes"][0]
    plan = light_plan(lane, GRID, light(relay=True, capabilities=frozenset()))
    assert plan["hits"] == [] and plan["keyframes"] == []


async def test_the_checker_names_a_cue_that_cannot_be_ready(hass: HomeAssistant) -> None:
    show = lane_show({"fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}, {"t": 0.5, "look": picture(90)}]})
    issues = await check_show(hass, show, {show["lanes"][0]["id"]: [curtain()]})
    late = [i for i in issues if i["kind"] == "late_cue"]
    assert len(late) == 1
    assert late[0]["t"] == 0.5
    assert "the gap is 0.5 s" in late[0]["message"] and "needs 1.5 s" in late[0]["message"]  # 1.32 s upload + 10 % + 50 ms margin


async def test_the_checker_accepts_a_small_change_in_a_short_gap(hass: HomeAssistant) -> None:
    show = lane_show({"fixtures": [HOME], "cues": [{"t": 0, "look": picture(30, lit=390)}, {"t": 1.0, "look": picture(30, lit=400)}]})
    issues = await check_show(hass, show, {show["lanes"][0]["id"]: [curtain()]})
    assert [i for i in issues if i["kind"] == "late_cue"] == []


async def test_the_checker_warns_about_untested_curtain_brightness(hass: HomeAssistant) -> None:
    show = lane_show({"fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}],
                      "accents": [{"start": 1, "end": 3, "pattern": "beat"}],
                      "brightness": [{"t": 2, "level": 20, "fade": 3}]})
    lane = show["lanes"][0]["id"]
    kinds = [i["kind"] for i in await check_show(hass, show, {lane: [curtain()]})]
    assert kinds.count("brightness_untested") == 2
    kinds = [i["kind"] for i in await check_show(hass, show, {lane: [curtain(brightness_packet=True)]})]
    assert "brightness_untested" not in kinds


async def test_the_checker_reports_budget_cap_relay_and_capabilities(hass: HomeAssistant) -> None:
    show = lane_show({"fixtures": ["light.a"],
                      "cues": [{"t": 0, "look": {"type": "light", "color": "red"}}, {"t": 0.1, "look": {"type": "off"}}],
                      "accents": [{"start": 1, "end": 3, "pattern": "strobe", "rate": 8}]})
    lane = show["lanes"][0]["id"]
    kinds = {i["kind"] for i in await check_show(hass, show, {lane: [light(capabilities=frozenset({"brightness"}))]})}
    assert {"cue_budget", "capability", "strobe_cap", "budget"} <= kinds
    kinds = {i["kind"] for i in await check_show(hass, show, {lane: [light(relay=True, capabilities=frozenset())]})}
    assert "relay" in kinds and "strobe_cap" not in kinds
