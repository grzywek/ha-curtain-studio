"""Song captures from the MilkDrop Visualizer relay (capture.py; plan *Pipeline*, step 1).

A fake relay source stands in for RelaySession: the test generates the relay's frames for a made-up song
(waveform frames of 1024 unsigned 8-bit samples, each stamped in the relay's clock with when it is heard,
beats and the palette) and pushes them while virtual time runs. The player is the fake Music Assistant
player; its media clock maps relay time to song positions. The song and its lyrics are invented.

At the end, a socket-level test runs the real RelaySession against a fake relay server on localhost:
reconnect after a drop, and an unknown frame that ends the session."""

from __future__ import annotations

import asyncio
import json
import struct
import uuid
import wave
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.capture import ALLOWED_RATES, CaptureManager, measure_rate, snap_rate
from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.dossier import DossierStore, dossier_key
from custom_components.curtain_studio.milkdrop import RelayBeat, RelaySession
from custom_components.curtain_studio.worker_api import NO_WORKER, WorkerQueue

from .fakes import FakeTime
from .ma_fakes import MA_PLAYER, MA_PLAYER_ID, SPOTIFY_ID, SPOTIFY_INSTANCE, FakeMass, add_music_assistant, track, unload_music_assistant
from .test_runner import rig  # noqa: F401 - rig is a fixture

