"""Exact beats from Music Assistant's MilkDrop Visualizer relay (milkdrop.py), against a fake relay on localhost.

The fake follows ``music_assistant/providers/milkdrop_visualizer/relay.py`` at tag 2.10.16: the auth
handshake (auth_ok, or close 4001), ``no such player``, ``stream/start``, replayed beat frames,
``server/time`` answers in its own monotonic clock, and 404 when the plugin is off. Its frames are packed
with copies of the relay's own packers, which are the wire contract."""

from __future__ import annotations

import asyncio
import json
import struct
import uuid
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.analysis import AnalysisError, apply_exact_beats
from custom_components.curtain_studio.ma import analyse_with_beats, fetch_playing
from custom_components.curtain_studio.milkdrop import MilkdropProtocolError, collect_beats, parse_frame
from custom_components.curtain_studio.ws_shows import ws_calibration_start

from .conftest import HOME
from .fakes import FakeTime
from .ma_fakes import MA_PLAYER, MA_PLAYER_ID, FakeMass, add_music_assistant, set_ma_player, track, unload_music_assistant
from .test_analysis import synth_energy
from .test_autoshow import call_ws, packets
from .test_runner import rig, run_out  # noqa: F401 - rig is a fixture

TOKEN = uuid.uuid4().hex  # a fresh made-up token each run; the fake relay accepts only this one
SERVER_OFFSET = 52_000.0  # the Music Assistant server's monotonic clock runs this far ahead of ours
WAVE_SAMPLES = 1024


# Copied from music_assistant/providers/milkdrop_visualizer/tap.py at tag 2.10.16: the wire contract.
def pack_wave_frame(timestamp_us: int, samples: bytes) -> bytes:
    return struct.pack(">Bq", 22, timestamp_us) + samples


def pack_beat_frame(timestamp_us: int, is_downbeat: bool) -> bytes:
    return struct.pack(">BqB", 17, timestamp_us, 1 if is_downbeat else 0)


class FakeRelay:
    """The relay's WebSocket route, with beats at given song times for a song whose start is known."""

    def __init__(self, time: FakeTime) -> None:
        self.time = time
        self.song_start: float | None = None  # our monotonic time of song position 0
        self.beats: list[tuple[float, bool]] = []  # song seconds, downbeat
        self.enabled = True
        self.extra_frames: list[bytes | str] = []
        self.clear_after: int | None = None
        self.auth_messages: list[dict[str, Any]] = []
        self.release: asyncio.Event | None = None  # set: the beats exist (a first play finds them 5-10 s in)
        # The ingress site (172.30.32.x:8094) where Home Assistant connects to a Music Assistant add-on: the relay
        # reads no auth message there; the auth middleware accepts only an Authorization: Bearer header.
        self.ingress = False

    def server_us(self, local: float) -> int:
        return int(round((local + SERVER_OFFSET) * 1_000_000))

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if self.ingress:
            if request.headers.get("Authorization") != f"Bearer {TOKEN}":
                await ws.close(code=4001, message=b"Ingress authentication failed")
                return ws
        else:
            msg = await ws.receive()
            auth = json.loads(msg.data)
            self.auth_messages.append(auth)
            if auth.get("type") != "auth" or auth.get("token") != TOKEN:
                await ws.close(code=4001, message=b"Invalid or expired token")
                return ws
            await ws.send_str('{"type": "auth_ok"}')
        if request.query.get("player") != MA_PLAYER_ID:
            await ws.send_str(json.dumps({"type": "error", "message": "no such player"}))
            await ws.close()
            return ws
        await ws.send_str(json.dumps({"type": "stream/start", "payload": {"visualizer": {"types": ["waveform", "beat", "color"]}}}))
        now_us = self.server_us(self.time.now())
        await ws.send_bytes(pack_wave_frame(now_us, bytes([0x80]) * WAVE_SAMPLES))
        if self.release is not None:
            await self.release.wait()
            now_us = self.server_us(self.time.now())
        sent = 0
        for song_t, downbeat in self.beats:
            ts = self.server_us(self.song_start + song_t)
            if ts > now_us:  # the relay sends only beats still ahead
                await ws.send_bytes(pack_beat_frame(ts, downbeat))
                sent += 1
                if self.clear_after is not None and sent == self.clear_after:
                    await ws.send_str('{"type": "stream/clear"}')
        await ws.send_str(json.dumps({"type": "color", "payload": {"primary": [200, 40, 90], "secondary": None}}))
        for frame in self.extra_frames:
            await (ws.send_str(frame) if isinstance(frame, str) else ws.send_bytes(frame))
        async for msg in ws:
            data = json.loads(msg.data)
            if data.get("type") == "client/time":
                now = self.server_us(self.time.now())
                await ws.send_str(json.dumps({"type": "server/time", "payload": {
                    "client_transmitted": data["payload"]["client_transmitted"], "server_received": now, "server_transmitted": now}}))
        return ws

    def app(self) -> web.Application:
        app = web.Application()
        if self.enabled:
            app.router.add_get("/milkdrop_visualizer", self.handle)
        return app


