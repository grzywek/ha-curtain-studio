"""Hue lamps in the fast mode of their bridge (docs/adr/043), against a bridge that answers as version 2 of its API does."""

from __future__ import annotations

import struct
from typing import Any

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio import dtls
from custom_components.curtain_studio.hue import NAME, NOT_PRESSED, Bridges, HueError, area, packet
from custom_components.curtain_studio.lamp_plan import level
from custom_components.curtain_studio.lamps import IDLE, PLAYING, TAKEN

from .test_room_lamps import BEATS, Rig, bulb, far, pulse, still

BRIDGE, HOST = "001788fffe000001", "192.0.2.63"
LAMPS = {name: f"00000000-0000-4000-8000-00000000000{n}" for n, name in enumerate(("sofa", "desk", "door"), 1)}
ENTERTAINS = {light: light.replace("8000", "9000") for light in LAMPS.values()}
AREA = "00000000-0000-4000-a000-000000000001"


class FakeBridge:
    """Its web API and its stream. The answers have the form of Philips's documentation."""

    def __init__(self, rig: Rig) -> None:
        self.rig, self.time = rig, rig.time
        self.pressed = True
        self.asked: list[tuple[str, str, Any]] = []
        self.areas: list[dict[str, Any]] = []
        self.active = False
        self.fails: Exception | None = None  # of the stream
        self.sent: list[tuple[float, dict[int, tuple[float, float, float]]]] = []  # when, and x, y and brightness of each channel
        self.lost = ""

    def call(self, host: str, key: str | None) -> Any:
        assert host == HOST

        async def call(method: str, path: str, body: Any = None) -> tuple[Any, dict[str, str]]:
            self.asked.append((method, path, body))
            if path == "/api":
                assert key is None and body["generateclientkey"] is True
                if not self.pressed:
                    return [{"error": {"type": NOT_PRESSED, "address": "", "description": "link button not pressed"}}], {}
                return [{"success": {"username": "an-app-key", "clientkey": "00112233445566778899AABBCCDDEEFF"}}], {}
            assert key == "an-app-key"
            if path == "/auth/v1":
                return None, {"hue-application-id": "an-application-id"}
            kind = path.split("/")[4]
            if kind == "light":
                return {"errors": [], "data": [{"id": light, "owner": {"rid": f"device-{light}", "rtype": "device"}} for light in LAMPS.values()]}, {}
            if kind == "entertainment":
                bridge = {"id": "of-the-bridge", "owner": {"rid": "the-bridge", "rtype": "device"}, "renderer": False}
                return {"errors": [], "data": [bridge, *({"id": ENTERTAINS[light], "owner": {"rid": f"device-{light}", "rtype": "device"}, "renderer": True} for light in LAMPS.values())]}, {}
            if method == "POST":
                self.areas.append({"id": AREA, "metadata": body["metadata"], **self._channels(body)})
                return {"errors": [], "data": [{"rid": AREA, "rtype": "entertainment_configuration"}]}, {}
            if method == "PUT" and "action" in body:
                self.active = body["action"] == "start"
            elif method == "PUT":
                self.areas[0].update(self._channels(body))
            return {"errors": [], "data": self.areas}, {}

        return call

    @staticmethod
    def _channels(body: dict[str, Any]) -> dict[str, Any]:
        found = body["locations"]["service_locations"]
        assert all(-1 <= each["positions"][0]["x"] <= 1 for each in found)
        return {"channels": [{"channel_id": n, "position": each["positions"][0], "members": [{"service": each["service"], "index": 0}]} for n, each in enumerate(found)]}

    async def connect(self, host: str, port: int, identity: bytes, key: bytes) -> FakeBridge:
        assert (host, port, identity, len(key)) == (HOST, 2100, b"an-application-id", 16) and self.active
        if self.fails is not None:
            raise self.fails
        self.lost = ""
        return self

    def send(self, data: bytes) -> None:
        assert self.active and data[:11] == b"HueStream\x02\x00" and data[14] == 1 and data[16:52] == AREA.encode()
        channels = {data[at]: tuple(value / 0xFFFF for value in struct.unpack_from(">HHH", data, at + 1)) for at in range(52, len(data), 7)}
        self.sent.append((self.time.now(), channels))

    def close(self) -> None:
        pass

    def levels(self, lamp: str) -> list[tuple[float, float]]:
        n = next(c["channel_id"] for c in self.areas[0]["channels"] if c["members"][0]["service"]["rid"] == ENTERTAINS[LAMPS[lamp]])
        return [(at, channels[n][2]) for at, channels in self.sent if n in channels]


@pytest.fixture
async def rig(hass: HomeAssistant):
    entry = MockConfigEntry(domain="hue", unique_id=BRIDGE, data={"host": HOST, "api_key": "of Home Assistant", "api_version": 2})
    entry.add_to_hass(hass)
    for name, light in LAMPS.items():
        er.async_get(hass).async_get_or_create("light", "hue", light, suggested_object_id=name, config_entry=entry)
    rig = Rig(hass)
    rig.bridge = FakeBridge(rig)
    rig.hue = Bridges(hass, rig.time, lambda: rig.room is not None and rig.room.stream_changed(), call=rig.bridge.call, connect=rig.bridge.connect)
    rig.hue.arrange([f"light.{name}" for name in LAMPS])
    yield rig
    await rig.close()