OFFSET = 52_000.0  # the relay's clock runs this far ahead of ours
RATE = 44100
FRAME = 1024
DURATION = 20
PLAIN = "alfa beta gamma\ndelta epsilon zeta"
SONG_SAMPLES = bytes((40 + (i * 7) // 300) % 216 for i in range(26 * 96000))  # enough for every rate below
KEY = dossier_key([f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}"])
WORKER = "curtain-studio-worker 0.1.0+0000000"


class FakeRelaySource:
    """Stands in for RelaySession: the test pushes frames into the sink."""

    def __init__(self, hass, player, sink, *, time_source) -> None:
        self.player = player
        self.sink = sink
        self.offset_s: float | None = OFFSET
        self.status = "connected"
        self.message = ""
        self._running = False
        self.starts = 0

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        self.starts += 1

    async def stop(self) -> None:
        self._running = False

    def local(self, server_us: int) -> float | None:
        return None if self.offset_s is None else server_us / 1_000_000 - self.offset_s


def server_us(local: float) -> int:
    return int(round((local + OFFSET) * 1_000_000))


def player_state(hass: HomeAssistant, time: FakeTime, t: dict[str, Any], state: str = "playing", position: float = 0.0) -> None:
    """The Music Assistant player with an exact (float) position, reported now."""
    hass.states.async_set(MA_PLAYER, state, {
        "friendly_name": "Living room A26", "mass_player_type": "player", "active_queue": MA_PLAYER_ID,
        "media_content_id": t["uri"], "media_content_type": "music", "media_title": t["name"],
        "media_artist": t["artists"][0]["name"], "media_album_name": t["album"]["name"], "media_duration": t["duration"],
        "media_position": position, "media_position_updated_at": time.utcnow(),
    })


@pytest.fixture
def worker_seen() -> bool:
    """Whether a worker has called the API before the test starts (recording is on only then)."""
    return True


@pytest.fixture
async def stage(hass: HomeAssistant, hass_storage, tmp_path, worker_seen):
    time = FakeTime()
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    t = track(duration=DURATION)
    t["metadata"]["lyrics"] = PLAIN
    mass.add(t, None)
    dossiers = DossierStore(hass)
    await dossiers.async_load()
    queue = WorkerQueue(hass, dossiers, time, directory=str(tmp_path / "capture"))
    await queue.async_load()
    if worker_seen:
        await queue.seen(WORKER)
    sources: dict[str, FakeRelaySource] = {}

    def factory(hass, player, sink, *, time_source):
        sources[player] = FakeRelaySource(hass, player, sink, time_source=time_source)
        return sources[player]

    manager = CaptureManager(hass, queue, time, relay_factory=factory)
    manager.follow((MA_PLAYER,))
    stage = SimpleNamespace(hass=hass, time=time, mass=mass, track=t, dossiers=dossiers, queue=queue, manager=manager,
                            sources=sources, dir=tmp_path / "capture")
    yield stage
    await manager.shutdown()
    unload_music_assistant(hass, entry)


async def start_song(stage, position: float = 0.0) -> FakeRelaySource:
    player_state(stage.hass, stage.time, stage.track, position=position)
    stage.manager.song_started(MA_PLAYER, Track.from_state(stage.hass.states.get(MA_PLAYER)))
    await stage.time.settle()
    return stage.sources[MA_PLAYER]


async def feed(stage, first_sample: int, last_sample: int, audible_at: float, *, rate: int = RATE, ahead: float = 0.5) -> None:
    """Waveform frames for samples [first_sample, last_sample), the first heard at `audible_at` (our clock).

    Each frame is pushed `ahead` seconds before it is heard, while virtual time runs."""
    sink = stage.sources[MA_PLAYER].sink
    for k, start in enumerate(range(first_sample, last_sample, FRAME)):
        audible = audible_at + k * FRAME / rate
        if audible - ahead > stage.time.now() + 0.2:
            await stage.time.run_until(audible - ahead)
        sink.relay_wave(server_us(audible), SONG_SAMPLES[start:start + FRAME])


async def finish(stage) -> None:
    player_state(stage.hass, stage.time, stage.track, state="idle")
    stage.manager.player_idle(MA_PLAYER)
    await stage.manager.drain()


def read_wav(path, width: int = 1) -> tuple[int, bytes]:
    with wave.open(str(path)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth()) == (1, width)
        return wav.getframerate(), wav.readframes(wav.getnframes())


def only_job(stage) -> dict[str, Any]:
    jobs = stage.queue.data["jobs"]
    assert len(jobs) == 1, stage.manager.snapshot()
    return jobs[0]


def status(stage) -> dict[str, Any]:
    return stage.manager.snapshot()[MA_PLAYER]


# ---------------------------------------------------------------- the rate
@pytest.mark.parametrize("rate", ALLOWED_RATES)
def test_every_allowed_rate_is_recognised_from_frame_timestamps(rate: int) -> None:
    stamps = [round(1e9 + k * FRAME / rate * 1e6) for k in range(64)]
    assert snap_rate(measure_rate(stamps)) == rate


def test_a_pause_in_the_timestamps_does_not_change_the_rate() -> None:
    stamps = [round(k * FRAME / 48000 * 1e6) for k in range(40)]
    stamps += [stamps[-1] + 9_000_000 + round(k * FRAME / 48000 * 1e6) for k in range(1, 40)]
    assert snap_rate(measure_rate(stamps)) == 48000


def test_rates_off_by_more_than_one_percent_are_refused() -> None:
    assert snap_rate(44100 * 1.009) == 44100
    assert snap_rate(44100 * 1.012) is None
    assert snap_rate(40000) is None
    assert snap_rate(None) is None


# ------------------------------------------------------------- whole songs
async def test_a_whole_song_becomes_a_job(stage) -> None:
    source = await start_song(stage)
    t0 = stage.time.now()
    source.offset_s = None  # the clocks are not synced yet: the first frames wait
    await feed(stage, 0, 5 * FRAME, t0)
    source.offset_s = OFFSET
    for k in range(1, 2 * DURATION):  # the relay's beats arrive in one burst, ahead of time
        source.sink.relay_beat(RelayBeat(server_us(t0 + k * 0.5), k % 4 == 1))
    source.sink.relay_message("color", {"primary": [200, 40, 90], "accent": [10, 20, 240], "on_dark": None})
    await feed(stage, 5 * FRAME, DURATION * RATE + 3 * FRAME, t0 + 5 * FRAME / RATE)
    assert status(stage)["state"] == "recording"
    await finish(stage)

    job = only_job(stage)
    assert job["key"] == KEY
    assert job["song"]["title"] == "Neon Harbour" and job["song"]["duration"] == DURATION
    assert job["song"]["uris"][1] == f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}"
    assert job["lyrics"]["lrc"].startswith("[00:12.50]") and job["lyrics"]["plain"] == PLAIN
    assert job["audio"]["sample_rate"] == RATE and job["audio"]["start_s"] == 0.0
    assert job["audio"]["duration_s"] == pytest.approx(DURATION)
    rate, samples = read_wav(stage.dir / job["audio"]["file"])
    assert rate == RATE and samples == SONG_SAMPLES[: DURATION * RATE]
    beats = job["relay_beats"]
    assert len(beats) == 2 * DURATION - 1
    assert beats[0] == {"t": 0.5, "downbeat": True} and beats[1] == {"t": 1.0, "downbeat": False}
    assert job["palette"] == {"colours": ["#c8285a", "#0a14f0"], "source": "relay"}
    assert status(stage)["state"] == "queued"


def show_cover(hass: HomeAssistant, answer: Any) -> None:
    """Home Assistant's media player with this answer for its picture."""
    entity = SimpleNamespace(async_get_media_image=answer)
    hass.data[MEDIA_PLAYER] = SimpleNamespace(get_entity=lambda _entity_id: entity)


async def record(stage, image: Any) -> dict[str, Any]:
    show_cover(stage.hass, image)
    try:
        await start_song(stage)
        await feed(stage, 0, DURATION * RATE + 3 * FRAME, stage.time.now())
        await finish(stage)
    finally:
        stage.hass.data.pop(MEDIA_PLAYER, None)
    return only_job(stage)


async def test_the_album_cover_goes_with_the_recording(stage) -> None:
    """A designer of choreographies sees the cover (docs/adr/016)."""

    async def image() -> tuple[bytes, str]:
        return b"a cover", "image/jpeg"

    job = await record(stage, image)
    assert (stage.dir / job["cover"]).read_bytes() == b"a cover"
    assert stage.queue.cover_path(job["job_id"]) == stage.dir / job["cover"]


async def test_a_cover_that_cannot_be_read_does_not_cost_the_recording(stage) -> None:
    async def image() -> tuple[bytes, str]:
        raise OSError("the cover's server is gone")

    job = await record(stage, image)
    assert job["cover"] is None and (stage.dir / job["audio"]["file"]).exists()


async def test_a_cover_that_comes_after_its_song_is_not_used(stage) -> None:
    """By then the player shows the next song's cover."""
    late = asyncio.Event()

    async def image() -> tuple[bytes, str]:
        await late.wait()
        return b"the next song's cover", "image/jpeg"

    show_cover(stage.hass, image)
    try:
        await start_song(stage)
        await feed(stage, 0, DURATION * RATE + 3 * FRAME, stage.time.now())
        player_state(stage.hass, stage.time, stage.track, state="idle")
        stage.manager.player_idle(MA_PLAYER)
        late.set()
        await stage.manager.drain()
    finally:
        stage.hass.data.pop(MEDIA_PLAYER, None)
    assert only_job(stage)["cover"] is None


async def test_lyrics_that_music_assistant_does_not_have_are_looked_up(stage) -> None:
    stage.track["metadata"].update(lyrics=None, lrc_lyrics=None)
    stage.mass.lyrics[stage.track["uri"]] = "[00:01.00]Looked up"
    await start_song(stage)
    await feed(stage, 0, DURATION * RATE + 3 * FRAME, stage.time.now())
    await finish(stage)
    assert only_job(stage)["lyrics"]["lrc"] == "[00:01.00]Looked up"


async def test_frames_of_the_song_before_play_was_reported_are_kept(stage) -> None:
    """The connection is open from the previous song, and the new song's first frames arrive before Home
    Assistant reports it: the pre-roll keeps them, and frames of the song before are left out."""
    source = await start_song(stage)  # the song before (the same fake track; only its frames matter)
    t0 = stage.time.now() + 2.0
    await feed(stage, 0, 86 * FRAME, t0 - 86 * FRAME / RATE)  # its last two seconds, ending where the new song starts
    await feed(stage, 0, 44 * FRAME, t0, ahead=1.2)  # the new song's first second, while the player still reports the song before
    assert stage.time.now() < t0 + 0.3
    await stage.time.run_until(t0 + 0.3)
    player_state(stage.hass, stage.time, stage.track, position=0.3)
    stage.manager.song_started(MA_PLAYER, Track.from_state(stage.hass.states.get(MA_PLAYER)))
    await stage.time.settle()
    assert source is stage.sources[MA_PLAYER] and source.running
    await feed(stage, 44 * FRAME, DURATION * RATE, t0 + 44 * FRAME / RATE)
    await finish(stage)
    job = only_job(stage)
    assert job["audio"]["start_s"] == 0.0
    _rate, samples = read_wav(stage.dir / job["audio"]["file"])
    assert samples == SONG_SAMPLES[: DURATION * RATE]


@pytest.mark.parametrize("ahead_s", [0.0, 1.0])
async def test_a_pause_continues_the_capture(stage, ahead_s: float) -> None:
    """Paused 10 s after 344 frames. With ahead_s, the relay had already sent a second of audio that was never
    heard before the pause, and sends it again on resume: the capture continues where the player resumed."""
    await start_song(stage)
    t0 = stage.time.now()
    pause_at = 344 * FRAME
    sent_to = pause_at + int(ahead_s * RATE) // FRAME * FRAME
    await feed(stage, 0, sent_to, t0, ahead=max(0.5, ahead_s + 0.2))
    await stage.time.run_until(t0 + pause_at / RATE)
    player_state(stage.hass, stage.time, stage.track, state="paused", position=pause_at / RATE)
    await stage.time.advance(10.0)
    resumed = stage.time.now()
    player_state(stage.hass, stage.time, stage.track, position=pause_at / RATE)
    await stage.time.settle()
    await feed(stage, pause_at, DURATION * RATE, resumed, ahead=0.2)
    assert status(stage)["state"] == "recording", status(stage)
    await finish(stage)
    job = only_job(stage)
    _rate, samples = read_wav(stage.dir / job["audio"]["file"])
    assert samples == SONG_SAMPLES[: DURATION * RATE]


async def test_a_seek_drops_the_capture(stage) -> None:
    await start_song(stage)
    t0 = stage.time.now()
    await feed(stage, 0, 5 * RATE, t0)
    await stage.time.run_until(t0 + 5 * RATE / RATE)
    jumped = stage.time.now()
    player_state(stage.hass, stage.time, stage.track, position=12.0)
    await feed(stage, 12 * RATE, 14 * RATE, jumped)
    st = status(stage)
    assert st["state"] == "dropped"
    assert "seek" in st["line"] + " ".join(st["details"])
    await feed(stage, 14 * RATE, DURATION * RATE, jumped + 2.0)
    await finish(stage)
    assert stage.queue.data["jobs"] == []
    assert stage.queue.blocked(KEY) is None  # captured again on the next play
    assert list(stage.dir.glob("*")) == [] if stage.dir.exists() else True


async def test_a_gap_of_more_than_a_second_drops_the_capture(stage) -> None:
    await start_song(stage)
    t0 = stage.time.now()
    await feed(stage, 0, 5 * RATE, t0)
    await feed(stage, int(6.5 * RATE) // FRAME * FRAME, 8 * RATE, t0 + int(6.5 * RATE) // FRAME * FRAME / RATE)
    st = status(stage)
    assert st["state"] == "dropped" and "gap" in " ".join([st["line"], *st["details"]])


async def test_a_short_hole_is_filled_with_silence_to_keep_the_timeline(stage) -> None:
    await start_song(stage)
    t0 = stage.time.now()
    await feed(stage, 0, 100 * FRAME, t0)
    await feed(stage, 110 * FRAME, DURATION * RATE + FRAME, t0 + 110 * FRAME / RATE)  # 10 frames (0.23 s) missing
    await finish(stage)
    job = only_job(stage)
    _rate, samples = read_wav(stage.dir / job["audio"]["file"])
    assert len(samples) == DURATION * RATE
    assert samples[100 * FRAME:110 * FRAME] == b"\x80" * (10 * FRAME)
    assert samples[110 * FRAME:] == SONG_SAMPLES[110 * FRAME: DURATION * RATE]


async def test_a_late_start_drops_the_capture(stage) -> None:
    await start_song(stage, position=5.0)
    await feed(stage, 5 * RATE, 8 * RATE, stage.time.now())
    st = status(stage)
    assert st["state"] == "dropped" and "5.0 s" in " ".join([st["line"], *st["details"]])
    await finish(stage)
    assert stage.queue.data["jobs"] == []


async def test_a_capture_that_stops_before_the_end_is_dropped(stage) -> None:
    await start_song(stage)
    await feed(stage, 0, 15 * RATE, stage.time.now())
    await finish(stage)
    assert stage.queue.data["jobs"] == []
    st = status(stage)
    assert st["state"] == "dropped" and "15.0 s" in " ".join([st["line"], *st["details"]])


async def test_an_unknown_sample_rate_drops_the_capture(stage) -> None:
    await start_song(stage)
    await feed(stage, 0, 3 * 40000, stage.time.now(), rate=40000)
    st = status(stage)
    assert st["state"] == "dropped"
    text = " ".join([st["line"], *st["details"]])
    assert "sample rate" in text and "40000 Hz" in text


@pytest.mark.parametrize("rate", [22050, 48000, 96000])
async def test_other_sample_rates(stage, rate: int) -> None:
    await start_song(stage)
    await feed(stage, 0, DURATION * rate + FRAME, stage.time.now(), rate=rate)
    await finish(stage)
    job = only_job(stage)
    got_rate, samples = read_wav(stage.dir / job["audio"]["file"])
    assert got_rate == rate and samples == SONG_SAMPLES[: DURATION * rate]


@pytest.mark.parametrize("worker_seen", [False])
async def test_nothing_is_recorded_before_a_worker_calls_and_the_next_song_is_after(stage) -> None:
    """Every other installation with auto shows on has no worker: it must write no audio and queue no job."""
    player_state(stage.hass, stage.time, stage.track, position=0.0)
    stage.manager.song_started(MA_PLAYER, Track.from_state(stage.hass.states.get(MA_PLAYER)))
    await stage.time.settle()
    assert MA_PLAYER not in stage.sources  # no relay connection either
    assert status(stage)["state"] == "skipped" and status(stage)["line"] == NO_WORKER
    assert stage.queue.status()["recording"] is False and stage.queue.status()["recording_note"] == NO_WORKER
    await finish(stage)
    assert stage.queue.data["jobs"] == [] and not stage.dir.exists()

    await stage.queue.seen(WORKER)  # the worker calls for the first time: recording starts with the next song
    assert stage.queue.status()["recording"] is True and stage.queue.status()["recording_note"] is None
    await start_song(stage)
    await feed(stage, 0, DURATION * RATE + FRAME, stage.time.now())
    await finish(stage)
    assert only_job(stage)["key"] == KEY


async def test_recording_stops_when_the_worker_has_not_called_for_7_days(stage) -> None:
    await stage.time.advance(7 * 86400 + 1)
    player_state(stage.hass, stage.time, stage.track, position=0.0)
    stage.manager.song_started(MA_PLAYER, Track.from_state(stage.hass.states.get(MA_PLAYER)))
    await stage.time.settle()
    assert status(stage)["state"] == "skipped" and status(stage)["line"] == NO_WORKER
    assert stage.queue.status()["recording_note"] == NO_WORKER


async def test_a_song_with_a_dossier_is_not_captured(stage) -> None:
    stage.dossiers.index[KEY] = {"song": {}, "created": "", "worker": "", "missing": []}
    await start_song(stage)
    await feed(stage, 0, DURATION * RATE + FRAME, stage.time.now())
    await finish(stage)
    assert stage.queue.data["jobs"] == []
    st = status(stage)
    assert st["state"] == "skipped" and "already has a dossier" in st["line"]


async def test_a_relay_that_refuses_ends_the_capture_with_its_reason(stage) -> None:
    source = await start_song(stage)
    await feed(stage, 0, 3 * RATE, stage.time.now())
    source.sink.relay_state("protocol", "The MilkDrop Visualizer relay sent data Curtain Studio does not recognise: unknown frame tag 23 (9 bytes).")
    st = status(stage)
    assert st["state"] == "dropped" and "tag 23" in " ".join([st["line"], *st["details"]])


async def test_the_auto_show_hook_starts_and_stops_captures(hass: HomeAssistant, rig, stage) -> None:
    async def no_relay(*_args, **_kwargs):
        from custom_components.curtain_studio.milkdrop import RelayBeats

        return RelayBeats("not_enabled", "off")

    await rig.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "draft": False, "fixtures": [], "fallback": None}}})
    capture = CaptureManager(hass, stage.queue, rig.time, relay_factory=lambda h, p, s, *, time_source: FakeRelaySource(h, p, s, time_source=time_source))
    auto = AutoShows(hass, rig.store, rig.manager, relay=no_relay, capture=capture)
    auto.start()
    player_state(hass, rig.time, stage.track, position=0.0)
    await rig.time.settle()
    pc = capture.players[MA_PLAYER]
    assert pc.session is not None and pc.session.running and pc.song is not None
    player_state(hass, rig.time, stage.track, state="idle")
    await rig.time.settle()
    await capture.drain()
    assert pc.song is None and (pc.session is None or not pc.session.running)
    await auto.shutdown()


