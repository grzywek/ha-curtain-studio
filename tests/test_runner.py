"""Shows played on a real CurtainEngine (fake link) and fake lights, on a virtual clock.

Covers the plan's phase 2 checks: sync, seek, pause, lead time, budget, strobe cap
and light restore, plus late-cue reports and the brightness rule."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.curtain_studio import _register_services
from custom_components.curtain_studio.budget import FULL_MESSAGES, UploadModel, margin
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.runner import ShowManager
from custom_components.curtain_studio.scheduler import Scheduler
from custom_components.curtain_studio.showmodel import ShowStore

from .conftest import HOME
from .fakes import PLAYER, SONG, FakeLights, FakeLink, FakeScenes, FakeTime, picture, set_player

CABINET = "light.cabinet"


async def run_out(time: FakeTime, coro: Any) -> Any:
    """Await `coro` while moving virtual time, for work that sleeps on it."""
    task = asyncio.ensure_future(coro)
    while not task.done():
        await time.advance(0.25)
    return task.result()


@pytest.fixture
async def rig(hass: HomeAssistant, hass_storage):
    time = FakeTime()
    data = hass.data.setdefault(DOMAIN, {})
    link = FakeLink(time, HOME)
    engine = CurtainEngine(hass, link, "Home curtain")
    engine.time = time
    engine.profile = "fast"
    data.setdefault("engines", {})[HOME] = engine
    lights = FakeLights(hass, time)
    lights.add(CABINET, ["hs"], brightness=128)
    scenes = FakeScenes(hass)
    store = ShowStore(hass)
    manager = ShowManager(hass, store, time)
    data["shows"], data["show_manager"] = store, manager
    rig = SimpleNamespace(time=time, link=link, engine=engine, lights=lights, scenes=scenes, store=store, manager=manager)
    yield rig
    await run_out(time, manager.shutdown())
    await run_out(time, engine.stop())


async def save(rig, *lanes: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return await rig.store.save_show({"name": "Test show", "song": dict(SONG), "lanes": list(lanes), **extra})


async def follow(hass: HomeAssistant, rig, show: dict[str, Any], position: float = 0.0):
    """Start following the song at `position`; returns (runner, mono time of song time 0)."""
    set_player(hass, rig.time, position=position)
    await rig.manager.play(show["id"], PLAYER, start="follow")
    runner = next(iter(rig.manager.runners.values()))
    return runner, rig.time.now() - position


def uploads(rig) -> list[dict[str, Any]]:
    return [u for u in rig.link.uploads() if u["kind"] == "upload"]


def packets(rig) -> list[dict[str, Any]]:
    return [u for u in rig.link.uploads() if u["kind"] == "packet"]


# ------------------------------------------------------------------ lead time
async def test_a_picture_is_uploaded_early_and_lands_on_its_cue(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}, {"t": 10, "look": picture(90)}]})
    runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(12)
    first, second = uploads(rig)
    assert first["start"] == pytest.approx(t0)  # the opening look goes up at once
    est = UploadModel.prior(FULL_MESSAGES, False, "fast")
    assert second["messages"] == FULL_MESSAGES
    assert second["start"] - t0 == pytest.approx(10 - est - margin(est), abs=0.02)
    assert 10 - margin(est) - 0.1 <= second["end"] - t0 <= 10.0  # visible just before its moment, never after
    assert runner.late == []


async def test_measured_uploads_move_the_start_earlier(hass: HomeAssistant, rig) -> None:
    """A slow link makes the first upload take longer; the next one starts earlier and still lands on time."""
    rig.link.write_s = 0.05
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}, {"t": 10, "look": picture(90)}]})
    runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(12)
    assert rig.engine.upload_model.factor > 1.2
    _first, second = uploads(rig)
    est = UploadModel.prior(FULL_MESSAGES, False, "fast")
    assert second["start"] - t0 < 10 - est - margin(est) - 0.2
    assert second["end"] - t0 <= 10.0
    assert runner.late == []


async def test_a_cue_that_cannot_be_ready_is_reported_with_the_reason(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [
        {"t": 0, "look": picture(30)}, {"t": 10, "look": picture(90)}, {"t": 10.5, "look": picture(150)},
    ]})
    runner, _t0 = await follow(hass, rig, show)
    await rig.time.advance(14)
    assert len(uploads(rig)) == 3
    assert [e["t"] for e in runner.late] == [10.5]
    assert "needs 1.5 s, the gap is 0.5 s" in runner.late[0]["message"]
    assert runner.late[0]["late_s"] > 0.5


async def test_the_whole_show_is_one_engine_job(hass: HomeAssistant, rig) -> None:
    serial = rig.engine.job_serial
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [
        {"t": 0, "look": picture(30)}, {"t": 5, "look": {"type": "scene", "scene": 18}}, {"t": 10, "look": picture(90)},
    ]})
    await follow(hass, rig, show)
    await rig.time.advance(12)
    assert rig.engine.job_serial == serial + 1
    assert rig.engine.status["job"] == "show Test show" and rig.engine.status["origin"] == "show"
    scene = [c for c in rig.link.commands if c[1] == "scene"]
    assert len(scene) == 1 and 4.7 < scene[0][0] - (rig.time.now() - 12) < 5.0  # a native look lands on time too


async def test_the_schedule_waits_for_a_running_show(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}]})
    await follow(hass, rig, show)
    await rig.time.advance(1)
    scheduler = Scheduler(hass)
    hass.data[DOMAIN]["scheduler"] = scheduler
    # Saving applies the rules at once: the rule's window is now.
    await scheduler.save({"enabled": True, "rules": [{"name": "All day", "days": list(range(7)), "start": "00:00", "end": "24:00",
                                                      "action": {"type": "scene", "scene": 5}}]})
    assert rig.engine.status["origin"] == "show" and rig.engine.running
    await run_out(rig.time, rig.manager.stop())
    await run_out(rig.time, scheduler.tick())
    assert [c[2][0] for c in rig.link.commands if c[1] == "scene"] == [5]


# ----------------------------------------------------------------- seek, pause
async def test_a_seek_puts_up_the_look_at_the_new_position(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [
        {"t": 0, "look": picture(30)}, {"t": 20, "look": picture(90)}, {"t": 40, "look": picture(150)},
    ]})
    runner, _t0 = await follow(hass, rig, show)
    await rig.time.advance(5)
    seek_at = rig.time.now()
    set_player(hass, rig.time, position=25.0)
    await rig.time.advance(3)
    second = uploads(rig)[1]
    assert second["start"] == pytest.approx(seek_at, abs=0.01)
    assert rig.engine.last_frame == picture(90)["frame"]
    assert runner.late == []  # a seek is not a late cue


async def test_a_jump_back_does_not_freeze_a_moving_look(hass: HomeAssistant, rig) -> None:
    """The next picture was due at 30 s of the song. After a jump back to 5 s, the look stood still for 25 seconds."""
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "effect", "effect": "plasma"}}]})
    await follow(hass, rig, show)
    await rig.time.advance(30)
    set_player(hass, rig.time, position=5.0)
    await rig.time.advance(1)
    before = len(uploads(rig))
    await rig.time.advance(8)
    assert len(uploads(rig)) > before + 2


async def test_pause_holds_the_show_and_resume_continues(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 5, "look": {"type": "light", "brightness": 80}}]})
    await follow(hass, rig, show)
    await rig.time.advance(3)
    set_player(hass, rig.time, "paused", position=3.0)
    await rig.time.advance(10)
    assert rig.lights.of(CABINET) == []
    resumed = rig.time.now()
    set_player(hass, rig.time, "playing", position=3.0)
    await rig.time.advance(1.9)
    assert rig.lights.of(CABINET) == []
    await rig.time.advance(0.3)
    (at, service, data), = rig.lights.of(CABINET)
    assert at == pytest.approx(resumed + 2.0, abs=0.01) and service == "turn_on" and data["brightness_pct"] == 80


async def test_the_lights_stop_when_only_the_speaker_of_a_group_says_that_it_is_paused(hass: HomeAssistant, rig) -> None:
    """Incident 2027-01-01: the music was paused in the Spotify app, its group said "playing" for two more minutes, and the lights blinked in silence."""
    speaker = "media_player.its_speaker"

    def group(state: str, at: float) -> None:
        set_player(hass, rig.time, position=at)
        now = hass.states.get(PLAYER)
        hass.states.async_set(PLAYER, "playing", {**now.attributes, "mass_player_type": "group", "group_members": [speaker]})
        hass.states.async_set(speaker, state)

    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "effect", "effect": "plasma"}}]})
    runner, _t0 = await follow(hass, rig, show)
    group("playing", 0.0)
    await rig.time.advance(20)
    hass.states.async_set(speaker, "paused")
    await rig.time.advance(3)
    before = len(uploads(rig))
    assert before and runner.state == "paused"
    await rig.time.advance(60)
    assert len(uploads(rig)) == before
    hass.states.async_set(speaker, "playing")
    await rig.time.advance(10)
    assert runner.state == "playing" and len(uploads(rig)) > before + 2


async def test_offsets_shift_every_fixture(hass: HomeAssistant, rig) -> None:
    """Speaker delay 200 ms (later), light reaction 100 ms (earlier): the command goes at 5.1 s."""
    await rig.store.save_settings({"players": {PLAYER: {"offset_ms": 200}}, "fixtures": {CABINET: {"offset_ms": 100}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 5, "look": {"type": "light"}}]})
    _runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(6)
    (at, _service, _data), = rig.lights.of(CABINET)
    assert at - t0 == pytest.approx(5.1, abs=0.01)


async def test_the_player_running_slightly_ahead_does_not_jolt_the_show(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 5, "look": {"type": "light"}}]})
    _runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(2)
    set_player(hass, rig.time, position=2.06)  # 60 ms ahead: glided, not a seek
    await rig.time.advance(4)
    (at, _service, _data), = rig.lights.of(CABINET)
    assert at - t0 == pytest.approx(5 - 0.06, abs=0.01)


# --------------------------------------------------------------- light limits
async def test_the_strobe_cap_holds_at_runtime(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 20}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 0, "look": {"type": "off"}}],
                            "accents": [{"start": 2, "end": 6, "pattern": "strobe", "rate": 10}]})
    _runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(7)
    flashes = [at - t0 for at, service, data in rig.lights.of(CABINET) if service == "turn_on"]
    assert flashes
    for start in [2 + i * 0.1 for i in range(30)]:
        assert sum(1 for t in flashes if start <= t < start + 1) <= 3


async def test_a_raised_strobe_cap_is_honoured(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 20, "strobe_max_hz": 5, "strobe_warning_accepted": True}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 0, "look": {"type": "off"}}],
                            "accents": [{"start": 2, "end": 6, "pattern": "strobe", "rate": 10}]})
    _runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(7)
    flashes = [at - t0 for at, service, _data in rig.lights.of(CABINET) if service == "turn_on"]
    assert sum(1 for t in flashes if 3 <= t < 4) == 5


async def test_a_light_never_gets_more_than_its_budget(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 2}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 0, "look": {"type": "light", "brightness": 50}}],
                            "accents": [{"start": 1, "end": 6, "pattern": "beat"}]},
                      analysis={"source": "tap", "bpm": 240.0, "phase": 0.0})
    _runner, _t0 = await follow(hass, rig, show)
    await rig.time.advance(8)
    times = [at for at, _service, _data in rig.lights.of(CABINET)]
    assert len(times) > 4
    assert all(b - a >= 0.5 - 1e-6 for a, b in zip(times, times[1:], strict=False))


async def test_the_budget_holds_when_a_seek_lands_just_before_a_cue(hass: HomeAssistant, rig) -> None:
    """After a seek the light gets its look at once; a cue 0.1 s later must still wait its turn."""
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 2}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [
        {"t": 0, "look": {"type": "light", "brightness": 50}}, {"t": 5, "look": {"type": "light", "brightness": 80}},
    ]})
    runner, _t0 = await follow(hass, rig, show)
    await rig.time.advance(1)
    set_player(hass, rig.time, position=4.9)
    await rig.time.advance(2)
    times = [at for at, _service, _data in rig.lights.of(CABINET)]
    assert len(times) == 3
    assert times[2] - times[1] >= 0.5 - 1e-6
    assert [e["t"] for e in runner.late] == [5]  # held back by the budget, so reported


async def test_a_relay_light_gets_cues_but_no_accents(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"relay": True}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET],
                            "cues": [{"t": 0, "look": {"type": "light"}}, {"t": 4, "look": {"type": "off"}}],
                            # A strobe would flash even an on/off light; a relay must not get it.
                            "accents": [{"start": 1, "end": 3, "pattern": "beat"}, {"start": 1, "end": 3, "pattern": "strobe", "rate": 1}]},
                      analysis={"source": "tap", "bpm": 120.0, "phase": 0.0})
    await follow(hass, rig, show)
    await rig.time.advance(6)
    assert [(service, data) for _at, service, data in rig.lights.of(CABINET)] == [("turn_on", {}), ("turn_off", {})]


async def test_a_refused_light_command_is_reported_and_the_lane_goes_on(hass: HomeAssistant, rig) -> None:
    calls = 0
    real = hass.services._services["light"]["turn_on"].job.target  # noqa: SLF001

    async def flaky(call: ServiceCall) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise HomeAssistantError("the Zigbee mesh did not answer")
        await real(call)

    hass.services.async_register("light", "turn_on", flaky)
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [
        {"t": 1, "look": {"type": "light", "brightness": 40}}, {"t": 3, "look": {"type": "light", "brightness": 90}},
    ]})
    runner, _t0 = await follow(hass, rig, show)
    await rig.time.advance(4)
    assert any("the Zigbee mesh did not answer" in e for e in runner.errors)
    assert [data["brightness_pct"] for _at, _service, data in rig.lights.of(CABINET)] == [90]


# -------------------------------------------------------------------- restore
@pytest.mark.parametrize("how", ["stop_show", "song_changes", "show_ends"])
async def test_lights_are_restored_when_the_show_is_over(hass: HomeAssistant, rig, how: str) -> None:
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 1, "look": {"type": "light", "brightness": 100, "color": "red"}}]})
    await follow(hass, rig, show)
    assert rig.scenes.calls[0][0] == "create" and rig.scenes.calls[0][1]["snapshot_entities"] == [CABINET]
    await rig.time.advance(2)
    assert hass.states.get(CABINET).attributes["brightness"] == 255
    if how == "stop_show":
        await run_out(rig.time, rig.manager.stop(player=PLAYER))
    elif how == "song_changes":
        set_player(hass, rig.time, position=0.0, content_id="spotify://track/other", title="Other song")
        await rig.time.advance(1)
    else:
        await rig.time.advance(SONG["duration"] + 3)
    assert [c[0] for c in rig.scenes.calls] == ["create", "turn_on", "delete"]
    assert hass.states.get(CABINET).attributes["brightness"] == 128
    assert rig.manager.runners == {}


# ----------------------------------------------------------------- brightness
async def test_curtain_brightness_rides_on_uploads_until_the_test_passes(hass: HomeAssistant, rig) -> None:
    lane = {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30, lit=390)}, {"t": 8, "look": picture(30, lit=400)}],
            "brightness": [{"t": 5, "level": 30, "fade": 0}]}
    show = await save(rig, lane)
    await follow(hass, rig, show)
    await rig.time.advance(10)
    assert packets(rig) == []
    first, second = uploads(rig)
    assert first["brightness"] == 100 and second["brightness"] == 30
    assert second["messages"] == FULL_MESSAGES  # a new brightness forces a full picture


async def test_a_confirmed_brightness_packet_dims_without_an_upload(hass: HomeAssistant, rig) -> None:
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    lane = {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30, lit=390)}, {"t": 8, "look": picture(30, lit=400)}],
            "brightness": [{"t": 5, "level": 30, "fade": 0}]}
    show = await save(rig, lane)
    _runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(10)
    (packet,) = packets(rig)
    assert packet["brightness"] == 30 and packet["start"] - t0 == pytest.approx(5.0, abs=0.01)
    _first, second = uploads(rig)
    assert second["brightness"] == 30 and second["messages"] == 1  # only the changed pixels


async def test_beat_pulses_at_a_full_budget_stay_on_the_beat(hass: HomeAssistant, rig) -> None:
    """Two packets a beat at 120 BPM fill a 4/s budget exactly; every pulse must still start on its beat.

    Regression (2026-12-12): the curtain lane counted its budget from the end of each write, so each
    pulse started one write (8 ms here) later than allowed, 16 ms a beat, until one was skipped as stale."""
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    lane = {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}],
            "brightness": [{"t": 0, "level": 20, "fade": 0}],
            "accents": [{"start": 2.05, "end": 12, "pattern": "beat", "intensity": 1.0}]}
    show = await save(rig, lane, analysis={"bpm": 120.0, "phase": 0.0})
    runner, t0 = await follow(hass, rig, show)
    await rig.time.advance(13)
    peaks = [p["start"] - t0 for p in packets(rig) if p["brightness"] == 100]
    assert len(peaks) == 19  # every beat from 2.5 s to 11.5 s
    assert max(abs(t - round(t * 2) / 2) for t in peaks) < 0.01
    assert runner.counts["accents_skipped"] == 0


async def test_a_scene_changes_brightness_with_its_own_command(hass: HomeAssistant, rig) -> None:
    lane = {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "scene", "scene": 18}}],
            "brightness": [{"t": 3, "level": 40, "fade": 0}]}
    show = await save(rig, lane)
    await follow(hass, rig, show)
    await rig.time.advance(5)
    assert [c[2][:2] for c in rig.link.commands if c[1] == "scene"] == [(18, 100), (18, 40)]


# ------------------------------------------------------------------ starting
async def test_play_starts_the_song_through_music_assistant(hass: HomeAssistant, rig) -> None:
    started: list[dict[str, Any]] = []

    async def play_media(call: ServiceCall) -> None:
        started.append(dict(call.data))
        set_player(hass, rig.time, position=0.0)

    hass.services.async_register("music_assistant", "play_media", play_media)
    hass.states.async_set(PLAYER, "idle", {})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 2, "look": {"type": "light"}}]})
    result = await rig.manager.play(show["id"], PLAYER)
    assert result["mode"] == "play"
    assert started == [{"entity_id": PLAYER, "media_id": SONG["uris"][0], "media_type": "track", "enqueue": "play"}]
    await rig.time.advance(3)
    assert len(rig.lights.of(CABINET)) == 1


async def test_a_song_that_never_starts_ends_the_show_and_restores(hass: HomeAssistant, rig) -> None:
    hass.services.async_register("music_assistant", "play_media", lambda call: None)
    hass.states.async_set(PLAYER, "idle", {})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 2, "look": {"type": "light"}}]})
    await rig.manager.play(show["id"], PLAYER)
    runner = next(iter(rig.manager.runners.values()))
    await rig.time.advance(31)
    assert runner.state == "ended" and "did not start" in runner.reason
    assert [c[0] for c in rig.scenes.calls] == ["create", "turn_on", "delete"]


async def test_follow_refuses_another_song(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 2, "look": {"type": "light"}}]})
    set_player(hass, rig.time, position=10.0, content_id="spotify://track/other", title="Other song", artist="Someone")
    with pytest.raises(ServiceValidationError, match="plays Someone – Other song"):
        await rig.manager.play(show["id"], PLAYER, start="follow")
    assert rig.scenes.calls == []  # nothing was touched


async def test_one_fixture_cannot_be_in_two_lanes(hass: HomeAssistant, rig) -> None:
    show = await save(rig, {"name": "A", "fixtures": [HOME], "cues": []}, {"name": "B", "fixtures": ["all"], "cues": []})
    set_player(hass, rig.time, position=0.0)
    with pytest.raises(ServiceValidationError, match="two lanes"):
        await rig.manager.play(show["id"], PLAYER, start="follow")


async def test_the_services_start_and_stop_a_show(hass: HomeAssistant, rig) -> None:
    hass.data[DOMAIN]["scheduler"] = None
    await _register_services(hass)
    await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 1, "look": {"type": "light", "brightness": 90}}]})
    set_player(hass, rig.time, position=0.0)
    response = await hass.services.async_call(
        DOMAIN, "play_show", {"show": "test show", "media_player": PLAYER}, blocking=True, return_response=True
    )
    assert response["mode"] == "follow" and response["fixtures"] == [CABINET]
    await rig.time.advance(2)
    task = hass.async_create_task(hass.services.async_call(DOMAIN, "stop_show", {}, blocking=True))
    await run_out(rig.time, task)
    assert rig.manager.runners == {}
    assert [c[0] for c in rig.scenes.calls] == ["create", "turn_on", "delete"]


# ---------------------------------------------------------------- calibration
async def test_the_flash_test_keeps_the_budget_and_puts_the_light_back(hass: HomeAssistant, rig) -> None:
    result = await run_out(rig.time, rig.manager.flash_test(CABINET, 5))
    assert result["flashes_per_s"] == 2 and result["flashes"] == 10 and result["commands"] == 20
    times = [at for at, _service, _data in rig.lights.of(CABINET)]
    assert all(b - a >= 0.25 - 1e-6 for a, b in zip(times, times[1:], strict=False))  # 4 commands/s
    assert [c[0] for c in rig.scenes.calls] == ["create", "turn_on", "delete"]
    assert hass.states.get(CABINET).attributes["brightness"] == 128


async def test_the_flash_test_never_passes_the_flash_cap(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"fixtures": {CABINET: {"budget": 20}}})
    result = await run_out(rig.time, rig.manager.flash_test(CABINET, 4))
    assert result["flashes_per_s"] == 3
    ons = [at for at, service, _data in rig.lights.of(CABINET) if service == "turn_on"]
    assert all(b - a >= 1 / 3 - 1e-6 for a, b in zip(ons, ons[1:], strict=False))


async def test_the_flash_test_refuses_curtains_relays_and_lights_in_a_show(hass: HomeAssistant, rig, curtains) -> None:
    with pytest.raises(ServiceValidationError, match="not a Home Assistant light"):
        await rig.manager.flash_test(curtains["home"].light)
    await rig.store.save_settings({"fixtures": {CABINET: {"relay": True}}})
    with pytest.raises(ServiceValidationError, match="relay"):
        await rig.manager.flash_test(CABINET)
    await rig.store.save_settings({"fixtures": {CABINET: {"relay": False}}})
    show = await save(rig, {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 1, "look": {"type": "light"}}]})
    await follow(hass, rig, show)
    with pytest.raises(ServiceValidationError, match="running show"):
        await rig.manager.flash_test(CABINET)


async def test_calibration_lists_lights_without_the_curtains(hass: HomeAssistant, rig, curtains) -> None:
    hass.states.async_set(curtains["home"].light, "on", {"friendly_name": "Home"})
    hass.states.async_set(PLAYER, "idle", {"friendly_name": "Kitchen", "mass_player_type": "player"})
    found = rig.manager.candidates()
    assert [e["entity_id"] for e in found["lights"]] == [CABINET]
    assert [e["entity_id"] for e in found["players"]] == [PLAYER]


async def test_one_speaker_is_listed_once_from_music_assistant(hass: HomeAssistant, rig) -> None:
    """Owner, 2026-12-12: "why do I see A26 twice and Maxik four times?" Every integration adds its own entity
    for the same speaker, and Music Assistant adds a dashboard display. Only its players are listed."""
    hass.states.async_set("media_player.a26", "unknown", {"friendly_name": "A26"})  # LinkPlay
    hass.states.async_set("media_player.a26_2", "idle", {"friendly_name": "A26", "mass_player_type": "player"})
    hass.states.async_set("media_player.maxik", "on", {"friendly_name": "Maxik"})  # Android TV Remote
    hass.states.async_set("media_player.maxik_2", "playing", {"friendly_name": "Maxik"})  # Cast
    hass.states.async_set("media_player.maxik_3", "idle", {"friendly_name": "Maxik", "mass_player_type": "player"})
    hass.states.async_set("media_player.maxik_4", "playing", {"friendly_name": "Maxik"})  # Music Assistant's dashboard
    hass.states.async_set("media_player.salon", "idle", {"friendly_name": "Salon", "mass_player_type": "player"})
    hass.states.async_set("media_player.salon_mass", "idle", {"friendly_name": "salon", "mass_player_type": "group"})
    found = rig.manager.candidates()["players"]
    assert found == [
        {"entity_id": "media_player.a26_2", "name": "A26"},
        {"entity_id": "media_player.maxik_3", "name": "Maxik"},
        {"entity_id": "media_player.salon", "name": "Salon (media_player.salon)"},  # two Music Assistant players, one name
        {"entity_id": "media_player.salon_mass", "name": "salon (media_player.salon_mass)"},
    ]
