"""The place in a song from the Spotify app, by its sound (docs/adr/031).

Order (owner, 2026-12-28): "so we are guessing this value, that must be why the curtain is more than a second early". The delay after the app's report was
the usual 1.93 s for every song."""

from __future__ import annotations

import random
import io
import zipfile
from typing import Any

import numpy as np
import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio import place
from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.listening import LiveBeats
from custom_components.curtain_studio.place import Keeper, Measured, Place
from custom_components.curtain_studio.recording import USUAL_DELAY_S

from .ma_fakes import MA_PLAYER, set_live_player, track
from .test_beat_light_shows import beats, found
from .test_capture import FakeRelaySource, player_state
from .test_choreography import file
from .test_choreography_plays import rig, settle, song_of, stage, wired  # noqa: F401 - fixtures
from .test_listening import ears  # noqa: F401 - a fixture
from .test_recording import LENGTH, spotify, start  # noqa: F401 - spotify is a fixture
from .test_runner import run_out

BANDS = Measured(b"bands", [0.5 + 2 * n for n in range(20)], 0.5)


# ------------------------------------------------------------- what to believe
def test_a_place_counts_only_when_nothing_else_fits_as_well() -> None:
    assert Place(0, 0.98, 0.7).sure and not Place(0, 0.85, 0.2).sure
    assert not Place(0, 0.99, 0.97).sure  # music made of loops: a bar earlier sounds the same


def test_one_answer_that_says_otherwise_moves_nothing_and_two_do() -> None:
    keeper = Keeper(100.0)
    assert keeper.take(Place(98.0, 0.6, 0.5)) is None and keeper.zero is None
    assert keeper.take(Place(98.0, 1.0, 0.5)) == 98.0
    assert keeper.take(Place(98.015, 1.0, 0.5)) is None  # as near as an answer can be
    assert keeper.take(Place(99.0, 1.0, 0.5)) is None and keeper.zero == 98.0
    assert keeper.take(Place(98.0, 1.0, 0.5)) is None
    assert keeper.take(Place(99.0, 1.0, 0.5)) is None  # the doubt began anew
    assert keeper.take(Place(99.01, 1.0, 0.5)) == 99.01


def test_it_asks_often_until_the_place_is_sure_and_seldom_afterwards() -> None:
    keeper = Keeper(100.0)
    assert keeper.wait(103.0) == place.OFTEN_S
    keeper.take(Place(98.0, 1.0, 0.5))
    assert keeper.wait(104.0) == place.OFTEN_S  # what was heard may still be the place before a jump
    assert keeper.wait(109.0) == place.SELDOM_S
    keeper.take(Place(99.0, 1.0, 0.5))
    assert keeper.wait(110.0) == place.OFTEN_S
    keeper.again(120.0)
    assert keeper.zero is None and keeper.wait(121.0) == place.OFTEN_S


def performance(seed: int = 1, bars: int = 144) -> list[float]:
    """When the bars of a song start that people play: about 1.87 s each, a little faster towards the end."""
    rng = random.Random(seed)
    starts, t = [], 0.4
    for n in range(bars):
        starts.append(t)
        t += 1.875 - 0.00006 * n + rng.gauss(0, 0.012)
    return starts


def heard(bars: list[float], *, longer: float = 1.0, later: float = 0.0, seed: int = 2, lost: tuple[int, ...] = ()) -> list[float]:
    """The bars that an analysis finds in another recording of the same performance."""
    rng = random.Random(seed)
    return [later + t * longer + rng.gauss(0, 0.01) for n, t in enumerate(bars) if n not in lost]


@pytest.mark.parametrize("rate", [1.0039, 0.9942, 1.012])
@pytest.mark.parametrize("later", [0.0, 1.3, -0.8])
def test_a_choreography_from_a_faster_recording_is_recognised(rate: float, later: float) -> None:
    """The file on the owner's computer ran 0.39 % faster than the song in Spotify: the lights were a second ahead at its end (2026-12-29)."""
    own = performance()
    song = [t for t in heard(own, longer=rate, later=later, lost=(0, 40, 41, 97, 140)) if t >= 0]
    found = place.speed(own, song)
    assert 1 / found == pytest.approx(rate, abs=0.0001)  # 0.03 s at the end of the song
    ours = [t / found for t in own]
    shift = place.shift(ours, Measured(b"", song, 0.47))
    assert min(abs(shift + later - k * 0.47) for k in range(-4, 5)) < 0.03


