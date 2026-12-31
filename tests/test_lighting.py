"""One lighting mode for the home, and the lamps of the room beside the curtain in a whole show (docs/adr/033). Time is virtual."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.lighting import LEVELS, STORE_KEY, Lighting, NeedsConfirmation
from custom_components.curtain_studio.showing import showing
from custom_components.curtain_studio.ws_lighting import LIGHTING_WS

from .fakes import SONG, FakeTime
from .lamp_fakes import HOST, FakeWled, header, mode_bytes, pack
from .test_choreography import file
from .test_config_flow import add_by_wire, board  # noqa: F401 - a fixture
from .test_choreography_plays import SCENE, lane, rig, wired  # noqa: F401 - fixtures
from .test_lights_store import MADE
from .test_wired_player import play_show

SHELF = {"id": "shelf", "name": "Shelf", "wled": {"host": HOST, "pixels": 10}, "cells": 5, "strength": 0.4, "party": 1.0}
LIGHTS = [{"id": "shelf", "kind": "strip", "cells": 5}]


def light() -> bytes:
    """Red in calm, green in normal, blue in party."""
    seconds = SONG["duration"]
    body = b"".join(mode_bytes(LIGHTS, seconds, 2, lambda *_, c=colour: c) for colour in ((255, 0, 0), (0, 255, 0), (0, 0, 255)))
    song = {k: SONG[k] for k in ("title", "artist", "duration", "uris")}
    return pack(header(LIGHTS, [{"id": m, "fps": 2} for m in ("calm", "normal", "party")], song=song, choreography=MADE), body)


@pytest.fixture
async def room(hass: HomeAssistant, rig):  # noqa: F811
    """The living room: a curtain by wire and a strip."""
    rig.wled = FakeWled(rig.time, 10)
    rig.lighting = Lighting(hass, rig.choreographies, rig.time, connect=rig.wled.connect, fetch=lambda host, port: rig.wled.fetch)
    await rig.lighting.async_load()
    rig.manager.lighting = rig.lighting
    await rig.lighting.save_lamps([SHELF])
    for mode in ("normal", "party"):
        await rig.lighting.set_levels(mode, darkness=0)  # the light as it was designed
    yield rig
    await rig.time.run(rig.lighting.shutdown()) if hasattr(rig.time, "run") else await rig.lighting.shutdown()


def shown(rig) -> tuple[int, int, int]:  # noqa: F811
    """The colour of the strip's first pixel now."""
    return tuple(rig.wled.shown[-1][1][:3])


async def test_the_strip_plays_the_songs_light_in_the_mode_of_the_home(hass: HomeAssistant, room) -> None:
    await room.choreographies.lights.take(room.key, light())
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 5)
    assert shown(room) == (0, 102, 0)  # 0.4 of 255
    await room.lighting.set_mode("calm")
    await room.time.run_until(start + 8)
    assert shown(room) == pytest.approx((71, 0, 0), abs=1)
    await room.lighting.set_mode("party", accept_warning=True)
    await room.time.run_until(start + 11)
    assert shown(room) == (0, 0, 255)


def in_two_parts() -> bytes:
    """Green all the time, and strong from the middle of the song on."""
    seconds = SONG["duration"]
    song = {k: SONG[k] for k in ("title", "artist", "duration", "uris")}
    body = b"".join(mode_bytes(LIGHTS, seconds, 2, lambda _light, _cell, t: (0, 255 if t >= seconds / 2 else 128, 0)) for _ in range(2))
    return pack(header(LIGHTS, [{"id": m, "fps": 2} for m in ("normal", "party")], song=song, choreography=MADE), body)


