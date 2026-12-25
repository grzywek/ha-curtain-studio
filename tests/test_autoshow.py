"""Auto shows (autoshow.py) and calibration, on a real CurtainEngine with a fake link, fake lights and a fake
Music Assistant shaped like 2.10.16, on a virtual clock.

The plan's phase 3 check: a song played through Music Assistant gets a drafted show on the curtain."""

from __future__ import annotations

import asyncio
import functools
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.draft import FALLBACK_LABEL, RULES_LABEL
from custom_components.curtain_studio.ws_shows import ws_calibration_offset, ws_calibration_start, ws_music_capture

from .conftest import HOME
from .ma_fakes import MA_PLAYER, FakeMass, add_music_assistant, set_ma_player, track, unload_music_assistant
from .test_analysis import synth_energy
from .test_runner import CABINET, rig, run_out  # noqa: F401 - rig is a fixture

SECTIONS = [(0.0, 0.35), (40.23, 1.0), (100.23, 0.4), (140.23, 1.0)]
OTHER = {"item_id": "413", "name": "Paper Satellites", "artist": "Nobody Real"}


@functools.cache
def curve() -> tuple[float, ...]:
    return tuple(synth_energy(120.0, 0.23, 200.0, sections=SECTIONS))


@pytest.fixture
async def stage(hass: HomeAssistant, rig):
    """The rig plus Music Assistant and auto shows on the A26 for the home curtain and the cabinet light."""
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    auto = AutoShows(hass, rig.store, rig.manager)
    rig.hass_auto = auto
    rig.mass = mass
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    await rig.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME, CABINET]}}})
    auto.start()
    yield rig
    await auto.shutdown()
    await run_out(rig.time, rig.manager.shutdown())
    unload_music_assistant(hass, entry)


def song(**kwargs: Any) -> dict[str, Any]:
    return track(**kwargs)


async def start_song(hass: HomeAssistant, stage, t: dict[str, Any], *, analysed: bool = True, position: float = 0.0) -> float:
    """The A26 starts `t`; returns the virtual time of song position 0."""
    stage.mass.add(t, list(curve()) if analysed else None)
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t, position=position)
    return stage.time.now() - position


async def settle(hass: HomeAssistant, stage, player: str = MA_PLAYER) -> dict[str, Any]:
    """Wait (in real time: the analysis runs in an executor) until the auto show has decided."""
    for _ in range(500):
        status = stage.hass_auto.status.get(player, {})
        if status.get("state") not in (None, "idle", "preparing"):
            break
        await asyncio.sleep(0.01)
        await stage.time.settle()
    await stage.time.advance(0.05)
    return stage.hass_auto.status[player]


def uploads(stage) -> list[dict[str, Any]]:
    return [u for u in stage.link.uploads() if u["kind"] == "upload"]


def packets(stage) -> list[dict[str, Any]]:
    return [u for u in stage.link.uploads() if u["kind"] == "packet"]


# ------------------------------------------------------------------- drafts
async def test_a_song_played_through_music_assistant_gets_a_drafted_show(hass: HomeAssistant, stage) -> None:
    t0 = await start_song(hass, stage, song())
    status = await settle(hass, stage)
    assert status["state"] == "draft" and status["label"] == RULES_LABEL
    assert status["show"] == "The Fake Lanterns – Neon Harbour"
    assert status["beats"] == "fitted" and "no Music Assistant token" in status["beats_message"]
    runner = next(iter(stage.manager.runners.values()))
    assert runner.trigger == "auto" and runner.show["origin"]["kind"] == "rules"
    assert stage.engine.status["origin"] == "show"
    await stage.time.run_until(t0 + 60)
    ups = uploads(stage)
    assert len(ups) >= 2  # the quiet opening look, then the loud section's look before its bar
    loud = runner.show["lanes"][0]["cues"][1]["t"]
    assert ups[1]["end"] - t0 <= loud + 0.05
    peaks = [p for p in packets(stage) if p["brightness"] == 100 and p["start"] - t0 > loud]
    assert len(peaks) >= 10  # beat pulses in the loud section
    light_cues = [c for c in stage.lights.of(CABINET) if c[1] == "turn_on" and "color_name" in c[2]]
    assert len(light_cues) >= 2