def test_the_same_speed_stays() -> None:
    own = performance()
    assert place.speed(own, own) == 1.0
    assert place.speed(own, heard(own, later=0.9)) == 1.0
    assert place.speed(own, heard(own, longer=1.0001)) == 1.0  # 0.03 s at the end: nobody sees that


def test_another_performance_is_not_stretched() -> None:
    own = performance()
    assert all(abs(place.speed(own, performance(seed=n)) - 1) < 0.002 for n in range(3, 20))  # by chance, a little fits better than nothing
    assert place.speed(own, [0.3 + 2.2 * n for n in range(120)]) == 1.0
    assert place.speed(own, [t * 1.04 for t in own]) == 1.0  # more than two recordings differ
    assert place.speed(own[:8], own[:8]) == 1.0 and place.speed([], own) == 1.0 and place.speed(own, []) == 1.0


def test_a_choreography_from_another_recording_counts_from_another_moment() -> None:
    bars = [0.7 + 2 * n for n in range(30)]
    measured = Measured(b"", bars, 0.5)
    assert place.shift([t + 0.21 for t in bars], measured) == pytest.approx(0.21)
    assert place.shift([t - 0.3 for t in bars], measured) == pytest.approx(-0.3)
    assert place.shift([t + 0.5 for t in bars], measured) == 0.0  # the same recording: only another beat is called the first
    assert place.shift([t + 0.01 for t in bars], measured) == 0.0
    assert place.shift([1.9 * n for n in range(30)], measured) == 0.0  # another tempo: nothing fits
    assert place.shift([], measured) == 0.0


def test_the_bands_come_out_of_the_copy_of_a_songs_measurements() -> None:
    out, bands = io.BytesIO(), io.BytesIO()
    np.save(bands, np.zeros((100, 3), np.float32))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as copy:
        copy.writestr("song.json", "{}")
        copy.writestr("bands.npy", bands.getvalue())
    assert place.bands_of(out.getvalue()) == bands.getvalue()
    assert place.bands_of(out.getvalue()[:-30]) is None and place.bands_of(b"") is None
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as copy:
        copy.writestr("song.json", "{}")
    assert place.bands_of(empty.getvalue()) is None


# ------------------------------------------------------------- while a song plays
class Heard:
    """In the listener's place: when the first second of the song was heard, from which moment on."""

    def __init__(self, desk: Any) -> None:
        self.time, self.parts, self.asked, self.fails = desk.time, [], [], False
        desk.manager.ears.finds_places = lambda _player: True
        desk.manager.ears.place = self.place

        async def measured(track: Track | None) -> Measured | None:
            return BANDS if track is not None and track.duration == LENGTH else None

        desk.manager.measured = measured

    def plays(self, since: float, zero: float) -> None:
        self.parts.append((since, zero))

    async def place(self, player: str, bands: bytes, since: float, until: float, near: float) -> Place | None:
        assert player == MA_PLAYER and bands == BANDS.bands and until <= self.time.now() and 2.9 <= until - since <= 6.1
        self.asked.append((since, until, near))
        if self.fails:
            raise ValueError("no answer")
        first, last = (next((z for at, z in reversed(self.parts) if at <= t), None) for t in (since, until))
        return Place(first, 1.0, 0.6) if first is not None and first == last else Place(0.0, 0.5, 0.4)


async def test_an_analysed_song_is_followed_by_its_sound(spotify) -> None:  # noqa: F811
    heard, zero = Heard(spotify), spotify.time.now() + 3.4  # 1.5 s later than usual
    heard.plays(zero, zero)
    await start(spotify, 0)
    await spotify.time.advance(3.4 + 2.9)
    assert spotify.began == [None]
    await spotify.time.advance(0.7)
    assert len(spotify.began) == 2 and spotify.time.now() + spotify.began[-1] <= zero + 3.7
    assert spotify.manager.players[MA_PLAYER].live.began == zero
    await spotify.time.advance(20)
    assert len(spotify.began) == 2  # it stays there
    assert heard.asked[-1][1] - heard.asked[-1][0] == pytest.approx(6) and heard.asked[-1][2] == pytest.approx(heard.asked[-1][0] - zero)
    asked = len(heard.asked)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)
    assert len(heard.asked) == asked


