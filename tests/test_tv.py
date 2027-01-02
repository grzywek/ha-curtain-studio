"""The curtain, the strips and the lamps follow the television, and take turns with music (tv.py, docs/adr/044). Time is virtual."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from zeroconf import service_type_name

from custom_components.curtain_studio.clock import REAL_TIME
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.lighting import Lighting
from custom_components.curtain_studio.runner import ShowManager
from custom_components.curtain_studio.showing import showing
from custom_components.curtain_studio.showmodel import ShowStore
from custom_components.curtain_studio.background import LEAVE_S, PAUSED_S, QUIET_S
from custom_components.curtain_studio.tv import SILENT_S, Television
from custom_components.curtain_studio.tv_pictures import PORT, Picture, Pictures
from custom_components.curtain_studio.ws_lighting import LIGHTING_WS

from .fakes import FakeScenes, FakeTime, set_player
from .lamp_fakes import HOST, FakeBulbs, FakeWled
from .test_choreography_plays import lane, rig, wired  # noqa: F401 - fixtures
from .test_config_flow import add_by_wire, board  # noqa: F401 - a fixture
from .test_hue import BRIDGE, HOST as HUE_HOST, LAMPS, FakeBridge
from .test_tv_pictures import App, until
from .test_wired_player import play_show

SHELF = {"id": "shelf", "name": "Shelf", "wled": {"host": HOST, "pixels": 10}, "cells": 5, "strength": 0.4}
SOFA = {"id": "sofa", "name": "Sofa lamp", "light": "light.sofa", "strength": 0.5}
RED, GREEN, BLACK = (255, 0, 0), (0, 255, 0), (0, 0, 0)


class Projector:
    """Sends its picture 15 times a second, as the app does, and a black one when nothing is on."""

    def __init__(self, television: Television) -> None:
        self.television, self.colour, self.task = television, BLACK, None

    async def _send(self) -> None:
        pictures = self.television.pictures
        while True:
            first = pictures.latest is None
            pictures.latest, pictures.at, pictures.sender = Picture(16, 9, bytes(self.colour) * 144), self.television.time.now(), "192.0.2.9"
            if first:
                self.television._wake()  # noqa: SLF001
            await self.television.time.sleep(1 / 15)

    def show(self, colour: tuple[int, int, int]) -> None:
        self.colour = colour
        if self.task is None:
            self.task = asyncio.get_running_loop().create_task(self._send())

    def off(self) -> None:
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.television.pictures.sender = None


@pytest.fixture
async def home(hass: HomeAssistant, rig, monkeypatch):  # noqa: F811
    """A curtain by wire, a strip that is off and a lamp that is off."""
    rig.wled = FakeWled(rig.time, 10)
    rig.wled.on = False
    rig.bulbs, scenes = FakeBulbs(hass, rig.time), FakeScenes(hass)
    monkeypatch.setattr("tests.test_wired_player.FakeScenes", lambda _hass: scenes)  # play_show would forget what was saved
    rig.board.listen()  # FakeBulbs took its light's commands
    serve, own = rig.board._serve, rig.bulbs._handle  # noqa: SLF001

    async def both(call):
        ids = call.data["entity_id"]
        await (serve if rig.board.entity_id in ([ids] if isinstance(ids, str) else ids) else own)(call)

    for service in ("turn_on", "turn_off"):
        hass.services.async_register("light", service, both)
    rig.bulbs.add("light.sofa", on=False)
    rig.lighting = Lighting(hass, rig.choreographies, rig.time, connect=rig.wled.connect, fetch=lambda host, port: rig.wled.fetch)
    await rig.lighting.async_load()
    rig.manager.lighting = rig.lighting
    await rig.lighting.save_lamps([SHELF, SOFA])
    rig.tv = rig.lighting.television = Television(hass, rig.manager, rig.lighting)
    rig.tv._listen = lambda: _runs(rig.tv, hass)  # noqa: SLF001 - no network port in a test
    await rig.tv.set(on=True)
    rig.projector = Projector(rig.tv)
    yield rig
    rig.projector.off()
    for ends in (rig.tv.shutdown(), rig.lighting.shutdown()):
        task = asyncio.get_running_loop().create_task(ends)
        await rig.time.advance(20)
        assert task.done()


async def _runs(tv: Television, hass: HomeAssistant) -> None:
    tv._follow()  # noqa: SLF001
    tv._wake()  # noqa: SLF001


def strip(home) -> tuple[int, int, int]:
    return tuple(home.wled.pixels[:3]) if home.wled.live else (0, 0, 0)


def curtain(home) -> tuple[int, int, int]:
    """The light of the whole curtain."""
    rows = home.board.rows(-1)
    return tuple(sum(rows[c::3]) for c in range(3))


async def test_all_lights_follow_the_picture_and_go_back_when_it_ends(hass: HomeAssistant, home) -> None:
    home.projector.show(RED)
    await home.time.advance(10)
    assert home.tv.state == "playing" and home.tv.status()["text"] == "The lights follow the picture."
    red = strip(home)
    assert red[0] == pytest.approx(0.4 * 255, abs=2) and red[1:] == (0, 0)
    assert curtain(home)[0] > 5000 and curtain(home)[1] == 0
    assert hass.states.get("light.sofa").state == "on" and showing(hass, home.engine)["kind"] == "television"
    home.projector.show(GREEN)
    await home.time.advance(10)
    assert strip(home)[1] > 90 and strip(home)[0] == 0 and curtain(home)[0] == 0
    home.projector.off()
    await home.time.advance(SILENT_S + LEAVE_S + 5)
    assert home.tv.state == "waiting" and not home.wled.live
    assert hass.states.get("light.sofa").state == "off" and hass.states.get(home.board.entity_id).state == "off"


async def test_a_dark_scene_is_a_dark_room_and_a_black_app_gives_the_lights_back(hass: HomeAssistant, home) -> None:
    home.projector.show(RED)
    await home.time.advance(10)
    home.projector.show(BLACK)
    await home.time.advance(15)
    assert strip(home) == (0, 0, 0) and home.wled.live and curtain(home) == (0, 0, 0)
    assert "Netflix" in home.tv.status()["text"]
    await home.time.advance(60)
    assert home.tv.state == "waiting" and not home.wled.live
    home.projector.show(RED)
    await home.time.advance(5)
    assert strip(home)[0] > 90


async def test_a_white_picture_gives_soft_white_on_everything(hass: HomeAssistant, home) -> None:
    home.projector.show((250, 250, 250))
    await home.time.advance(10)
    red, green, blue = strip(home)  # with the light of its white LEDs
    assert red == green == blue and 20 < red < 60
    red, green, blue = curtain(home)
    assert red == green == blue > 1000
    sent = [data for _at, port, data in home.wled.packets if port == 4048][-1]
    assert sent[2] == 0x1B and sent[13] == 25  # half the light, at a strength of 0.4 of 255: 51 steps, and each of the white LEDs stands for two
    home.projector.show(RED)
    await home.time.advance(10)
    assert [data for _at, port, data in home.wled.packets if port == 4048][-1][13] == 0


async def test_nothing_begins_while_the_picture_is_black_or_the_switch_is_off(hass: HomeAssistant, home) -> None:
    home.projector.show(BLACK)
    await home.time.advance(10)
    assert home.wled.packets == [] and home.board.packets == []
    task = asyncio.get_running_loop().create_task(home.tv.set(on=False))
    await home.time.advance(5)
    assert task.done()
    home.projector.show(RED)
    await home.time.advance(10)
    assert home.wled.packets == [] and home.tv.status()["state"] == "off"


async def test_music_takes_the_lights_at_once_and_the_picture_gets_them_back(hass: HomeAssistant, home) -> None:
    home.projector.show(RED)
    await home.time.advance(10)
    start = await play_show(hass, home, lane((0, home.look)))
    await home.time.run_until(start + 3)
    assert home.tv.state == "music" and home.lighting.runner is home.runner and home.runner.state == "playing"
    before = home.engine.job_serial
    await home.time.run_until(start + 30)
    assert home.engine.job_serial == before and home.lighting.runner is home.runner  # nobody else sends anything
    stopping = asyncio.get_running_loop().create_task(home.runner.stop("the music ended"))
    await home.time.advance(QUIET_S - 2)
    assert stopping.done() and home.tv.state == "music"
    await home.time.advance(10)
    assert home.tv.state == "playing" and strip(home)[0] > 90 and strip(home)[1:] == (0, 0)
    assert curtain(home)[0] > 5000 and curtain(home)[1] == 0


async def test_without_light_with_music_the_picture_gets_the_lights_at_once(hass: HomeAssistant, home) -> None:
    """The owner switched from music to television on 2026-12-31 and waited ten seconds for a song that would have got no lights anyway."""

    class Shows:
        on = False
        lost_lights = staticmethod(lambda _player: None)

    home.tv.auto_shows = Shows()
    start = await play_show(hass, home, lane((0, home.look)))
    home.projector.show(RED)
    await home.time.run_until(start + 5)
    assert home.tv.state == "music"
    stopping = asyncio.get_running_loop().create_task(home.runner.stop("light with music is off"))
    await home.time.advance(2)
    assert stopping.done() and home.tv.state == "playing" and strip(home)[0] > 60


async def test_switched_on_again_the_lights_follow_at_once_while_the_projector_is_there(hass: HomeAssistant, home) -> None:
    """On 2026-12-31, the way from normal light to television took 4.5 seconds: the app on the projector had to connect again."""
    home.projector.show(RED)
    await home.time.advance(5)
    assert strip(home)[0] > 90
    task = asyncio.get_running_loop().create_task(home.tv.set(on=False))
    await home.time.advance(3)
    assert task.done() and not home.wled.live and home.tv.status()["state"] == "off" and home.tv.pictures.sender is not None
    await home.time.advance(120)
    assert not home.wled.live and hass.states.get("light.sofa").state == "off"
    await home.tv.set(on=True)
    await home.time.advance(1)
    assert home.tv.state == "playing" and strip(home)[0] > 60
    task = asyncio.get_running_loop().create_task(home.tv.set(on=False))
    await home.time.advance(3)
    stopped: list[bool] = []

    async def stop() -> None:
        stopped.append(True)

    home.tv.pictures.stop = stop
    home.projector.off()
    home.tv._wake()  # noqa: SLF001 - what a real connection does
    await home.time.advance(1)
    assert task.done() and stopped == [True] and home.tv._task is None, "nobody listens for a projector that has gone"  # noqa: SLF001


async def test_paused_music_gives_way_and_the_player_gets_its_lights_back_later(hass: HomeAssistant, home) -> None:
    lost: list[str] = []

    class Shows:
        on = True
        lost_lights = staticmethod(lost.append)

    home.tv.auto_shows = Shows()
    start = await play_show(hass, home, lane((0, home.look)))
    home.projector.show(RED)
    await home.time.run_until(start + 5)
    assert home.tv.state == "music"
    set_player(hass, home.time, state="paused", position=5.0)
    await home.time.advance(PAUSED_S - 3)
    assert home.tv.state == "music" and home.runner.state == "paused"
    await home.time.advance(15)
    assert home.tv.state == "playing" and strip(home)[0] > 90
    assert home.runner.done and lost == [home.runner.player]


async def test_a_lamp_that_is_on_stays_as_it_is_until_somebody_switches_it_off(hass: HomeAssistant, home) -> None:
    """The strip under the cupboards is the kitchen's light, too."""
    home.wled.on = True
    home.bulbs.add("light.sofa", on=True)
    home.projector.show(RED)
    await home.time.advance(10)
    assert home.wled.packets == [] and home.bulbs.calls == [] and curtain(home)[0] > 5000
    assert "Shelf, Sofa lamp" in home.tv.status()["text"]
    home.wled.on = False
    await home.time.advance(10)
    assert strip(home)[0] > 90 and home.bulbs.calls == []
    home.bulbs.add("light.sofa", on=False)
    await home.time.advance(10)
    assert home.bulbs.calls and home.tv.left_out == set() and strip(home)[0] > 90