@pytest.mark.parametrize("mode", ["normal", "party"])
async def test_the_weaker_part_of_a_song_belongs_to_the_curtain(hass: HomeAssistant, room, mode: str) -> None:
    """The owner on 2026-12-29: the best moments are those in which a few LEDs on the curtain are left and the room is dark."""
    room.key = await room.choreographies.store(file(SONG, body=bytes((0, 160, 0)) * 400 * round(SONG["duration"] * 15)))
    await room.choreographies.lights.take(room.key, in_two_parts())
    await room.lighting.set_mode(mode, accept_warning=True)
    await room.lighting.set_levels(darkness=60)
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + SONG["duration"] / 4)
    assert 0 < shown(room)[1] < 40 and max(room.board.rows(-1)) > 20  # the curtain plays on, and the strip is the weak end of its picture
    before = len(room.wled.shown)
    await room.time.run_until(start + SONG["duration"] / 2 + 5)
    assert max(max(pixels) for _at, pixels in room.wled.shown[before:]) > 100  # in party, it only flashes
    await room.lighting.set_levels(darkness=0)  # in the middle of the song
    await room.time.run_until(start + SONG["duration"] / 2 + 7)
    lit, curtain = shown(room)[1], max(room.board.rows(-1))
    await room.lighting.set_levels(brightness=25)
    await room.time.run_until(start + SONG["duration"] / 2 + 9)
    assert 0 < shown(room)[1] < 0.3 * lit
    assert max(room.board.rows(-1)) == pytest.approx(0.5**1.5 * curtain, rel=0.1)  # the curtain gets darker with the lamps


async def test_a_song_without_light_of_its_own_gets_it_from_the_curtain(hass: HomeAssistant, room) -> None:
    room.key = await room.choreographies.store(file(SONG, body=bytes((0, 0, 200)) * 400 * round(SONG["duration"] * 15)))
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 6)
    r, g, b = shown(room)
    assert b > 60 and b > 3 * max(r, g)


async def test_light_that_arrives_during_its_song_plays_at_once(hass: HomeAssistant, room) -> None:
    hass.data[DOMAIN].update(lighting=room.lighting, show_manager=room.manager, choreographies=room.choreographies)
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 5)
    now = showing(hass, room.engine)
    assert (now["kind"], now["title"], now["room_light"]) == ("own", SONG["title"], "live")
    await room.choreographies.lights.take(room.key, light())
    await room.time.run_until(start + 8)
    assert shown(room) == (0, 102, 0) and showing(hass, room.engine)["room_light"] == "designed"


async def test_scenes_light_the_room_too(hass: HomeAssistant, room) -> None:
    start = await play_show(hass, room, lane((0, SCENE)))
    await room.time.run_until(start + 10)
    assert any(max(pixels) > 20 for _at, pixels in room.wled.shown)


async def test_the_strip_gets_its_own_light_back_when_the_owner_stops_the_show(hass: HomeAssistant, room) -> None:
    await room.choreographies.lights.take(room.key, light())
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 5)
    assert room.lighting.status()["lamps"][0]["now"]["state"] == "playing"
    await room.manager.stop()
    await room.time.run_until(start + 6)
    sent = len(room.wled.shown)
    await room.time.run_until(start + 9)
    assert len(room.wled.shown) == sent and room.lighting.runner is None
    assert room.lighting.status()["lamps"][0]["now"]["state"] == "idle"


async def test_the_lamps_stay_with_the_curtain_of_their_room(hass: HomeAssistant, room) -> None:
    await room.lighting.save_lamps([SHELF], "another curtain")
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 5)
    assert room.wled.shown == [] and room.lighting.runner is None


async def test_a_strip_that_is_connected_during_a_song_joins_in(hass: HomeAssistant, room) -> None:
    """The owner connects a strip while music plays, and wants to see it work."""
    await room.lighting.save_lamps([])
    await room.choreographies.lights.take(room.key, light())
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 3)
    assert room.wled.shown == []
    await room.lighting.save_lamps([SHELF])
    await room.time.run_until(start + 6)
    assert shown(room) == (0, 102, 0)
    await room.lighting.save_lamps([{**SHELF, "enabled": False}])
    await room.time.run_until(start + 8)
    sent = len(room.wled.shown)
    await room.time.run_until(start + 9)
    assert len(room.wled.shown) == sent and room.lighting.runner is None