async def test_after_a_jump_the_new_place_is_found(spotify) -> None:  # noqa: F811
    """Before, a show that knew when its song had begun stayed at the old place in it."""
    heard, zero = Heard(spotify), spotify.time.now() + 1.9
    heard.plays(zero, zero)
    await start(spotify, 0)
    await spotify.time.advance(10)
    assert spotify.manager.players[MA_PLAYER].live.began == zero
    now = spotify.time.now()
    heard.plays(now + 2.2, now + 2.2 - 20)  # second 20, heard 2.2 s after the report
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=20)
    await spotify.hass.async_block_till_done()
    assert spotify.began[-1] is None
    await spotify.time.advance(2)
    assert spotify.manager.players[MA_PLAYER].live.began == zero  # the sound is still that of the old place
    await spotify.time.advance(5)
    assert spotify.manager.players[MA_PLAYER].live.began == pytest.approx(now + 2.2 - 20)


@pytest.mark.parametrize("early", [0, 4])
async def test_a_song_on_repeat_is_followed_every_time(spotify, early: int) -> None:  # noqa: F811
    """Incident 2026-12-29: the owner repeated a song seven times in Spotify. Its place was found only the first time, so the lights kept the usual
    delay from then on and were out of time. `early`: with a crossfade, the song starts again before its end."""
    heard, zero = Heard(spotify), spotify.time.now() + 1.9
    heard.plays(zero, zero)
    await start(spotify, 0)
    played = 0.0
    for delay in (2.6, 0.7, 3.1):
        await spotify.time.advance(LENGTH - early - played)
        zero = spotify.time.now() + delay
        heard.plays(zero, zero)
        set_live_player(spotify.hass, spotify.time, spotify.songs[0])
        await spotify.hass.async_block_till_done()
        assert spotify.began[-1] is None
        played = delay + 4
        await spotify.time.advance(played)
        assert spotify.began[-1] is not None and spotify.manager.players[MA_PLAYER].live.began == pytest.approx(zero)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