async def test_the_owner_chooses_which_lamps_follow_the_television(hass: HomeAssistant, home) -> None:
    """The ceiling lamps light the projection screen (the owner, 2026-12-30). During music, they play as before."""
    async def save(television: bool) -> None:
        saving = asyncio.get_running_loop().create_task(home.lighting.save_lamps([SHELF, {**SOFA, "television": television}]))
        await home.time.advance(10)
        assert saving.done()

    assert home.lighting.lamps[1]["television"]  # also for lamps that were saved before there was a choice
    await save(False)
    home.projector.show(RED)
    await home.time.advance(10)
    assert strip(home)[0] > 90 and home.bulbs.calls == [] and hass.states.get("light.sofa").state == "off"
    assert home.tv.status()["text"] == "The lights follow the picture."  # it is no lamp that somebody has switched on
    await save(True)  # in the middle of a film
    assert strip(home)[0] > 90 and hass.states.get("light.sofa").state == "on"
    await save(False)
    assert strip(home)[0] > 90 and hass.states.get("light.sofa").state == "off"
    start = await play_show(hass, home, lane((0, home.look)))
    await home.time.run_until(start + 5)
    assert next(each for each in home.lighting.room.status() if each["id"] == "sofa")["state"] == "playing"


async def test_somebody_who_uses_the_curtain_during_a_film_keeps_it(hass: HomeAssistant, home) -> None:
    home.projector.show(RED)
    await home.time.advance(5)
    playing = asyncio.get_running_loop().create_task(home.engine.play({"type": "picture", "frame": [60] * 400}))
    await home.time.advance(20)
    assert playing.done() and curtain(home)[1] > 0 == curtain(home)[0]
    assert strip(home)[0] > 90 and "something else" in home.tv.status()["text"]
    home.projector.off()
    await home.time.advance(20)
    assert hass.states.get(home.board.entity_id).state == "on"


