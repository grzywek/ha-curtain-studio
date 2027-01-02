"""Light without music, in a mood that somebody chooses (ambience.py, docs/adr/050). Time is virtual."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio import ambience_light
from custom_components.curtain_studio.ambience import Ambience
from custom_components.curtain_studio.ambience_light import COLOURED_FROM, Mood, heads, on_curtain, places, read
from custom_components.curtain_studio.background import LEAVE_S, PAUSED_S, QUIET_S
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.lighting import Lighting
from custom_components.curtain_studio.lights_file import MODES
from custom_components.curtain_studio.runner import ShowManager
from custom_components.curtain_studio.showing import showing
from custom_components.curtain_studio.showmodel import ShowStore
from custom_components.curtain_studio.ws_lighting import ws_ambience_set

from .test_choreography_plays import lane, rig, wired  # noqa: F401 - fixtures
from .test_config_flow import add_by_wire, board  # noqa: F401 - a fixture
from .test_tv import GREEN, SHELF, SOFA, curtain, home, strip  # noqa: F401 - a fixture
from .test_wired_player import play_show

MOST_LOAD = 68_000  # docs/curtain-by-wire-pictures.md
ALL = [mood["id"] for mood in heads()]


# ------------------------------------------------------------------- the files
@pytest.mark.parametrize("name", ALL)
def test_each_mood_flows_and_suits_the_curtain(name: str) -> None:
    """Nothing may flash or jump, also where the loop begins again. The owner asked for light that is there all evening."""
    mood = read(name)
    steps, each = (1800, 1 / 15) if mood.repeats == 0 else (900, mood.seconds / 900)
    before, most = None, 0.0
    for n in range(steps + 2):  # and a little further, over the seam
        now = mood.picture(n * each)
        assert sum(now) < MOST_LOAD
        if before is not None:
            most = max(most, sum(abs(a - b) for a, b in zip(now, before, strict=True)) / 1200)
        before = now
    assert most < 2.5  # of 255, from one picture to the next, on average over the curtain


def test_dusk_ends_in_the_dark_and_no_other_mood_ends() -> None:
    assert [(mood["id"], mood["minutes"]) for mood in heads() if mood["minutes"]] == [("dusk", 30), ("dawn", 30)]
    dusk, out = read("dusk"), []
    assert dusk.seconds == 1800 and not dusk.over(1799) and dusk.over(1800)
    assert not any(on_curtain(dusk, 1799, 1.0))
    dusk.light(1799, list(range(dusk.cells + 3)), out)
    assert max(out) < 0.001
    assert not read("embers").over(1e9) and not read("dawn").over(1e9)


def test_dawn_rises_slowly_and_stays_a_bright_morning() -> None:
    """Whoever wakes up by it needs the light. So it must not begin again in the dark, and nothing may jump where its last two minutes begin again."""
    dawn, out = read("dawn"), []
    light = []
    for second in (0, 300, 600, 900, 1200, 1500, 1799, 1801, 5000, 100_000):
        dawn.light(second, [dawn.cells], out)
        light.append(sum(dawn.picture(second)) / 1000 + 100 * sum(out))
    assert light[0] < 1 and light[:7] == sorted(light[:7]) and light[1] < light[6] / 10
    assert min(light[7:]) > 0.9 * light[6]
    before, after = dawn.picture(1799.9), dawn.picture(1800.1)
    assert max(abs(a - b) for a, b in zip(before, after, strict=True)) < 4


def test_a_falling_star_crosses_the_sky_now_and_then() -> None:
    mood, falls, last = read("shooting_stars"), 0, -99.0
    for n in range(1800):
        now, before = mood.picture(n / 15), mood.picture(n / 15 - 1 / 15)
        if sum(1 for a, b in zip(now, before, strict=True) if a - b > 60) > 3:
            falls += n / 15 - last > 4
            last = n / 15
    assert 6 <= falls <= 12  # in two minutes


@pytest.mark.parametrize("name", ALL)
def test_the_lamp_that_people_sit_under_is_warm_in_every_mood(name: str) -> None:
    """Nobody looks good in green or blue light from above."""
    mood, out, lit = read(name), [], 0
    for part in range(20):
        mood.light(mood.seconds * part / 20, [mood.cells], out)
        red, green, blue = out
        assert red > green > blue or red < 0.02  # at the beginning of Dawn and at the end of Dusk, it is off
        lit += red > 0.02
    assert lit > 8


def test_strips_are_windows_onto_one_way_and_lamps_have_a_side() -> None:
    lamps = [
        {"id": "near", "wled": {}, "cells": 5, "way": [0.5, 0.9], "side": [0, 0]}, {"id": "back", "wled": {}, "cells": 5, "way": [0.9, 0.5], "side": [0, 0]},
        {"id": "across", "wled": {}, "cells": 5, "way": [0.5, 0.9], "side": [1, 1]}, {"id": "long", "wled": {}, "cells": 30, "way": [9, 9], "side": [0, 0]},
        {"id": "sofa", "cells": 1, "way": [1, 1], "side": [0.1, 0.1]}, {"id": "screen", "cells": 1, "way": [1, 1], "side": [0.9, 0.9]},
        {"id": "other", "cells": 1, "way": [2, 2], "side": [0.9, 0.9]}, {"id": "nowhere", "cells": 1, "way": [0, 0], "side": [0.5, 0.5]},
    ]
    found = places(lamps, 140)
    assert found["near"] == [7, 8, 9, 10, 11] and found["back"] == [11, 10, 9, 8, 7]
    assert found["across"][0] == 7 + ambience_light.ACROSS
    assert found["long"][:16] == [*range(126, 140), 139, 138]  # beyond its end, the way comes back
    assert (found["sofa"], found["screen"], found["other"], found["nowhere"]) == ([140], [141], [142], [140])  # without a place, a lamp is warm
    assert COLOURED_FROM > 0.5


def test_a_file_that_is_not_whole_is_refused() -> None:
    data = (ambience_light.FOLDER / "embers.csam").read_bytes()
    for broken in (b"CSCH" + data[4:], data[:4] + b"\x02" + data[5:]):
        with pytest.raises(ValueError, match="no mood"):
            Mood(broken)


# ------------------------------------------------------------------- the room
@pytest.fixture
async def room(hass: HomeAssistant, home):  # noqa: F811
    """The room of the television's tests, with its projector still off."""
    home.ambience = home.lighting.ambience = Ambience(hass, home.manager, home.lighting, None, home.tv.auto_shows)
    home.ambience.time = home.time
    await home.ambience.async_load()
    yield home
    await do(home, home.ambience.shutdown())