# ------------------------------------------------------------------ the setting
async def test_the_first_party_needs_a_confirmation(hass: HomeAssistant, hass_storage) -> None:
    lighting = Lighting(hass, time_source=FakeTime())
    with pytest.raises(NeedsConfirmation, match="seizures"):
        await lighting.set_mode("party")
    assert lighting.mode == "normal"
    await lighting.set_mode("party", accept_warning=True)
    await lighting.set_mode("calm")
    await lighting.set_mode("party")  # he has read it
    with pytest.raises(ValueError, match="disco"):
        await lighting.set_mode("disco")
    again = Lighting(hass, time_source=FakeTime())
    await again.async_load()
    assert (again.mode, again.party_accepted) == ("party", True)


async def test_each_mode_remembers_its_brightness_and_darkness(hass: HomeAssistant, hass_storage) -> None:
    lighting = Lighting(hass, time_source=FakeTime())
    assert lighting.status()["levels"] == LEVELS
    await lighting.set_mode("calm")
    await lighting.set_levels(brightness=15.4)
    await lighting.set_levels("party", darkness=90, curtain=10, strips=70)
    await lighting.set_levels(white=30)
    with pytest.raises(ValueError, match="Only Calm has the setting White"):
        await lighting.set_levels("party", white=30)
    assert lighting.setting == ("calm", 0, pytest.approx(0.164, abs=0.001))
    with pytest.raises(ValueError, match="Calm has no Darkness setting"):
        await lighting.set_levels(darkness=10)
    for wrong in (-1, 101, True, "much"):
        with pytest.raises(ValueError, match="from 0 to 100"):
            await lighting.set_levels(brightness=wrong)
    again = Lighting(hass, time_source=FakeTime())
    await again.async_load()
    assert again.levels == {
        "calm": {"curtain": 30, "strips": 15, "lamps": 15, "white": 30}, "normal": LEVELS["normal"], "party": {"curtain": 10, "strips": 70, "lamps": 50, "darkness": 90},
    }


async def test_one_brightness_from_before_becomes_three(hass: HomeAssistant, hass_storage) -> None:
    """Until 2.31 a mode had one brightness, and 50 meant the curtain as it was designed."""
    kept = {"calm": {"brightness": 100}, "normal": {"brightness": 36, "darkness": 100}, "party": {"brightness": 51, "darkness": 79}}
    hass_storage[STORE_KEY] = {"version": 1, "minor_version": 1, "key": STORE_KEY, "data": {"mode": "calm", "lamps": [], "levels": kept}}
    lighting = Lighting(hass, time_source=FakeTime())
    await lighting.async_load()
    assert lighting.levels == {
        "calm": {"curtain": 100, "strips": 100, "lamps": 100, "white": 0}, "normal": {"curtain": 72, "strips": 36, "lamps": 36, "darkness": 100},
        "party": {"curtain": 100, "strips": 51, "lamps": 51, "darkness": 79},
    }


async def test_settings_from_before_the_darkness_and_broken_ones_are_filled_in(hass: HomeAssistant, hass_storage) -> None:
    data = {"mode": "party", "party_accepted": True, "curtain": None, "lamps": [SHELF], "levels": {"calm": {"brightness": "x", "darkness": 5}, "party": None}}
    hass_storage[STORE_KEY] = {"version": 1, "minor_version": 1, "key": STORE_KEY, "data": data}
    lighting = Lighting(hass, time_source=FakeTime())
    await lighting.async_load()
    assert lighting.mode == "party" and len(lighting.lamps) == 1
    assert lighting.levels == LEVELS


async def test_lamps_that_cannot_be_read_stay_in_the_store(hass: HomeAssistant, hass_storage) -> None:
    """A mistake in the file must not cost the owner his settings."""
    broken = [{"id": "shelf"}]
    hass_storage[STORE_KEY] = {"version": 1, "minor_version": 1, "key": STORE_KEY, "data": {"mode": "calm", "party_accepted": False, "curtain": None, "lamps": broken}}
    lighting = Lighting(hass, time_source=FakeTime())
    await lighting.async_load()
    assert lighting.lamps == [] and lighting.mode == "calm"
    await lighting.set_mode("normal")
    assert hass_storage[STORE_KEY]["data"]["lamps"] == broken


