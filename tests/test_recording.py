"""Songs from the Spotify app, recorded through the listener (docs/adr/024).

Order (owner, 2026-12-27): "I want to control it only from Spotify". Choreographies waited for a full play in Music Assistant, which he
never uses, so none was made."""

from __future__ import annotations

from array import array
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.capture import LIVE_NOT_RECORDED, CaptureManager
from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.dossier import DossierStore
from custom_components.curtain_studio.recording import MOST_SILENT, delay_from, silences
from custom_components.curtain_studio.showmodel import MEASURED_STEP_MS, ShowStore
from custom_components.curtain_studio.worker_api import WorkerQueue

from .fakes import FakeTime
from .ma_fakes import MA_PLAYER, FakeMass, add_music_assistant, provider_track, set_live_player, unload_music_assistant
from .test_capture import WORKER, read_wav

RATE = 1000  # samples per second: enough to see where a song begins
DELAY = 1.9  # how much later than reported the speaker plays
LENGTH = 30


class Room:
    """What the listener heard: songs one after another, each a level of its own, with complete silence in between."""

    def __init__(self, time: FakeTime) -> None:
        self.time, self.sound, self.fails = time, {}, None
        self.zero = time.now()
        self.from_ = self.zero - 5
        self.asked: list[tuple[float, float]] = []

    def plays(self, at: float, seconds: float, level: int, lead: float = 0.0) -> None:
        """A song that is heard from `at` on. `lead`: silence that belongs to its start."""
        self.sound[round((at - self.zero) * RATE)] = (round(seconds * RATE), level, round(lead * RATE))

    def has(self, player: str) -> bool:
        return player == MA_PLAYER

    async def sound_(self, player: str, since: float, until: float) -> tuple[bytes, int, float]:
        assert until <= self.time.now(), "asked for sound that nobody has heard yet"
        self.asked.append((since, until))
        if self.fails:
            raise ValueError(self.fails)
        first = max(since, self.from_)
        n0 = round((first - self.zero) * RATE)
        out = array("h", bytes(2 * round((until - first) * RATE)))
        for at, (n, level, lead) in self.sound.items():
            for i in range(max(at + lead, n0), min(at + n, n0 + len(out))):
                out[i - n0] = level if i % 2 else -level
        return out.tobytes(), RATE, self.zero + n0 / RATE


@pytest.fixture
async def spotify(hass: HomeAssistant, hass_storage, tmp_path):
    time, mass = FakeTime(), FakeMass()
    entry = add_music_assistant(hass, mass)
    songs = []
    for n, name in enumerate(("Neon Harbour", "Paper Tide", "Slow Comet", "Glass Orchard", "Last Ember")):
        song = provider_track(f"0rec{n}", name=name, duration=LENGTH)
        mass.add(song, None)
        songs.append(song)
    mass.search = songs
    store, dossiers = ShowStore(hass), DossierStore(hass)
    await store.async_load()
    await dossiers.async_load()
    queue = WorkerQueue(hass, dossiers, time, directory=str(tmp_path / "capture"))
    await queue.async_load()
    await queue.seen(WORKER)
    manager = CaptureManager(hass, queue, time, store=store)
    room = Room(time)
    manager.ears = SimpleNamespace(has=room.has, sound=room.sound_)
    yield SimpleNamespace(hass=hass, time=time, songs=songs, store=store, queue=queue, manager=manager, room=room, dir=tmp_path / "capture", dossiers=dossiers)
    await manager.shutdown()
    unload_music_assistant(hass, entry)


def says(desk: Any) -> dict[str, Any]:
    return desk.manager.snapshot()[MA_PLAYER]


async def start(desk: Any, n: int, position: float = 0.0) -> None:
    set_live_player(desk.hass, desk.time, desk.songs[n], position=position)
    await desk.hass.async_block_till_done()
    desk.manager.song_started(MA_PLAYER, Track.from_state(desk.hass.states.get(MA_PLAYER)))
    await desk.time.settle()


async def listen(desk: Any, *which: int, gap: float = 0.4, delay: float = DELAY) -> None:
    """Whole songs one after another, with `gap` seconds of silence at the end of each, then nothing more."""
    for n in which:
        desk.room.plays(desk.time.now() + delay, LENGTH - gap, 1000 * (n + 1))
        await start(desk, n)
        await desk.time.advance(LENGTH)
    set_live_player(desk.hass, desk.time, None, state="idle")
    await desk.hass.async_block_till_done()
    desk.manager.player_idle(MA_PLAYER)
    await desk.time.advance(10)
    await desk.time.settle()


