"""Jobs, shows and the schedule on a curtain by wire (docs/adr/014), against a fake board."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio import scheduler as scheduler_module
from custom_components.curtain_studio.clock import REAL_TIME
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.library import Library
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.runner import ShowManager
from custom_components.curtain_studio.scheduler import Scheduler
from custom_components.curtain_studio.showmodel import ShowStore
from custom_components.curtain_studio.sources import Show
from custom_components.curtain_studio.wire import CATCH_UP_S, EFFECT, PICTURE_S, NotByWire
from custom_components.curtain_studio.wired_player import STEP_S, WiredEngine

from .fakes import PLAYER, SONG, FakeLink, FakeScenes, FakeTime, frame_of, picture, set_player
from .test_runner import run_out
from .wire_fakes import BOARD, FakeBoard

OFF = 254
SCENE = {"type": "scene", "scene": 7}


@pytest.fixture
async def rig(hass: HomeAssistant, hass_storage):
    time = FakeTime()
    board = FakeBoard(hass, time)
    link = board.link()
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=BOARD, title="Living room",
        data={"address": BOARD, "connection": "esphome", "light": board.light.id, "first_strand": "right", "feeds": 1, "led_boost": 1.5},
    )
    entry.add_to_hass(hass)
    engine = WiredEngine(hass, link, "Living room", entry.entry_id)
    engine.time = time
    link.start()
    library = Library(hass)
    store = ShowStore(hass)
    manager = ShowManager(hass, store, time)
    data = hass.data.setdefault(DOMAIN, {})
    data.update(library=library, engines={BOARD: engine}, shows=store, show_manager=manager)
    yield SimpleNamespace(engine=engine, link=link, board=board, time=time, library=library, store=store, manager=manager, entry=entry)
    await run_out(time, manager.shutdown())
    await run_out(time, engine.stop())
    await link.stop()


async def finish(rig) -> None:
    while rig.engine.running:
        await rig.time.advance(0.25)


async def first_picture(rig) -> None:
    for _ in range(50):
        if rig.board.packets:
            return
        await rig.time.advance(0.05)
    raise AssertionError("nothing was sent")


async def never_waits():
    """What effects and scrolling text do: the next picture is due at once."""
    k = 0
    while True:
        yield Show([k % 180] * 400, 0.0)
        k += 1


# ------------------------------------------------------------------ pace
async def test_a_source_that_never_waits_keeps_to_fifteen_pictures_a_second(hass: HomeAssistant, rig) -> None:
    """`wait(0)` returns without letting go of the event loop, so an unpaced send would stop Home Assistant: this test would hang."""
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await first_picture(rig)
    start = rig.board.times[0]
    await rig.time.run_until(start + 10)
    assert 140 <= len(rig.board.packets) <= 151
    gaps = [b - a for a, b in zip(rig.board.times, rig.board.times[1:], strict=False)]
    assert min(gaps) >= PICTURE_S - 1e-9


async def test_late_waits_do_not_add_up(hass: HomeAssistant, rig, monkeypatch) -> None:
    """Home Assistant wakes up a few milliseconds late each time (2026-12-28: 14.2 pictures a second instead of 15). After a long hold-up, the pictures
    go on from there and do not come in a burst."""
    sleep, held_up_at = rig.time.sleep, [rig.time.now() + 3]

    def late(seconds: float):
        if 0 < seconds <= PICTURE_S and held_up_at and rig.time.now() > held_up_at[0]:
            held_up_at.clear()
            return sleep(seconds + 0.15)
        return sleep(seconds + 0.004 if seconds > 0 else seconds)

    monkeypatch.setattr(rig.time, "sleep", late)
    monkeypatch.setattr("custom_components.curtain_studio.player.monotonic", rig.time.now)
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await first_picture(rig)
    await rig.time.run_until(rig.board.times[0] + 10)
    times = rig.board.times
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    k = gaps.index(max(gaps))
    assert max(gaps) > 0.2 and min(gaps) >= PICTURE_S - CATCH_UP_S
    for part in (times[: k + 1], times[k + 1 :]):
        assert (len(part) - 1) / (part[-1] - part[0]) == pytest.approx(15, abs=0.05)
    assert rig.engine.status["fps"] == pytest.approx(15, abs=0.1)


async def test_home_assistant_stays_responsive_in_real_time(hass: HomeAssistant, rig) -> None:
    rig.engine.time = rig.link.time = rig.board.time = REAL_TIME
    beats = 0

    async def heart() -> None:
        nonlocal beats
        while True:
            await asyncio.sleep(0.01)
            beats += 1

    task = asyncio.ensure_future(heart())
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await asyncio.sleep(1.2)
    await rig.engine.stop()
    task.cancel()
    assert beats > 40
    assert 5 <= len(rig.board.packets) <= 17


@pytest.mark.parametrize(
    "action", [{"type": "effect", "effect": "fire"}, {"type": "text", "text": "A long line of text", "mode": "scroll", "loops": 0}]
)
async def test_effects_and_scrolling_text_keep_the_speed_they_have_on_bluetooth(hass: HomeAssistant, rig, action: dict[str, Any]) -> None:
    source = rig.engine.source(action)
    holds = [(await source.__anext__()).hold for _ in range(5)]
    await source.aclose()
    assert holds == [STEP_S] * 5
    # On Bluetooth they still go as fast as the curtain takes them.
    source = CurtainEngine(hass, FakeLink(rig.time, "AA:AA:AA:AA:AA:01"), "Garage").source(action)
    assert (await source.__anext__()).hold == 0
    await source.aclose()


async def test_a_pause_that_an_action_sets_itself_stays(hass: HomeAssistant, rig) -> None:
    source = rig.engine.source({"type": "animation", "frames": [frame_of(0), frame_of(60)], "durations": [80, 900]})
    assert [(await source.__anext__()).hold for _ in range(2)] == [0.08, 0.9]
    await source.aclose()
    source = rig.engine.source(picture(30))
    assert (await source.__anext__()).hold is None
    await source.aclose()


# ------------------------------------------------------------------ pictures
async def test_a_picture_is_placed_for_the_visible_area_and_stays(hass: HomeAssistant, rig) -> None:
    frame = [OFF] * 400
    frame[0] = 0
    await run_out(rig.time, rig.engine.set_view({"mirror": True}))
    await rig.engine.play({"type": "picture", "frame": frame})
    await finish(rig)
    assert rig.board.lit() == {(19, 0): (170, 0, 0)}
    assert rig.engine.snapshot()["showing"] == "picture"
    await run_out(rig.time, rig.engine.set_view({}))  # the picture on show moves at once
    assert rig.board.lit() == {(0, 0): (170, 0, 0)}


async def test_a_picture_of_red_green_and_blue_reaches_the_curtain_and_the_page(hass: HomeAssistant, rig) -> None:
    rgb = [10, 20, 30] * 400
    await run_out(rig.time, rig.engine.send(rgb, brightness=50))
    assert set(rig.board.lit().values()) == {(5, 10, 15)}
    assert rig.engine.snapshot()["frame"] == rgb


async def test_the_time_a_picture_takes(hass: HomeAssistant, rig) -> None:
    dark, white = (rig.engine.estimate_upload(frame_of(255, lit=n)) for n in (0, 400))
    assert 0.03 < dark < white <= 0.07
    assert rig.engine.estimate_upload(frame_of(255), brightness=20) < white


async def test_a_moving_picture_goes_on_after_its_job(hass: HomeAssistant, rig) -> None:
    """On Bluetooth the job ends with the upload and the curtain moves the picture itself. Here Home Assistant draws it."""
    frame = [OFF] * 400
    frame[210] = 0
    await rig.engine.play({"type": "picture", "frame": frame, "movement": "loop_left", "speed": 100})
    await finish(rig)
    assert rig.engine.snapshot()["motion"] == {"movement": "loop_left", "speed": 100}
    seen = {next(iter(rig.board.lit(k))) for k in range(len(rig.board.packets))}
    await rig.time.advance(2)
    seen |= {next(iter(rig.board.lit(k))) for k in range(len(rig.board.packets))}
    assert seen == {(x, 10) for x in range(20)}


# ------------------------------------------------------------------ brightness and colour
async def test_brightness_changes_the_picture_on_show(hass: HomeAssistant, rig) -> None:
    await rig.engine.play(picture(0))
    await finish(rig)
    await run_out(rig.time, rig.engine.set_brightness(40))
    assert rig.board.lit()[0, 0] == (68, 0, 0)
    assert rig.engine.snapshot()["level"] == 40 and rig.engine.snapshot()["frame"] == frame_of(0)


async def test_a_brightness_change_does_not_start_a_movement_again(hass: HomeAssistant, rig) -> None:
    await rig.engine.play({"type": "picture", "frame": frame_of(0, lit=20), "movement": "up", "speed": 100})
    await finish(rig)
    await rig.time.advance(3)
    await run_out(rig.time, rig.engine.set_brightness(50))
    assert rig.board.lit() == {(x, 0): (85, 0, 0) for x in range(20)}


async def test_a_solid_colour(hass: HomeAssistant, rig) -> None:
    await run_out(rig.time, rig.engine.set_color(120, 100))
    assert set(rig.board.lit().values()) == {(0, 170, 0)}
    snap = rig.engine.snapshot()
    assert snap["showing"] == "color" and snap["native"]["fill"] == 60
    await run_out(rig.time, rig.engine.set_brightness(50))
    assert set(rig.board.lit().values()) == {(0, 85, 0)}


async def test_off_and_on(hass: HomeAssistant, rig) -> None:
    await rig.engine.play(picture(0))
    await finish(rig)
    await run_out(rig.time, rig.engine.play({"type": "off"}))
    assert hass.states.get(rig.board.entity_id).state == "off"
    assert rig.engine.snapshot()["showing"] == "off" and rig.engine.status["item"] == "off"
    await run_out(rig.time, rig.engine.turn_on())
    assert rig.board.lit()[0, 0] == (170, 0, 0) and rig.engine.showing == "picture"


async def test_switched_on_with_nothing_to_show_the_curtain_is_white(hass: HomeAssistant, rig) -> None:
    """A light that is on and dark looks broken."""
    await run_out(rig.time, rig.engine.turn_on())
    assert len(rig.board.lit()) == 400 and rig.engine.showing == "color"


async def test_switching_on_a_curtain_that_is_on_keeps_what_it_shows(hass: HomeAssistant, rig) -> None:
    """After a restart of Home Assistant only the board knows the picture."""
    rig.board.report("on", EFFECT, 255)
    await run_out(rig.time, rig.engine.turn_on())
    assert rig.board.packets == []


# ------------------------------------------------------------------ the person wins
@pytest.mark.parametrize(("state", "effect", "showing", "item"), [("off", None, "off", "off"), ("on", "Rainbow", None, "another effect")])
async def test_somebody_who_takes_the_light_ends_the_job(hass: HomeAssistant, rig, state, effect, showing, item) -> None:
    serial = await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await first_picture(rig)
    rig.board.report(state, effect, 200)
    await rig.time.advance(1)
    sent, calls = len(rig.board.packets), len(rig.board.calls)
    await rig.time.advance(5)
    assert not rig.engine.running
    assert (len(rig.board.packets), len(rig.board.calls)) == (sent, calls)
    assert hass.states.get(rig.board.entity_id).state == state
    status = rig.engine.status
    assert (status["state"], status["error"], status["item"]) == ("idle", None, item)
    assert rig.engine.showing == showing and rig.engine.job_serial != serial
    # What somebody starts afterwards takes the light again.
    await rig.engine.play(picture(0))
    await finish(rig)
    assert rig.board.takes_pictures and rig.board.lit()[0, 0] == (170, 0, 0)


async def test_a_job_that_tries_again_does_not_take_the_light_back(hass: HomeAssistant, rig) -> None:
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await first_picture(rig)
    rig.board.deaf = True
    await rig.time.advance(0.2)  # the job now waits before it tries again
    assert rig.engine.running and not rig.link.available
    rig.board.report("off")
    await rig.time.advance(5)
    assert not rig.engine.running and rig.engine.status["error"] is None
    assert len(rig.board.calls) == 1 and hass.states.get(rig.board.entity_id).state == "off"


async def test_a_board_that_refuses_pictures_is_reported(hass: HomeAssistant, rig) -> None:
    rig.board.deaf = True
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await finish(rig)
    snap = rig.engine.snapshot()
    assert "does not accept pictures" in snap["status"]["error"]
    assert snap["link"]["available"] is False and "does not accept pictures" in snap["link"]["error"]
    rig.board.deaf = False
    await rig.time.advance(3)
    assert rig.engine.snapshot()["link"]["available"] is True


async def test_a_job_survives_a_short_refusal(hass: HomeAssistant, rig) -> None:
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    await first_picture(rig)
    rig.board.deaf = True
    await rig.time.advance(0.2)
    rig.board.deaf = False
    await rig.time.advance(5)
    assert rig.engine.running and rig.engine.status["error"] is None


async def test_the_schedule_goes_on_after_a_power_cut(hass: HomeAssistant, rig, monkeypatch) -> None:
    """The effect ends when its board is away for longer than it tries. The schedule starts it again, as on Bluetooth."""
    scheduler = Scheduler(hass)
    await scheduler.async_load()
    rule = {"name": "Evening", "action": {"type": "effect", "effect": "plasma"}, "days": list(range(7)), "start": "00:00", "end": "24:00"}
    await scheduler.save({"enabled": True, "rules": [rule]})
    await first_picture(rig)
    rig.board.report("unavailable")
    await finish(rig)
    assert "not connected" in rig.engine.status["error"]
    rig.board.report("off")
    await rig.time.advance(2)
    assert rig.board.takes_pictures  # the last picture is back at once
    later = dt_util.now() + timedelta(minutes=10)
    monkeypatch.setattr(scheduler_module.dt_util, "now", lambda: later)
    if later.date() == (later - timedelta(minutes=10)).date():
        await scheduler.tick()
        assert rig.engine.running and rig.engine.status["error"] is None


async def test_a_board_that_keeps_restarting_is_reported(hass: HomeAssistant, rig) -> None:
    await rig.engine.play(picture(0))
    await finish(rig)
    for _ in range(2):
        rig.board.report("unavailable")
        await rig.time.advance(5)
        rig.board.report("off")
        await rig.time.advance(2)
    assert "restarted twice" in rig.engine.status["error"] and rig.engine.showing == "off"


# ------------------------------------------------------------------ what only Bluetooth has
async def test_the_page_learns_what_each_kind_of_curtain_can_do(hass: HomeAssistant, rig) -> None:
    wired = rig.engine.snapshot()["capabilities"]
    bluetooth = CurtainEngine(hass, FakeLink(rig.time, "AA:AA:AA:AA:AA:01"), "Garage").snapshot()["capabilities"]
    assert wired.keys() == bluetooth.keys()
    assert [k for k, v in wired.items() if v] == ["rgb"]
    assert [k for k, v in bluetooth.items() if not v] == ["rgb"]


async def test_a_built_in_scene_is_refused_and_the_running_job_goes_on(hass: HomeAssistant, rig) -> None:
    await rig.engine.start("endless", lambda: rig.engine.run_source(never_waits()))
    for action in (SCENE, {"type": "music", "mode": 1}):
        with pytest.raises(NotByWire, match="Bluetooth controller"):
            await rig.engine.play(action)
    assert rig.engine.running
    with pytest.raises(NotByWire):
        await rig.engine.speed_test(profile="fast")
    with pytest.raises(NotByWire):
        await rig.engine.probe_brightness(15)


async def test_a_playlist_skips_a_built_in_scene_and_says_so(hass: HomeAssistant, rig) -> None:
    scene = await rig.library.save_item("Fireworks", SCENE)
    red = await rig.library.save_item("Red", picture(0))
    await rig.engine.play_playlist({"name": "Evening", "steps": [{"item": scene["id"]}, {"item": red["id"], "seconds": 60}]})
    await first_picture(rig)
    assert rig.board.lit()[0, 0] == (170, 0, 0)
    status = rig.engine.snapshot()["status"]
    assert status["item"] == "Evening · Red"
    assert len(status["skipped"]) == 1 and status["skipped"][0].startswith("Fireworks: This curtain is connected by wire. Built-in scenes")
    await rig.engine.play(picture(60))
    assert rig.engine.status["skipped"] == []


async def test_a_playlist_with_nothing_to_show_ends_with_a_reason(hass: HomeAssistant, rig) -> None:
    """It used to go round without a pause when all its items had been deleted, and Home Assistant stopped."""
    scene = await rig.library.save_item("Fireworks", SCENE)
    for steps in ([{"item": scene["id"]}], [{"item": "deleted"}]):
        await rig.engine.play_playlist({"name": "Evening", "steps": steps, "loop": True})
        await finish(rig)
        assert "nothing this curtain can show" in rig.engine.status["error"]


async def test_the_schedule_skips_a_built_in_scene_once(hass: HomeAssistant, rig, monkeypatch) -> None:
    await rig.engine.play(picture(0))
    await finish(rig)
    scheduler = Scheduler(hass)
    await scheduler.async_load()
    tried = []
    play = rig.engine.play

    async def counted(action, **kwargs):
        tried.append(action)
        return await play(action, **kwargs)

    monkeypatch.setattr(rig.engine, "play", counted)
    rule = {"name": "Party", "action": SCENE, "days": list(range(7)), "start": "00:00", "end": "24:00"}
    await scheduler.save({"enabled": True, "rules": [rule]})
    assert rig.engine.status["error"].startswith("The schedule skips Party: This curtain is connected by wire.")
    assert rig.board.lit()[0, 0] == (170, 0, 0)  # the picture stays
    later = dt_util.now() + timedelta(minutes=10)
    monkeypatch.setattr(scheduler_module.dt_util, "now", lambda: later)
    if later.date() == (later - timedelta(minutes=10)).date():
        await scheduler.tick()
        assert tried == [SCENE]


# ------------------------------------------------------------------ shows
async def play_show(hass: HomeAssistant, rig, *lanes: dict[str, Any]) -> float:
    FakeScenes(hass)
    show = await rig.store.save_show({"name": "Test show", "song": dict(SONG), "lanes": list(lanes)})
    rig.issues = await rig.manager.check(show)
    set_player(hass, rig.time, position=0.0)
    await rig.manager.play(show["id"], PLAYER, start="follow")
    rig.runner = next(iter(rig.manager.runners.values()))
    return rig.time.now()


async def test_a_show_lands_its_cues_and_dims_pictures_without_the_brightness_test(hass: HomeAssistant, rig) -> None:
    lane = {
        "name": "Home", "fixtures": [BOARD],
        "cues": [{"t": 0, "look": picture(0)}, {"t": 10, "look": picture(60)}],
        "brightness": [{"t": 0, "level": 100, "fade": 0}, {"t": 5, "level": 50, "fade": 0}, {"t": 10, "level": 100, "fade": 0}],
    }
    start = await play_show(hass, rig, lane)
    await rig.time.run_until(start + 12)
    assert rig.issues == []
    half = next(at for k, at in enumerate(rig.board.times) if rig.board.lit(k)[0, 0] == (85, 0, 0))
    green = next(at for k, at in enumerate(rig.board.times) if rig.board.lit(k)[0, 0][1])
    assert half - start == pytest.approx(5, abs=0.07)
    # The change starts on its moment and takes LOOK_FADE_S (tests/test_fades.py).
    assert 10 - 0.02 < green - start < 10 + PICTURE_S + 0.02
    assert rig.runner.late == []


async def test_an_opening_scene_follows_the_song_and_its_beats(hass: HomeAssistant, rig) -> None:
    """The scenes that open a song (prelude.py) draw for the song's position, fifteen times a second."""
    beats = [k / 2 for k in range(20)]
    look = {"type": "prelude", "style": "prism", "times": beats, "strong": beats[::4]}
    start = await play_show(hass, rig, {"name": "Home", "fixtures": [BOARD], "cues": [{"t": 0, "look": look}]})
    await rig.time.run_until(start + 6)
    sent = [at - start for at in rig.board.times if 1 < at - start < 5]
    assert len(sent) == pytest.approx(4 / PICTURE_S, abs=1)
    shown = {data for at, data in rig.board.packets if 1 < at - start < 5}
    assert len(shown) > 10  # it moves
    # A jump in the song shows at once in what is drawn: the picture belongs to the position, not to a count of pictures.
    positions = []
    source = rig.engine.source(look, position=lambda: positions[-1])
    positions.append(3.0)
    early = (await source.__anext__()).frame
    positions.append(8.2)
    late = (await source.__anext__()).frame
    await source.aclose()
    assert early != late
    assert rig.engine.status["error"] is None and rig.runner.late == []


