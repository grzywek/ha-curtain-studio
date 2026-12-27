"""The media clock: extrapolation, glide, seek, pause and track changes (plan, *Clock and sync*)."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.clock import GLIDE_LIMIT, GLIDE_RATE, MediaClock

from .fakes import PLAYER, FakeTime, set_player


@pytest.fixture
def time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def clock(hass: HomeAssistant, time: FakeTime):
    set_player(hass, time, position=10.0)
    clock = MediaClock(hass, PLAYER, time)
    events: list[str] = []
    clock.start()
    clock.add_listener(events.append)
    clock.events = events
    yield clock
    clock.stop()


async def test_position_runs_on_between_updates(hass: HomeAssistant, time: FakeTime, clock) -> None:
    assert clock.playing and clock.position() == pytest.approx(10.0)
    await time.advance(2.5)
    assert clock.position() == pytest.approx(12.5)


async def test_report_with_an_age_is_extrapolated(hass: HomeAssistant, time: FakeTime) -> None:
    """media_position is valid at media_position_updated_at, not when the state arrives."""
    set_player(hass, time, position=30.0)
    await time.advance(0.4)  # the state reaches us 0.4 s after the player measured it
    clock = MediaClock(hass, PLAYER, time)
    clock.start()
    assert clock.position() == pytest.approx(30.4)
    clock.stop()


async def test_small_differences_are_glided_not_jumped(hass: HomeAssistant, time: FakeTime, clock) -> None:
    """A report 50 ms ahead must not make the show jump: the clock catches up smoothly."""
    await time.advance(1.0)
    before = clock.position()
    set_player(hass, time, position=11.05)  # 50 ms ahead of the extrapolation
    await time.settle()
    assert clock.events[-1] == "glide"
    assert clock.position() == pytest.approx(before, abs=1e-6)  # no jump at the update
    glide = 0.05 / GLIDE_RATE
    await time.advance(glide / 2)
    assert clock.position() == pytest.approx(11.05 + glide / 2 - 0.025, abs=1e-6)
    await time.advance(glide / 2 + 0.1)
    assert clock.position() == pytest.approx(11.05 + glide + 0.1, abs=1e-6)  # caught up


async def test_glide_never_runs_backwards(hass: HomeAssistant, time: FakeTime, clock) -> None:
    await time.advance(1.0)
    set_player(hass, time, position=10.93)  # 70 ms behind
    await time.settle()
    last = clock.position()
    for _ in range(20):
        await time.advance(0.05)
        now = clock.position()
        assert now > last
        last = now


@pytest.mark.parametrize(("ahead", "kind"), [(GLIDE_LIMIT - 0.002, "glide"), (GLIDE_LIMIT + 0.002, "seek")])
async def test_the_80_ms_limit(hass: HomeAssistant, time: FakeTime, clock, ahead: float, kind: str) -> None:
    await time.advance(1.0)
    set_player(hass, time, position=11.0 + ahead)
    await time.settle()
    assert clock.events[-1] == kind


async def test_seek_jumps(hass: HomeAssistant, time: FakeTime, clock) -> None:
    await time.advance(1.0)
    set_player(hass, time, position=42.0)
    await time.settle()
    assert clock.events[-1] == "seek"
    assert clock.position() == pytest.approx(42.0)


async def test_pause_freezes_and_resume_continues(hass: HomeAssistant, time: FakeTime, clock) -> None:
    await time.advance(2.0)
    set_player(hass, time, "paused", position=12.0)
    await time.settle()
    assert clock.events[-1] == "pause" and not clock.playing
    await time.advance(30.0)
    assert clock.position() == pytest.approx(12.0)
    set_player(hass, time, "playing", position=12.0)
    await time.settle()
    assert clock.events[-1] == "resume"
    await time.advance(1.0)
    assert clock.position() == pytest.approx(13.0)


async def test_buffering_counts_as_pause(hass: HomeAssistant, time: FakeTime, clock) -> None:
    set_player(hass, time, "buffering", position=10.0)
    await time.settle()
    assert clock.events[-1] == "pause"


async def test_another_song_and_a_stopped_player_end_what_it_follows(hass: HomeAssistant, time: FakeTime, clock) -> None:
    set_player(hass, time, position=0.0, content_id="spotify://track/other", title="Other")
    await time.settle()
    assert clock.events[-1] == "track"
    hass.states.async_set(PLAYER, "idle", {})
    await time.settle()
    assert clock.events[-1] == "gone"


@pytest.mark.parametrize("target", [11.2, 11.4, 15.0])  # inside the glide, at its end, long after
async def test_the_moment_of_a_position_counts_the_glide(hass: HomeAssistant, time: FakeTime, clock, target: float) -> None:
    """Lanes sleep until mono_at(t); after a glide the clock must really be at t then."""
    await time.advance(1.0)
    set_player(hass, time, position=11.06)  # 60 ms ahead: a 0.6 s glide
    await time.settle()
    when = clock.mono_at(target)
    await time.run_until(when)
    assert clock.position() == pytest.approx(target, abs=1e-6)


# -------------------------------------------------------------- Music Assistant's whole seconds
def _spotify(hass: HomeAssistant, time: FakeTime, state: str, position: int, reported) -> None:
    hass.states.async_set(PLAYER, state, {
        "mass_player_type": "player", "media_content_id": "spotify_connect--x://audio_source/main", "media_title": "Neon Harbour", "media_artist": "The Fake Lanterns",
        "media_duration": 180, "media_position": position, "media_position_updated_at": reported,
    })


async def test_a_pause_of_a_song_from_the_spotify_app(hass: HomeAssistant) -> None:
    """The reports of 2026-12-27: the pause at 16.48 s is reported as 16. The song goes on after 0.64 s, Home Assistant says so 2.75 s later with
    the time from before the pause, and corrects it later still. The clock lost up to 3 s in each of these steps."""
    time = FakeTime()
    clock = MediaClock(hass, PLAYER, time)
    _spotify(hass, time, "playing", 0, time.utcnow())
    clock.start()
    await time.advance(16.48)
    _spotify(hass, time, "paused", 16, time.utcnow())
    await hass.async_block_till_done()
    assert clock.position() == pytest.approx(16.48)
    paused = time.utcnow()
    await time.advance(0.64)
    resumed = time.utcnow()
    await time.advance(2.75)
    _spotify(hass, time, "playing", 16, paused)
    await hass.async_block_till_done()
    assert clock.position() == pytest.approx(16.48 + 2.75, abs=0.1)
    await time.advance(1)
    _spotify(hass, time, "playing", 16, resumed)
    await hass.async_block_till_done()
    assert clock.position() == pytest.approx(16.48 + 3.75, abs=0.1)
    clock.stop()


async def test_after_a_long_pause_the_song_has_not_played_on(hass: HomeAssistant) -> None:
    time = FakeTime()
    clock = MediaClock(hass, PLAYER, time)
    _spotify(hass, time, "playing", 0, time.utcnow())
    clock.start()
    await time.advance(40)
    _spotify(hass, time, "paused", 40, time.utcnow())
    await hass.async_block_till_done()
    paused = time.utcnow()
    await time.advance(300)
    _spotify(hass, time, "playing", 40, paused)
    await hass.async_block_till_done()
    assert clock.position() == pytest.approx(40 + 2.7, abs=0.1)
    _spotify(hass, time, "playing", 95, time.utcnow())  # and a jump is still one
    await hass.async_block_till_done()
    assert clock.position() == pytest.approx(95)
    clock.stop()