async def do(room, work, seconds: float = 5) -> None:
    """Something that waits for the time of the room."""
    task = asyncio.get_running_loop().create_task(work)
    await room.time.advance(seconds)
    assert task.done()
    task.result()


async def test_a_mood_lights_the_whole_room_until_it_is_switched_off(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("golden_hour"))
    assert room.ambience.status()["state"] == "playing" and room.ambience.status()["text"] == ""
    red, green, blue = strip(room)
    assert red > green > blue and red > 30
    assert curtain(room)[0] > 10_000 and hass.states.get("light.sofa").state == "on"
    shown = showing(hass, room.engine)
    assert (shown["kind"], shown["choreography"], room.engine.status["item"]) == ("ambience", "Golden hour", "Ambience: Golden hour")
    await do(room, room.ambience.choose(None))
    await room.time.advance(LEAVE_S + 2)
    assert room.ambience.status()["state"] == "off" and not room.wled.live
    assert hass.states.get("light.sofa").state == "off" and hass.states.get(room.board.entity_id).state == "off"


async def test_a_lamp_that_was_on_joins_in_and_gets_its_light_back(hass: HomeAssistant, room) -> None:
    room.bulbs.add("light.sofa", on=True)
    await do(room, room.ambience.choose("embers"))
    assert room.lighting.room.status()[1]["state"] == "playing"
    await do(room, room.ambience.choose(None), 8)
    assert hass.states.get("light.sofa").state == "on"


async def test_music_comes_first_and_the_mood_comes_back(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("lagoon"))
    start = await play_show(hass, room, lane((0, room.look)))
    await room.time.run_until(start + 3)
    assert room.ambience.status()["state"] == "waiting" and room.lighting.runner is room.runner
    assert room.ambience.status()["text"] == "The lights are following the music. Lagoon comes back when it ends."
    before = room.engine.job_serial
    await room.time.run_until(start + 30)
    assert room.engine.job_serial == before  # nobody else sends anything to the curtain
    await do(room, room.runner.stop("the music ended"), QUIET_S - 2)
    assert room.ambience.status()["state"] == "waiting"
    await room.time.advance(10)
    assert room.ambience.status()["state"] == "playing" and strip(room)[2] > strip(room)[0]
    assert PAUSED_S > QUIET_S


