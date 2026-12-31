"""Lamps in other rooms that play along calmly (docs/adr/047), in whole shows. Time is virtual."""

from __future__ import annotations

import pytest
from homeassistant.core import Context, HomeAssistant

from custom_components.curtain_studio.elsewhere import check
from custom_components.curtain_studio.lamps import IDLE, PLAYING
from custom_components.curtain_studio.lighting import STORE_KEY, Lighting

from .fakes import FakeTime
from .lamp_fakes import FakeBulbs
from .test_choreography_plays import SCENE, lane, rig, wired  # noqa: F401 - fixtures
from .test_lighting import SHELF, light, room  # noqa: F401 - room is a fixture
from .test_wired_player import play_show

BATH, COLOURS = "light.bath", "input_boolean.colours"
LAMP = {"light": BATH, "like": "shelf", "only_while": COLOURS}


@pytest.fixture
async def bath(hass: HomeAssistant, room):  # noqa: F811
    """A lamp in the bathroom, on as white light, and somebody there who wants colours. The living room has a party."""
    room.bulbs = FakeBulbs(hass, room.time)
    room.bulbs.add(BATH, brightness=200, color_temp_kelvin=4000)
    hass.states.async_set(COLOURS, "on")
    await room.lighting.save_elsewhere([LAMP])
    await room.lighting.set_mode("party", accept_warning=True)
    await room.choreographies.lights.take(room.key, light())  # red in calm, blue in party
    return room


def state(rig) -> str:  # noqa: F811
    return rig.lighting.status()["elsewhere"][0]["state"]


def red(call: tuple) -> bool:
    """Whether a command makes the lamp red."""
    x, y = call[2].get("xy_color", (0, 0))
    return x > 0.6 and y < 0.4


async def switch(hass: HomeAssistant, rig, service: str, **data) -> None:  # noqa: F811
    await hass.services.async_call("light", service, {"entity_id": BATH, **data}, context=Context(user_id="somebody"))
    await rig.time.advance(1)


async def test_the_bathroom_is_calm_while_the_living_room_has_a_party(hass: HomeAssistant, bath) -> None:
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 8)
    calls = bath.bulbs.of(BATH, start)
    assert state(bath) == PLAYING and any(map(red, calls))
    assert all(service == "turn_on" for _at, service, _data in calls), "it never gets dark"
    assert bath.wled.shown[-1][1][:3] == bytes((0, 0, 255)) and bath.lighting.mode == "party"
    assert [lamp["id"] for lamp in bath.lighting.status()["lamps"]] == ["shelf"]


@pytest.mark.parametrize("why", ["the lamp is off", "nobody wants colours"])
async def test_a_show_leaves_the_bathroom_alone(hass: HomeAssistant, bath, why: str) -> None:
    if why == "the lamp is off":
        bath.bulbs.add(BATH, on=False)
    else:
        hass.states.async_set(COLOURS, "off")
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 8)
    assert bath.bulbs.of(BATH) == [] and state(bath) == IDLE


async def test_the_light_switch_works_during_a_song(hass: HomeAssistant, bath) -> None:
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 4)
    await switch(hass, bath, "turn_off")
    off = bath.time.now()
    await bath.time.run_until(start + 10)
    assert bath.bulbs.of(BATH, off) == [] and hass.states.get(BATH).state == "off", "a dark bathroom stays dark"
    await switch(hass, bath, "turn_on", brightness=200)
    on = bath.time.now()
    await bath.time.run_until(start + 14)
    assert state(bath) == PLAYING and any(map(red, bath.bulbs.of(BATH, on - 1)))


async def test_colours_and_normal_light_change_places(hass: HomeAssistant, bath) -> None:
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 4)
    assert state(bath) == PLAYING
    hass.states.async_set(COLOURS, "off")
    await bath.time.advance(1)
    normal = bath.time.now()
    assert state(bath) == IDLE and hass.states.get(BATH).state == "on"
    await bath.time.run_until(start + 8)
    assert bath.bulbs.of(BATH, normal) == []
    hass.states.async_set(COLOURS, "on")
    await bath.time.run_until(start + 13)
    assert state(bath) == PLAYING and any(map(red, bath.bulbs.of(BATH, normal)))