async def test_a_hue_bridge_is_connected_once_and_its_key_is_told_to_nobody(hass: HomeAssistant, hass_storage) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: PLC0415

    from .test_hue import BRIDGE, HOST, LAMPS, FakeBridge  # noqa: PLC0415

    entry = MockConfigEntry(domain="hue", unique_id=BRIDGE, data={"host": HOST, "api_key": "of Home Assistant"})
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create("light", "hue", LAMPS["sofa"], suggested_object_id="sofa", config_entry=entry)
    time = FakeTime()
    bridge = FakeBridge(SimpleNamespace(time=time))
    lighting = Lighting(hass, time_source=time, hue_call=bridge.call, hue_connect=bridge.connect)
    await lighting.save_lamps([{"id": "sofa", "light": "light.sofa"}])
    assert lighting.status()["hue"] == [{"bridge": BRIDGE, "lamps": 1, "connected": False, "works": False, "problem": ""}]
    await lighting.connect_hue(BRIDGE)
    assert lighting.status()["hue"][0]["connected"] and "an-app-key" not in str(lighting.status())
    again = Lighting(hass, time_source=time, hue_call=bridge.call, hue_connect=bridge.connect)
    await again.async_load()
    assert again.status()["hue"][0]["connected"] and again.hue.stream("light.sofa") is not None
    await again.forget_hue(BRIDGE)
    assert not again.status()["hue"][0]["connected"] and "an-app-key" not in str(hass_storage[STORE_KEY]["data"])
    await lighting.shutdown()
    await again.shutdown()


