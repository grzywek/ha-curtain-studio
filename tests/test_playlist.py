"""Playlists of saved designs: what reaches the curtain, and what the page is told it shows."""

from __future__ import annotations

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio import protocol as proto
from custom_components.curtain_studio import ws_subscribe
from custom_components.curtain_studio.const import DOMAIN, MOVEMENTS
from custom_components.curtain_studio.library import Library
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.ws import ws_preview_action

from .conftest import HOME
from .fakes import FakeLink, FakeTime, frame_of
from .test_preview import latest, ws_call
from .test_runner import run_out


@pytest.fixture
async def rig(hass: HomeAssistant, hass_storage):
    time = FakeTime()
    link = FakeLink(time, HOME)
    engine = CurtainEngine(hass, link, "Home curtain")
    engine.time = time
    engine.profile = "fast"
    library = Library(hass)
    data = hass.data.setdefault(DOMAIN, {})
    data["library"] = library
    data["engines"] = {HOME: engine}
    yield engine, link, time, library
    await run_out(time, engine.stop())


def show_packets(link: FakeLink) -> list[list[int]]:
    """Payloads of the D0 show packets: movement, brightness, speed, 1."""
    return [list(msg[3:-1]) for _at, msg in link.sent if msg[1] == proto.CMD_PICTURE and msg[3:-1][3] == 0x01]


async def first_upload(link: FakeLink, time: FakeTime) -> None:
    for _ in range(200):
        if show_packets(link):
            return
        await time.advance(0.25)
    raise AssertionError("nothing was uploaded")


async def test_a_playlist_shows_a_saved_moving_picture_as_moving(hass: HomeAssistant, rig) -> None:
    """Owner report, 2026-12-13: "Candy cane · Loop left fast" (speed 100) moved in the preview but stood
    still on the page's "Live on curtain" stage while his playlist played it. The snapshot the page mirrors
    carried the picture and no movement, so the stage drew a still frame."""
    engine, link, time, library = rig
    item = await library.save_item(
        "Candy cane · Loop left fast", {"type": "gallery", "id": "candy_cane", "movement": "loop_left", "speed": 100}
    )
    await engine.play_playlist({"name": "Garden", "steps": [{"item": item["id"], "seconds": 20}], "loop": False})
    await first_upload(link, time)

    # The curtain gets the movement and the speed with the picture...
    assert show_packets(link)[-1] == [MOVEMENTS["loop_left"], 100, 100, 1]
    # ...and the page is told the curtain moves it.
    assert engine.snapshot()["motion"] == {"movement": "loop_left", "speed": 100}


async def test_a_still_picture_or_a_built_in_scene_has_no_motion(hass: HomeAssistant, rig) -> None:
    engine, link, time, _library = rig
    await engine.play({"type": "picture", "frame": frame_of(30), "movement": "loop_right", "speed": 40})
    await first_upload(link, time)
    assert engine.snapshot()["motion"] == {"movement": "loop_right", "speed": 40}

    await engine.play({"type": "picture", "frame": frame_of(30)})
    while engine.running:
        await time.advance(0.25)
    assert engine.snapshot()["motion"] is None

    await run_out(time, engine.play({"type": "scene", "scene": 5}))
    assert engine.snapshot()["motion"] is None


async def test_the_stage_gets_the_motion_and_imitates_it(hass: HomeAssistant, rig, hass_ws_client) -> None:
    """Through Home Assistant's websocket client, the way the page goes: the snapshot names the movement,
    and preview_action turns that picture into the same rolling frames the preview showed."""
    engine, link, time, _library = rig
    for handler in (ws_subscribe, ws_preview_action):
        websocket_api.async_register_command(hass, handler)
    snapshots = await hass_ws_client(hass)
    await snapshots.send_json_auto_id({"type": "curtain_studio/subscribe", "curtain": HOME})
    assert (await snapshots.receive_json())["success"]

    picture = [30] + [254] * 399  # one lit LED, top left
    await engine.play({"type": "picture", "frame": picture, "movement": "loop_left", "speed": 100})
    await first_upload(link, time)
    snap = await latest(snapshots)
    assert snap["frame"] == picture and snap["motion"] == {"movement": "loop_left", "speed": 100}

    client = await hass_ws_client(hass)
    action = {"type": "picture", "frame": snap["frame"], **snap["motion"]}
    preview = await ws_call(client, type="curtain_studio/preview_action", action=action, frames=60)
    assert len(preview["frames"]) == 20 and preview["frames"][0] == picture
    assert preview["frames"][1][19] == 30 and preview["frames"][1][0] == 254  # it rolled one LED to the left