async def test_the_television_comes_first_and_hands_over_without_a_dark_moment(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("golden_hour"))
    room.projector.show(GREEN)
    await room.time.advance(6)
    assert room.tv.state == "playing" and strip(room)[1] > 90 and strip(room)[0] == 0
    assert room.ambience.status()["text"] == "The lights are following the television. Golden hour comes back when it ends."
    room.projector.off()
    darkest = 255
    for _ in range(80):
        await room.time.advance(0.1)
        darkest = min(darkest, sum(strip(room)))
    assert room.ambience.status()["state"] == "playing" and darkest > 20
    assert strip(room)[0] > strip(room)[1] and curtain(room)[0] > 10_000


async def test_another_mood_passes_over_and_has_its_own_name(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("golden_hour"))
    darkest = 1e9
    task = asyncio.get_running_loop().create_task(room.ambience.choose("lagoon"))
    for _ in range(50):
        await room.time.advance(0.1)
        darkest = min(darkest, sum(curtain(room)))
    assert task.done() and room.engine.status["item"] == "Ambience: Lagoon"
    assert darkest > 3000 and curtain(room)[2] > curtain(room)[0] and strip(room)[2] > strip(room)[0]


async def test_dusk_puts_everything_out_for_good(hass: HomeAssistant, room) -> None:
    """Somebody has fallen asleep: a lamp that was on before must not come on again."""
    room.bulbs.add("light.sofa", on=True)
    await do(room, room.ambience.choose("dusk"))
    assert room.ambience.status()["state"] == "playing" and curtain(room)[0] > 10_000
    room.ambience._began -= 1785  # noqa: SLF001 - as after a restart of Home Assistant, half an hour later
    lit = []
    for _ in range(40):
        await room.time.advance(1)
        lit.append(hass.states.get("light.sofa").state == "on" and hass.states.get("light.sofa").attributes.get("brightness", 0) > 3)
    assert room.ambience.chosen is None and room.ambience.status()["state"] == "off" and not room.wled.live
    assert hass.states.get("light.sofa").state == "off" and hass.states.get(room.board.entity_id).state == "off" and not any(lit[20:])
    # The next one gives back what was before, as always.
    room.bulbs.add("light.sofa", on=True)
    await do(room, room.ambience.choose("embers"))
    await do(room, room.ambience.choose(None), 8)
    assert hass.states.get("light.sofa").state == "on"


async def test_dawn_stays_on_after_its_half_hour(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("dawn"))
    assert room.ambience.status()["state"] == "playing" and sum(strip(room)) == 0 and room.wled.live
    room.ambience._began -= 1795  # noqa: SLF001 - as after a restart of Home Assistant, half an hour later
    await room.time.advance(20)
    assert room.ambience.status()["state"] == "playing" and room.ambience.chosen == "dawn"
    assert sum(strip(room)) > 100 and sum(curtain(room)) > 30_000 and hass.states.get("light.sofa").state == "on"


async def test_brightness_counts_at_once_and_for_all_moods(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("golden_hour"))
    strips, pictures = sum(strip(room)), sum(curtain(room))
    await do(room, room.ambience.set_brightness(20))
    assert sum(strip(room)) < strips / 3 and sum(curtain(room)) < pictures / 2
    await do(room, room.ambience.set_brightness(100))
    assert sum(strip(room)) > strips * 1.3
    for wrong in (-1, 101, True):
        with pytest.raises(ValueError, match="0 to 100"):
            await room.ambience.set_brightness(wrong)
    with pytest.raises(ValueError, match="no mood party"):
        await room.ambience.choose("party")


async def test_a_mood_looks_the_same_in_every_mode(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("golden_hour"))
    seen = []
    for mode in MODES:
        await do(room, room.lighting.set_mode(mode, accept_warning=True))
        assert room.ambience.status()["state"] == "playing"
        seen.append(sum(strip(room)))
    assert max(seen) < 1.35 * min(seen)  # it moves on meanwhile


async def test_a_lamp_that_somebody_uses_stays_his(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("embers"))
    await do(room, room.lighting.release(["sofa"]), 1)
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.sofa", "brightness": 200}, blocking=True)
    await room.time.advance(20)
    assert hass.states.get("light.sofa").attributes["brightness"] == 200 and room.wled.live
    await do(room, room.ambience.choose(None), 8)
    assert hass.states.get("light.sofa").attributes["brightness"] == 200