THREE = [bulb("sofa"), bulb("desk"), bulb("door")]


async def test_a_key_needs_the_button(rig: Rig) -> None:
    rig.bridge.pressed = False
    with pytest.raises(HueError, match="is not pressed yet"):
        await rig.hue.pair(BRIDGE)
    assert rig.hue.keys == {} and rig.hue.stream("light.sofa") is None
    assert rig.hue.status() == [{"bridge": BRIDGE, "lamps": 3, "connected": False, "works": False, "problem": ""}]
    rig.bridge.pressed = True
    await rig.hue.pair(BRIDGE)
    assert rig.hue.status()[0]["connected"] and rig.bridge.areas[0]["metadata"]["name"] == NAME and len(rig.bridge.areas[0]["channels"]) == 3
    assert "an-app-key" not in str(rig.hue.status()) and rig.hue.stream("light.kitchen") is None


async def test_our_area_is_used_again_and_follows_the_lamps(rig: Rig) -> None:
    call = rig.bridge.call(HOST, "an-app-key")
    first = await area(call, list(LAMPS.values()))
    assert await area(call, list(LAMPS.values())) == first and sum(method == "POST" for method, _, _ in rig.bridge.asked) == 1
    fewer = await area(call, list(LAMPS.values())[:1])
    assert fewer.id == first.id and list(fewer.channels) == [LAMPS["sofa"]] and len(rig.bridge.areas) == 1
    with pytest.raises(HueError, match="None of these lamps"):
        await area(call, ["another"])


def test_a_packet_has_the_form_of_the_documentation() -> None:
    data = packet(AREA, 257, {1: (1.0, 0.0, 0.0), 0: (level(0.5),) * 3})
    assert data[:16] == b"HueStream\x02\x00\x01\x00\x00\x01\x00" and data[16:52].decode() == AREA and len(data) == 52 + 2 * 7
    white, red = struct.unpack(">BHHH", data[52:59]), struct.unpack(">BHHH", data[59:])
    assert white[0] == 0 and white[1] / 0xFFFF == pytest.approx(0.3127, abs=0.001) and white[2] / 0xFFFF == pytest.approx(0.3290, abs=0.001)
    assert white[3] / 0xFFFF == pytest.approx(level(0.5), abs=0.001)
    assert red[0] == 1 and red[1] / 0xFFFF == pytest.approx(0.64, abs=0.001) and red[2] / 0xFFFF == pytest.approx(0.33, abs=0.001) and red[3] == 0xFFFF


async def test_all_lamps_get_every_beat_at_the_same_moment(rig: Rig) -> None:
    """The owner on 2026-12-30: "hue sometimes drop out of sync, sometimes one does not manage to light up, or with a small delay"."""
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, pulse, beats=BEATS, fast=rig.hue.stream)
    rig.runner.play(0.0)
    begun = rig.time.now()
    await rig.time.advance(12)
    assert set(rig.states().values()) == {PLAYING} and rig.hue.status()[0]["works"]
    assert not [call for call in rig.bulbs.calls if call[2] in ("turn_on", "turn_off")], "no commands beside the stream"
    beats = [begun + beat - 0.03 for beat in BEATS]
    for lamp in LAMPS:
        rises = [at for (_, a), (at, b) in zip(rig.bridge.levels(lamp), rig.bridge.levels(lamp)[1:], strict=False) if a < 0.8 <= b and at > begun + 1.5]
        assert len(rises) >= 20 and far(rises, beats) < 0.045
    assert all(len({channels[n][2] for n in channels}) == 1 for _, channels in rig.bridge.sent), "all at once"
    await rig.room.stop()
    assert not rig.bridge.active and set(rig.states().values()) == {IDLE}
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90, "as before the song"