@pytest.mark.parametrize("to", [5, 20])
async def test_a_song_is_followed_after_a_pause_and_a_jump_close_to_its_end(spotify, to: int) -> None:  # noqa: F811
    """The same evening: a pause in the last seconds of a song ended it, although the owner went back in it and played on."""
    heard, zero = Heard(spotify), spotify.time.now() + 1.9
    heard.plays(zero, zero)
    await start(spotify, 0)
    await spotify.time.advance(24)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], state="paused", position=24)
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(40)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=24)
    await spotify.hass.async_block_till_done()
    spotify.manager.goes_on(MA_PLAYER, Track.from_state(spotify.hass.states.get(MA_PLAYER)))  # autoshow.py
    zero = spotify.time.now() + 2.2 - 24
    heard.plays(spotify.time.now() - 30, zero)  # nothing was heard during the pause
    await spotify.time.advance(4.5)
    assert spotify.manager.players[MA_PLAYER].live.began == pytest.approx(zero, abs=0.05)
    zero = spotify.time.now() + 2.2 - to
    heard.plays(zero + to, zero)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=to)
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(7)
    assert spotify.manager.players[MA_PLAYER].live.began == pytest.approx(zero, abs=0.05)
    since, _until, near = heard.asked[-1]
    assert near == pytest.approx(since - zero, abs=1)  # the listener is told where to look, or it may take a place that sounds the same
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_the_place_that_is_expected_counts_the_pauses(spotify) -> None:  # noqa: F811
    """Many songs have places that sound the same. The listener takes the one next to the place that is expected."""
    heard, zero = Heard(spotify), spotify.time.now() + 1.9
    heard.plays(zero, zero)
    await start(spotify, 0)
    await spotify.time.advance(10)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], state="paused", position=10)
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(60)
    heard.fails = True  # so that only the report says where the song is
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=10)
    await spotify.hass.async_block_till_done()
    asked = len(heard.asked)
    await spotify.time.advance(4)
    assert all(near < 20 for _since, _until, near in heard.asked[asked:]) and len(heard.asked) > asked
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_a_listener_that_cannot_say_the_place_is_told_once(spotify) -> None:  # noqa: F811
    """On 2026-12-29, the place of one song was not found for its whole length, and the diary said nothing about it."""
    heard = Heard(spotify)
    heard.fails = True
    told = []
    spotify.manager.no_place = lambda player, why: told.append((player, why))
    await start(spotify, 0)
    await spotify.time.advance(8)
    assert told == []
    await spotify.time.advance(18)
    assert told == [(MA_PLAYER, "no answer")]
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_a_song_without_its_measurements_is_told_once(spotify) -> None:  # noqa: F811
    """On 2026-12-31, the lights of 124 songs were half a beat off, and the page Sync called their position "ok"."""
    Heard(spotify)
    told = []
    spotify.manager.no_place = lambda player, why: told.append((player, why))

    async def nothing(_track: Track | None) -> None:
        return None

    spotify.manager.measured = nothing
    await start(spotify, 0)
    await spotify.time.advance(15)
    assert told == []  # nobody has analysed it: there is nothing to say
    spotify.manager.is_analysed = lambda _track: True
    await start(spotify, 1)
    await spotify.time.advance(30)
    assert told == [(MA_PLAYER, "The measurements of this song are missing.")]
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_a_song_is_never_heard_before_it_was_reported(spotify) -> None:  # noqa: F811
    """Incident 2026-12-31: a song begins with four bars that sound the same. The silence before them and the first bar fitted the second bar as well, and the
    lights were 7.5 s ahead for 15 s."""
    heard, reported = Heard(spotify), spotify.time.now()
    heard.plays(reported - 60, reported - 6.1)  # what the first pieces of sound fit
    heard.plays(reported + 4.5, reported + 1.4)
    await start(spotify, 0)
    await spotify.time.advance(5.4)
    assert heard.asked and spotify.began == [None]
    await spotify.time.advance(2.8)
    assert spotify.manager.players[MA_PLAYER].live.began == pytest.approx(reported + 1.4)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_a_song_that_was_chosen_during_a_pause_is_found_too(spotify) -> None:  # noqa: F811
    """Incident 2027-01-01: another song was chosen while the music was paused. The speaker began with its second second, so the song's start was 0.66 s before
    the first report. The listener was sure of the place for the whole song, and it was refused each time."""
    heard, chosen = Heard(spotify), spotify.time.now()
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], state="paused")
    await spotify.hass.async_block_till_done()
    spotify.manager.song_started(MA_PLAYER, Track.from_state(spotify.hass.states.get(MA_PLAYER)))
    await spotify.time.advance(2.45)
    heard.plays(chosen, chosen - 0.66)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=2)
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(4)
    assert spotify.manager.players[MA_PLAYER].live.began == pytest.approx(chosen - 0.66)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_a_place_that_seems_too_early_counts_when_it_stays(spotify) -> None:  # noqa: F811
    """A report can be later than expected. Then the lights must not be wrong for the whole song."""
    heard, reported = Heard(spotify), spotify.time.now()
    heard.plays(reported, reported - 0.9)
    await start(spotify, 0)
    await spotify.time.advance(12)
    assert heard.asked and spotify.manager.players[MA_PLAYER].live.keeper.zero is None
    await spotify.time.advance(8)
    assert spotify.manager.players[MA_PLAYER].live.began == pytest.approx(reported - 0.9)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_the_delay_is_learned_from_the_songs_that_were_found(spotify) -> None:  # noqa: F811
    """With a crossfade, there is no silence to measure it from, so it was never known on the owner's speaker."""
    heard = Heard(spotify)
    for n, delay in enumerate((3.0, 1.8, 1.7, 1.75)):  # nobody knows what was before the first one, so it does not count
        zero = spotify.time.now() + delay
        heard.plays(zero, zero)
        await start(spotify, n)
        await spotify.time.advance(LENGTH)
    assert spotify.store.measured_delay(MA_PLAYER) == pytest.approx(1.75, abs=0.01)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_another_version_of_a_song_is_told_once(spotify) -> None:  # noqa: F811
    Heard(spotify)
    told = []
    spotify.manager.song_unlike = lambda _player, unlike: told.append(unlike)
    await start(spotify, 0)
    spotify.manager.players[MA_PLAYER].live.keeper.changed -= place.UNLIKE_S - 10
    await spotify.time.advance(9)
    assert told == []
    await spotify.time.advance(12)
    assert told == [True] and spotify.began == [None]
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(20)


async def test_a_listener_that_fails_or_cannot_do_it_changes_nothing(spotify) -> None:  # noqa: F811
    heard = Heard(spotify)
    heard.fails = True
    await start(spotify, 0)
    await spotify.time.advance(9)
    assert heard.asked and spotify.began == [None]
    spotify.manager.ears.finds_places = lambda _player: False
    asked = len(heard.asked)
    await start(spotify, 1)
    await spotify.time.advance(9)
    assert len(heard.asked) == asked


