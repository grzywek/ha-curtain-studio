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
from custom_components.curtain_studio.recording import AGAIN_S, MOST_SILENT, USUAL_DELAY_S, break_off, delay_from, silences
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
        self.time, self.sound, self.fails = time, [], None
        self.zero = time.now()
        self.from_ = self.zero - 5
        self.breaks: list[tuple[float, float]] = []  # no sound came: what came next is a stretch of its own
        self.asked: list[tuple[float, float]] = []

    def plays(self, at: float, seconds: float, level: int, lead: float = 0.0) -> None:
        """A song that is heard from `at` on. `lead`: silence that belongs to its start."""
        self.sound.append((round((at - self.zero) * RATE), round(seconds * RATE), lambda n: level if n >= lead * RATE else 0))

    def plays_part(self, at: float, first: float, last: float) -> None:
        """Seconds `first` to `last` of a song whose sound tells where in it one is (see `position`)."""
        self.sound.append((round((at - self.zero) * RATE), round((last - first) * RATE), lambda n: 200 + (n + round(first * RATE)) // 4))

    def stops(self, at: float) -> None:
        """Nothing that plays goes on after `at`."""
        n = round((at - self.zero) * RATE)
        self.sound = [(a, min(length, max(0, n - a)), level) for a, length, level in self.sound]

    def has(self, player: str) -> bool:
        return player == MA_PLAYER

    def asked_for_songs(self) -> list[tuple[float, float]]:
        """Without the few seconds after a skip or a pause that say where the song is."""
        return [a for a in self.asked if a[1] - a[0] > 10]

    async def sound_(self, player: str, since: float, until: float) -> tuple[bytes, int, float]:
        assert until <= self.time.now(), "asked for sound that nobody has heard yet"
        self.asked.append((since, until))
        if self.fails:
            raise ValueError(self.fails)
        edges = [self.from_, *(t for pair in self.breaks for t in pair), until]
        first, until = max(((max(a, since), min(b, until)) for a, b in zip(edges[::2], edges[1::2], strict=True)), key=lambda s: s[1] - s[0])
        if until <= first:
            raise ValueError("no sound of that time")
        n0 = round((first - self.zero) * RATE)
        out = array("h", bytes(2 * round((until - first) * RATE)))
        for at, n, level in self.sound:
            for i in range(max(at, n0), min(at + n, n0 + len(out))):
                out[i - n0] += level(i - at) if i % 2 else -level(i - at)
        return out.tobytes(), RATE, self.zero + n0 / RATE


def position(sample: int) -> float:
    """Where in its song a sample of `plays_part` is, in seconds."""
    return (abs(sample) - 200) * 4 / RATE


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
    room, began = Room(time), []
    manager.song_began = lambda _player, heard, _measured=None: began.append(None if heard is None else round(heard - time.now(), 2))
    manager.ears = SimpleNamespace(has=room.has, sound=room.sound_, finds_places=lambda _player: False)
    yield SimpleNamespace(hass=hass, time=time, songs=songs, store=store, queue=queue, manager=manager, room=room, began=began, dir=tmp_path / "capture", dossiers=dossiers)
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
    await listen(spotify, 0, 1, 2, 3)  # nobody knows what was before the first one, so its delay does not count
    assert spotify.store.live_delay(MA_PLAYER) == pytest.approx(DELAY, abs=0.01)
    await spotify.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": 1500}}})
    assert spotify.store.live_delay(MA_PLAYER) == 1.5  # the owner's own wins
    await spotify.store.keep_measured_delay(MA_PLAYER, DELAY + (MEASURED_STEP_MS - 1) / 1000)
    assert spotify.store.measured_delay(MA_PLAYER) == pytest.approx(DELAY, abs=0.01)  # not moved for so little


async def test_a_song_is_recorded_before_the_delay_is_known(spotify) -> None:
    """Incident 2026-12-27: with a crossfade, there was never a silence to measure the delay from, and every recording waited for it."""
    spotify.room.plays(spotify.time.now() + USUAL_DELAY_S, LENGTH, 1000)
    await start(spotify, 0)
    await spotify.time.advance(LENGTH)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(10)
    assert recorded(spotify) == [("Neon Harbour", 1000, 30.0)] and spotify.store.measured_delay(MA_PLAYER) is None


async def test_a_song_whose_first_seconds_are_missing_is_still_used(spotify) -> None:
    """The silent speaker joins a moment after the music starts."""
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    spotify.room.from_ = spotify.time.now() + DELAY + 3.0
    await listen(spotify, 0)
    assert recorded(spotify) == [("Neon Harbour", 1000, 27.0)]
    assert spotify.queue.data["jobs"][0]["audio"]["start_s"] == pytest.approx(3.0, abs=0.01)


async def test_a_song_joined_too_late_is_not_used(spotify) -> None:
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    spotify.room.from_ = spotify.time.now() + DELAY + 14.0
    await listen(spotify, 0)
    assert recorded(spotify) == [] and "missed the first 14 s" in says(spotify)["details"][0]


# --------------------------------------------------------------- what is not used
async def test_a_skipped_song_is_not_used(spotify) -> None:
    await start(spotify, 0)
    await spotify.time.advance(12)
    await listen(spotify, 1, 2, 3)
    assert [name for name, *_ in recorded(spotify)] == ["Paper Tide", "Slow Comet", "Glass Orchard"]
    assert len(spotify.room.asked_for_songs()) == 3  # the listener was not asked for the first one


async def test_a_failed_recording_is_remembered_until_the_song_is_recorded(spotify) -> None:
    song = {"title": "Neon Harbour", "artist": "The Fake Lanterns", "duration": LENGTH}
    spotify.room.plays(spotify.time.now() + DELAY, LENGTH, 1000)
    await start(spotify, 0)
    await spotify.time.advance(8)
    assert spotify.manager.is_recording(song) and spotify.manager.why_not(song) is None
    await listen(spotify, 1)  # he skipped to another one
    assert not spotify.manager.is_recording(song) and spotify.manager.why_not(song) == "The song ended 22 s early."
    assert spotify.manager.why_not({**song, "title": "Paper Tide"}) is None
    await listen(spotify, 0)
    assert spotify.manager.why_not(song) is None


@pytest.mark.parametrize("to", [22, 1])
async def test_a_jump_costs_the_recording(spotify, to: int) -> None:
    await start(spotify, 0)
    await spotify.time.advance(8)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=to)
    await spotify.hass.async_block_till_done()
    assert says(spotify)["state"] == "dropped" and "skipped within" in says(spotify)["details"][0]
    await spotify.time.advance(LENGTH - 8)
    spotify.manager.player_idle(MA_PLAYER)
    await spotify.time.advance(10)
    assert recorded(spotify) == [] and spotify.room.asked_for_songs() == []


async def plays_with_pauses(desk: Any, *pauses: tuple[float, float], late: float = 2.7, breaks: bool = True) -> None:
    """A whole song with pauses: (position, seconds). As on 2026-12-27, the speaker loses what it had not played yet, the song goes on a little
    before the position it was paused at, and Home Assistant hears of that `late`, with the position and the time from before the pause."""
    room, time, song = desk.room, desk.time, desk.songs[0]
    await start(desk, 0)
    room.plays_part(time.now() + DELAY, 0, LENGTH)
    at = 0.0
    for paused_at, seconds in pauses:
        await time.advance(paused_at - at)
        since = time.now()
        set_live_player(desk.hass, time, song, state="paused", position=paused_at)
        await desk.hass.async_block_till_done()
        state = desk.hass.states.get(MA_PLAYER)
        if breaks:
            room.stops(since + 0.2)
            heard = since + seconds + 1.1
            room.breaks.append((since + 0.2, heard))
            room.plays_part(heard, paused_at - AGAIN_S, LENGTH)
        await time.advance(seconds + late)
        desk.hass.states.async_set(MA_PLAYER, "playing", state.attributes)
        await desk.hass.async_block_till_done()
        at = paused_at + late
    await time.advance(LENGTH - at)
    set_live_player(desk.hass, time, None, state="idle")
    await desk.hass.async_block_till_done()
    desk.manager.player_idle(MA_PLAYER)
    await time.advance(10)


def sound_of(desk: Any, n: int = 0) -> array:
    return array("h", read_wav(desk.dir / desk.queue.data["jobs"][n]["audio"]["file"], 2)[1])


@pytest.mark.parametrize("pauses", [[(9.5, 3.0)], [(9.5, 60.0)], [(0.7, 5.0)], [(4.2, 3.0), (12.4, 12.0)]])
async def test_a_paused_song_is_put_together_again(spotify, pauses) -> None:
    """Incident 2026-12-27: a whole song was lost because of a pause of 3 seconds. What was heard after a pause is where it belongs in the
    song, and what the speaker threw away is silent."""
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    await plays_with_pauses(spotify, *pauses)
    sound, missing = sound_of(spotify), spotify.queue.data["jobs"][0]["audio"]["start_s"]
    assert len(sound) / RATE + missing == pytest.approx(LENGTH, abs=0.01)
    wrong = [i / RATE for i, x in enumerate(sound) if x and abs(position(x) - i / RATE - missing) > 0.02]
    assert len(wrong) <= len(pauses) * 25  # only the soft edges of the holes
    silent = sum(1 for x in sound if not x) / RATE
    assert silent <= len(pauses) * (DELAY + 0.1)
    # At the moment Home Assistant hears that the song goes on, the lights know where the speaker is.
    assert spotify.began == [None, *(pytest.approx(1.1 - 2.7 + AGAIN_S - at, abs=0.02) for at, _ in pauses)]


async def test_a_pause_that_the_speaker_did_not_notice(spotify) -> None:
    """On 2026-12-27, Home Assistant reported a pause of 0.24 s, and the music played on."""
    await spotify.store.save_settings({"players": {MA_PLAYER: {"measured_delay_ms": 1900}}})
    await plays_with_pauses(spotify, (9.5, 0.2), late=0.0, breaks=False)
    sound = sound_of(spotify)
    assert spotify.began == [None, pytest.approx(DELAY - 9.5 - 0.2, abs=1.5)]
    assert len(sound) == LENGTH * RATE and all(abs(position(x) - i / RATE) < 0.02 for i, x in enumerate(sound))


async def test_a_jump_during_a_pause_costs_the_recording(spotify) -> None:
    await start(spotify, 0)
    await spotify.time.advance(8)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], state="paused", position=8)
    await spotify.hass.async_block_till_done()
    await spotify.time.advance(4)
    set_live_player(spotify.hass, spotify.time, spotify.songs[0], position=22)
    await spotify.hass.async_block_till_done()
    assert says(spotify)["state"] == "dropped" and "skipped within" in says(spotify)["details"][0]