async def test_the_television_has_brightness_settings_of_its_own(hass: HomeAssistant, home) -> None:
    await home.lighting.set_levels("normal", strips=5, lamps=5, curtain=5)
    home.projector.show(RED)
    await home.time.advance(10)
    usual, whole = strip(home)[0], curtain(home)[0]
    assert usual > 90
    await home.tv.set(strips=25, curtain=20)
    await home.time.advance(5)
    assert strip(home)[0] < 0.3 * usual and curtain(home)[0] < 0.5 * whole
    await home.lighting.set_levels("normal", strips=100, darkness=30)  # those of the music change nothing now
    await home.time.advance(5)
    assert strip(home)[0] < 0.3 * usual
    await home.tv.set(curtain=0)
    await home.time.advance(10)
    assert hass.states.get(home.board.entity_id).state == "off" and home.tv.state == "playing"
    with pytest.raises(ValueError, match="0 to 100"):
        await home.tv.set(strips=101)


async def test_every_mode_works_with_the_television(hass: HomeAssistant, home) -> None:
    home.projector.show(RED)
    await home.time.advance(10)
    for mode in ("calm", "party", "normal"):
        await home.lighting.set_mode(mode, accept_warning=True)
        await home.time.advance(10)
        assert strip(home)[0] == pytest.approx(0.4 * 255, abs=3) and curtain(home)[0] > 5000, mode  # as bright in each


