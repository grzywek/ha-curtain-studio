"""The media clock: extrapolation, glide, seek, pause and track changes (plan, *Clock and sync*)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.clock import GLIDE_LIMIT, GLIDE_RATE, MediaClock
from custom_components.curtain_studio.const import DOMAIN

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


# -------------------------------------------------------------- a group that says it plays while its speaker is paused
SPEAKER, OTHER, SILENT = "media_player.speaker", "media_player.other_speaker", "media_player.silent"


class Group:
    """A group with a speaker and the listener's silent one, as on the owner's player."""

    def __init__(self, hass: HomeAssistant, *members: str) -> None:
        self.hass, self.time, self.members, self.told = hass, FakeTime(), list(members or (SILENT, SPEAKER)), []
        hass.data.setdefault(DOMAIN, {})["shows"] = SimpleNamespace(usual_delay=lambda _player: 0.78, live_delay=lambda _player: 0.78, listeners=lambda: {PLAYER: {"address": "http://192.0.2.10:8791", "speaker": SILENT}})
        self.reported = self.time.utcnow()
        for member in self.members:
            hass.states.async_set(member, "playing")
        self.says("playing")
        self.clock = MediaClock(hass, PLAYER, self.time)
        self.clock.start()
        self.clock.add_listener(self.told.append)

    def says(self, state: str, title: str = "Neon Harbour") -> None:
        self.hass.states.async_set(PLAYER, state, {
            "mass_player_type": "group", "media_content_id": "spotify_connect://audio_source/main", "media_title": title, "media_artist": "The Fake Lanterns",
            "media_duration": 180, "media_position": 0, "media_position_updated_at": self.reported, "group_members": self.members,
        })

    async def speaker(self, state: str, member: str = SPEAKER) -> None:
        self.hass.states.async_set(member, state)
        await self.hass.async_block_till_done()
        await self.time.settle()


async def test_the_clock_stops_with_the_speaker_of_a_group_that_says_it_plays(hass: HomeAssistant) -> None:
    """Incident 2027-01-01: the owner paused the music in the Spotify app, and the lights went on blinking. Music Assistant's group said "playing" for
    two more minutes. Its speaker was paused at once, and the listener's silent one said "playing" again 0.2 s later."""
    group = Group(hass)
    await group.time.advance(20)
    await group.speaker("paused")
    await group.speaker("paused", SILENT)
    await group.time.advance(0.2)
    await group.speaker("playing", SILENT)
    await group.time.advance(1)
    assert group.told == ["pause"] and not group.clock.playing
    assert group.clock.position() == pytest.approx(20)  # and not where the song would be when the clock has noticed
    assert group.clock.time.now() - group.clock.paused_at == pytest.approx(1.2)
    group.says("playing")  # the volume changed, for example
    await hass.async_block_till_done()
    await group.time.advance(60)
    assert group.told == ["pause"] and group.clock.position() == pytest.approx(20)
    await group.speaker("playing")  # the group never tells of this
    assert group.told == ["pause", "resume"] and group.clock.playing
    assert group.clock.position() == pytest.approx(20.6)
    await group.time.advance(5)
    hass.states.async_set(PLAYER, "playing", {**hass.states.get(PLAYER).attributes, "volume_level": 0.4})  # with the position from before the pause
    await hass.async_block_till_done()
    assert group.told == ["pause", "resume", "glide"] and group.clock.position() == pytest.approx(25.6)
    group.clock.stop()


async def test_a_speaker_that_stops_for_a_moment_between_two_songs_is_no_pause(hass: HomeAssistant) -> None:
    group = Group(hass)
    await group.time.advance(20)
    for state in ("paused", "idle"):
        await group.speaker(state)
        await group.time.advance(0.42)
    await group.speaker("playing")
    await group.time.advance(5)
    assert group.told == [] and group.clock.position() == pytest.approx(25.84)
    group.clock.stop()


async def test_a_group_plays_as_long_as_one_of_its_speakers_does(hass: HomeAssistant) -> None:
    group = Group(hass, SILENT, SPEAKER, OTHER)
    await group.speaker("paused")
    await group.time.advance(5)
    assert group.told == [] and group.clock.playing
    await group.speaker("paused", OTHER)
    await group.time.advance(1.1)
    assert group.told == ["pause"]
    await group.speaker("playing", OTHER)
    assert group.told == ["pause", "resume"]
    group.clock.stop()


async def test_another_song_during_such_a_pause_waits_for_the_speaker(hass: HomeAssistant) -> None:
    group = Group(hass)
    await group.time.advance(20)
    await group.speaker("paused")
    await group.time.advance(2)
    group.reported = group.time.utcnow()
    group.says("playing", "Paper Tide")
    await hass.async_block_till_done()
    assert group.told == ["pause", "track"] and not group.clock.playing and group.clock.position() == pytest.approx(0)
    await group.time.advance(8)
    assert group.clock.position() == pytest.approx(0)
    await group.speaker("playing")
    assert group.told == ["pause", "track", "resume"] and group.clock.position() == pytest.approx(0.6)
    group.clock.stop()


