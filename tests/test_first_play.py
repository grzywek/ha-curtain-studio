"""A song's first play: Music Assistant analyses it live, so its API has no BPM or energy curve yet, but the
MilkDrop Visualizer relay sends its beats a few seconds in. The owner tried 2.6.0 on a new song and saw only
"No show … has not analysed … yet" (2026-12-12): a first play must get a show from the live beats, and the
next play the full draft."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.autoshow import ACTION_PLUGIN_FIRST_PLAY, NO_BEATS_YET, AutoShows
from custom_components.curtain_studio.draft import LIVE_LABEL, RULES_LABEL, palette_colors
from custom_components.curtain_studio.milkdrop import collect_beats

from .conftest import HOME
from .ma_fakes import MA_PLAYER, set_ma_player, track
from .test_analysis import synth_energy
from .test_milkdrop import beats_120, relay_stage  # noqa: F401 - relay_stage is a fixture
from .test_runner import rig, run_out  # noqa: F401 - rig is a fixture

FALLBACK = {"type": "scene", "scene": 54}


def auto_shows(hass: HomeAssistant, stage) -> AutoShows:
    async def relay(hass_, player, *, time_source, wait_s: float = 4.0):
        return await collect_beats(hass_, player, time_source=time_source, session=stage.session, wait_s=min(wait_s, 5.0), quiet_s=0.2)

    return AutoShows(hass, stage.store, stage.manager, relay=relay)


async def wait_for(auto: AutoShows, stage, state: str) -> dict[str, Any]:
    """Wait in real time (the relay is a real socket, the analysis runs in an executor) for a status."""
    for _ in range(600):
        if auto.status.get(MA_PLAYER, {}).get("state") == state:
            break
        await asyncio.sleep(0.01)
        await stage.time.settle()
    status = auto.status.get(MA_PLAYER, {})
    assert status.get("state") == state, status
    return status


def peaks(stage, level: int, after: float) -> list[float]:
    return [p["start"] for p in stage.link.uploads() if p["kind"] == "packet" and p["brightness"] == level and p["start"] > after]


def on_grid(t: float, origin: float, step: float) -> float:
    """Distance from t to the nearest point of origin + k * step."""
    return abs(((t - origin) + step / 2) % step - step / 2)


async def test_a_first_play_gets_a_show_from_live_beats_and_the_next_play_the_full_draft(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    await stage.store.record_brightness_test(HOME, works=True, flicker=False)
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": FALLBACK}}})
    await stage.serve()
    auto = auto_shows(hass, stage)
    auto.start()
    try:
        # First play: the API has no analysis; the relay finds the beats only 8 s in.
        first = track(bpm=None)
        stage.mass.add(first, None)
        stage.mass.play(first)
        stage.relay.release = asyncio.Event()
        stage.relay.beats = beats_120(400, phase=0.27)
        t0 = stage.time.now()
        stage.relay.song_start = t0
        set_ma_player(hass, stage.time, first, position=0.0)

        status = await wait_for(auto, stage, "waiting_beats")
        assert status["line"] == "Waiting for beats (first play)…" and status["action"] is None
        await stage.time.advance(1)
        assert [c[2][0] for c in stage.link.commands if c[1] == "scene"] == [54]  # the fallback look meanwhile

        await stage.time.advance(7)
        stage.relay.release.set()
        status = await wait_for(auto, stage, "live")
        assert status["line"] == "Playing a show from live beats."
        assert status["label"] == LIVE_LABEL and status["beats"] == "milkdrop"
        (runner,) = stage.manager.runners.values()
        show = runner.show
        assert show["origin"]["label"] == LIVE_LABEL and show["analysis"]["beat_source"] == "milkdrop"
        cues = show["lanes"][0]["cues"]
        assert [round(c["t"], 2) for c in cues[:3]] == [0.0, 16.27, 32.27]  # a new look every 8 bars, on a downbeat
        assert cues[0]["look"]["params"]["color"] == "rose"  # the album palette's primary colour
        assert palette_colors({"primary": [200, 40, 90]}) == [("rose", [200, 40, 90])]

        started = stage.time.now()
        await stage.time.run_until(t0 + 30)
        downs = peaks(stage, 100, started + 2)
        beats = peaks(stage, 82, started + 2)  # 55 % rest + 60 % of the way up
        assert len(downs) >= 5 and len(beats) >= 15
        assert all(on_grid(t, t0 + 0.27, 2.0) < 0.01 for t in downs)  # on the relay's downbeats
        assert all(on_grid(t, t0 + 0.27, 0.5) < 0.01 for t in beats)  # on the relay's beats
        uploads = [u for u in stage.link.uploads() if u["kind"] == "upload" and u["start"] > started + 2]
        assert any(abs(u["end"] - (t0 + 16.27)) < 0.3 for u in uploads)  # the next look lands on its downbeat

        # Next play: Music Assistant has analysed the song by now.
        full = track()
        stage.mass.add(full, synth_energy(120.0, 0.27, 200.0))
        stage.mass.play(full)
        set_ma_player(hass, stage.time, None, state="idle")
        await stage.time.advance(1)
        assert stage.manager.runners == {}
        stage.relay.song_start = stage.time.now()
        set_ma_player(hass, stage.time, full, position=0.0)
        status = await wait_for(auto, stage, "draft")
        assert status["label"] == RULES_LABEL and status["beats"] == "milkdrop"
        assert status["line"] == "Playing a rule-based draft." and status["action"] is None
    finally:
        await auto.shutdown()


async def test_a_first_play_without_the_plugin_says_what_to_do(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": FALLBACK}}})
    await stage.serve(enabled=False)
    auto = auto_shows(hass, stage)
    auto.start()
    try:
        first = track(bpm=None)
        stage.mass.add(first, None)
        stage.mass.play(first)
        set_ma_player(hass, stage.time, first)
        status = await wait_for(auto, stage, "fallback")
        assert status["line"] == "Showing the fallback look."
        assert status["action"] == ACTION_PLUGIN_FIRST_PLAY
        assert status["details"][0] == "The MilkDrop Visualizer plugin is off in Music Assistant."
    finally:
        await auto.shutdown()


async def test_a_first_play_whose_beats_never_come(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME]}}})
    await stage.serve()
    auto = AutoShows(hass, stage.store, stage.manager, relay=lambda h, p, *, time_source, wait_s=4.0: collect_beats(
        h, p, time_source=time_source, session=stage.session, wait_s=0.3, quiet_s=0.2))
    auto.start()
    try:
        first = track(bpm=None)
        stage.mass.add(first, None)
        stage.mass.play(first)
        set_ma_player(hass, stage.time, first)
        status = await wait_for(auto, stage, "nothing")
        assert status["line"] == NO_BEATS_YET and status["action"] is None
        assert stage.manager.runners == {}
    finally:
        await auto.shutdown()


async def test_without_smart_fades_nothing_gets_analysed_and_the_status_says_so(hass: HomeAssistant, relay_stage) -> None:
    """Smart Fades is optional in Music Assistant 2.10 ("builtin": false) and the only analysis that stores beats."""
    from custom_components.curtain_studio.autoshow import ACTIONS, NOT_ANALYSING

    stage = relay_stage
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": FALLBACK}}})
    asked: list[str] = []

    async def relay(hass_, player, *, time_source, wait_s=4.0):
        asked.append(player)
        raise AssertionError("no beats to wait for without Smart Fades")

    for state, words in (("missing", "is not installed"), ("unavailable", "but not running")):
        stage.mass.smart_fades = state
        auto = AutoShows(hass, stage.store, stage.manager, relay=relay)
        auto.start()
        try:
            first = track(bpm=None, name=f"Song {state}")
            stage.mass.add(first, None)
            stage.mass.play(first)
            set_ma_player(hass, stage.time, first)
            status = await wait_for(auto, stage, "fallback")
            assert status["line"] == NOT_ANALYSING
            assert status["action"] == "Turn on Smart Fades in Music Assistant (Settings → Providers → Smart Fades) so songs get analysed."
            assert status["action"] == ACTIONS["no_smart_fades"] and words in status["details"][0]
        finally:
            await auto.shutdown()
            set_ma_player(hass, stage.time, None, state="idle")
            await stage.time.advance(1)
    assert asked == []


async def test_a_song_that_played_to_the_end_without_analysis_asks_for_a_capture(hass: HomeAssistant, relay_stage) -> None:
    """The owner's case (2026-12-12): Smart Fades on, the song played fully, and the next play still had no analysis."""
    from custom_components.curtain_studio.autoshow import ACTION_CAPTURE, PLAYED_NOT_ANALYSED

    stage = relay_stage
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": FALLBACK}}})
    await stage.serve()
    auto = AutoShows(hass, stage.store, stage.manager, relay=lambda h, p, *, time_source, wait_s=4.0: collect_beats(
        h, p, time_source=time_source, session=stage.session, wait_s=0.3, quiet_s=0.2))
    auto.start()
    try:
        song = track(bpm=None)  # 200 s long
        stage.mass.add(song, None)
        stage.mass.play(song)
        set_ma_player(hass, stage.time, song, position=0.0)
        status = await wait_for(auto, stage, "fallback")
        assert status["line"] == NO_BEATS_YET  # a first play: the next one should have the analysis
        await stage.time.advance(195)
        set_ma_player(hass, stage.time, None, state="idle")  # it played to the end
        await stage.time.advance(5)

        set_ma_player(hass, stage.time, song, position=0.0)  # played again, still not analysed
        for _ in range(300):
            if auto.status[MA_PLAYER].get("line") == PLAYED_NOT_ANALYSED:
                break
            await asyncio.sleep(0.01)
            await stage.time.settle()
        status = auto.status[MA_PLAYER]
        assert status["line"] == PLAYED_NOT_ANALYSED and status["action"] == ACTION_CAPTURE
        assert any("saw this song play to the end" in d for d in status["details"])
    finally:
        await auto.shutdown()