@pytest.fixture
async def relay_stage(hass: HomeAssistant, rig, socket_enabled):
    """The rig, a fake Music Assistant whose entry points at a fake relay on 127.0.0.1, and a session to reach it."""
    relay = FakeRelay(rig.time)
    servers: list[TestServer] = []
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)

    async def serve(enabled: bool = True, token: str | None = TOKEN) -> None:
        relay.enabled = enabled
        server = TestServer(relay.app(), host="127.0.0.1")
        await server.start_server()
        servers.append(server)
        data = {"url": f"http://127.0.0.1:{server.port}"}
        if token:
            data["token"] = token
        hass.config_entries.async_update_entry(entry, data=data)

    session = aiohttp.ClientSession()
    stage = SimpleNamespace(**vars(rig), relay=relay, serve=serve, mass=mass, session=session)
    yield stage
    await session.close()
    for server in servers:
        await server.close()
    await run_out(rig.time, rig.manager.shutdown())
    unload_music_assistant(hass, entry)


def beats_120(count: int = 120, *, phase: float = 0.31, per_bar: int = 4) -> list[tuple[float, bool]]:
    return [(phase + k * 0.5, k % per_bar == 0) for k in range(count)]


async def collect(hass: HomeAssistant, stage, **kwargs: Any):
    return await collect_beats(hass, MA_PLAYER, time_source=stage.time, session=stage.session, wait_s=kwargs.pop("wait_s", 1.0), quiet_s=0.2, **kwargs)


# ------------------------------------------------------------------ wire format
def test_frames_parse_as_the_relay_packs_them() -> None:
    assert parse_frame(pack_beat_frame(1_234_567_890, True)) == ("beat", parse_frame(pack_beat_frame(1_234_567_890, True))[1])
    kind, beat = parse_frame(pack_beat_frame(1_234_567_890, True))
    assert kind == "beat" and beat.server_us == 1_234_567_890 and beat.downbeat is True
    assert parse_frame(pack_beat_frame(5, False))[1].downbeat is False
    assert parse_frame(pack_wave_frame(77, bytes(WAVE_SAMPLES))) == ("wave", 77)


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        (b"", "empty"),
        (bytes([99]) + bytes(9), "unknown frame tag 99"),
        (pack_beat_frame(1, True) + b"\x00", "beat frame of 11 bytes"),
        (pack_wave_frame(1, bytes(10)), "waveform frame of 19 bytes"),
    ],
)
def test_frames_outside_the_contract_fail_loudly(frame: bytes, message: str) -> None:
    with pytest.raises(MilkdropProtocolError, match=message):
        parse_frame(frame)


