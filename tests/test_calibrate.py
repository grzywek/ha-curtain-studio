"""Guided sync: the speaker delay from taps on the click track (calibrate.py), and each fixture's reaction time.

Taps on a periodic click give the delay only modulo one beat (parent session, 2026-12-12: a speaker 1.2 s late read
as 0.2 s, and cues would land whole beats late). The first tap, a reaction to the first click after the silence,
picks the whole number of beats."""

from __future__ import annotations

import random

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.calibrate import (
    DEVICE_FIRST,
    FIRST_STEP_MS,
    MIN_STEP_MS,
    MIN_TAPS,
    REACTION_S,
    SCREEN_FIRST,
    TOGETHER,
    OffsetSearch,
    tap_delay,
)
from custom_components.curtain_studio.clicktrack import beat_times
from custom_components.curtain_studio.draft import calibration_show
from custom_components.curtain_studio.ws_shows import ws_calibration_fixture_offset, ws_calibration_start, ws_calibration_taps

from .conftest import HOME
from .ma_fakes import MA_PLAYER
from .test_autoshow import call_ws, song, stage, start_song  # noqa: F401 - stage is a fixture
from .test_runner import CABINET, rig  # noqa: F401 - rig is a fixture

CLICKS = beat_times()  # 3.0, 3.5, …: 120 BPM after 3 s of silence
MAX_DELAY_S = 5.0


def taps(delay: float, reaction: float = REACTION_S, count: int = 20, jitter: float = 0.012, seed: int = 3,
         start: int = 0, first: bool = True) -> list[float]:
    """The player's position at each tap: a reaction to click `start`, then steady taps on the clicks after it."""
    rng = random.Random(seed)
    steady = [CLICKS[start + k] + delay + rng.gauss(0, jitter) for k in range(1, count)]
    return ([CLICKS[start] + delay + reaction] if first else []) + steady


# ------------------------------------------------------------------ the maths
@pytest.mark.parametrize("delay", [0.15, 0.8, 1.7, 2.3])
def test_the_delay_is_found_in_whole_beats_and_the_rest(delay: float) -> None:
    result = tap_delay(taps(delay), CLICKS, MAX_DELAY_S)
    assert result.ok, result.message
    assert result.delay_s == pytest.approx(delay, abs=0.03)
    assert result.used == 19 and result.dropped == 0 and result.spread_s < 0.02


@pytest.mark.parametrize("reaction", [0.12, 0.28])
def test_a_quicker_or_slower_first_reaction_still_picks_the_right_beat(reaction: float) -> None:
    result = tap_delay(taps(1.7, reaction=reaction), CLICKS, MAX_DELAY_S)
    assert result.ok, result.message
    assert result.delay_s == pytest.approx(1.7, abs=0.03)
    assert result.coarse_s == pytest.approx(1.7 + reaction - REACTION_S)


@pytest.mark.parametrize("delay", [0.15, 1.7])
def test_steady_taps_without_a_first_reaction_are_refused(delay: float) -> None:
    """The owner missed the first click and joined in on the fifth: the whole beats would be wrong."""
    result = tap_delay(taps(delay, first=False, start=4), CLICKS, MAX_DELAY_S)
    assert not result.ok and "differ by" in result.message and "first click" in result.message


def test_a_first_tap_during_the_silence_is_refused() -> None:
    result = tap_delay([CLICKS[0] - 1.0] + taps(0.3)[1:], CLICKS, MAX_DELAY_S)
    assert not result.ok and "before the first click could be heard" in result.message


def test_a_first_tap_later_than_any_speaker_lags_is_refused() -> None:
    result = tap_delay(taps(0.3, start=12), CLICKS, MAX_DELAY_S)  # first tap 6.5 s after the first click
    assert not result.ok and "missed first click" in result.message


def test_a_stray_first_tap_far_from_the_steady_taps_is_refused() -> None:
    steady = taps(0.3, start=10)[1:]
    result = tap_delay([CLICKS[0] + 0.3 + REACTION_S] + steady, CLICKS, MAX_DELAY_S)
    assert not result.ok and "steady taps started" in result.message