async def test_a_saved_show_for_the_song_wins(hass: HomeAssistant, stage) -> None:
    saved = await stage.store.save_show({
        "name": "My harbour show",
        "song": {"title": "Neon Harbour", "artist": "The Fake Lanterns"},
        "lanes": [{"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "scene", "scene": 18}}]}],
    })
    await start_song(hass, stage, song())
    status = await settle(hass, stage)
    assert status["state"] == "show" and status["show"] == "My harbour show"
    runner = next(iter(stage.manager.runners.values()))
    assert runner.show["id"] == saved["id"]
    assert stage.mass.commands("audio_analysis/wave_form") == []  # no draft was needed


async def test_a_song_not_analysed_yet_gets_the_fallback_look(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": {"type": "scene", "scene": 54}}}})
    await start_song(hass, stage, song(bpm=None), analysed=False)
    status = await settle(hass, stage)
    assert status["state"] == "fallback" and status["label"] == FALLBACK_LABEL
    assert status["line"] == "Showing the fallback look."
    assert any("has not analysed" in d and "first time it plays" in d for d in status["details"])
    assert any("no Music Assistant token" in d for d in status["details"])  # no relay beats either
    await stage.time.advance(1)
    assert [c[2][0] for c in stage.link.commands if c[1] == "scene"] == [54]
    assert stage.lights.of(CABINET) == []  # the fallback shows on curtains only


async def test_without_a_fallback_nothing_happens_and_the_reason_is_shown(hass: HomeAssistant, stage) -> None:
    await start_song(hass, stage, song(bpm=None), analysed=False)
    status = await settle(hass, stage)
    assert status["state"] == "nothing" and status["line"] == "No show for this song."
    assert any("has not analysed" in d for d in status["details"])
    assert stage.manager.runners == {}


async def test_drafts_can_be_turned_off(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"draft": False}}})
    await start_song(hass, stage, song())
    status = await settle(hass, stage)
    assert status["state"] == "nothing" and status["message"] == "Drafts are off for this player."
    assert stage.mass.calls == []


# ---------------------------------------------------------- the song changes
async def test_the_next_song_replaces_the_show_and_a_stop_ends_it(hass: HomeAssistant, stage) -> None:
    await start_song(hass, stage, song())
    await settle(hass, stage)
    first = next(iter(stage.manager.runners.values()))
    await stage.time.advance(5)
    await start_song(hass, stage, song(item_id=OTHER["item_id"], name=OTHER["name"], artist=OTHER["artist"]))
    status = await settle(hass, stage)
    for _ in range(50):
        if stage.hass_auto.status[MA_PLAYER]["show"] == "Nobody Real – Paper Satellites":
            break
        await asyncio.sleep(0.01)
        status = await settle(hass, stage)
    assert status["show"] == "Nobody Real – Paper Satellites"
    assert first.state == "ended" and first.reason in ("the song changed", "The Fake Lanterns – Neon Harbour started", "Nobody Real – Paper Satellites started")
    second = next(iter(stage.manager.runners.values()))
    assert second is not first
    await stage.time.advance(3)
    set_ma_player(hass, stage.time, None, state="idle")
    await stage.time.advance(1)
    assert stage.manager.runners == {}
    assert second.reason == "the player stopped"
    assert stage.hass_auto.status[MA_PLAYER]["state"] == "idle"
    assert ("turn_on", {"entity_id": f"scene.curtain_studio_show_{second.id}"}) in stage.scenes.calls  # the light went back


async def test_pausing_keeps_the_show(hass: HomeAssistant, stage) -> None:
    await start_song(hass, stage, song())
    await settle(hass, stage)
    runner = next(iter(stage.manager.runners.values()))
    await stage.time.advance(5)
    t = song()
    set_ma_player(hass, stage.time, t, state="paused", position=5)
    await stage.time.advance(2)
    set_ma_player(hass, stage.time, t, state="playing", position=5)
    await stage.time.advance(2)
    assert next(iter(stage.manager.runners.values())) is runner and runner.state == "playing"
    assert len([c for c in stage.mass.calls if c[0] == "music/tracks/get"]) == 1  # no second draft


async def test_a_show_started_by_hand_stays(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    saved = await stage.store.save_show({
        "name": "Hand show", "song": {"title": "Neon Harbour"},
        "lanes": [{"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "scene", "scene": 18}}]}],
    })
    await start_song(hass, stage, song())
    await stage.time.advance(0.5)
    await stage.manager.play(saved["id"], MA_PLAYER, start="follow")
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True}}})  # auto shows turn on mid-song
    status = await settle(hass, stage)
    assert status["state"] == "show" and status["message"] == "A show is already playing for this song."
    assert [r.trigger for r in stage.manager.runners.values()] == ["service"]