# ------------------------------------------------------------------- the relay
async def test_beats_come_back_in_our_clock(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    stage.relay.song_start = stage.time.now() - 10.0  # the song is 10 s in
    stage.relay.beats = beats_120()
    await stage.serve()
    found = await collect(hass, stage)
    assert found.status == "beats"
    assert stage.relay.auth_messages == [{"type": "auth", "token": TOKEN}]
    assert found.offset_s == pytest.approx(SERVER_OFFSET, abs=1e-6)
    # Only the beats still ahead, each at its audible moment in our monotonic time.
    expected = [(stage.relay.song_start + t, d) for t, d in beats_120() if t > 10.0]
    assert len(found.beats) == len(expected)
    assert all(abs(a[0] - b[0]) < 1e-5 and a[1] == b[1] for a, b in zip(found.beats, expected, strict=True))
    assert found.colors == {"primary": [200, 40, 90], "secondary": None}
    assert found.waves == 1 and found.events == ["stream/start"]


async def test_the_plugin_switched_off(hass: HomeAssistant, relay_stage) -> None:
    await relay_stage.serve(enabled=False)
    found = await collect(hass, relay_stage)
    assert found.status == "not_enabled"
    assert found.message == "The MilkDrop Visualizer plugin is off in Music Assistant."


async def test_no_token_in_home_assistant(hass: HomeAssistant, relay_stage) -> None:
    await relay_stage.serve(token=None)
    found = await collect(hass, relay_stage)
    assert found.status == "no_token"


async def test_a_refused_token(hass: HomeAssistant, relay_stage) -> None:
    await relay_stage.serve(token="expired")
    found = await collect(hass, relay_stage)
    assert found.status == "auth" and "rejected" in found.message and "Invalid or expired token" in found.message


async def test_an_unknown_player(hass: HomeAssistant, relay_stage) -> None:
    await relay_stage.serve()
    from homeassistant.helpers import entity_registry as er

    er.async_get(hass).async_update_entity(MA_PLAYER, new_unique_id="someoneelse")
    found = await collect(hass, relay_stage)
    assert found.status == "no_player" and found.message == f"The MilkDrop Visualizer relay does not know {MA_PLAYER}."


async def test_an_unknown_frame_ends_the_visit_loudly(hass: HomeAssistant, relay_stage, caplog) -> None:
    stage = relay_stage
    stage.relay.song_start = stage.time.now()
    stage.relay.beats = beats_120()
    stage.relay.extra_frames = [bytes([23]) + bytes(12)]
    await stage.serve()
    found = await collect(hass, stage)
    assert found.status == "protocol" and "unknown frame tag 23" in found.message
    assert "unknown frame" in caplog.text


async def test_no_beats_yet(hass: HomeAssistant, relay_stage) -> None:
    await relay_stage.serve()
    found = await collect(hass, relay_stage, wait_s=0.3)
    assert found.status == "no_beats" and "after it has analysed the song" in found.message


async def test_a_clear_drops_the_beats_of_the_old_timeline(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    stage.relay.song_start = stage.time.now()
    stage.relay.beats = beats_120(20)
    stage.relay.clear_after = 5
    await stage.serve()
    found = await collect(hass, stage)
    assert found.status == "beats" and len(found.beats) == 15 and found.events == ["stream/start", "stream/clear"]


# ------------------------------------------------------- into the song's analysis
def fitted(duration: float = 200.0) -> dict[str, Any]:
    return {"duration": duration, "beats_per_bar": 4, "first_downbeat": 0.73, "bpm": 120.2, "phase": 0.23, "beat_source": "fitted"}


def test_exact_beats_replace_the_fitted_grid() -> None:
    energy = [0.5] * 1800
    relay = [(30.31 + k * 0.5, k % 4 == 2) for k in range(200)]  # the relay's list starts mid-song; downbeats on the 3rd
    out = apply_exact_beats(fitted(), energy, relay)
    assert out["beat_source"] == "milkdrop" and out["bpm"] == 120.0
    assert out["beats"][0] == pytest.approx(0.31) and out["beats"][-1] < 200.0  # extended back to the start and to the end
    assert all(abs(b - a - 0.5) < 1e-6 for a, b in zip(out["beats"], out["beats"][1:], strict=False))
    assert out["first_downbeat"] == pytest.approx(1.31)  # 31.31 is flagged: bars every 4 beats from there
    assert all(abs((b - 1.31) % 2.0) < 1e-6 or abs((b - 1.31) % 2.0 - 2.0) < 1e-6 for b in out["bars"])
    assert out["beats_exact"] == 200


def test_three_four_time_from_the_downbeat_flags() -> None:
    relay = [(0.4 + k * 0.6, k % 3 == 0) for k in range(60)]
    out = apply_exact_beats(fitted(), [0.5] * 1800, relay)
    assert out["beats_per_bar"] == 3
    assert out["bars"][:3] == [0.4, 2.2, 4.0]


def test_too_few_beats_are_refused() -> None:
    with pytest.raises(AnalysisError, match="at least 8"):
        apply_exact_beats(fitted(), [0.5] * 1800, [(1.0 + k * 0.5, False) for k in range(5)])


async def test_the_analysis_takes_the_relay_beats_at_the_players_position(hass: HomeAssistant, relay_stage) -> None:
    """The player reports 12 s; relay beats at song 12.31 s, 12.81 s… become those song positions."""
    stage = relay_stage
    t = track()
    stage.mass.add(t, synth_energy(120.0, 0.23, 200.0))
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t, position=12.0)
    stage.relay.song_start = stage.time.now() - 12.0
    stage.relay.beats = beats_120(380, phase=0.31)
    await stage.serve()
    playing = await fetch_playing(hass, MA_PLAYER)

    async def relay(hass_, player, *, time_source):
        return await collect_beats(hass_, player, time_source=time_source, session=stage.session, wait_s=1.0, quiet_s=0.2)

    analysis, info = await analyse_with_beats(hass, playing, time_source=stage.time, relay=relay)
    assert info["source"] == "milkdrop" and info["status"] == "beats"
    assert analysis["beat_source"] == "milkdrop"
    exact = [b for b in analysis["beats"] if b > 12.0]
    assert exact[0] == pytest.approx(12.31, abs=1e-3)
    assert analysis["first_downbeat"] == pytest.approx(0.31, abs=1e-3)  # every 4th beat from 0.31 is flagged


async def test_without_the_plugin_the_fitted_grid_stays_and_says_why(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    t = track()
    stage.mass.add(t, synth_energy(120.0, 0.23, 200.0))
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t)
    await stage.serve(enabled=False)
    playing = await fetch_playing(hass, MA_PLAYER)
    analysis, info = await analyse_with_beats(hass, playing, time_source=stage.time,
                                              relay=lambda h, p, *, time_source: collect_beats(h, p, time_source=time_source, session=stage.session))
    assert analysis["beat_source"] == "fitted" and info["source"] == "fitted"
    assert info["message"] == ("The MilkDrop Visualizer plugin is off in Music Assistant. "
                               "Using beats estimated from the tempo and energy curve.")


async def test_calibration_flashes_on_the_relays_beats(hass: HomeAssistant, relay_stage) -> None:
    """The relay's beats sit 40 ms after where the fitted grid would put them; the flashes follow the relay."""
    stage = relay_stage
    await stage.store.record_brightness_test(HOME, works=True, flicker=False)
    t = track()
    stage.mass.add(t, synth_energy(120.0, 0.23, 200.0))
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t, position=0.0)
    t0 = stage.time.now()
    stage.relay.song_start = t0
    stage.relay.beats = beats_120(400, phase=0.27)
    await stage.serve()
    kind, result = await call_ws(hass, stage, ws_calibration_start, media_player=MA_PLAYER, fixtures=[HOME])
    assert kind == "result", result
    assert result["beats"]["source"] == "milkdrop"
    await stage.time.run_until(t0 + 10)
    peaks = [p["start"] - t0 for p in packets(stage) if p["brightness"] == 100 and p["start"] - t0 > 2]
    assert len(peaks) >= 14
    assert all(abs(((p - 0.27) + 0.25) % 0.5 - 0.25) < 0.01 for p in peaks)