async def test_the_panels_commands(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    lighting = Lighting(hass, time_source=FakeTime())
    hass.data.setdefault(DOMAIN, {})["lighting"] = lighting
    assert await async_setup_component(hass, "websocket_api", {})
    for command in LIGHTING_WS:
        websocket_api.async_register_command(hass, command)
    client = await hass_ws_client(hass)

    async def ask(command: str, **more):
        await client.send_json_auto_id({"type": f"curtain_studio/{command}", **more})
        return await client.receive_json()

    status = (await ask("lighting"))["result"]
    assert (status["mode"], status["modes"], status["lamps"]) == ("normal", ["calm", "normal", "party"], [])
    refused = await ask("lighting/mode", mode="party")
    assert refused["error"]["code"] == "warning" and "seizures" in refused["error"]["message"]
    assert (await ask("lighting/mode", mode="party", accept_warning=True))["result"]["mode"] == "party"
    assert (await ask("lighting/mode", mode="disco"))["error"]["code"] == "invalid"
    saved = (await ask("lighting/lamps", lamps=[SHELF]))["result"]["lamps"][0]
    assert saved["wled"]["pixels"] == 10 and saved["now"]["state"] == "idle"
    assert (await ask("lighting/levels", brightness=70, darkness=20))["result"]["levels"]["party"] == {"curtain": 100, "strips": 70, "lamps": 70, "darkness": 20}
    assert (await ask("lighting/levels", mode="calm", brightness=10))["result"]["levels"]["calm"] == {"curtain": 20, "strips": 10, "lamps": 10, "white": 0}
    assert (await ask("lighting/levels", curtain=10))["result"]["levels"]["party"] == {"curtain": 10, "strips": 70, "lamps": 70, "darkness": 20}
    assert "from 0 to 100" in (await ask("lighting/levels", brightness=170))["error"]["message"]
    wrong = await ask("lighting/lamps", lamps=[{**SHELF, "wled": {"host": "http://x", "pixels": 10}}])
    assert "without http://" in wrong["error"]["message"] and len(lighting.lamps) == 1
    assert status["hue"] == []
    no_lamp = await ask("lighting/hue/connect", bridge="001788fffe000001")
    assert "Connect a lamp first" in no_lamp["error"]["message"]
    assert (await ask("lighting/hue/forget", bridge="001788fffe000001"))["result"]["hue"] == []
    await client.send_json_auto_id({"type": "curtain_studio/lighting/subscribe"})
    assert (await client.receive_json())["success"] and (await client.receive_json())["event"]["mode"] == "party"
    await lighting.set_mode("calm")
    assert (await client.receive_json())["event"]["mode"] == "calm"
    await lighting.shutdown()


async def test_light_with_music_is_a_switch_that_tells_buttons_who_plays(hass: HomeAssistant, board) -> None:  # noqa: F811
    await add_by_wire(hass, board)
    entity = er.async_get(hass).async_get_entity_id("switch", DOMAIN, "light_with_music")
    lighting = hass.data[DOMAIN]["lighting"]
    await lighting.save_lamps([SHELF])
    await hass.async_block_till_done()
    state = hass.states.get(entity)
    assert state.state == "on" and (state.attributes["playing"], state.attributes["normal_light"]) == ([], [])
    await hass.services.async_call("switch", "turn_off", {"entity_id": entity}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "off" and hass.data[DOMAIN]["shows"].light_with_music is False
    await hass.services.async_call("switch", "turn_on", {"entity_id": entity}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "on"
    await hass.services.async_call(DOMAIN, "release_lamps", {"lamps": ["shelf"]}, blocking=True)
    await hass.services.async_call(DOMAIN, "rejoin_lamps", {"lamps": ["shelf"]}, blocking=True)
    assert lighting.room.normal_light() == [] and state.attributes["active"] is False, "it does not play, so there is nothing to take"
    with pytest.raises(ServiceValidationError, match="There is no lamp attic. These lamps play along: shelf"):
        await hass.services.async_call(DOMAIN, "release_lamps", {"lamps": ["shelf", "attic"]}, blocking=True)


async def test_the_mode_is_an_entity_and_an_action(hass: HomeAssistant, board) -> None:  # noqa: F811
    """For dashboards, automations and a button on the wall. Two curtains have one mode."""
    await add_by_wire(hass, board)
    entity = er.async_get(hass).async_get_entity_id("select", DOMAIN, "lighting_mode")
    assert hass.states.get(entity).state == "normal" and hass.states.get(entity).attributes["options"] == ["calm", "normal", "party"]
    await hass.services.async_call("select", "select_option", {"entity_id": entity, "option": "calm"}, blocking=True)
    assert hass.data[DOMAIN]["lighting"].mode == "calm" and hass.states.get(entity).state == "calm"
    with pytest.raises(ServiceValidationError, match="seizures"):
        await hass.services.async_call("select", "select_option", {"entity_id": entity, "option": "party"}, blocking=True)
    with pytest.raises(ServiceValidationError, match="seizures"):
        await hass.services.async_call(DOMAIN, "set_lighting_mode", {"mode": "party"}, blocking=True)
    assert hass.states.get(entity).state == "calm"
    await hass.services.async_call(DOMAIN, "set_lighting_mode", {"mode": "party", "accept_warning": True}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "party"
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "set_lighting_mode", {"mode": "disco"}, blocking=True)
    # The same for its settings: an evening with little light on one button.
    def number(key: str) -> str | None:
        return er.async_get(hass).async_get_entity_id("number", DOMAIN, f"lighting_{key}")

    bright, dark = number("curtain"), number("darkness")
    assert number("strips") is number("lamps") is None  # there are none yet
    await hass.data[DOMAIN]["lighting"].save_lamps([SHELF])
    await hass.async_block_till_done()
    assert hass.states.get(number("strips")).state == "50" and number("lamps") is None
    assert hass.states.get(dark).state == "70"
    await hass.services.async_call("number", "set_value", {"entity_id": dark, "value": 40}, blocking=True)
    assert hass.data[DOMAIN]["lighting"].levels["party"]["darkness"] == 40
    await hass.services.async_call(DOMAIN, "set_lighting_mode", {"mode": "calm", "brightness": 15}, blocking=True)
    await hass.async_block_till_done()
    assert (hass.states.get(bright).state, hass.states.get(dark).state) == ("30", "unavailable")
    with pytest.raises(ServiceValidationError, match="Calm has no Darkness setting"):
        await hass.services.async_call(DOMAIN, "set_lighting_mode", {"mode": "calm", "darkness": 15}, blocking=True)