async def test_auto_shows_off_does_nothing(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    await start_song(hass, stage, song())
    await stage.time.advance(1)
    assert MA_PLAYER not in stage.hass_auto.status
    assert stage.manager.runners == {} and stage.mass.calls == []


# --------------------------------------------------------------- calibration
async def call_ws(hass: HomeAssistant, stage, handler, **msg: Any) -> tuple[str, Any]:
    connection = MagicMock()
    handler(hass, connection, {"id": 1, **msg})
    for _ in range(500):
        if connection.send_result.called or connection.send_error.called:
            break
        await asyncio.sleep(0.01)
        await stage.time.settle()
    if connection.send_error.called:
        return "error", connection.send_error.call_args.args[2]
    return "result", connection.send_result.call_args.args[1]


async def test_calibration_flashes_on_the_beats_and_follows_the_nudged_delay(hass: HomeAssistant, stage) -> None:
    """Every pulse within 20 ms of its beat, for the whole run.

    Regression (2026-12-12, found by this test): the curtain lane counted its packet budget from the
    end of each write, so at a full budget (two packets a beat at 120 BPM and 4/s) each pulse started
    16 ms later than the one before, until the runner skipped one as stale."""
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    t0 = await start_song(hass, stage, song())
    kind, result = await call_ws(hass, stage, ws_calibration_start, media_player=MA_PLAYER, fixtures=[HOME])
    assert kind == "result", result
    assert result["bpm"] == pytest.approx(120.0, abs=0.05) and result["offset_ms"] == 0
    runner = next(iter(stage.manager.runners.values()))
    assert runner.trigger == "calibration" and runner.show["origin"]["kind"] == "calibration"
    phase = runner.show["analysis"]["phase"]

    def peak_phases(after: float) -> list[float]:
        out = []
        for p in packets(stage):
            if p["brightness"] == 100 and p["start"] > after:
                d = (p["start"] - t0 - phase) % 0.5
                out.append(d if d < 0.25 else d - 0.5)
        return out

    await stage.time.run_until(t0 + 10)
    before = peak_phases(t0 + 2)
    assert len(before) >= 14 and max(abs(d) for d in before) < 0.02  # on every fitted beat

    for _ in range(5):
        kind, result = await call_ws(hass, stage, ws_calibration_offset, media_player=MA_PLAYER, step_ms=10)
    assert result == {"media_player": MA_PLAYER, "offset_ms": 50}
    assert stage.store.player_offset(MA_PLAYER) == 0.05 and runner.player_offset == 0.05
    nudged = stage.time.now()
    await stage.time.run_until(t0 + 20)
    after = peak_phases(nudged + 1)
    assert len(after) >= 14 and all(0.035 < d < 0.07 for d in after)  # 50 ms later, as the speaker plays later


async def test_calibration_needs_an_analysed_song(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    await start_song(hass, stage, song(bpm=None), analysed=False)
    kind, message = await call_ws(hass, stage, ws_calibration_start, media_player=MA_PLAYER)
    assert kind == "error" and "has not analysed" in message


async def test_the_capture_command(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    await start_song(hass, stage, song())
    kind, result = await call_ws(hass, stage, ws_music_capture, media_player=MA_PLAYER, sample_s=0, redact_lyrics=True)
    assert kind == "result", result
    assert result["track"]["bpm"] == 120.0 and result["lyrics_redacted"] is True


async def test_opening_preserves_the_lights_and_gets_the_fitted_beats(hass: HomeAssistant, stage) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": {"type": "prelude", "style": "highway"}}}})
    await start_song(hass, stage, song())
    assert (await run_out(stage.time, settle(hass, stage)))["state"] == "draft"
    (runner,) = stage.manager.runners.values()
    lanes = {lane["kind"]: lane for lane in runner.show["lanes"]}
    assert len(lanes["light"]["cues"]) >= 2
    lane = lanes["curtain"]
    (cue,) = lane["cues"]
    assert cue["look"]["style"] == "highway" and len(cue["look"]["times"]) > 300
    assert not lane["brightness"] and not lane["accents"]
