"""Guided calibration: the speaker delay from taps on the beats the owner hears (calibrate.py), and each light's
reaction time set against the curtain."""

from __future__ import annotations

import random

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.calibrate import tap_delay
from custom_components.curtain_studio.draft import calibration_show
from custom_components.curtain_studio.ws_shows import ws_calibration_fixture_offset, ws_calibration_start, ws_calibration_taps

from .conftest import HOME
from .ma_fakes import MA_PLAYER
from .test_autoshow import call_ws, song, stage, start_song  # noqa: F401 - stage is a fixture
from .test_runner import CABINET, rig  # noqa: F401 - rig is a fixture

BEATS = [0.31 + k * 0.5 for k in range(200)]  # 120 BPM


def taps(delay: float, count: int = 16, jitter: float = 0.0, seed: int = 3, start: int = 20) -> list[float]:
    rng = random.Random(seed)
    return [BEATS[start + k] + delay + rng.gauss(0, jitter) for k in range(count)]


# ------------------------------------------------------------------ the maths
def test_steady_taps_give_the_delay() -> None:
    result = tap_delay(taps(0.12), BEATS)
    assert result.ok and result.change_s == pytest.approx(0.12) and result.spread_s == pytest.approx(0.0, abs=1e-9)
    assert result.used == 16 and result.dropped == 0


def test_human_jitter_averages_out_to_the_median() -> None:
    result = tap_delay(taps(0.12, count=20, jitter=0.015), BEATS)
    assert result.ok and result.change_s == pytest.approx(0.12, abs=0.01)
    assert 0.008 < result.spread_s < 0.025


def test_taps_far_from_the_rest_are_dropped() -> None:
    hits = taps(-0.08, count=14, jitter=0.01)
    hits[3] += 0.2  # a stray tap
    hits[9] -= 0.15
    result = tap_delay(hits, BEATS)
    assert result.ok and result.dropped == 2
    assert result.change_s == pytest.approx(-0.08, abs=0.01)


def test_taps_that_vary_too_much_set_nothing() -> None:
    result = tap_delay(taps(0.1, count=20, jitter=0.07), BEATS)
    assert not result.ok and "varied by" in result.message and result.spread_s > 0.05


def test_too_few_taps() -> None:
    result = tap_delay(taps(0.1, count=5), BEATS)
    assert not result.ok and "at least 8" in result.message


def test_too_many_stray_taps() -> None:
    rng = random.Random(9)
    hits = taps(0.05, count=10) + [b + rng.uniform(-0.24, 0.24) for b in BEATS[40:46]]
    result = tap_delay(hits, BEATS)
    assert not result.ok and "Too many taps" in result.message


def test_half_a_beat_off_is_ambiguous() -> None:
    """At 120 BPM a tap 220 ms late may as well be 280 ms early on the next beat."""
    result = tap_delay(taps(0.22), BEATS)
    assert not result.ok and "halfway between two beats" in result.message


def test_no_grid() -> None:
    assert not tap_delay(taps(0.1), [1.0]).ok


# ------------------------------------------------------------ on the real runner
async def test_taps_set_the_speaker_delay_of_the_running_calibration(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    t0 = await start_song(hass, stage, song())
    kind, result = await call_ws(hass, stage, ws_calibration_start, media_player=MA_PLAYER, fixtures=[HOME])
    assert kind == "result", result
    runner = next(iter(stage.manager.runners.values()))
    await stage.time.run_until(t0 + 20)
    # The speaker plays 150 ms after the position the player reports; the owner taps on what he hears.
    grid = [b for b in runner.show["analysis"]["beats"] or [] if 8 < b < 18] or [
        runner.show["analysis"]["phase"] + k * 60 / runner.show["analysis"]["bpm"] for k in range(16, 36)]
    rng = random.Random(1)
    heard = [runner.clock.mono_at(b) + 0.15 + rng.gauss(0, 0.012) for b in grid]
    kind, result = await call_ws(hass, stage, ws_calibration_taps, media_player=MA_PLAYER, taps=heard)
    assert kind == "result" and result["ok"], result
    assert 140 <= result["offset_ms"] <= 160 and result["spread_ms"] <= 20
    assert stage.store.player_offset(MA_PLAYER) == pytest.approx(result["offset_ms"] / 1000)
    assert runner.player_offset == pytest.approx(result["offset_ms"] / 1000)


async def test_taps_need_a_running_calibration(hass: HomeAssistant, stage) -> None:
    kind, message = await call_ws(hass, stage, ws_calibration_taps, media_player=MA_PLAYER, taps=[1.0, 2.0])
    assert kind == "error" and "Press Play click track first" in message


async def test_a_lights_reaction_time_moves_while_it_flashes_with_the_curtain(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    await start_song(hass, stage, song())
    kind, result = await call_ws(hass, stage, ws_calibration_start, media_player=MA_PLAYER, fixtures=[HOME, CABINET])
    assert kind == "result", result
    runner = next(iter(stage.manager.runners.values()))
    light = next(w for w in runner.workers if w.fixture.id == CABINET)
    for _ in range(3):
        kind, result = await call_ws(hass, stage, ws_calibration_fixture_offset, fixture=CABINET, step_ms=10)
    assert result == {"fixture": CABINET, "offset_ms": 30}
    assert stage.store.fixture_settings(CABINET)["offset_ms"] == 30
    assert light.fixture.offset == pytest.approx(0.03)  # the running show follows at once


async def test_a_light_that_cannot_dim_blinks_once_a_bar(hass: HomeAssistant, rig) -> None:
    rig.lights.add("light.plug", ["onoff"])
    fixtures, _missing = rig.manager.resolve_fixtures(["light.plug"])
    analysis = {"bpm": 120.0, "phase": 0.31, "first_downbeat": 0.31, "beats_per_bar": 4, "duration": 200.0}
    raw, notes = calibration_show({"title": "x", "duration": 200.0}, analysis, fixtures)
    (lane,) = raw["lanes"]
    assert lane["cues"] == [{"t": 0.0, "look": {"type": "off"}}]
    assert lane["accents"] == [{"start": 0.31, "end": 200.0, "pattern": "strobe", "rate": 0.5, "intensity": 1.0}]
    assert any("on every bar" in n for n in notes)
