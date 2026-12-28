"""The room of the 3D preview (docs/adr/029): the server's check of a room file, what is stored, and the panel's commands."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.room import MAX_BYTES, MAX_HEAVY_BYTES, Room, check
from custom_components.curtain_studio.ws_room import ROOM_WS

from .test_choreography import desk, file  # noqa: F401 - desk is a fixture
from .test_setup import setup_two_curtains
from .test_worker_api import KEY

CASES = json.loads((Path(__file__).parent / "fixtures" / "room_files.json").read_text(encoding="utf-8"))
ROOM: dict[str, Any] = CASES["room"]
IMAGE: str = ROOM["images"]["oak"]


def changed(case: dict[str, Any]) -> dict[str, Any]:
    room = copy.deepcopy(ROOM)
    if not case["path"]:
        return room
    place: Any = room
    for step in case["path"][:-1]:
        place = place[step]
    if case.get("remove"):
        del place[case["path"][-1]]
    else:
        place[case["path"][-1]] = case["value"]
    return room


def light(room: dict[str, Any], **more: Any) -> dict[str, Any]:
    """Without the heavy part of the file."""
    return {**{key: value for key, value in room.items() if key not in ("images", "models")}, **more}


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda case: case["name"])
def test_the_server_reads_a_room_file_as_the_page_does(case: dict[str, Any]) -> None:
    """The page's side of the same cases is in test_room_frontend.py."""
    if case["fine"]:
        assert check(changed(case)) == changed(case)  # nothing is added or dropped: the page gets back what it sent
    else:
        with pytest.raises(ValueError, match="cannot be saved"):
            check(changed(case))


def test_a_mistake_is_named_by_its_place() -> None:
    room = copy.deepcopy(ROOM)
    room["boxes"][1]["size"] = [1, 0, 1]
    with pytest.raises(ValueError, match=r"boxes → 2 → size"):
        check(room)


def test_what_the_page_knows_and_the_server_does_not_is_kept() -> None:
    room = {**copy.deepcopy(ROOM), "sockets": {"group": "gu10", "bulbs": 3}}
    room["lights"][1]["curtain"] = "AA:BB:CC:DD:EE:01"
    assert check(room) == room


def test_a_file_that_is_too_large_is_refused() -> None:
    with pytest.raises(ValueError, match="without its images and models it is larger than 512 KB"):
        check({**ROOM, "note": "x" * MAX_BYTES})
    half = MAX_HEAVY_BYTES // 2
    check({**ROOM, "images": {"oak": IMAGE + "A" * half}})
    with pytest.raises(ValueError, match="images and models are larger than 3 MB"):  # one message carries both
        check({**ROOM, "images": {"oak": IMAGE + "A" * half}, "models": {"stool": {**ROOM["models"]["stool"], "note": "x" * half}}})


async def test_a_room_without_images_and_models_keeps_the_stored_ones(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """A slider saves the room after every move: it must neither send two megabytes nor lose the images and models."""
    store = Room(hass)
    await store.async_load()
    assert store.file is None
    with pytest.raises(ValueError, match="uses the image “oak”"):  # nothing is stored that it could keep
        await store.save(light(ROOM))
    with pytest.raises(ValueError, match="uses the model “stool”"):
        await store.save(light(ROOM, images=ROOM["images"]))
    assert store.file is None and not hass_storage
    await store.save(ROOM)
    await store.save(light(ROOM, name="Moved"))
    assert store.file == {**ROOM, "name": "Moved"}
    assert not {"images", "models"} & set(hass_storage[f"{DOMAIN}.room"]["data"]["room"])
    again = Room(hass)
    await again.async_load()
    assert again.file == store.file
    # They leave with an empty list, once nothing uses them.
    with pytest.raises(ValueError, match="uses the image “oak”"):
        await again.save({**ROOM, "images": {}})
    with pytest.raises(ValueError, match="uses the model “stool”"):
        await again.save({**ROOM, "models": {}})
    assert again.file == store.file
    plain = light(ROOM, images={}, drawings=[], materials={**ROOM["materials"], "oak": {"color": "#c3a88d"}})
    await again.save(plain)
    assert again.file == light(plain, models=ROOM["models"])
    await again.save({**plain, "models": {}, "objects": []})
    assert again.file == light(plain, objects=[])


async def test_the_integration_sets_the_room_up(hass: HomeAssistant) -> None:
    await setup_two_curtains(hass)
    assert isinstance(hass.data[DOMAIN]["room"], Room)
    assert {f"{DOMAIN}/room", f"{DOMAIN}/room/save", f"{DOMAIN}/choreographies/beats"} <= set(hass.data["websocket_api"])


@pytest.fixture
async def commands(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """The room's commands with Home Assistant's real web server, which the whole setup's tests replace."""
    hass.data.setdefault(DOMAIN, {})["room"] = Room(hass)
    for handler in ROOM_WS:
        websocket_api.async_register_command(hass, handler)


async def test_the_panel_loads_and_saves_the_room(hass: HomeAssistant, commands: None, hass_ws_client) -> None:
    client = await hass_ws_client(hass)

    async def ask(command: str, **fields: Any) -> dict[str, Any]:
        await client.send_json_auto_id({"type": f"{DOMAIN}/{command}", **fields})
        return await client.receive_json()

    assert (await ask("room"))["result"] == {"room": None}
    assert (await ask("room/save", room=ROOM))["success"]
    assert (await ask("room"))["result"] == {"room": ROOM}
    wrong = await ask("room/save", room={**ROOM, "spaces": []})
    assert not wrong["success"] and "spaces" in wrong["error"]["message"]
    assert (await ask("room"))["result"] == {"room": ROOM}  # a refused file changes nothing


async def test_only_an_administrator_saves_the_room(hass: HomeAssistant, commands: None, hass_ws_client, hass_read_only_access_token: str) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": f"{DOMAIN}/room/save", "room": ROOM})
    reply = await client.receive_json()
    assert not reply["success"] and reply["error"]["code"] == "unauthorized"
    await client.send_json_auto_id({"type": f"{DOMAIN}/room"})
    assert (await client.receive_json())["result"] == {"room": None}


async def test_the_preview_gets_the_beats_of_a_choreography(hass: HomeAssistant, desk, hass_ws_client) -> None:  # noqa: F811
    client = await hass_ws_client(hass)
    beats = {"times": [0.5, 1.0, 1.5, 2.0, 2.5], "bars": [0, 4]}
    await desk.store.store(file(beats=beats))
    await client.send_json_auto_id({"type": f"{DOMAIN}/choreographies/beats", "song_key": KEY})
    assert (await client.receive_json())["result"] == beats
    assert await desk.store.bars(KEY) == [0.5, 2.5]
    await client.send_json_auto_id({"type": f"{DOMAIN}/choreographies/beats", "song_key": KEY, "universal_id": "none"})
    assert not (await client.receive_json())["success"]