async def test_a_song_that_somebody_skipped_to_begins_where_the_one_before_breaks_off(spotify) -> None:
    """On 2026-12-27, one song was heard 1.06 s after its report and another one 3.4 s after it, and not 1.93 s as after a whole song."""
    room, time = spotify.room, spotify.time
    room.plays(time.now(), 60, 5000)
    await start(spotify, 1)
    await time.advance(9)
    heard = time.now() + 3.4
    room.stops(heard)
    room.plays_part(heard + 0.036, 0, LENGTH)
    await start(spotify, 0)
    await time.advance(4.6)
    assert spotify.began == [None, None, pytest.approx(3.4 - 3.5, abs=0.02)]  # the lights follow the song from here on
    await time.advance(LENGTH - 4.6)
    spotify.manager.player_idle(MA_PLAYER)
    await time.advance(10)
    assert [j["song"]["title"] for j in spotify.queue.data["jobs"]] == ["Neon Harbour"]
    assert position(sound_of(spotify)[10 * RATE]) == pytest.approx(10 - 0.036, abs=0.01)
    assert spotify.store.measured_delay(MA_PLAYER) is None and not spotify.manager.players[MA_PLAYER].changes


def test_only_loud_music_breaks_off() -> None:
    loud, quiet, gap = [3000, -3000] * 300, [20, -20] * 300, [0] * 40
    assert break_off(array("h", loud + gap + quiet).tobytes(), 1000, 5.0, 5.0, 9.0) == 5.6
    assert break_off(array("h", quiet + gap + loud).tobytes(), 1000, 5.0, 5.0, 9.0) is None  # that is how a song ends by itself
    assert break_off(array("h", loud * 2).tobytes(), 1000, 5.0, 5.0, 9.0) is None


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
    assert len(spotify.queue.data["jobs"]) == 3 and len(spotify.room.asked_for_songs()) == 3


