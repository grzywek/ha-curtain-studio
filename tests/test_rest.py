"""A curtain on which nothing changes switches itself off (docs/adr/028)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.ble import CurtainLinkError
from custom_components.curtain_studio.player import REST_CHECK_S, REST_MIN, CurtainEngine
from custom_components.curtain_studio.wired_player import WiredEngine

from .conftest import HOME
from .fakes import PLAYER, SONG, FakeScenes, picture, set_player
from .test_runner import rig as bluetooth, run_out  # noqa: F401 - a fixture
from .test_websocket_view import call, ws  # noqa: F401 - a fixture
from .test_wired_player import rig as wired  # noqa: F401 - a fixture
from .wire_fakes import BOARD


@pytest.fixture(params=["bluetooth", "wired"])
def rig(request):  # noqa: F811
    """The same on both kinds of curtain."""
    return request.getfixturevalue(request.param)


async def minutes(rig, count: float) -> None:  # noqa: F811
    """Time goes by, and Home Assistant calls the curtain every REST_CHECK_S."""
    for _ in range(round(count * 60 / REST_CHECK_S)):
        await rig.time.advance(REST_CHECK_S)
        await run_out(rig.time, rig.engine.rest())


async def show(rig, action: dict[str, Any]) -> None:  # noqa: F811
    await rig.engine.play(action)
    while rig.engine.running:
        await rig.time.advance(0.25)


def is_on(rig) -> bool:  # noqa: F811
    return rig.engine.link.state.get("power") is not False


async def test_a_picture_that_nobody_changes_goes_out_after_five_minutes(hass: HomeAssistant, rig) -> None:
    """The owner, 2026-12-28: "after a few minutes without a change of the picture it should switch off"."""
    assert REST_MIN == 5
    await show(rig, picture(0))
    serial = rig.engine.job_serial
    await minutes(rig, 4.75)
    assert is_on(rig)
    await minutes(rig, 0.75)
    assert not is_on(rig) and rig.engine.showing == "off"
    assert rig.engine.native_view()["label"] == "Switched off: nothing changed for 5 min"
    assert rig.engine.job_serial == serial  # for the schedule, it is nobody's new command


async def test_every_change_starts_the_time_again(hass: HomeAssistant, rig) -> None:
    await show(rig, picture(0))
    for change in (lambda: show(rig, picture(60)), lambda: rig.engine.set_brightness(40), lambda: rig.engine.set_color(120, 100)):
        await minutes(rig, 4)
        await run_out(rig.time, change())
    await minutes(rig, 4)
    assert is_on(rig)
    await minutes(rig, 1.5)
    assert not is_on(rig)


async def test_switched_on_again_by_hand_it_stays_on_for_as_long(hass: HomeAssistant, rig) -> None:
    await show(rig, picture(0))
    await minutes(rig, 6)
    await run_out(rig.time, rig.engine.turn_on())
    assert is_on(rig) and rig.engine.native_view() is None
    await run_out(rig.time, rig.engine.send(picture(60)["frame"]))
    await minutes(rig, 4.5)
    assert is_on(rig)
    await minutes(rig, 1)
    assert not is_on(rig)


async def test_never_is_never(hass: HomeAssistant, rig) -> None:
    rig.engine.set_rest(0)
    await show(rig, picture(0))
    await minutes(rig, 11)
    assert is_on(rig)


async def test_what_moves_by_itself_stays_on(hass: HomeAssistant, rig) -> None:
    rig.engine.set_rest(1)  # by wire, every minute of a movement is 900 pictures
    await show(rig, {**picture(0, lit=40), "movement": "left"})
    await minutes(rig, 1.5)
    assert is_on(rig)


async def test_the_curtains_own_scenes_stay_on(hass: HomeAssistant, bluetooth) -> None:  # noqa: F811
    await run_out(bluetooth.time, bluetooth.engine.native({"type": "scene", "scene": 7}))
    await minutes(bluetooth, 10)
    assert is_on(bluetooth)


async def test_a_picture_with_a_time_of_its_own_stays_for_that_time(hass: HomeAssistant, rig) -> None:
    """The schedule and playlists say how long. After that, the picture is only left over."""
    await rig.engine.play(picture(0), duration=3600)
    await minutes(rig, 20)
    assert is_on(rig) and rig.engine.running
    await run_out(rig.time, rig.engine.stop())
    await minutes(rig, 5.5)
    assert not is_on(rig)


# ------------------------------------------------------------------ shows
async def play_show(hass: HomeAssistant, rig, look: dict[str, Any]) -> None:  # noqa: F811
    FakeScenes(hass)
    curtain = BOARD if isinstance(rig.engine, WiredEngine) else HOME
    song = {**SONG, "duration": 1200.0}
    lane = {"name": "Home", "fixtures": [curtain], "cues": [{"t": 0, "look": look}]}
    saved = await rig.store.save_show({"name": "Test show", "song": song, "lanes": [lane]})
    set_player(hass, rig.time, position=0.0, duration=1200.0)
    await rig.manager.play(saved["id"], PLAYER, start="follow")
    await rig.time.advance(2)


@pytest.mark.parametrize("look", [picture(0), {"type": "prelude", "scene": "constellation"}], ids=["a still picture", "a scene"])
async def test_after_a_long_pause_the_show_lights_the_curtain_again(hass: HomeAssistant, rig, look) -> None:
    rig.engine.set_rest(1)
    await play_show(hass, rig, look)
    await minutes(rig, 1.5)
    assert is_on(rig)  # the song plays, so also a still look has a reason to be there
    at = 2 + 1.5 * 60
    set_player(hass, rig.time, "paused", position=at, duration=1200.0)
    await minutes(rig, 0.75)
    assert is_on(rig)
    await minutes(rig, 0.75)
    assert not is_on(rig) and rig.engine.running  # the show still has the curtain
    set_player(hass, rig.time, "playing", position=at, duration=1200.0)
    await rig.time.advance(2)
    assert is_on(rig) and rig.engine.showing == "picture" and not rig.engine.resting


async def test_the_song_goes_on_while_the_curtain_switches_off(hass: HomeAssistant, bluetooth) -> None:  # noqa: F811
    await play_show(hass, bluetooth, picture(0))
    set_player(hass, bluetooth.time, "paused", position=2.0, duration=1200.0)
    await minutes(bluetooth, 4.75)
    bluetooth.link.command_s = 3.0  # a slow Bluetooth connection
    await bluetooth.time.advance(REST_CHECK_S)
    off = hass.async_create_task(bluetooth.engine.rest())
    await bluetooth.time.advance(1)
    set_player(hass, bluetooth.time, "playing", position=2.0, duration=1200.0)
    await bluetooth.time.advance(10)
    assert off.done() and bluetooth.link.commands[-1][1:] == ("power", (False,))
    assert bluetooth.engine.showing == "picture" and bluetooth.link.uploads()[-1]["start"] > bluetooth.link.commands[-1][0]


# --------------------------------------------------------------- by wire
async def test_a_picture_from_before_a_restart_goes_out_too(hass: HomeAssistant, wired) -> None:  # noqa: F811
    await show(wired, picture(0))
    await wired.link.stop()
    link = wired.board.link()
    engine = WiredEngine(hass, link, "Living room", wired.entry.entry_id)
    engine.time = wired.time
    link.start()
    wired.engine = engine
    assert engine.showing is None and wired.board.takes_pictures
    await minutes(wired, 6)
    assert not is_on(wired)
    await link.stop()


async def test_an_effect_that_somebody_chose_on_the_board_stays(hass: HomeAssistant, wired) -> None:  # noqa: F811
    await show(wired, picture(0))
    wired.board.report("on", "Rainbow", 255)
    await minutes(wired, 10)
    assert is_on(wired) and wired.board.calls[-1][0] == "turn_on"


async def test_after_a_power_cut_the_picture_is_back_and_goes_out_later(hass: HomeAssistant, wired) -> None:  # noqa: F811
    await show(wired, picture(0))
    wired.board.report("unavailable")
    await minutes(wired, 10)
    wired.board.report("off")
    await wired.time.advance(2)
    assert wired.board.takes_pictures and wired.engine.showing == "picture"  # the page said "off" until 2026-12-28
    await minutes(wired, 5.5)
    assert not is_on(wired)


async def test_a_curtain_that_does_not_answer_is_asked_again_later(hass: HomeAssistant, bluetooth, caplog, monkeypatch) -> None:  # noqa: F811
    asked = []

    async def refuse(on: bool) -> None:
        asked.append(bluetooth.time.now())
        raise CurtainLinkError("out of reach")

    await show(bluetooth, picture(0))
    with monkeypatch.context() as patch:
        patch.setattr(bluetooth.link, "set_power", refuse)
        await minutes(bluetooth, 9)
        assert len(asked) == 1 and "tries again in 5 min: out of reach" in caplog.text and bluetooth.engine.showing == "picture"
    await minutes(bluetooth, 2)
    assert not is_on(bluetooth)


# ------------------------------------------------------------ the setting
async def test_the_setting_goes_through_the_websocket_and_is_kept(hass: HomeAssistant, ws) -> None:  # noqa: F811
    client, entries = ws
    info = await call(client, type="curtain_studio/info")
    assert {c["rest_after"] for c in info["result"]["curtains"]} == {REST_MIN}
    reply = await call(client, type="curtain_studio/curtain_rest/save", curtain=HOME, minutes=30)
    assert reply["success"] and reply["result"] == {"curtain": HOME, "rest_after": 30}
    assert entries[HOME].options["rest_after"] == 30
    again = CurtainEngine(hass, hass.data["curtain_studio"]["engines"][HOME].link, "Home", entries[HOME].entry_id)
    assert again.rest_after == 30


@pytest.mark.parametrize("wrong", [-1, 1441, 2.5, "5"])
async def test_a_wrong_time_is_refused(hass: HomeAssistant, ws, wrong) -> None:  # noqa: F811
    client, entries = ws
    reply = await call(client, type="curtain_studio/curtain_rest/save", curtain=HOME, minutes=wrong)
    assert not reply["success"] and "rest_after" not in entries[HOME].options
