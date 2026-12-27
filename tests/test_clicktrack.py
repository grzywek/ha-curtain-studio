"""The guided sync with a click track (owner feedback 2026-12-12: the curtain has its own unknown delay, so the
screen, not the curtain, is the reference): the track's beat times, its file, and the flow on a real runner."""

from __future__ import annotations

import io
import random
import wave
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.clicktrack import (
    BEATS_PER_BAR,
    CLICK_URL,
    FILE_NAME,
    RATE,
    SECONDS,
    ClickTrackView,
    beat_times,
    render_wav,
)
from custom_components.curtain_studio.ws_shows import (
    ws_calibration_fixture_offset,
    ws_calibration_taps,
    ws_click_answer,
    ws_click_fixture,
    ws_click_start,
    ws_click_state,
    ws_click_stop,
    ws_click_volume,
)

from .conftest import HOME
from .fakes import PLAYER, set_player
from .test_autoshow import call_ws
from .test_runner import rig, run_out  # noqa: F401 - rig is a fixture

INTERNAL = "http://192.0.2.5:8123"


def test_the_beats_are_every_half_second_after_three_seconds_of_silence() -> None:
    beats = beat_times()
    assert beats[0] == 3.0 and len(beats) == 354 and beats[-1] == 179.5  # three minutes: time for several devices
    assert all(abs(b - a - 0.5) < 1e-9 for a, b in zip(beats, beats[1:], strict=False))


def test_the_file_has_a_click_on_every_beat_and_silence_between() -> None:
    data = render_wav()
    with wave.open(io.BytesIO(data)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, RATE)
        assert wav.getnframes() == SECONDS * RATE
        samples = memoryview(wav.readframes(wav.getnframes())).cast("h")
    peaks = []
    for t in beat_times()[:8]:
        start = round(t * RATE)
        peaks.append(max(abs(s) for s in samples[start:start + int(0.04 * RATE)]))
        assert max(abs(s) for s in samples[start + int(0.1 * RATE):start + int(0.4 * RATE)]) == 0  # silence between
    assert max(abs(s) for s in samples[: round(beat_times()[0] * RATE)]) == 0  # nothing before the first click
    for k, peak in enumerate(peaks):
        if k % BEATS_PER_BAR == 0:
            assert peak > 25000  # beat 1: louder
        else:
            assert 9000 < peak < 16000
    assert len(data) < 8_500_000  # three minutes, mono, 22.05 kHz, 16-bit


async def test_the_file_is_served_without_a_login_and_nothing_else_is(hass: HomeAssistant, hass_client_no_auth, tmp_path) -> None:
    hass.config.config_dir = str(tmp_path)
    assert await async_setup_component(hass, "http", {})
    hass.http.register_view(ClickTrackView())
    client = await hass_client_no_auth()
    response = await client.get(f"{CLICK_URL}/{FILE_NAME}")
    assert response.status == 200 and response.headers["Content-Type"] == "audio/wav"
    assert len(await response.read()) == len(render_wav())
    assert (await client.get(f"{CLICK_URL}/secrets.yaml")).status == 404
    assert (await client.get(f"{CLICK_URL}/..%2Fsecrets.yaml")).status in (400, 404)  # Home Assistant refuses traversal itself


# ---------------------------------------------------------------- the flow
@pytest.fixture
async def clicks(hass: HomeAssistant, rig, tmp_path):
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_update(internal_url=INTERNAL)
    calls: list[tuple[str, dict[str, Any]]] = []

    async def record(call: ServiceCall) -> None:
        calls.append((call.service, dict(call.data)))

    for service in ("play_media", "media_stop", "volume_mute", "volume_set"):
        hass.services.async_register("media_player", service, record)
    rig.calls = calls
    yield rig
    await run_out(rig.time, rig.manager.shutdown())