def recorded(desk: Any) -> list[tuple[str, int, float]]:
    """Each job: its song, the level of its sound, and how long it is."""
    out = []
    for job in desk.queue.data["jobs"]:
        rate, samples = read_wav(desk.dir / job["audio"]["file"], 2)
        sound = array("h", samples)
        assert job["audio"]["format"] == "wav_s16_mono" and rate == job["audio"]["sample_rate"]
        assert {abs(x) for x in sound} <= {0, max(sound)}  # nothing of another song
        out.append((job["song"]["title"], max(sound), round(len(sound) / rate, 1)))
    return out


# ------------------------------------------------------------- where a song begins
def test_the_delay_is_where_the_silences_agree() -> None:
    assert delay_from([[(1.0, 1.9)], [(1.6, 2.4)], [(0.2, 1.95)]]) == 1.9  # 2.4: that song starts with silence of its own
    assert delay_from([[(1.0, 1.9)], [(1.6, 2.4)]]) is None  # too few
    assert delay_from([[(0.1, 0.4)], [(1.0, 1.3)], [(2.0, 2.4)], [(3.0, 3.3)]]) is None  # no two agree
    assert delay_from([[(1.0, 1.9)], [(1.5, 1.9), (3.1, 4.0)], [(3.0, 3.5)], [(1.2, 1.91)]]) == 1.9  # a rest in the music leads nobody astray
    assert delay_from([[], [], []]) is None and delay_from([]) is None


def test_silence_is_found_with_room_for_dither() -> None:
    sound = array("h", [500] * 1000 + [1, -2, 3, 0] * 100 + [500] * 600)
    assert silences(sound.tobytes(), 1000, 10.0, 10.0, 12.0) == [(11.0, 11.4)]
    assert silences(sound.tobytes(), 1000, 10.0, 11.2, 12.0) == [(11.2, 11.4)]
    assert silences(sound.tobytes(), 1000, 10.0, 5.0, 6.0) == []


# ------------------------------------------------------------------- whole songs
async def test_songs_from_the_spotify_app_become_jobs(spotify) -> None:
    await listen(spotify, 0, 1, 2)
    assert recorded(spotify) == [("Neon Harbour", 1000, 30.0), ("Paper Tide", 2000, 30.0), ("Slow Comet", 3000, 30.0)]
    assert {j["audio"]["start_s"] for j in spotify.queue.data["jobs"]} == {0.0}
    assert says(spotify)["state"] == "queued"


async def test_the_delay_is_measured_and_used_by_the_shows(spotify) -> None:
    assert spotify.store.live_delay(MA_PLAYER) is None
    await listen(spotify, 0, 1, 2)
    assert spotify.store.live_delay(MA_PLAYER) == pytest.approx(DELAY, abs=0.01)
    await spotify.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": 1500}}})
    assert spotify.store.live_delay(MA_PLAYER) == 1.5  # the owner's own wins
    await spotify.store.keep_measured_delay(MA_PLAYER, DELAY + (MEASURED_STEP_MS - 1) / 1000)
    assert spotify.store.measured_delay(MA_PLAYER) == pytest.approx(DELAY, abs=0.01)  # not moved for so little


async def test_the_first_songs_wait_until_the_delay_is_known(spotify) -> None:
    spotify.room.plays(spotify.time.now() + DELAY, LENGTH - 0.4, 1000)
    await start(spotify, 0)
    await spotify.time.advance(LENGTH)
    spotify.room.plays(spotify.time.now() + DELAY, LENGTH - 0.4, 2000)
    await start(spotify, 1)
    await spotify.time.advance(10)
    assert spotify.queue.data["jobs"] == []  # two changes of songs so far
    await spotify.time.advance(LENGTH - 10)
    spotify.room.plays(spotify.time.now() + DELAY, LENGTH - 0.4, 3000)
    await start(spotify, 2)
    await spotify.time.advance(10)
    assert recorded(spotify) == [("Neon Harbour", 1000, 30.0), ("Paper Tide", 2000, 30.0)]


async def test_a_song_whose_first_seconds_are_missing_is_still_used(spotify) -> None:
    """The silent speaker joins a moment after the music starts."""
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    spotify.room.from_ = spotify.time.now() + DELAY + 3.0
    await listen(spotify, 0)
    assert recorded(spotify) == [("Neon Harbour", 1000, 27.0)]
    assert spotify.queue.data["jobs"][0]["audio"]["start_s"] == pytest.approx(3.0, abs=0.01)