async def test_other_lamps_in_the_settings_join_in(hass: HomeAssistant, room) -> None:
    await do(room, room.lighting.save_lamps([SOFA]))
    await do(room, room.ambience.choose("golden_hour"))
    assert not room.wled.live
    await do(room, room.lighting.save_lamps([SHELF, SOFA]), 8)
    assert sum(strip(room)) > 60 and room.ambience.status()["state"] == "playing"


async def test_whoever_uses_the_curtain_keeps_it_until_somebody_chooses_a_mood(hass: HomeAssistant, room) -> None:
    await do(room, room.ambience.choose("embers"))
    await do(room, room.engine.turn_off(), 3)
    await room.time.advance(5)
    assert hass.states.get(room.board.entity_id).state == "off" and room.wled.live
    assert "something else" in room.ambience.status()["text"]
    await do(room, room.ambience.choose("embers"))  # the same one
    assert room.ambience.status()["text"] == "" and sum(curtain(room)) > 1000
    await do(room, room.engine.turn_off(), 3)
    await room.time.advance(5)
    await do(room, room.ambience.choose("lagoon"))
    assert room.ambience.status()["text"] == "" and sum(curtain(room)) > 3000


async def test_a_mood_goes_on_after_a_restart(hass: HomeAssistant, room, hass_storage) -> None:
    await do(room, room.ambience.choose("velvet"))
    await do(room, room.ambience.set_brightness(30))
    await do(room, room.ambience.shutdown(), 5)
    assert not room.wled.live
    later = room.lighting.ambience = Ambience(hass, room.manager, room.lighting)
    await later.async_load()
    assert (later.chosen, later.brightness) == ("velvet", 30)
    await later.start()
    await room.time.advance(5)
    assert later.status()["state"] == "playing" and room.wled.live
    room.ambience = later


# ------------------------------------------------------------------- in Home Assistant
async def test_a_dashboard_can_choose_a_mood_and_its_brightness(hass: HomeAssistant, board) -> None:  # noqa: F811
    await add_by_wire(hass, board)
    select, number = "select.curtain_studio_ambience", "number.curtain_studio_ambience_brightness"
    assert hass.states.get(select).state == "off" and hass.states.get(select).attributes["options"] == ["off", *ALL]
    assert hass.states.get(number).state == "50"
    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": "lagoon"}, blocking=True)
    await hass.services.async_call("number", "set_value", {"entity_id": number, "value": 35}, blocking=True)
    assert hass.states.get(select).state == "lagoon" and hass.states.get(number).state == "35"
    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": "off"}, blocking=True)
    assert hass.states.get(select).state == "off" and hass.data[DOMAIN]["lighting"].ambience.chosen is None


async def test_the_pages_command(hass: HomeAssistant, hass_storage, hass_ws_client) -> None:
    assert await async_setup_component(hass, "websocket_api", {})
    websocket_api.async_register_command(hass, ws_ambience_set)
    lighting = hass.data.setdefault(DOMAIN, {"engines": {}})["lighting"] = Lighting(hass)
    lighting.ambience = Ambience(hass, ShowManager(hass, ShowStore(hass)), lighting)
    await lighting.ambience.async_load()
    client = await hass_ws_client(hass)

    async def ask(**message) -> dict:
        await client.send_json_auto_id({"type": "curtain_studio/ambience/set", **message})
        return await client.receive_json()

    told = (await ask(mood="dusk", brightness=60))["result"]["ambience"]
    assert (told["mood"], told["brightness"]) == ("dusk", 60) and [mood["id"] for mood in told["moods"]] == ALL
    assert all(len(mood["colours"]) >= 4 and mood["about"] for mood in told["moods"])
    assert hass_storage["curtain_studio.ambience"]["data"]["mood"] == "dusk"
    refused = await ask(mood="nothing")
    assert not refused["success"] and "no mood nothing" in refused["error"]["message"]
    assert (await ask(mood=None))["result"]["ambience"]["mood"] is None


def test_what_the_card_says() -> None:
    """Run in Node, with the page's own code."""
    done = subprocess.run(["node", str(Path(__file__).parent / "frontend" / "room_ambience.mjs")], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