async def test_the_length_of_the_song_before_is_waited_out(spotify) -> None:  # noqa: F811
    """Incident 2026-12-28: for a quarter of a second, Spotify's next song had the length of the one before. Its analysis was not found."""
    heard = Heard(spotify)
    await start(spotify, 1)
    zero = spotify.time.now() + 1.9
    heard.plays(zero, zero)
    set_live_player(spotify.hass, spotify.time, {**spotify.songs[0], "duration": 77})
    await spotify.hass.async_block_till_done()
    spotify.manager.song_started(MA_PLAYER, Track.from_state(spotify.hass.states.get(MA_PLAYER)))
    await spotify.time.advance(0.25)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0])
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(7)
    live = spotify.manager.players[MA_PLAYER].live
    assert live.duration == LENGTH and live.began == zero


# ------------------------------------------------------------- Music Assistant's queue
async def queued(desk: Any, n: int, position: float = 0.0, state: str = "playing", *, new: bool = True) -> None:  # noqa: F811
    """A song that somebody started in Music Assistant and not in the Spotify app, or what became of it."""
    player_state(desk.hass, desk.time, desk.songs[n], state, position)
    await desk.hass.async_block_till_done()
    if new:
        desk.manager.song_started(MA_PLAYER, Track.from_state(desk.hass.states.get(MA_PLAYER)))
        await desk.time.settle()


@pytest.fixture
def queue_of(spotify):  # noqa: F811
    spotify.manager.relay_factory = lambda hass, player, sink, *, time_source: FakeRelaySource(hass, player, sink, time_source=time_source)
    return spotify


async def test_a_song_of_the_queue_is_followed_by_its_sound_too(queue_of) -> None:
    """Incident 2026-12-31: Spotify kept stopping, so the owner played a song in Music Assistant. No delay was set for his new speaker, and the lights were
    2.5 s early for the whole song, although the listener heard where it was."""
    heard, zero = Heard(queue_of), queue_of.time.now() + 2.53
    heard.plays(zero, zero)
    await queued(queue_of, 0)
    await queue_of.time.advance(7)
    song = queue_of.manager.players[MA_PLAYER].queued
    assert queue_of.began[0] is None and song.began == pytest.approx(zero)
    assert heard.asked[0][2] == pytest.approx(heard.asked[0][0] - (zero - 2.53)), "the first guess is what is set for the speaker"
    assert queue_of.store.measured_delay(MA_PLAYER) is None, "that is a delay of the Spotify app"
    now = queue_of.time.now()
    heard.plays(now + 2.53, now + 2.53 - 20)  # somebody moves it to second 20
    await queued(queue_of, 0, 20, new=False)
    assert queue_of.began[-1] is None
    await queue_of.time.advance(7)
    assert song.began == pytest.approx(now + 2.53 - 20)
    await queued(queue_of, 0, 27, "paused", new=False)
    asked = len(heard.asked)
    await queue_of.time.advance(10)
    assert len(heard.asked) == asked
    now = queue_of.time.now()
    heard.plays(now + 2.8, now + 2.8 - 27)
    await queued(queue_of, 0, 27, new=False)
    await queue_of.time.advance(7)
    assert song.began == pytest.approx(now + 2.8 - 27)
    zero = queue_of.time.now() + 2.53
    heard.plays(zero, zero)
    await queued(queue_of, 1)
    assert queue_of.began[-1] is None and queue_of.manager.players[MA_PLAYER].queued is not song
    queue_of.manager.player_idle(MA_PLAYER)
    asked = len(heard.asked)
    await queue_of.time.advance(20)
    assert len(heard.asked) == asked and queue_of.manager.players[MA_PLAYER].queued is None


async def test_without_a_listener_a_song_of_the_queue_keeps_the_delay_of_the_speaker(queue_of) -> None:
    queue_of.manager.ears.has = lambda _player: False
    await queued(queue_of, 0)
    await queue_of.time.advance(9)
    assert queue_of.manager.players[MA_PLAYER].queued is None and queue_of.began == [None]