async def test_a_song_joined_too_late_is_not_used(spotify) -> None:
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    spotify.room.from_ = spotify.time.now() + DELAY + 9.0
    await listen(spotify, 0)
    assert recorded(spotify) == [] and "missed the first 9 s" in says(spotify)["details"][0]


# --------------------------------------------------------------- what is not used
async def test_a_skipped_song_is_not_used(spotify) -> None:
    await start(spotify, 0)
    await spotify.time.advance(12)
    await listen(spotify, 1, 2, 3)
    assert [name for name, *_ in recorded(spotify)] == ["Paper Tide", "Slow Comet", "Glass Orchard"]
    assert len(spotify.room.asked) == 3  # the listener was not asked for the first one


@pytest.mark.parametrize(("position", "state", "reason"), [(4, "paused", "paused"), (22, "playing", "skipped within"), (1, "playing", "skipped within")])
async def test_a_pause_or_a_jump_costs_the_recording(spotify, position: int, state: str, reason: str) -> None:
    await start(spotify, 0)
    await spotify.time.advance(8)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], state=state, position=position)
    await spotify.hass.async_block_till_done()
    assert says(spotify)["state"] == "dropped" and reason in says(spotify)["details"][0]
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=8)
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(LENGTH - 8)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(10)
    assert recorded(spotify) == [] and spotify.room.asked == []


async def test_a_report_that_only_repeats_itself_changes_nothing(spotify) -> None:
    """On 2026-12-27, turning the volume up sent a dozen reports within a few seconds, all with the song's first position."""
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    spotify.room.plays(spotify.time.now() + DELAY, LENGTH - 0.4, 1000)
    await start(spotify, 0)
    state = spotify.hass.states.get(MA_PLAYER)
    for n in range(12):
        await spotify.time.advance(2)
        spotify.hass.states.async_set(MA_PLAYER, "playing", {**state.attributes, "volume_level": n / 20})
        await spotify.hass.async_block_till_done()
    await spotify.time.advance(LENGTH - 24)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(10)
    assert recorded(spotify) == [("Neon Harbour", 1000, 30.0)]


async def test_a_song_that_already_played_when_home_assistant_started(spotify) -> None:
    await start(spotify, 0, position=17)
    assert says(spotify)["state"] == "dropped" and "already playing" in says(spotify)["details"][0]


async def test_the_listeners_reason_is_shown(spotify) -> None:
    spotify.room.fails = "The listener didn't give the song: HTTP 404, 0.3 s of the sound got lost on the way to the listener."
    await listen(spotify, 0)
    assert recorded(spotify) == [] and "got lost" in says(spotify)["details"][0]


async def test_silence_at_volume_0_is_no_song(spotify) -> None:
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    await listen(spotify, 0, gap=LENGTH * (MOST_SILENT + 0.1))
    assert recorded(spotify) == [] and "silent" in says(spotify)["details"][0]


async def test_an_analysed_song_is_not_taken_again(spotify) -> None:
    await listen(spotify, 0, 1, 2)
    await listen(spotify, 1)
    assert len(spotify.queue.data["jobs"]) == 3 and len(spotify.room.asked) == 3


async def test_without_a_listener_nothing_changes(spotify) -> None:
    spotify.manager.ears = None
    await listen(spotify, 0)
    assert recorded(spotify) == []
    await start(spotify, 1)
    assert says(spotify)["state"] == "skipped" and says(spotify)["line"] == LIVE_NOT_RECORDED


async def test_a_song_that_fades_into_the_next_one_is_no_recording(spotify) -> None:
    """Its sound would hold two songs, and there is no silence in between that says how late it is heard."""
    spotify.songs[0]["duration"] = LENGTH + 6
    set_live_player(spotify.hass, spotify.time, {**spotify.songs[0], "duration": LENGTH})
    await spotify.hass.async_block_till_done()
    spotify.manager.song_started(MA_PLAYER, Track.from_state(spotify.hass.states.get(MA_PLAYER)))
    await spotify.time.settle()
    assert says(spotify)["state"] == "dropped" and "Crossfade duration" in says(spotify)["details"][0] and len(says(spotify)["details"]) == 1
    await spotify.time.advance(LENGTH)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(10)
    assert recorded(spotify) == [] and spotify.room.asked == []