async def test_without_a_listener_nothing_changes(spotify) -> None:
    spotify.manager.ears = None
    await listen(spotify, 0)
    assert recorded(spotify) == []
    await start(spotify, 1)
    assert says(spotify)["state"] == "skipped" and says(spotify)["line"] == LIVE_NOT_RECORDED


async def test_songs_that_fade_into_each_other_are_recorded(spotify) -> None:
    """Incident 2026-12-27: no song of a whole evening was recorded, because Music Assistant faded each one into the next. The source then
    counts a song only until the next one starts."""
    fade, room, time = 6, spotify.room, spotify.time
    for song in spotify.songs:
        song["duration"] = LENGTH + fade
    for n in (0, 1, 2):
        room.plays(time.now() + USUAL_DELAY_S, LENGTH + fade, 1000 * (n + 1))
        set_live_player(spotify.hass, time, {**spotify.songs[n], "duration": LENGTH})
        await spotify.hass.async_block_till_done()
        spotify.manager.song_started(MA_PLAYER, Track.from_state(spotify.hass.states.get(MA_PLAYER)))
        await time.settle()
        assert says(spotify)["state"] == "recording"
        await time.advance(LENGTH)
    spotify.manager.player_idle(MA_PLAYER)
    await time.advance(10)
    assert [(j["song"]["title"], j["song"]["duration"]) for j in spotify.queue.data["jobs"]] == [("Neon Harbour", 36.0), ("Paper Tide", 36.0), ("Slow Comet", 36.0)]
    sound = sound_of(spotify, 1)
    assert len(sound) == 36 * RATE
    assert {abs(x) for x in sound[7 * RATE : 29 * RATE]} == {2000}  # only this song
    assert abs(sound[31 * RATE]) < 5000 * 0.9 and abs(sound[-RATE]) < 5000 * 0.2  # the next one fades out with it