async def test_without_the_stream_the_lamps_play_through_home_assistant(rig: Rig) -> None:
    await rig.hue.pair(BRIDGE)
    rig.bridge.fails = dtls.DtlsError("nobody answered")
    await rig.start(THREE, pulse, beats=BEATS, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(6)
    assert set(rig.states().values()) == {PLAYING} and rig.bulbs.of("light.sofa") and not rig.bridge.sent
    assert "nobody answered" in rig.hue.status()[0]["problem"] and not rig.bridge.active


async def test_a_stream_that_breaks_hands_over_in_the_middle_of_the_song(rig: Rig) -> None:
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, pulse, beats=BEATS, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    assert rig.bridge.sent and not rig.bulbs.of("light.desk")
    rig.bridge.lost = "the other side ended the connection"
    await rig.time.advance(4)
    assert rig.bulbs.of("light.desk") and set(rig.states().values()) == {PLAYING}


async def test_a_lamp_that_somebody_takes_leaves_the_stream(rig: Rig) -> None:
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, still, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    await rig.hass.services.async_call("light", "turn_off", {"entity_id": "light.desk"}, blocking=True)
    taken = rig.time.now()
    await rig.time.advance(3)
    assert rig.states() == {"sofa": PLAYING, "desk": TAKEN, "door": PLAYING}
    assert {brightness for at, brightness in rig.bridge.levels("desk") if at > taken + 0.7} == {0.0} and rig.bridge.levels("sofa")[-1][1] > 0.5
    await rig.room.stop()
    assert rig.hass.states.get("light.desk").state == "off", "it stays as he left it"


async def test_normal_light_shines_although_the_bridge_ignores_commands(rig: Rig) -> None:
    """On 2026-12-31, the owner's lamp was white in Home Assistant and stayed coloured on his ceiling: while the bridge streams, it only pretends to
    carry out commands for the lamps of the area."""
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, still, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    await rig.hass.services.async_call("light", "turn_on", {"entity_id": "light.desk", "brightness": 204, "xy_color": (0.38, 0.377)}, blocking=True)
    his = rig.time.now()
    await rig.time.advance(3)
    channel = next(c["channel_id"] for c in rig.bridge.areas[0]["channels"] if c["members"][0]["service"]["rid"] == ENTERTAINS[LAMPS["desk"]])
    shown = {tuple(round(value, 3) for value in channels[channel]) for at, channels in rig.bridge.sent if at > his + 0.7}
    assert shown == {(0.38, 0.377, 0.8)} and rig.states() == {"sofa": PLAYING, "desk": TAKEN, "door": PLAYING}
    way = [brightness for at, brightness in rig.bridge.levels("desk") if his - 0.05 < at < his + 0.7]
    assert max(abs(b - a) for a, b in zip(way, way[1:], strict=False)) < 0.1, "it passes over"
    before = len(rig.bulbs.of("light.desk"))
    await rig.room.stop()
    await rig.time.advance(1)
    again = rig.bulbs.of("light.desk")[before:]
    assert [(service, data["brightness"]) for _, service, data in again] == [("turn_on", 204)], "the bridge is told again once it listens"
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90, "the others are as before the song"


async def test_normal_light_passes_back_into_the_show_without_a_dark_moment(rig: Rig) -> None:
    """The owner on 2026-12-31: "first the normal light goes out, it is dark for a moment, and then the ambilight jumps in"."""
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, still, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    await rig.room.hand_over({"desk"})
    await rig.hass.services.async_call("light", "turn_on", {"entity_id": "light.desk", "brightness": 255, "xy_color": (0.38, 0.377)}, blocking=True)
    await rig.time.advance(3)
    back = rig.time.now()
    going = rig.hass.async_create_task(rig.room.hand_back({"desk"}))
    await rig.time.advance(2)
    await going
    assert set(rig.states().values()) == {PLAYING} and rig.room.normal_light() == []
    show = rig.bridge.levels("sofa")[-1][1]
    way = [brightness for at, brightness in rig.bridge.levels("desk") if at >= back]
    assert min(way) >= 0.5 * show and way[-1] == pytest.approx(show, abs=0.01), "never dark on the way"
    await rig.room.stop()
    assert rig.hass.states.get("light.desk").state == "off", "the white does not come back after the song"


async def test_lamps_that_were_off_do_not_stay_lit_after_the_stream(rig: Rig) -> None:
    """On 2026-12-31, the owner's three lamps stayed in the last colour of the television. For Home Assistant they had been off all the time, so its
    scene had nothing to do. And the next show left them out, because they were on."""
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, still, fast=rig.hue.stream)
    rig.bulbs.add("light.sofa", on=False)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    ends = rig.time.now()
    await rig.room.stop()
    assert [service for _, service, _ in rig.bulbs.of("light.sofa", ends)][-1] == "turn_off"
    assert [(service, data["brightness"]) for _, service, data in rig.bulbs.of("light.desk", ends)][-1] == ("turn_on", 90)
    assert not rig.bridge.active and rig.hass.states.get("light.sofa").state == "off"


async def test_what_the_bridge_reports_of_its_stream_is_nobodys_hand(rig: Rig) -> None:
    """On 2026-12-31, three lamps left the light of the television as soon as they had joined it: Home Assistant put the name of the person who had
    just switched them off on what the bridge said about its own stream."""
    await rig.hue.pair(BRIDGE)
    who = Context(user_id="somebody")
    await rig.hass.services.async_call("light", "turn_off", {"entity_id": "light.desk"}, blocking=True, context=who)
    await rig.time.advance(0.5)
    await rig.start(THREE, still, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(2)
    rig.bulbs.report("light.desk", True, brightness=60)
    await rig.time.advance(2)
    assert set(rig.states().values()) == {PLAYING}


async def test_a_pause_keeps_the_light_and_the_end_gives_the_lamps_back(rig: Rig) -> None:
    await rig.hue.pair(BRIDGE)
    await rig.start(THREE, still, fast=rig.hue.stream)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    before = rig.bridge.levels("sofa")[-1][1]
    rig.runner.pause()
    await rig.time.advance(1)
    assert rig.bridge.levels("sofa")[-1][1] == before > 0
    await rig.time.advance(30)
    assert not rig.bridge.active and set(rig.states().values()) == {IDLE}