async def test_other_lamps_in_the_settings_join_during_a_film(hass: HomeAssistant, home) -> None:
    home.projector.show(RED)
    await home.time.advance(10)
    saving = asyncio.get_running_loop().create_task(home.lighting.save_lamps([{**SHELF, "strength": 0.2}]))
    await home.time.advance(10)
    assert saving.done() and strip(home)[0] == pytest.approx(0.2 * 255, abs=2)


async def test_the_first_projector_is_remembered_and_another_one_has_to_be_allowed(hass: HomeAssistant, home) -> None:
    may = home.tv._may  # noqa: SLF001
    assert may("192.0.2.9") and may("192.0.2.10")  # a phone that looks for servers connects, too
    home.projector.show(BLACK)
    await home.time.advance(1)
    assert may("192.0.2.9") and not may("192.0.2.10")
    again = Television(hass, home.manager, home.lighting)
    await again.async_load()
    assert (again.on, again.address, again.levels) == (True, "192.0.2.9", home.tv.levels)
    await home.tv.allow("192.0.2.10")
    assert may("192.0.2.10") and not may("192.0.2.9")


@pytest.fixture
def listening(monkeypatch) -> list[int]:
    """The ports that were opened, without opening them."""
    ports: list[int] = []

    async def start(self, port: int = 0) -> None:
        ports.append(port)

    monkeypatch.setattr(Pictures, "start", start)
    return ports