async def test_the_click_track_flow(hass: HomeAssistant, clicks) -> None:
    rig = clicks
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    set_player(hass, rig.time, state="idle", position=None, volume=0.0)
    cache = Path(hass.config.path(".cache", "curtain_studio"))
    cache.mkdir(parents=True)
    (cache / "click-120bpm-60s.wav").write_bytes(b"RIFF")  # the click track of an earlier version
    kind, result = await call_ws(hass, rig, ws_click_start, media_player=PLAYER)
    assert kind == "result", result
    url = f"{INTERNAL}{CLICK_URL}/{FILE_NAME}"
    assert result["url"] == url and result["first_beat"] == 3.0
    # Owner, 2026-12-12: the A26 played the click track at volume 0 and nothing was heard. The page says so.
    assert (result["player_state"], result["volume"], result["muted"]) == ("idle", 0, False)
    assert [f.name for f in cache.iterdir()] == [FILE_NAME]  # the old one is gone
    assert rig.calls == [("play_media", {"entity_id": PLAYER, "media_content_id": url, "media_content_type": "music"})]
    with wave.open(str(Path(hass.config.path(".cache", "curtain_studio")) / FILE_NAME)) as written:
        assert written.getnframes() == SECONDS * RATE  # generated once, in the cache folder

    # The player starts the click track.
    set_player(hass, rig.time, position=0.0, content_id=url, title=FILE_NAME, artist="", duration=SECONDS)
    t0 = rig.time.now()
    await rig.time.advance(3)
    kind, state = await call_ws(hass, rig, ws_click_state, media_player=PLAYER)
    assert state["playing"] and state["position"] == pytest.approx(3.0, abs=0.01)
    assert state["offset_ms"] == 0 and state["bpm"] == 120 and state["first_beat"] == 3.0
    assert (state["player_state"], state["volume"]) == ("playing", 30)

    # Step 1: the speaker plays 1.2 s after the player's position, more than two beats. The owner taps 0.2 s after
    # hearing the first click, then on every click.
    session = rig.manager.clicks[PLAYER]
    kind, few = await call_ws(hass, rig, ws_calibration_taps, media_player=PLAYER, taps=[session.clock.mono_at(b) for b in beat_times()[4:7]])
    assert kind == "result" and not few["ok"] and few["more"] and "3 of 6 taps" in few["message"], few
    assert rig.store.player_offset(PLAYER) == 0
    rng = random.Random(4)
    clicks = beat_times()
    taps = [session.clock.mono_at(clicks[0]) + 1.2 + 0.2] + [session.clock.mono_at(b) + 1.2 + rng.gauss(0, 0.012) for b in clicks[1:20]]
    kind, tapped = await call_ws(hass, rig, ws_calibration_taps, media_player=PLAYER, taps=taps)
    assert kind == "result" and tapped["ok"] and tapped["beat_source"] == "click", tapped
    assert 1170 <= tapped["offset_ms"] <= 1230 and tapped["coarse_ms"] == pytest.approx(1200, abs=2)
    assert rig.store.player_offset(PLAYER) == pytest.approx(tapped["offset_ms"] / 1000)

    # Step 2: the curtain flashes on the clicks with the screen; its own reaction time moves.
    kind, started = await call_ws(hass, rig, ws_click_fixture, media_player=PLAYER, fixture=HOME)
    assert kind == "result", started
    (runner,) = rig.manager.runners.values()
    assert runner.show["analysis"]["beat_source"] == "click" and runner.show["analysis"]["beats"][:2] == [3.0, 3.5]
    assert runner.player_offset == pytest.approx(tapped["offset_ms"] / 1000)
    assert started["offsets"] == {HOME: 0}
    for _ in range(2):
        kind, moved = await call_ws(hass, rig, ws_calibration_fixture_offset, fixture=HOME.lower(), step_ms=10)
    assert moved == {"fixture": HOME, "offset_ms": 20}
    curtain = runner.workers[0]
    assert curtain.fixture.offset == pytest.approx(0.02)  # the curtain's own offset, not the speaker's
    assert rig.store.player_offset(PLAYER) == pytest.approx(tapped["offset_ms"] / 1000)
    await rig.time.run_until(t0 + 14)
    peaks = [p["start"] for p in rig.link.uploads() if p["kind"] == "packet" and p["brightness"] == 100]
    bars = [session.clock.mono_at(b) + rig.store.player_offset(PLAYER) for b in beat_times()[::BEATS_PER_BAR]]
    assert len(peaks) >= 3 and all(min(abs(p + 0.02 - h) for h in bars) < 0.012 for p in peaks[-3:])  # 20 ms early
    assert all(b - a == pytest.approx(2.0, abs=0.012) for a, b in zip(peaks[-3:], peaks[-2:]))  # once a bar only

    # Which lit up first? The curtain was seen after the screen: its commands go out earlier, then the answer flips.
    kind, first = await call_ws(hass, rig, ws_click_answer, media_player=PLAYER, fixture=HOME, answer="screen_first")
    assert kind == "result" and first == {"fixture": HOME, "offset_ms": 180, "step_ms": 160, "done": False, "answers": 1}
    assert curtain.fixture.offset == pytest.approx(0.18)  # the flashing curtain follows at once
    kind, second = await call_ws(hass, rig, ws_click_answer, media_player=PLAYER, fixture=HOME, answer="device_first")
    assert second["offset_ms"] == 100 and second["step_ms"] == 80
    kind, last = await call_ws(hass, rig, ws_click_answer, media_player=PLAYER, fixture=HOME, answer="together")
    assert last["done"] and last["offset_ms"] == 100 and rig.store.fixture_settings(HOME)["offset_ms"] == 100
    kind, again = await call_ws(hass, rig, ws_click_answer, media_player=PLAYER, fixture=HOME, answer="together")
    assert kind == "error" and "Flash with the box" in again

    kind, stopped = await call_ws(hass, rig, ws_click_stop, media_player=PLAYER)
    assert stopped == {"stopped": 1, "click_track": True}
    assert rig.calls[-1] == ("media_stop", {"entity_id": PLAYER})
    assert rig.manager.clicks == {} and rig.manager.runners == {}