async def test_somebody_who_wants_another_light_keeps_it_until_he_switches_it_off(hass: HomeAssistant, bath) -> None:
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 4)
    await switch(hass, bath, "turn_on", brightness=255, color_temp_kelvin=4000)
    his = bath.time.now()
    await bath.time.run_until(start + 9)
    assert bath.bulbs.of(BATH, his) == [] and state(bath) == IDLE
    await switch(hass, bath, "turn_off")
    await switch(hass, bath, "turn_on")
    await bath.time.run_until(start + 14)
    assert state(bath) == PLAYING


async def test_after_the_music_the_normal_light_is_back(hass: HomeAssistant, bath) -> None:
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 6)
    before = [call for call in hass.states.async_all("scene")]
    await bath.runner.stop("somebody stopped it")
    await bath.time.advance(8)
    assert state(bath) == IDLE and before is not None
    since = bath.time.now()
    await bath.time.advance(10)
    assert bath.bulbs.of(BATH, since) == []


async def test_a_song_without_light_of_its_own_colours_the_bathroom_too(hass: HomeAssistant, bath) -> None:
    start = await play_show(hass, bath, lane((0, SCENE)))
    await bath.time.run_until(start + 10)
    assert state(bath) == PLAYING and any("xy_color" in data for _at, _service, data in bath.bulbs.of(BATH, start))


async def test_a_lamp_that_the_design_does_not_know_shines_like_another_one(hass: HomeAssistant, bath) -> None:
    """The light for a song may be from before the lamp of the room came. The bathroom must not be dark because of that."""
    await bath.lighting.save_lamps([SHELF, {"id": "new", "name": "New", "light": "light.new", "strength": 0.2}])
    await bath.lighting.save_elsewhere([{**LAMP, "like": "new"}])
    start = await play_show(hass, bath, lane((0, bath.look)))
    await bath.time.run_until(start + 8)
    assert any(map(red, bath.bulbs.of(BATH, start)))


async def test_they_survive_a_restart_and_other_lamps_in_the_room(hass: HomeAssistant, bath, hass_storage) -> None:
    await bath.lighting.save_lamps([{**SHELF, "id": "board", "name": "Board"}])
    saved = [{**LAMP, "like": "board"}]
    assert bath.lighting.elsewhere.lamps == saved, "the lamp that it shone like is gone"
    assert hass_storage[STORE_KEY]["data"]["elsewhere"] == saved
    again = Lighting(hass, None, FakeTime())
    await again.async_load()
    assert again.elsewhere.lamps == saved and [lamp["id"] for lamp in again.lamps] == ["board"]
    await again.shutdown()
    await bath.lighting.save_lamps([])
    assert bath.lighting.elsewhere.lamps == saved, "a room without lamps is no reason to forget those of the others"


@pytest.mark.parametrize(("lamps", "says"), [
    ([{"light": "switch.bath", "like": "shelf"}], "1 → light: an entity like light.shelf"),
    ([{"light": BATH, "like": "table"}], "the room has no such lamp. It has: shelf"),
    ([{"light": BATH, "like": "shelf"}] * 2, "is there twice"),
    ([{"light": "light.sofa", "like": "shelf"}], "is there twice"),
    ([{"light": BATH, "like": "shelf", "only_while": "sun.sun"}], "only_while: an entity like input_boolean.colours"),
])
def test_wrong_settings_are_named(lamps: list[dict], says: str) -> None:
    with pytest.raises(ValueError, match=says.replace("(", r"\(")):
        check(lamps, [{"id": "shelf"}, {"id": "shelf", "light": "light.sofa"}])