# ------------------------------------------------------------- the session
TOKEN = uuid.uuid4().hex


class Sink:
    def __init__(self) -> None:
        self.waves: list[int] = []
        self.beats: list[RelayBeat] = []
        self.messages: list[str] = []
        self.states: list[str] = []

    def relay_wave(self, server_us: int, samples: bytes) -> None:
        assert len(samples) == FRAME
        self.waves.append(server_us)

    def relay_beat(self, beat: RelayBeat) -> None:
        self.beats.append(beat)

    def relay_message(self, kind: str, payload: Any) -> None:
        self.messages.append(kind)

    def relay_state(self, state: str, message: str) -> None:
        self.states.append(state)


class RelayServer:
    """The relay's WebSocket route (tag 2.10.16 wire format): each connection sends `frames[n]` and closes."""

    def __init__(self, connections: list[list[bytes | str]]) -> None:
        self.connections = connections
        self.served = 0
        self.headers: list[str | None] = []

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.headers.append(request.headers.get("Authorization"))
        auth = json.loads((await ws.receive()).data)
        assert auth == {"type": "auth", "token": TOKEN}
        await ws.send_str('{"type": "auth_ok"}')
        ping = json.loads((await ws.receive()).data)
        await ws.send_str(json.dumps({"type": "server/time", "payload": {
            "client_transmitted": ping["payload"]["client_transmitted"], "server_received": 9_000_000_000, "server_transmitted": 9_000_000_000}}))
        frames = self.connections[min(self.served, len(self.connections) - 1)]
        self.served += 1
        await ws.send_str('{"type": "stream/start", "payload": {}}')
        for frame in frames:
            await (ws.send_str(frame) if isinstance(frame, str) else ws.send_bytes(frame))
        await asyncio.sleep(0.05)
        await ws.close()
        return ws