def test_taps_far_from_the_rest_are_dropped() -> None:
    hits = taps(0.8, count=16, jitter=0.01)
    hits[3] += 0.2  # stray taps
    hits[9] -= 0.15
    result = tap_delay(hits, CLICKS, MAX_DELAY_S)
    assert result.ok and result.dropped == 2
    assert result.delay_s == pytest.approx(0.8, abs=0.01)


def test_taps_that_vary_too_much_set_nothing() -> None:
    result = tap_delay(taps(0.5, jitter=0.12), CLICKS, MAX_DELAY_S)
    assert not result.ok and result.more  # further taps may still do


def test_few_taps_must_be_closer_together_than_many() -> None:
    few, many = (tap_delay(taps(0.5, jitter=0.065, count=n, seed=1), CLICKS, MAX_DELAY_S) for n in (7, 30))
    assert not few.ok and few.more and "too uneven" in few.message
    assert many.ok and many.delay_s == pytest.approx(0.5, abs=0.04)


def test_too_few_taps() -> None:
    result = tap_delay(taps(0.1, count=5), CLICKS, MAX_DELAY_S)
    assert not result.ok and result.more and f"5 of {MIN_TAPS}" in result.message


@pytest.mark.parametrize("delay", [0.15, 1.3, 2.3])
def test_taps_on_the_high_clicks_only(delay: float) -> None:
    """Incident (2026-12-27): the owner tapped the high click, as the flashing box suggests, "all the time". The panel stopped after 10
    seconds and said "Tap at least 8 times. You tapped 6.", which nobody can do better at one tap every 2 seconds."""
    rng = random.Random(5)
    hits = [CLICKS[0] + delay + REACTION_S] + [c + delay + rng.gauss(0, 0.03) for c in CLICKS[4:24:4]]
    assert len(hits) == 6 and hits[-1] - hits[0] < 10.5
    result = tap_delay(hits, CLICKS, MAX_DELAY_S)
    assert result.ok, result.message
    assert result.delay_s == pytest.approx(delay, abs=0.05) and result.per_bar == 1


def test_too_many_stray_taps() -> None:
    rng = random.Random(9)
    hits = taps(0.4, count=11) + [b + 0.4 + rng.choice([-1, 1]) * rng.uniform(0.12, 0.24) for b in CLICKS[12:18]]
    result = tap_delay(hits, CLICKS, MAX_DELAY_S)
    assert not result.ok and "Too many taps" in result.message


def test_a_delay_beyond_what_can_be_stored_is_refused() -> None:
    result = tap_delay(taps(5.04, reaction=0.15), CLICKS, MAX_DELAY_S)
    assert not result.ok and "can set up to 5 s" in result.message


def test_no_clicks() -> None:
    assert not tap_delay(taps(0.1), [3.0], MAX_DELAY_S).ok


# ------------------------------------------------- which lit up first (OffsetSearch)
# Owner, 2026-12-12: with a flash on every click, "the light flashes so I have no idea whether it's ahead or behind
# and by how much". Now the owner only says which lit up first, and the search finds the reaction time.

BAR_MS = 2000  # the device and the screen flash once a bar: every 2 s at 120 BPM


def observer(latency_ms: float, jnd_ms: float):
    """An owner who sees a device `latency_ms` slow, and calls flashes closer than `jnd_ms` together.

    Flashes repeat every bar, so a device lighting up more than half a bar after the screen looks early for the
    next flash."""

    def look(offset_ms: int) -> str:
        gap = (latency_ms - offset_ms + BAR_MS / 2) % BAR_MS - BAR_MS / 2  # how much after the nearest screen flash
        if abs(gap) < jnd_ms:
            return TOGETHER
        return SCREEN_FIRST if gap > 0 else DEVICE_FIRST

    return look


