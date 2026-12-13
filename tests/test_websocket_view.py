"""The panel's commands for the visible area, playlist placements and Duplicate playlist, through Home
Assistant's own websocket client (CLAUDE.md: every new panel call gets a round trip)."""

from __future__ import annotations

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio import ws_info
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.library import Library
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.view import CurtainView, to_curtain
from custom_components.curtain_studio.ws import EXTRA_WS

from .conftest import GARAGE, HOME
from .fakes import FakeLink, FakeTime, frame_of
from .test_runner import run_out

WINDOW = {"x": 3, "y": 5, "width": 15, "height": 15, "mirror": True, "flip_vertical": False, "size": "fit"}


@pytest.fixture
async def ws(hass: HomeAssistant, hass_storage, hass_ws_client):
    """Two curtains with config entries, the panel's commands registered, and a real websocket client."""
    time = FakeTime()
    data = hass.data.setdefault(DOMAIN, {})
    data["library"] = Library(hass)
    pool = data.setdefault("engines", {})
    entries = {}
    for address, title in ((HOME, "Home"), (GARAGE, "Garage")):
        entry = MockConfigEntry(domain=DOMAIN, unique_id=address, data={"address": address}, title=title)
        entry.add_to_hass(hass)
        engine = CurtainEngine(hass, FakeLink(time, address), title, entry.entry_id)
        engine.time = time
        pool[address] = engine
        entries[address] = entry
    for handler in (*EXTRA_WS, ws_info):
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    yield client, entries
    for engine in pool.values():
        await run_out(time, engine.stop())


async def call(client, **msg):
    await client.send_json_auto_id(msg)
    return await client.receive_json()


async def test_saving_a_curtains_view_goes_through_the_websocket(hass: HomeAssistant, ws) -> None:
    client, entries = ws
    reply = await call(client, type="curtain_studio/curtain_view/save", curtain=HOME, view=WINDOW)
    assert reply["success"], reply
    assert reply["result"] == {"curtain": HOME, "view": WINDOW}
    assert entries[HOME].options["view"] == WINDOW
    assert "view" not in entries[GARAGE].options

    info = await call(client, type="curtain_studio/info")
    views = {c["address"]: c["view"] for c in info["result"]["curtains"]}
    assert views[HOME] == WINDOW and views[GARAGE] == CurtainView().as_dict()


async def test_a_wrong_view_comes_back_as_a_readable_error(hass: HomeAssistant, ws) -> None:
    client, _entries = ws
    reply = await call(client, type="curtain_studio/curtain_view/save", curtain=HOME, view={"x": 10, "width": 15})
    assert not reply["success"]
    assert reply["error"]["code"] == "invalid" and "visible area" in reply["error"]["message"]
    # One curtain at a time: "all" is refused when there are two.
    reply = await call(client, type="curtain_studio/curtain_view/save", curtain="all", view=WINDOW)
    assert not reply["success"] and "Pick one curtain" in reply["error"]["message"]


async def test_a_preview_shows_what_the_curtains_leds_would_get(hass: HomeAssistant, ws) -> None:
    client, _entries = ws
    await call(client, type="curtain_studio/curtain_view/save", curtain=HOME, view=WINDOW)
    action = {"type": "picture", "frame": frame_of(30)}
    place = {"size": 5, "x": 13, "y": 15}
    reply = await call(client, type="curtain_studio/preview_action", action=action, curtain=HOME, place=place)
    assert reply["success"], reply
    expected, _ = to_curtain(frame_of(30), "still", CurtainView.from_dict(WINDOW), place)
    assert reply["result"]["frames"] == [expected] and reply["result"]["placed"] is True

    # Without a curtain the preview is the picture as drawn (the stage's motion imitation sends the LEDs' own).
    plain = await call(client, type="curtain_studio/preview_action", action=action)
    assert plain["result"]["frames"] == [frame_of(30)] and plain["result"]["placed"] is False

    wrong = await call(client, type="curtain_studio/preview_action", action=action, curtain=HOME, place={"size": 99})
    assert not wrong["success"] and "size" in wrong["error"]["message"]


async def test_playlist_steps_with_placements_and_duplicate_go_through_the_websocket(hass: HomeAssistant, ws) -> None:
    client, _entries = ws
    item = await call(client, type="curtain_studio/library/save", name="Tree", action={"type": "picture", "frame": frame_of(60)})
    item_id = item["result"]["item_id"]
    saved = await call(
        client,
        type="curtain_studio/playlist/save",
        name="Window",
        steps=[{"item": item_id, "seconds": 30, "place": {"size": "original", "x": 0, "y": 0, "mirror": None}}],
    )
    assert saved["success"], saved
    playlist_id = saved["result"]["playlist_id"]

    copy = await call(client, type="curtain_studio/playlist/duplicate", playlist_id=playlist_id)
    assert copy["success"], copy
    library = hass.data[DOMAIN]["library"]
    duplicate = library.playlist(copy["result"]["playlist_id"])
    assert duplicate["name"] == "Window (copy)"
    assert duplicate["steps"] == [{"item": item_id, "seconds": 30.0, "place": {"size": "original", "x": 0, "y": 0}}]

    named = await call(client, type="curtain_studio/playlist/duplicate", playlist_id=playlist_id, name="Garage")
    assert library.playlist(named["result"]["playlist_id"])["name"] == "Garage"
    missing = await call(client, type="curtain_studio/playlist/duplicate", playlist_id="nope")
    assert not missing["success"] and "not found" in missing["error"]["message"]