def wave_frame(ts: int) -> bytes:
    return struct.pack(">Bq", 22, ts) + bytes([0x80]) * FRAME


async def serve(hass: HomeAssistant, relay: RelayServer):
    app = web.Application()
    app.router.add_get("/milkdrop_visualizer", relay.handle)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    entry = add_music_assistant(hass, FakeMass())
    hass.config_entries.async_update_entry(entry, data={"url": f"http://127.0.0.1:{server.port}", "token": TOKEN})
    return server, entry


async def wait_for(condition, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


async def test_the_session_reconnects_after_a_drop(hass: HomeAssistant, socket_enabled) -> None:
    relay = RelayServer([
        [wave_frame(1_000_000), wave_frame(1_023_220), struct.pack(">BqB", 17, 1_500_000, 1), '{"type": "color", "payload": {"primary": [1, 2, 3]}}'],
        [wave_frame(2_000_000)],
    ])
    server, entry = await serve(hass, relay)
    sink = Sink()
    async with aiohttp.ClientSession() as session:
        relay_session = RelaySession(hass, MA_PLAYER, sink, session=session, reconnect_s=(0.01,))
        relay_session.start()
        try:
            await wait_for(lambda: len(sink.waves) >= 3)
        finally:
            await relay_session.stop()
    await server.close()
    unload_music_assistant(hass, entry)
    assert sink.waves == [1_000_000, 1_023_220, 2_000_000]
    assert sink.beats == [RelayBeat(1_500_000, True)]
    assert "color" in sink.messages and "stream/start" in sink.messages
    assert sink.states.count("connected") >= 2 and "dropped" in sink.states
    assert relay_session.connects >= 2 and relay_session.offset_s is not None
    assert relay.headers[0] == f"Bearer {TOKEN}"


# aiohttp re-arms the WebSocket heartbeat when its close handshake reads the server's last frames; the timer
# fires once on a closed socket and does nothing.
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_an_unknown_frame_ends_the_session_loudly(expected_lingering_timers, hass: HomeAssistant, socket_enabled, caplog) -> None:
    relay = RelayServer([[wave_frame(1_000_000), struct.pack(">Bq", 23, 1)]])
    server, entry = await serve(hass, relay)
    sink = Sink()
    async with aiohttp.ClientSession() as session:
        relay_session = RelaySession(hass, MA_PLAYER, sink, session=session, reconnect_s=(0.01,))
        relay_session.start()
        await wait_for(lambda: not relay_session.running)
    await server.close()
    unload_music_assistant(hass, entry)
    assert relay_session.status == "protocol" and "tag 23" in relay_session.message
    assert relay.served == 1  # no reconnect: the same data would come again
    assert "unknown frame" in caplog.text