async def test_the_capture_records_the_relays_frames(hass: HomeAssistant, relay_stage) -> None:
    from custom_components.curtain_studio.ma import capture

    stage = relay_stage
    t = track()
    stage.mass.add(t, synth_energy(120.0, 0.23, 200.0))
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t)
    stage.relay.song_start = stage.time.now()
    stage.relay.beats = beats_120(30)
    await stage.serve()
    import custom_components.curtain_studio.ma as ma_module

    original = ma_module.collect_beats

    async def via_test_session(*args, **kwargs):
        return await original(*args, session=stage.session, wait_s=1.0, quiet_s=0.2, **kwargs)

    ma_module.collect_beats = via_test_session
    try:
        out = await capture(hass, MA_PLAYER, time_source=stage.time)
    finally:
        ma_module.collect_beats = original
    relay = out["milkdrop"]
    assert relay["status"] == "beats" and relay["beats"] == 30
    binary = [f["binary"] for f in relay["frames"] if "binary" in f]
    assert binary[0] == pack_wave_frame(stage.relay.server_us(stage.time.now()), bytes([0x80]) * WAVE_SAMPLES).hex()
    assert binary[1] == pack_beat_frame(stage.relay.server_us(stage.relay.song_start + 0.31), True).hex()
    assert any('"stream/start"' in f.get("text", "") for f in relay["frames"])
    await asyncio.sleep(0)


async def test_the_ingress_site_takes_the_token_from_the_header(hass: HomeAssistant, relay_stage) -> None:
    """Music Assistant as a Home Assistant add-on: the entry's URL is the ingress site, where the relay reads no
    auth message. Before 2.6.1 the owner's capture showed 'Ingress authentication failed'."""
    stage = relay_stage
    stage.relay.ingress = True
    stage.relay.song_start = stage.time.now()
    stage.relay.beats = beats_120(20)
    await stage.serve()
    found = await collect(hass, stage)
    assert found.status == "beats" and len(found.beats) == 20


async def test_a_token_the_ingress_site_refuses(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    stage.relay.ingress = True
    await stage.serve(token="expired")
    found = await collect(hass, stage)
    assert found.status == "auth"
    assert found.message == ("Music Assistant rejected Home Assistant's token for the MilkDrop Visualizer relay: "
                             "Ingress authentication failed.")