async def test_a_pause_that_the_group_tells_of_is_told_once(hass: HomeAssistant) -> None:
    """Both come: the speaker's pause and, 0.26 s later, the group's. When the song goes on, the speaker is first again."""
    group = Group(hass)
    await group.time.advance(20)
    await group.speaker("paused")
    await group.time.advance(0.26)
    group.says("paused")
    await hass.async_block_till_done()
    await group.time.advance(10)
    assert group.told == ["pause"]
    await group.speaker("playing")
    assert group.told == ["pause"]
    await group.time.advance(2.1)
    group.says("playing")
    await hass.async_block_till_done()
    assert group.told == ["pause", "resume"] and group.clock.playing
    group.says("idle")
    await hass.async_block_till_done()
    await group.speaker("paused")
    await group.time.advance(3)
    await group.speaker("playing")
    group.says("playing", "Paper Tide")
    await hass.async_block_till_done()
    assert group.clock.playing
    group.clock.stop()


# -------------------------------------------------------------- and a speaker that plays before its group says so
async def begins(group: Group, title: str = "Neon Harbour", *, position: int = 0) -> None:
    """The speaker plays a song, and its group has not said so yet."""
    group.hass.states.async_set(SPEAKER, "playing", {
        "media_content_id": "spotify_connect://audio_source/main", "media_title": title, "media_artist": "The Fake Lanterns", "media_duration": 180,
        "media_position": position, "media_position_updated_at": group.time.utcnow(),
    })
    await group.hass.async_block_till_done()


async def test_a_song_begins_with_the_speaker_and_not_with_its_group(hass: HomeAssistant) -> None:
    """Measured on 2027-01-01 with the listener: the music was heard at 49.22 s, the speaker said so at 49.26 and the group at 50.19. Spotify had counted
    since 44.9, so its position was 3.6 s ahead of the sound."""
    group = Group(hass)
    group.says("idle")
    await group.speaker("idle")
    await group.time.advance(30)
    assert group.told == ["gone"]
    group.reported = group.time.utcnow()
    group.says("idle")
    await group.time.advance(4.3)
    await begins(group)
    assert group.told == ["gone", "resume"] and group.clock.playing
    heard = group.clock.position() - 0.78  # the show takes the usual delay off
    assert heard == pytest.approx(0.5)
    await group.time.advance(0.93)
    group.says("playing")  # with a position that is 5.2 s old by now
    await hass.async_block_till_done()
    assert group.told == ["gone", "resume", "glide"] and group.clock.position() - 0.78 == pytest.approx(1.43)
    group.reported = group.time.utcnow()
    group.says("playing")  # somebody went back to the start
    await hass.async_block_till_done()
    assert group.told[-1] == "seek" and group.clock.position() == pytest.approx(0)
    group.clock.stop()


async def test_a_song_goes_on_with_the_speaker_after_a_pause(hass: HomeAssistant) -> None:
    group = Group(hass)
    await group.time.advance(20)
    group.reported = group.time.utcnow()
    hass.states.async_set(PLAYER, "paused", {**hass.states.get(PLAYER).attributes, "media_position": 20, "media_position_updated_at": group.reported})
    await group.speaker("paused")
    await group.time.advance(10)
    assert group.told == ["pause"]
    await begins(group, position=20)
    assert group.told == ["pause", "resume"]
    at = group.clock.position()
    assert at == pytest.approx(20.6)
    await group.time.advance(2.1)
    hass.states.async_set(PLAYER, "playing", hass.states.get(PLAYER).attributes)
    await hass.async_block_till_done()
    assert group.told == ["pause", "resume", "glide"] and group.clock.position() == pytest.approx(at + 2.1)
    group.clock.stop()


async def test_a_speaker_that_names_another_song_than_its_group_is_not_ahead(hass: HomeAssistant) -> None:
    """For a moment, each of them may still have the song before."""
    group = Group(hass)
    group.says("idle")
    await group.speaker("idle")
    await begins(group, "Paper Tide")
    assert group.told == ["gone"] and not group.clock.playing
    group.clock.stop()


async def test_a_song_that_began_with_the_speaker_ends_with_it(hass: HomeAssistant) -> None:
    group = Group(hass)
    group.says("idle")
    await group.speaker("idle")
    await begins(group)
    await group.time.advance(0.4)
    await group.speaker("idle")  # and the group never said that it plays
    assert group.told == ["gone", "resume", "gone"]
    group.clock.stop()