async def test_no_url_for_music_assistant(hass: HomeAssistant, rig, tmp_path) -> None:
    hass.config.config_dir = str(tmp_path)
    set_player(hass, rig.time, state="idle", position=None)
    kind, message = await call_ws(hass, rig, ws_click_start, media_player=PLAYER)
    assert kind == "error" and "no URL that Music Assistant can reach" in message


async def test_the_click_track_unmutes_a_muted_speaker(hass: HomeAssistant, clicks) -> None:
    """Owner, 2026-12-13: the page said "A26 is muted. Unmute it to hear the clicks." Curtain Studio unmutes it itself."""
    rig = clicks
    set_player(hass, rig.time, state="idle", position=None, volume=0.06, muted=True)
    kind, result = await call_ws(hass, rig, ws_click_start, media_player=PLAYER)
    assert kind == "result", result
    assert rig.calls[0] == ("volume_mute", {"entity_id": PLAYER, "is_volume_muted": False})
    assert rig.calls[1][0] == "play_media"  # unmuted before the first click
    assert result["unmuted"] and result["unmute_error"] is None


async def test_a_speaker_that_will_not_unmute_still_plays_and_the_page_says_why(hass: HomeAssistant, clicks) -> None:
    rig = clicks

    async def refuse(call: ServiceCall) -> None:
        raise HomeAssistantError("Entity does not support this service.")

    hass.services.async_register("media_player", "volume_mute", refuse)
    set_player(hass, rig.time, state="idle", position=None, muted=True)
    kind, result = await call_ws(hass, rig, ws_click_start, media_player=PLAYER)
    assert kind == "result", result
    assert [c[0] for c in rig.calls] == ["play_media"]
    assert not result["unmuted"] and result["unmute_error"] == "Entity does not support this service."
    assert result["muted"]  # the page shows the warning with the reason


async def test_the_volume_slider_sets_the_volume_and_unmutes(hass: HomeAssistant, clicks) -> None:
    """The sync section's Volume slider: the owner sets the speaker's volume without leaving the page."""
    rig = clicks
    set_player(hass, rig.time, state="idle", position=None, volume=0.06, muted=True)
    kind, result = await call_ws(hass, rig, ws_click_volume, media_player=PLAYER, volume=40)
    assert kind == "result" and result == {"volume": 40, "unmuted": True}
    assert rig.calls == [
        ("volume_mute", {"entity_id": PLAYER, "is_volume_muted": False}),
        ("volume_set", {"entity_id": PLAYER, "volume_level": 0.4}),
    ]
    set_player(hass, rig.time, state="idle", position=None, volume=0.4, muted=False)
    kind, result = await call_ws(hass, rig, ws_click_volume, media_player=PLAYER, volume=25)
    assert result == {"volume": 25, "unmuted": False} and rig.calls[-1] == ("volume_set", {"entity_id": PLAYER, "volume_level": 0.25})

    async def refuse(call: ServiceCall) -> None:
        raise HomeAssistantError("Player is unavailable")

    hass.services.async_register("media_player", "volume_set", refuse)
    kind, message = await call_ws(hass, rig, ws_click_volume, media_player=PLAYER, volume=30)
    assert kind == "error" and message == f"{PLAYER} did not change its volume: Player is unavailable"
    kind, message = await call_ws(hass, rig, ws_click_volume, media_player="media_player.nothing", volume=30)
    assert kind == "error" and "does not exist" in message