def search(latency_ms: float, jnd_ms: float, start_ms: int = 0, limit: int = 5000) -> tuple[int, int, OffsetSearch]:
    found, look, offset = OffsetSearch(), observer(latency_ms, jnd_ms), start_ms
    for _ in range(30):
        offset = found.answer(look(offset), offset, limit)
        if found.done:
            return offset, found.answers, found
    raise AssertionError(f"no end after 30 answers, at {offset} ms")


@pytest.mark.parametrize("latency", [-180, 0, 37, 120, 260, 450, 900])
def test_the_answers_find_the_reaction_time(latency: float) -> None:
    offset, answers, _ = search(latency, jnd_ms=30)
    assert abs(offset - latency) < 30 and answers <= 10, (offset, answers)


def test_a_device_more_than_a_second_late_settles_a_bar_off() -> None:
    """The limit ADR 007 names: 1.6 s late looks 0.4 s early, and the search ends a whole bar off."""
    offset, _answers, _ = search(1600, jnd_ms=30)
    assert abs(offset - (1600 - BAR_MS)) < 30


@pytest.mark.parametrize("latency", [5, 43, 155, 333, 777])
def test_an_owner_who_never_says_together_still_gets_there(latency: float) -> None:
    offset, answers, found = search(latency, jnd_ms=0.5)
    assert abs(offset - latency) <= MIN_STEP_MS / 2 + 0.5 and answers <= 16, (offset, answers)
    assert found.step_ms == MIN_STEP_MS


def test_a_device_after_the_screen_gets_its_commands_earlier() -> None:
    found = OffsetSearch()
    assert found.answer(SCREEN_FIRST, 100, 5000) == 100 + FIRST_STEP_MS  # reacts later than set: send earlier
    assert found.answer(DEVICE_FIRST, 260, 5000) == 260 - FIRST_STEP_MS // 2  # flipped: half the step back
    assert found.step_ms == FIRST_STEP_MS // 2


def test_together_ends_at_once_and_keeps_the_value() -> None:
    found = OffsetSearch()
    assert found.answer(TOGETHER, 120, 5000) == 120 and found.done
    with pytest.raises(ValueError, match="Flash with the box"):
        found.answer(SCREEN_FIRST, 120, 5000)


def test_the_search_starts_from_the_saved_value_each_time() -> None:
    """A hand-made 10 ms step between two answers counts."""
    found = OffsetSearch()
    found.answer(SCREEN_FIRST, 0, 5000)
    assert found.answer(SCREEN_FIRST, 170, 5000) == 170 + FIRST_STEP_MS


def test_the_value_stays_within_what_can_be_stored() -> None:
    found = OffsetSearch()
    offset = 0
    for _ in range(10):
        offset = found.answer(SCREEN_FIRST, offset, 1000)
    assert offset == 1000


def test_an_unknown_answer_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown answer"):
        OffsetSearch().answer("sooner", 0, 5000)


# ------------------------------------------------------------ on the real runner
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


async def test_the_click_track_flashes_every_device_once_a_bar_only(hass: HomeAssistant, rig) -> None:
    """Owner, 2026-12-12: a flash on every click was too fast to judge. Only the high click flashes."""
    fixtures, _missing = rig.manager.resolve_fixtures([HOME, CABINET])
    analysis = {"bpm": 120.0, "beats": CLICKS, "phase": 3.0, "first_downbeat": 3.0, "beats_per_bar": 4, "duration": 180.0}
    every_beat, _ = calibration_show({"title": "x", "duration": 180.0}, analysis, fixtures)
    raw, notes = calibration_show({"title": "x", "duration": 180.0}, analysis, fixtures, bars_only=True)
    assert {lane["accents"][0]["pattern"] for lane in every_beat["lanes"]} == {"beat"}  # without it: every click
    assert [lane["accents"][0]["pattern"] for lane in raw["lanes"]] == ["bar", "bar"]
    assert not any("every bar" in n for n in notes)  # once a bar is the plan here, not a limit to explain