async def test_the_pages_commands(hass: HomeAssistant, hass_storage, hass_ws_client, listening) -> None:
    assert await async_setup_component(hass, "websocket_api", {})
    for command in LIGHTING_WS:
        websocket_api.async_register_command(hass, command)
    manager = ShowManager(hass, ShowStore(hass))
    lighting = hass.data.setdefault(DOMAIN, {"engines": {}})["lighting"] = Lighting(hass)
    lighting.television = Television(hass, manager, lighting)
    client = await hass_ws_client(hass)

    async def ask(command: str, **message) -> dict:
        await client.send_json_auto_id({"type": f"curtain_studio/television/{command}", **message})
        return await client.receive_json()

    told = (await ask("set", on=True, strips=20))["result"]["television"]
    assert (told["on"], told["state"], told["levels"], told["address"]) == (True, "waiting", {"curtain": 40, "strips": 20, "lamps": 30}, None)
    assert listening == [PORT] and "Waiting" in told["text"]
    assert (await ask("allow", address="192.0.2.9"))["result"]["television"]["address"] == "192.0.2.9"
    refused = await ask("set", curtain=200)
    assert not refused["success"] and "0 to 100" in refused["error"]["message"]
    assert (await ask("set", on=False))["result"]["television"]["state"] == "off"
    assert hass_storage["curtain_studio.television"]["data"] == {"on": False, "address": "192.0.2.9", "levels": {"curtain": 40, "strips": 20, "lamps": 30}}