async def test_opening_starts_before_the_relay_and_keeps_moving_with_the_beats(hass: HomeAssistant, relay_stage) -> None:
    stage = relay_stage
    stage.engine.profile = "max"
    opening = {"type": "prelude", "style": "auto"}
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": opening}}})
    await stage.serve()
    auto = auto_shows(hass, stage)
    auto.start()
    try:
        first = track(bpm=None)
        stage.mass.add(first, None)
        stage.mass.play(first)
        stage.relay.release = asyncio.Event()
        stage.relay.beats = beats_120(400, phase=0.27)
        stage.relay.song_start = stage.time.now()
        set_ma_player(hass, stage.time, first, position=0.0)
        await wait_for(auto, stage, "waiting_beats")
        await stage.time.advance(2)
        (early,) = stage.manager.runners.values()
        initial = early.show["lanes"][0]["cues"][0]["look"]
        assert initial["type"] == "prelude" and initial["style"] != "auto"
        assert len(stage.link.uploads()) >= 2
        assert stage.link.uploads()[0]["end"] - stage.relay.song_start < 1
        stage.relay.release.set()
        await run_out(stage.time, wait_for(auto, stage, "live"))
        (live,) = stage.manager.runners.values()
        updated = live.show["lanes"][0]["cues"][0]["look"]
        assert updated["style"] == initial["style"] and len(updated["times"]) > 300
    finally:
        await auto.shutdown()