async def test_a_show_skips_a_built_in_scene_and_goes_on(hass: HomeAssistant, rig) -> None:
    lane = {"name": "Home", "fixtures": [BOARD], "cues": [
        {"t": 0, "look": picture(0)}, {"t": 5, "look": SCENE}, {"t": 10, "look": picture(60)}]}
    start = await play_show(hass, rig, lane)
    assert [i["kind"] for i in rig.issues] == ["capability"] and rig.issues[0]["t"] == 5
    await rig.time.run_until(start + 8)
    assert rig.board.lit()[0, 0] == (170, 0, 0)
    assert any("Built-in scenes would need" in e for e in rig.runner.errors)
    await rig.time.run_until(start + 12)
    assert rig.board.lit()[0, 0] == (0, 170, 0)


async def test_a_blackout_in_a_show_is_not_somebody_taking_the_light(hass: HomeAssistant, rig) -> None:
    lane = {"name": "Home", "fixtures": [BOARD], "cues": [
        {"t": 0, "look": picture(0)}, {"t": 5, "look": {"type": "off"}}, {"t": 10, "look": picture(60)}]}
    start = await play_show(hass, rig, lane)
    await rig.time.run_until(start + 7)
    assert hass.states.get(rig.board.entity_id).state == "off" and rig.engine.running
    await rig.time.run_until(start + 12)
    assert rig.board.lit()[0, 0] == (0, 170, 0)