async def test_a_button_on_the_wall_can_switch_it(hass: HomeAssistant, board, listening) -> None:  # noqa: F811
    await add_by_wire(hass, board)
    entity = er.async_get(hass).async_get_entity_id("switch", DOMAIN, "television")
    assert hass.states.get(entity).state == "off" and listening == []  # no port is open before the owner wants it
    await hass.services.async_call("switch", "turn_on", {"entity_id": entity}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "on" and listening == [PORT]
    await hass.services.async_call("switch", "turn_off", {"entity_id": entity}, blocking=True)
    assert hass.states.get(entity).state == "off" and hass.data[DOMAIN]["lighting"].television.state == "off"


async def test_a_port_that_another_program_has_is_told(hass: HomeAssistant, home, monkeypatch) -> None:
    async def start(self, port: int = 0) -> None:
        raise OSError("address in use")

    monkeypatch.setattr(Pictures, "start", start)
    tv = Television(hass, home.manager, home.lighting)
    await tv.set(on=True)
    assert tv.status()["state"] == "broken" and "HyperHDR" in tv.status()["text"]
    await tv.set(on=False)
    assert (tv.status()["state"], tv.status()["text"]) == ("off", "")


async def test_from_the_apps_first_message_to_the_strip(hass: HomeAssistant, socket_enabled, unused_tcp_port, monkeypatch) -> None:
    """Everything together, over a real connection and in real time: only the strip is not real. The app finds Curtain Studio by its name in the network."""
    known: list = []

    class Zeroconf:
        async def async_register_service(self, service, allow_name_change: bool = False, strict: bool = True) -> None:
            """As the real one: strictly, a name has 15 letters at most. Hyperion's has 17, so no app found 2.37.0 (the owner, 2026-12-30)."""
            service_type_name(service.name, strict=strict)
            known.append(service)

        async def async_unregister_service(self, service) -> None:
            known.remove(service)

    async def instance(_hass):
        return Zeroconf()

    monkeypatch.setattr("homeassistant.components.zeroconf.async_get_async_instance", instance)
    hass.config.components.add("zeroconf")
    hass.data.setdefault(DOMAIN, {}).setdefault("engines", {})
    wled = FakeWled(REAL_TIME, 10)
    wled.on = False
    lighting = Lighting(hass, connect=wled.connect, fetch=lambda host, port: wled.fetch)
    await lighting.save_lamps([SHELF])
    tv = lighting.television = Television(hass, ShowManager(hass, ShowStore(hass)), lighting, port=unused_tcp_port)
    await tv.start()
    await tv.set(on=True)
    assert [(s.type, s.port) for s in known] == [("_hyperiond-flatbuf._tcp.local.", unused_tcp_port)] and known[0].parsed_addresses() == [tv.own_address]
    app = await App().connect(unused_tcp_port)
    await app.send("register", "color")  # one colour for the whole picture: more blue than green, more green than red
    await until(lambda: wled.live and max(wled.pixels[:3]) > 40)
    red, green, blue = wled.pixels[:3]
    assert red < green < blue and tv.state == "playing" and tv.address == "127.0.0.1"
    app.writer.close()
    await until(lambda: not wled.live)  # at once, and not after WLED's own 2.5 s
    await tv.shutdown()
    await lighting.shutdown()
    assert known == [] and tv.status()["state"] == "off"


async def test_hue_lamps_follow_the_picture_through_the_fast_mode_of_their_bridge_and_without_a_curtain(hass: HomeAssistant) -> None:
    time = FakeTime()
    FakeScenes(hass)
    bulbs, bridge = FakeBulbs(hass, time), FakeBridge(SimpleNamespace(time=time))
    entry = MockConfigEntry(domain="hue", unique_id=BRIDGE, data={"host": HUE_HOST, "api_key": "of Home Assistant"})
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create("light", "hue", LAMPS["sofa"], suggested_object_id="sofa", config_entry=entry)
    bulbs.add("light.sofa", on=False)
    hass.data.setdefault(DOMAIN, {}).setdefault("engines", {})
    lighting = Lighting(hass, time_source=time, hue_call=bridge.call, hue_connect=bridge.connect)
    await lighting.save_lamps([SOFA])
    await lighting.connect_hue(BRIDGE)
    tv = lighting.television = Television(hass, ShowManager(hass, ShowStore(hass), time), lighting)
    tv._listen = lambda: _runs(tv, hass)  # noqa: SLF001
    await tv.set(on=True)
    projector = Projector(tv)
    projector.show(RED)
    await time.advance(8)
    assert tv.state == "playing" and lighting.room.status()[0]["state"] == "playing"
    before = [sent for at, sent in bridge.sent if at > time.now() - 1]
    assert len(before) > 20  # a stream, and not a command a second
    (x, _y, bright), = before[-1].values()
    assert x > 0.6 and bright > 0.1  # red
    projector.show(GREEN)
    await time.advance(8)
    (x, y, _bright), = bridge.sent[-1][1].values()
    assert y > x
    projector.off()
    await time.advance(15)
    assert tv.state == "waiting" and not bridge.active
    for ends in (tv.shutdown(), lighting.shutdown()):
        task = asyncio.get_running_loop().create_task(ends)
        await time.advance(10)
        assert task.done()