# ------------------------------------------------------------- the show and the listener
@pytest.mark.parametrize("source", ["queue", "spotify"])
async def test_what_the_sound_says_counts_for_both_sources(hass: HomeAssistant, ears, source: str) -> None:  # noqa: F811
    song = track()
    await ears.choreographies.store(file(song_of(song), beats=beats(0.3)))
    if source == "queue":
        player_state(hass, ears.time, song)
    else:
        set_live_player(hass, ears.time, song)
    began = ears.time.now()
    await settle(ears, "choreography")
    runner = next(iter(ears.manager.runners.values()))
    ears.manager.song_began(MA_PLAYER, began + 2.53)
    assert runner.player_offset == pytest.approx(2.53, abs=0.01)
    ears.manager.song_began(MA_PLAYER, None)
    assert runner.player_offset == pytest.approx(ears.store.player_offset(MA_PLAYER) if source == "queue" else USUAL_DELAY_S, abs=0.01)


async def test_a_show_moves_to_where_the_song_is_heard(hass: HomeAssistant, ears) -> None:  # noqa: F811
    song = track()
    await ears.choreographies.store(file(song_of(song), beats=beats(0.3)))
    set_live_player(hass, ears.time, song)
    began = ears.time.now()
    await settle(ears, "choreography")
    runner = await found(ears)
    runner.live_delay = runner.usual_delay = USUAL_DELAY_S
    assert runner.deadline(0.0, 0.0) == pytest.approx(began + USUAL_DELAY_S, abs=0.05)
    measured = Measured(b"", [t - 0.2 for t in runner.downbeats], 0.5)
    ears.manager.song_began(MA_PLAYER, began + 3.2, measured)
    # The choreography comes from a recording that began 0.2 s earlier, so its second 0 was heard 0.2 s before the analysis's.
    assert runner.deadline(0.0, 0.0) == pytest.approx(began + 3.0, abs=0.001)
    runner.set_bars([b - 0.2 for b in runner.downbeats])
    assert runner.deadline(0.0, 0.0) == pytest.approx(began + 3.2, abs=0.001)
    ears.manager.song_began(MA_PLAYER, None)
    assert runner.deadline(0.0, 0.0) == pytest.approx(began + USUAL_DELAY_S, abs=0.05)


async def test_the_listener_is_asked_on_its_own_clock(hass: HomeAssistant, ears) -> None:  # noqa: F811
    live: LiveBeats = ears.live
    one = live.players[MA_PLAYER]
    one.take({"now": 5000.0, "state": "in time", "beats": [], "places": True}, 100.0, 100.0)  # 4900 s ahead of ours
    asked = []

    async def post(url: str, body: bytes) -> dict[str, Any]:
        asked.append((url, body))
        return answers.pop(0)

    live.post = post
    answers: list[dict[str, Any]] = [
        {"heard_at": 5003.0, "position": 12.5, "score": 0.98, "rival": 0.5}, {"error": "no sound of that time"}, {"heard_at": 5003.0}, {"heard_at": 9e9, "position": 1, "score": 1, "rival": 0},
    ]
    assert live.finds_places(MA_PLAYER)
    assert await live.place(MA_PLAYER, b"bands", 103.0, 106.0, 12.0) == (pytest.approx(103.0 - 12.5), 0.98, 0.5)
    assert asked == [(f"{one.address}/place?from=5003.0000&to=5006.0000&near=12.0000", b"bands")]
    assert await live.place(MA_PLAYER, b"bands", 103.0, 106.0, 12.0) is None
    for _ in range(2):
        with pytest.raises(ValueError):
            await live.place(MA_PLAYER, b"bands", 103.0, 106.0, 12.0)


async def test_a_song_whose_length_comes_late_still_plays_its_own_choreography(hass: HomeAssistant, ears) -> None:  # noqa: F811
    """Incident 2026-12-28: "Motyle I Ćmy" has its own choreography, and tiles played for the whole song."""
    song = track()
    await ears.choreographies.store(file(song_of(song), beats=beats(0.3)))
    set_live_player(hass, ears.time, {**song, "duration": song["duration"] - 26}, position=222)
    await hass.async_block_till_done()
    await run_out(ears.time, ears.time.sleep(0.25))
    assert all(r.workers[0].look_type() != "choreography" for r in ears.manager.runners.values())
    set_live_player(hass, ears.time, song)
    await settle(ears, "choreography")
    runner = await found(ears)
    assert runner.workers[0].look_type() == "choreography"