async def test_somebody_who_switches_the_light_off_ends_the_curtains_part_of_a_show(hass: HomeAssistant, rig) -> None:
    lane = {"name": "Home", "fixtures": [BOARD], "cues": [{"t": t, "look": picture(t)} for t in range(0, 40, 2)]}
    start = await play_show(hass, rig, lane)
    await rig.time.run_until(start + 5)
    rig.board.report("off")
    await rig.time.run_until(start + 12)
    assert not rig.engine.running and rig.manager.runners == {}
    assert hass.states.get(rig.board.entity_id).state == "off"


async def test_the_boards_light_is_not_offered_to_shows(hass: HomeAssistant, rig) -> None:
    hass.states.async_set("light.lamp", "on", {"friendly_name": "Lamp", "supported_color_modes": ["hs"]})
    assert [x["entity_id"] for x in rig.manager.candidates()["lights"]] == ["light.lamp"]
    # One that a saved show or an auto show still names is left out with a reason.
    fixtures, missing = rig.manager.resolve_fixtures([rig.board.entity_id, "light.lamp"])
    assert [fx.id for fx in fixtures] == ["light.lamp"]
    assert "belongs to the curtain Living room" in missing[0]
    with pytest.raises(ServiceValidationError):
        rig.manager._fixtures(rig.board.entity_id)


async def test_the_rule_based_draft_uses_no_built_in_scenes(hass: HomeAssistant, rig) -> None:
    from custom_components.curtain_studio.draft import curtain_lane

    fixture = rig.manager._fixtures(BOARD)[0]
    cues = [{"t": float(k), "level": level} for k, level in enumerate(("low", "mid", "high") * 4)]
    _lane, settings, facts, notes = curtain_lane("curtain-1", fixture, cues, {"bpm": 120}, 1, hass)
    assert {s["look"]["type"] for s in settings} == {"effect"}
    assert facts.pictures_dim and notes == []


async def test_a_flicker_found_on_bluetooth_no_longer_counts(hass: HomeAssistant, rig) -> None:
    await rig.store.record_brightness_test(BOARD, works=False, flicker=True)
    fixture = rig.manager._fixtures(BOARD)[0]
    assert fixture.brightness_packet and not fixture.settings["brightness_flicker"]
