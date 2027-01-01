"""The room's lamps during a whole song, on virtual time: strips on a fake WLED and lamps on a fake Zigbee network."""

from __future__ import annotations

import asyncio
import signal
import time as real
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import pairwise
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.curtain_studio.bulbs import MESSAGES_PER_S
from custom_components.curtain_studio.lamp_plan import level
from custom_components.curtain_studio.lamps import FAILED, IDLE, NOT_REACHED, PLAYING, TAKEN, check
from custom_components.curtain_studio.lights_file import read
from custom_components.curtain_studio.room_lamps import RoomLamps

from .fakes import FakeScenes, FakeTime
from .lamp_fakes import HOST, FakeBulbs, FakeRunner, FakeWled, lights_file

STRIP = {"id": "shelf", "kind": "strip", "cells": 4}
SPOTS = [{"id": name, "kind": "spot", "cells": 1} for name in ("sofa", "desk", "door")]
LIGHTS = [STRIP, *SPOTS]
BEATS = [n * 0.5 for n in range(40)]


def pulse(name: str, cell: int, t: float) -> tuple[int, int, int]:
    """On every beat all lamps are at their full light, and half a beat later they are dim."""
    value = 255 if t % 0.5 < 0.2 else 90
    return value, 0, value // 3


def still(name: str, cell: int, t: float) -> tuple[int, int, int]:
    return 200, 0, 100


def counting(name: str, cell: int, t: float) -> tuple[int, int, int]:
    """A strip whose light says the time: a tenth of the byte is the second."""
    return min(255, round(t * 10)), 0, 0


THREE_MODES = {"calm": still, "normal": still, "party": still}


class Rig:
    """A room, a song and somebody to start it."""

    def __init__(self, hass: HomeAssistant, delay: float = 0.0) -> None:
        self.hass, self.time = hass, FakeTime()
        self.wled = FakeWled(self.time)
        self.bulbs, self.scenes = FakeBulbs(hass, self.time), FakeScenes(hass)
        for name in ("sofa", "desk", "door"):
            self.bulbs.add(f"light.{name}")
        self.runner = FakeRunner(self.time, delay=delay)
        self.room: RoomLamps | None = None

    async def start(self, lamps: list[dict[str, Any]], colours: Any = pulse, *, mode: str = "normal", lights: Any = None, fps: float = 30, **more: Any) -> RoomLamps:
        """A show takes the lamps. Its song plays when the test says so."""
        song = {key: more.pop(key) for key in ("rate", "beats", "bars") if key in more}
        self.room = self.runner.lamps = RoomLamps(
            self.hass, check(lamps), time=self.time, connect=self.wled.connect, fetch=lambda host, port: self.wled.fetch, **more
        )
        await self.room.play(self.runner, read(lights_file(lights or LIGHTS, colours, fps=fps)), mode, **song)
        return self.room

    async def next_show(self, colours: Any = pulse, *, title: str = "Another Song", mode: str = "normal", **song: Any) -> FakeRunner:
        """The room's lamps get another show, which does not play yet."""
        self.runner = FakeRunner(self.time, title=title)
        self.runner.lamps = self.room
        await self.room.play(self.runner, read(lights_file(LIGHTS, colours)), mode, **song)
        return self.runner

    async def close(self) -> None:
        if self.room is not None:
            await self.room.stop()
        await self.time.advance(3)  # the lamps' last reports

    def states(self) -> dict[str, str]:
        return {each["id"]: each["state"] for each in self.room.status()}


@pytest.fixture
async def rig(hass: HomeAssistant):
    rig = Rig(hass)
    yield rig
    await rig.close()


def strip(**more: Any) -> dict[str, Any]:
    return {"id": "shelf", "wled": {"host": HOST, "pixels": 8}, "strength": 1.0, **more}


def bulb(name: str = "sofa", **more: Any) -> dict[str, Any]:
    return {"id": name, "light": f"light.{name}", "strength": 1.0, **more}


THREE = [bulb("sofa"), bulb("desk"), bulb("door")]


def peaks(rig: Rig, name: str = "sofa", since: float = -1e9) -> list[float]:
    """When a lamp was told to be at its full light."""
    return [at for at, service, data in rig.bulbs.of(f"light.{name}", since) if data.get("brightness") == 255]


def far(times: list[float], beats: list[float]) -> float:
    return max(min(abs(t - beat) for beat in beats) for t in times)


# ------------------------------------------------------------------ time
async def test_nothing_happens_before_the_song_starts(rig: Rig) -> None:
    await rig.start([strip(), *THREE])
    await rig.time.advance(5)
    assert rig.wled.packets == [] and rig.bulbs.calls == [] and rig.scenes.calls == []
    assert set(rig.states().values()) == {IDLE}


async def test_a_strip_shows_the_light_of_the_second_that_is_heard(hass: HomeAssistant) -> None:
    """The speaker is 0.4 s late and the strip needs 0.1 s."""
    rig = Rig(hass, delay=0.4)
    await rig.start([strip(offset_ms=100)], counting)
    zero = rig.runner.play(3.0)
    await rig.time.advance(8)
    assert rig.states() == {"shelf": PLAYING}
    for heard in (4.0, 6.5, 9.0):
        shown = rig.wled.at(zero + heard - 0.1)[0]
        assert shown == pytest.approx(255 * (heard * 10 / 255) ** 2, abs=0.6)
    await rig.close()


async def test_a_lamp_gets_every_beat_in_time(hass: HomeAssistant) -> None:
    rig = Rig(hass, delay=0.25)
    await rig.start([bulb(offset_ms=80)], beats=BEATS)
    zero = rig.runner.play(0.0)
    await rig.time.advance(16)
    at = peaks(rig, since=zero + 2 - 0.1)
    assert len(at) == pytest.approx(28, abs=1), "two a second for fourteen seconds"
    assert far([t + 0.08 - zero for t in at], BEATS) <= 1 / 30, "80 ms before each beat is heard"
    assert all(data["transition"] == 0 for t, _, data in rig.bulbs.of("light.sofa", zero + 2) if data.get("brightness") == 255)
    await rig.close()


async def test_a_file_from_a_recording_at_another_speed(rig: Rig) -> None:
    """The file runs 2 % faster than the song that is heard (docs/adr/031)."""
    await rig.start([strip(), bulb(budget=5)], pulse, rate=1.02, beats=BEATS)
    zero = rig.runner.play(0.0)
    await rig.time.advance(17)
    heard = [beat / 1.02 for beat in BEATS]
    late = peaks(rig, since=zero + 14)
    assert len(late) >= 5 and far([t - zero for t in late], heard) <= 1 / 30
    turned = [t - zero for (_, a), (t, b) in pairwise(rig.wled.shown) if t > zero + 14 and b[0] > a[0] + 100]
    assert len(turned) >= 5 and far(turned, heard) <= 0.05


async def test_after_a_jump_in_the_song_the_lamps_are_at_the_new_place(rig: Rig) -> None:
    def halves(name: str, cell: int, t: float) -> tuple[int, int, int]:
        return (255, 0, 0) if t < 10 else (0, 0, 255)

    await rig.start([strip(), bulb()], halves)
    rig.runner.play(1.0)
    await rig.time.advance(4)
    assert rig.wled.at(rig.time.now())[:3] == b"\xff\x00\x00"
    jump = rig.time.now()
    rig.runner.play(15.0)
    await rig.time.advance(0.5)
    assert rig.wled.at(jump + 0.04)[:3] == b"\x00\x00\xff"
    (at, service, data), *more = rig.bulbs.of("light.sofa", jump)
    assert not more and at == jump and service == "turn_on" and data["xy_color"][1] < 0.1 and data["transition"] == 0.3


async def test_beats_after_a_jump_are_in_time_again(rig: Rig) -> None:
    await rig.start([bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4.13)
    zero = rig.runner.play(11.3)
    await rig.time.advance(6)
    at = peaks(rig, since=zero + 11.9)
    assert len(at) >= 9 and far([t - zero for t in at], BEATS) <= 1 / 30


async def test_a_new_delay_of_the_speaker_moves_the_beats(rig: Rig) -> None:
    """Nobody pokes the lamps then, only their `wake` is set (ShowRunner.song_began)."""
    await rig.start([bulb()], beats=BEATS)
    zero = rig.runner.play(0.0)
    await rig.time.advance(4)
    rig.runner.delay = 0.21
    rig.room.wake.set()
    await rig.time.advance(8)
    at = peaks(rig, since=zero + 5)
    assert len(at) >= 13 and far([t - zero - 0.21 for t in at], BEATS) <= 1 / 30


# ------------------------------------------------------------------ what the network and the lamp can do
@pytest.mark.parametrize("budget", [2, 4])
async def test_a_lamp_gets_no_more_commands_than_its_budget(rig: Rig, budget: float) -> None:
    def wild(name: str, cell: int, t: float) -> tuple[int, int, int]:
        n = int(t * 7)
        return n * 97 % 256, n * 57 % 256, n * 31 % 256

    await rig.start([bulb(budget=budget)], wild)
    rig.runner.play(0.0)
    for place in (5.0, 5.2, 11.0):  # also while somebody searches through the song
        await rig.time.advance(3.1)
        rig.runner.play(place)
        await rig.time.advance(0.1)
    await rig.time.advance(5)
    at = [when for when, _, _ in rig.bulbs.of("light.sofa")]
    assert len(at) > 6 * budget
    assert min(b - a for a, b in pairwise(at)) >= 1 / budget - 1e-6


@pytest.mark.parametrize(("messages", "beats"), [(None, 29), (10, 10)])
async def test_three_lamps_together_stay_within_what_the_network_carries(rig: Rig, messages: int | None, beats: int) -> None:
    """Every beat has another colour. On a slower network the lamps leave some out, and none comes late."""

    def colourful(name: str, cell: int, t: float) -> tuple[int, int, int]:
        n = int(t * 2) + len(name)
        high = 255 if t % 0.5 < 0.2 else 120
        return (high, 0, 0) if n % 3 == 0 else (0, high, 0) if n % 3 == 1 else (0, 0, high)

    await rig.start(THREE, colourful, beats=BEATS, **({"messages_per_s": messages} if messages else {}))
    zero = rig.runner.play(0.0)
    await rig.time.advance(18)
    sent = [(at, 2 if "xy_color" in data or "color_temp_kelvin" in data else 1) for at, _, _, data, _ in rig.bulbs.calls]
    for at, _ in sent:
        assert sum(cost for when, cost in sent if at - 1 + 1e-6 < when <= at) <= (messages or MESSAGES_PER_S)
    for name in ("sofa", "desk", "door"):
        at = peaks(rig, name, zero + 3)
        assert len(at) >= beats
        assert far([t - zero for t in at], BEATS) <= 1 / 30
    assert sum(cost == 2 for _, cost in sent) > (70 if messages is None else 10)


async def test_light_that_stands_still_sends_nothing(rig: Rig) -> None:
    await rig.start([bulb()], still)
    rig.runner.play(0.0)
    await rig.time.advance(15)
    assert len(rig.bulbs.calls) == 1


async def test_the_colour_is_sent_only_when_it_changes(rig: Rig) -> None:
    """It costs a Zigbee message of its own."""
    await rig.start([bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(10)
    calls = rig.bulbs.of("light.sofa")
    assert "xy_color" in calls[0][2] and len(calls) > 30
    assert not [data for _, _, data in calls[1:] if "xy_color" in data]


@pytest.mark.parametrize(
    ("modes", "rgb", "key", "value"),
    [
        (["color_temp", "xy"], (255, 0, 0), "xy_color", [0.64, 0.33]),
        (["hs"], (255, 0, 0), "hs_color", [0, 100]),
        (["rgbw"], (255, 0, 0), "rgb_color", [255, 0, 0]),
        (["color_temp", "xy"], (255, 255, 255), "color_temp_kelvin", 6500),
        (["color_temp", "xy"], (255, 158, 79), "color_temp_kelvin", 2700),
        (["color_temp"], (255, 0, 0), "color_temp_kelvin", 2000),
        (["rgb"], (255, 255, 255), "rgb_color", [255, 255, 255]),
        (["brightness"], (255, 0, 0), None, None),
    ],
)
async def test_a_lamp_gets_the_colour_as_it_takes_it(rig: Rig, modes: list[str], rgb: tuple[int, int, int], key: str | None, value: Any) -> None:
    rig.bulbs.add("light.sofa", modes)
    await rig.start([bulb()], lambda name, cell, t: rgb)
    rig.runner.play(0.0)
    await rig.time.advance(1)
    (_, service, data), *_ = rig.bulbs.of("light.sofa")
    colours = {k: v for k, v in data.items() if k not in ("brightness", "transition")}
    assert service == "turn_on" and data["brightness"] == 255
    assert colours == ({} if key is None else {key: pytest.approx(value, abs=250 if key == "color_temp_kelvin" else 1 if key == "rgb_color" else 0.02)})


async def test_a_lamp_that_cannot_glide_gets_no_time_for_it(rig: Rig) -> None:
    rig.bulbs.add("light.sofa", supported_features=0)
    await rig.start([bulb()])
    rig.runner.play(0.0)
    await rig.time.advance(5)
    assert rig.bulbs.calls and not [1 for *_, data, _ in rig.bulbs.calls if "transition" in data]


async def test_a_lamp_that_stays_dark_is_switched_off_and_on_again(rig: Rig) -> None:
    def gap(name: str, cell: int, t: float) -> tuple[int, int, int]:
        return (0, 0, 0) if 3 <= t < 8 or 10 <= t < 10.8 else (255, 0, 0)

    await rig.start([bulb()], gap)
    zero = rig.runner.play(0.0)
    await rig.time.advance(15)
    calls = [(round(at - zero), service, data.get("brightness")) for at, service, data in rig.bulbs.of("light.sofa", zero + 1)]
    assert calls == [(3, "turn_off", None), (8, "turn_on", 255), (10, "turn_on", 1), (11, "turn_on", 255)]
    assert rig.states() == {"sofa": PLAYING}, "and nobody takes that for a hand on the switch"


async def test_in_party_a_lamp_goes_out_between_two_flashes(rig: Rig) -> None:
    """2026-12-30: "now they glow". Its lowest brightness is light enough to see in a dark room."""
    def flashes(name: str, cell: int, t: float) -> tuple[int, int, int]:
        return (255, 0, 0) if t % 1 < 0.1 else (0, 0, 0)

    await rig.start([bulb()], {"party": flashes}, mode="party", beats=[float(n) for n in range(20)])
    zero = rig.runner.play(0.0)
    await rig.time.advance(6)
    calls = [(round(at - zero, 1), service) for at, service, _data in rig.bulbs.of("light.sofa", zero + 1.9)]
    assert calls[:6] == [(2.0, "turn_on"), (2.2, "turn_off"), (3.0, "turn_on"), (3.2, "turn_off"), (4.0, "turn_on"), (4.2, "turn_off")]
    assert rig.states() == {"sofa": PLAYING}, "and nobody takes that for a hand on the switch"


async def test_the_long_way_into_the_dark_is_nobodys_hand_on_the_switch(rig: Rig) -> None:
    """Some lamps say that they are on until the glide into the dark has ended."""
    await rig.start([bulb()], lambda name, cell, t: (max(0, round(255 - 60 * t)), 0, 0) if t < 5 else (0, 0, 0))
    rig.runner.play(0.0)
    await rig.time.advance(4.5)
    for _ in range(4):
        rig.bulbs.report("light.sofa", True, brightness=9)
        await rig.time.advance(0.1)
        rig.bulbs.report("light.sofa", True, brightness=8)
        await rig.time.advance(0.6)
    assert rig.states() == {"sofa": PLAYING}


# ------------------------------------------------------------------ the brightness of the modes
async def test_another_mode_during_the_song(rig: Rig) -> None:
    await rig.start([strip(strength=0.1), bulb(strength=0.1)], THREE_MODES)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    normal = rig.wled.at(rig.time.now())[0]
    assert rig.bulbs.calls[-1][3]["brightness"] == round(255 * level(0.1 * (200 / 255) ** 2))
    changed = rig.time.now()
    rig.room.set_mode("party")
    await rig.time.advance(1.1)
    way = [picture[0] for when, picture in rig.wled.shown if when > changed]
    assert way == sorted(way) and len(way) >= 25 and max(b - a for a, b in pairwise(way)) <= 6, "the strip passes over in a second"
    assert way[-1] == pytest.approx(5 * normal, abs=5)
    assert rig.bulbs.calls[-1][0] == changed and rig.bulbs.calls[-1][3]["transition"] == 1.0
    assert rig.bulbs.calls[-1][3]["brightness"] == round(255 * level(0.5 * (200 / 255) ** 2))
    rig.room.set_mode("calm")
    await rig.time.advance(1.1)
    assert rig.wled.at(rig.time.now())[0] == pytest.approx(0.7 * normal, abs=1)


async def test_a_mode_that_the_file_does_not_have_is_refused(rig: Rig) -> None:
    await rig.start([bulb()])
    with pytest.raises(ValueError, match="party"):
        rig.room.set_mode("party")
    assert rig.room.mode.id == "normal"


# ------------------------------------------------------------------ strips
async def test_two_strips_on_one_controller_play_in_one_stream(rig: Rig) -> None:
    def ends(name: str, cell: int, t: float) -> tuple[int, int, int]:
        return (255, 0, 0) if name == "shelf" and cell == 0 else (0, 0, 255) if name == "floor" and cell == 0 else (0, 0, 0)

    lamps = [
        {"id": "shelf", "wled": {"host": HOST, "pixels": 4, "first": 2}, "strength": 1.0},
        {"id": "floor", "wled": {"host": HOST, "pixels": 4, "first": 10, "reversed": True}, "strength": 1.0},
    ]
    await rig.start(lamps, ends, lights=[STRIP, {"id": "floor", "kind": "strip", "cells": 4}])
    rig.runner.play(0.0)
    await rig.time.advance(1)
    shown = rig.wled.at(rig.time.now())
    lit = {n: shown[3 * n : 3 * n + 3] for n in range(len(shown) // 3) if any(shown[3 * n : 3 * n + 3])}
    assert lit == {2: b"\xff\x00\x00", 13: b"\x00\x00\xff"}
    assert rig.wled.open_ports == [4048]


async def test_a_strip_that_the_file_does_not_know_goes_on_with_the_one_before_it(rig: Rig) -> None:
    """A strip that is added later would be dark in every song that is designed already."""
    lamps = [
        {"id": "shelf", "wled": {"host": HOST, "pixels": 4, "first": 0}, "strength": 1.0},
        {"id": "new", "wled": {"host": HOST, "pixels": 2, "first": 4}, "strength": 1.0},
        {"id": "elsewhere", "wled": {"host": "192.0.2.77", "pixels": 2}, "strength": 1.0},
    ]
    await rig.start(lamps, lambda name, cell, t: (255, 0, 0) if cell == 0 else (0, 0, 255) if cell == STRIP["cells"] - 1 else (0, 0, 0))
    rig.runner.play(0.0)
    await rig.time.advance(1)
    shown = rig.wled.at(rig.time.now())
    first, last = shown[12:15], shown[15:18]
    assert first[0] and not first[2] and last[2] and not last[0]
    said = {each["id"]: each["problem"] for each in rig.room.status()}
    assert "nothing for this lamp" not in said["new"] and "nothing for this lamp" in said["elsewhere"]


async def test_lamps_without_light_in_the_file_stay_dark_and_say_so(rig: Rig) -> None:
    lamps = [{"id": "kitchen", "wled": {"host": HOST, "pixels": 8}}, {"id": "hall", "light": "light.sofa"}]
    await rig.start(lamps, still)
    rig.runner.play(0.0)
    await rig.time.advance(2)
    assert not any(rig.wled.at(rig.time.now()))
    assert [service for _, service, _ in rig.bulbs.of("light.sofa")] == ["turn_off"]
    assert all("nothing for this lamp" in each["problem"] for each in rig.room.status())


async def test_a_lamp_that_is_switched_off_in_the_settings_is_left_alone(rig: Rig) -> None:
    await rig.start([strip(enabled=False), bulb(enabled=False), bulb("desk")])
    rig.runner.play(0.0)
    await rig.time.advance(3)
    assert rig.wled.packets == [] and not rig.bulbs.of("light.sofa") and rig.bulbs.of("light.desk")
    assert rig.states() == {"shelf": "off", "sofa": "off", "desk": PLAYING}


# ------------------------------------------------------------------ the end
async def test_all_lamps_return_to_what_they_were_when_the_song_ends(rig: Rig) -> None:
    rig.bulbs.add("light.desk", on=False)
    await rig.start([strip(), bulb(), bulb("desk")])
    rig.runner.play(0.0)
    await rig.time.advance(6)
    assert rig.wled.live and rig.hass.states.get("light.desk").state == "on"
    await rig.room.stop()
    assert not rig.wled.live
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90
    assert rig.hass.states.get("light.desk").state == "off"
    assert rig.scenes.saved == {}, "and no temporary scene is left"
    sent = len(rig.bulbs.calls), len(rig.wled.packets)
    await rig.room.stop()
    await rig.time.advance(5)
    assert (len(rig.bulbs.calls), len(rig.wled.packets)) == sent


async def test_the_room_has_its_light_during_a_pause_and_the_show_after_it(rig: Rig) -> None:
    await rig.start([strip(), bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    rig.runner.pause()
    await rig.time.advance(0.9)
    assert rig.wled.live, "a song that somebody skips in stops for a moment"
    await rig.time.advance(0.2)
    assert not rig.wled.live and rig.hass.states.get("light.sofa").attributes["brightness"] == 90
    rig.bulbs.add("light.sofa", brightness=33)  # somebody dims the lamp while the music is quiet
    sent = len(rig.bulbs.calls)
    await rig.time.advance(20)
    assert len(rig.bulbs.calls) == sent
    zero = rig.runner.play(4.0)
    await rig.time.advance(5)
    assert rig.wled.live and len(peaks(rig, since=zero + 5.9)) >= 6
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 33


async def test_a_short_gap_leaves_the_lamps_as_they_are(rig: Rig) -> None:
    await rig.start([strip(), bulb()], still)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    rig.runner.pause()
    await rig.time.advance(0.5)
    rig.runner.play(4.0)
    await rig.time.advance(3)
    assert len(rig.bulbs.calls) == 1 and [service for service, _ in rig.scenes.calls] == ["create"]
    assert rig.wled.open_ports == [4048]


async def test_a_song_right_after_the_end_keeps_the_rooms_own_light_as_well(rig: Rig) -> None:
    """Home Assistant shows a lamp's state from the song before for a moment. It must not become the light that the room returns to."""
    await rig.start([bulb()])
    rig.runner.play(0.0)
    await rig.time.advance(4)
    rig.runner.pause()
    await rig.time.advance(1.05)
    rig.bulbs.report("light.sofa", True, brightness=255)  # the last beat's report arrives after the lamp was given back
    rig.runner.play(0.0)
    await rig.time.advance(1)
    rig.bulbs.report("light.sofa", True, brightness=90)
    await rig.time.advance(5)
    assert len(peaks(rig)) > 10
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90


async def test_the_end_during_the_way_back_loses_no_lamp(rig: Rig) -> None:
    """The song is closed at the moment in which a pause gives the lamps back."""
    await rig.start([bulb()], still)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    restoring = asyncio.Event()
    go_on = asyncio.Event()

    async def slow(call: Any) -> None:
        restoring.set()
        await go_on.wait()
        await rig.scenes._handle(call)

    rig.hass.services.async_register("scene", "turn_on", slow)
    rig.runner.pause()
    await rig.time.advance(1.1)
    assert restoring.is_set()
    stopping = asyncio.create_task(rig.room.stop())
    await rig.time.settle()
    go_on.set()
    await stopping
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90 and rig.scenes.saved == {}


async def test_a_lamp_whose_state_cannot_be_kept_does_not_play(rig: Rig) -> None:
    async def broken(call: Any) -> None:
        raise HomeAssistantError("no scenes today")

    rig.hass.services.async_register("scene", "create", broken)
    await rig.start([strip(), bulb()])
    rig.runner.play(0.0)
    await rig.time.advance(3)
    assert rig.bulbs.calls == [] and rig.states() == {"shelf": PLAYING, "sofa": FAILED}
    assert "no scenes today" in rig.room.status()[1]["problem"]


async def test_a_way_back_that_failed_is_told(rig: Rig) -> None:
    async def broken(call: Any) -> None:
        raise HomeAssistantError("the coordinator is away")

    await rig.start([bulb()])
    rig.runner.play(0.0)
    await rig.time.advance(3)
    rig.hass.services.async_register("scene", "turn_on", broken)
    await rig.room.stop()
    assert "the coordinator is away" in rig.room.status()[0]["problem"]


# ------------------------------------------------------------------ from song to song
def red(name: str, cell: int, t: float) -> tuple[int, int, int]:
    return 255, 0, 0


def blue(name: str, cell: int, t: float) -> tuple[int, int, int]:
    return 0, 0, 255


async def test_the_lamps_pass_from_one_song_to_the_next(rig: Rig) -> None:
    """The room's own light does not come up in between."""
    await rig.start([strip(), bulb()], red)
    rig.runner.play(0.0)
    await rig.time.advance(5)
    rig.runner.end()
    await rig.time.advance(2)
    dim = rig.wled.at(rig.time.now())[0]
    assert 80 < dim < 200, "the strip gets darker while it waits"
    begins = rig.time.now()
    (await rig.next_show(blue)).play(0.0)
    await rig.time.advance(3)
    way = [picture[:3] for when, picture in rig.wled.shown if when >= begins]
    assert way[0][0] == pytest.approx(dim, abs=8) and way[7][0] > 20 and way[7][2] > 80, "no cut and no gap"
    assert way[-1] == b"\x00\x00\xff" and next(n for n, each in enumerate(way) if each[2] == 255) <= 16
    (_, service, data), = rig.bulbs.of("light.sofa", begins)
    assert service == "turn_on" and data["transition"] == 0.5 and data["xy_color"][1] < 0.1
    assert [each for each, _ in rig.scenes.calls] == ["create"] and rig.wled.open_ports == [4048], "one snapshot and one stream for both songs"
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90 and not rig.wled.live


async def test_the_room_gets_its_light_back_when_no_song_follows(rig: Rig) -> None:
    await rig.start([strip(), bulb()], red)
    rig.runner.play(0.0)
    await rig.time.advance(5)
    rig.runner.end()
    await rig.time.advance(5.9)
    assert rig.wled.live and rig.wled.at(rig.time.now())[0] <= 1
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 255
    await rig.time.advance(0.2)
    assert not rig.wled.live and rig.hass.states.get("light.sofa").attributes["brightness"] == 90
    (await rig.next_show(blue)).play(0.0)
    await rig.time.advance(3)
    assert rig.wled.live and set(rig.states().values()) == {PLAYING}


async def test_a_show_that_somebody_stops_gives_the_room_its_light_at_once(rig: Rig) -> None:
    await rig.start([strip(), bulb()], red)
    rig.runner.play(0.0)
    await rig.time.advance(5)
    stopped = rig.runner
    stopped.state, stopped.done = "stopping", True
    await rig.room.give_back(stopped)
    assert not rig.wled.live and rig.hass.states.get("light.sofa").attributes["brightness"] == 90
    assert set(rig.states().values()) == {IDLE} and rig.scenes.saved == {}
    sent = len(rig.wled.packets), len(rig.bulbs.calls)
    await rig.time.advance(10)
    assert (len(rig.wled.packets), len(rig.bulbs.calls)) == sent
    begins = rig.time.now()
    (await rig.next_show(blue)).play(0.0)
    await rig.time.advance(3)
    assert rig.wled.live and rig.wled.at(rig.time.now())[:3] == b"\x00\x00\xff"
    assert rig.bulbs.of("light.sofa", begins) and set(rig.states().values()) == {PLAYING}
    await rig.room.give_back(stopped)
    await rig.time.advance(3)
    assert rig.wled.live and set(rig.states().values()) == {PLAYING}, "it has the lamps no more"


async def test_a_picture_that_is_due_while_the_show_goes_does_not_break_the_strip(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    """On 2026-12-30, the owner stopped a show, and the strip under his cupboards asked for one more picture before its stream had ended. The show was gone,
    so the strip failed and stayed out of the next show for the same song."""
    room = await rig.start([strip()], red)
    rig.runner.play(0.0)
    await rig.time.advance(5)
    (controller,) = room._controllers.values()
    stop = controller.stream.stop

    async def later() -> None:
        controller.stream.stop = stop
        await rig.time.sleep(0.1)  # three pictures are due until the stream ends
        await stop()

    controller.stream.stop = later
    going = asyncio.create_task(room.give_back(rig.runner))
    await rig.time.advance(0.5)
    await going
    assert rig.states() == {"shelf": IDLE} and "the pictures ended" not in caplog.text
    assert rig.wled.at(rig.time.now() - 0.45)[:3] == b"\xff\x00\x00", "it keeps its last picture until then"


async def test_a_song_that_begins_while_the_lamps_go_back_waits_for_them(rig: Rig) -> None:
    """Otherwise the light of the show that was stopped would be saved as the room's."""
    await rig.start([bulb()], red)
    rig.runner.play(0.0)
    await rig.time.advance(5)
    go_on = asyncio.Event()

    async def slow(service_call: Any) -> None:
        await go_on.wait()
        await rig.scenes._handle(service_call)

    rig.hass.services.async_register("scene", "turn_on", slow)
    stopping = asyncio.create_task(rig.room.give_back(rig.runner))
    await rig.time.advance(0.1)
    (await rig.next_show(blue)).play(0.0)
    await rig.time.advance(3)
    go_on.set()
    await stopping
    await rig.time.advance(3)
    assert rig.states() == {"sofa": PLAYING}
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90


async def test_a_show_that_was_replaced_cannot_end_the_next_one(rig: Rig) -> None:
    await rig.start([strip(), bulb()], red)
    first = rig.runner
    first.play(0.0)
    await rig.time.advance(3)
    (await rig.next_show(blue)).play(0.0)
    first.end()
    await rig.time.advance(10)
    assert rig.wled.live and rig.wled.at(rig.time.now())[:3] == b"\x00\x00\xff"


async def test_a_show_whose_song_does_not_play_yet_gets_the_lamps_when_it_does(rig: Rig) -> None:
    await rig.start([strip(), bulb()], red)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    show = await rig.next_show(blue)
    await rig.time.advance(4)
    assert rig.wled.live and rig.wled.at(rig.time.now())[2] == 0
    show.play(0.0)
    await rig.time.advance(1)
    assert rig.wled.at(rig.time.now())[:3] == b"\x00\x00\xff"


async def test_a_lamp_stays_his_when_the_same_song_gets_another_show(rig: Rig) -> None:
    """A draft takes the place of the scene that the song began with, and that is a new runner (ShowManager._launch)."""
    await rig.start([strip(), bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await call(rig, "turn_off", {"entity_id": "light.sofa"})
    rig.wled.on = False
    await rig.time.advance(2)
    rig.runner.end()
    (await rig.next_show(title="Invented Song")).play(6.1)
    await rig.time.advance(3)
    assert rig.states() == {"shelf": TAKEN, "sofa": TAKEN, "desk": PLAYING}
    rig.runner.end()
    (await rig.next_show(title="Invented Song")).play(0.0)
    await rig.time.advance(3)
    assert rig.states() == {"shelf": PLAYING, "sofa": PLAYING, "desk": PLAYING}, "the same song from its start is a new one"


async def test_better_light_for_the_same_song(rig: Rig) -> None:
    await rig.start([strip(), bulb(), bulb("desk")], red)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await call(rig, "turn_off", {"entity_id": "light.desk"})
    came = rig.time.now()
    rig.room.set_file(read(lights_file(LIGHTS, {"normal": blue})))
    await rig.time.advance(2)
    way = [picture[:3] for when, picture in rig.wled.shown if when > came]
    assert 0 < way[6][0] < 255 and 0 < way[6][2] < 255 and way[-1] == b"\x00\x00\xff"
    assert [data["xy_color"][1] < 0.1 for _, _, data in rig.bulbs.of("light.sofa", came)] == [True]
    assert rig.states() == {"shelf": PLAYING, "sofa": PLAYING, "desk": TAKEN}
    with pytest.raises(ValueError, match="normal"):
        rig.room.set_file(read(lights_file(LIGHTS, {"calm": red})))
    await rig.time.advance(1)
    assert rig.wled.at(rig.time.now())[:3] == b"\x00\x00\xff"


async def test_light_without_the_mode_that_plays_changes_nothing(rig: Rig) -> None:
    await rig.start([strip()], red)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    with pytest.raises(ValueError, match="party"):
        await rig.next_show(blue, mode="party")
    rig.runner = rig.room.runner
    await rig.time.advance(3)
    assert rig.wled.at(rig.time.now())[:3] == b"\xff\x00\x00"


async def test_a_plan_that_was_begun_for_other_light_is_not_played(rig: Rig) -> None:
    """The plan takes a moment on a small computer, and the light changes meanwhile."""
    rig.time.work_s = 0.4
    await rig.start([bulb()], red)
    rig.runner.play(0.0)
    await rig.time.advance(0.2)
    rig.room.set_file(read(lights_file(LIGHTS, blue)))
    await rig.time.advance(3)
    assert [data["xy_color"][1] < 0.1 for *_, data, _ in rig.bulbs.calls] == [True]


# ------------------------------------------------------------------ other settings
async def test_other_settings_while_the_lamps_play(rig: Rig) -> None:
    rig.bulbs.add("light.lounge", brightness=44)
    await rig.start([strip(), bulb(), bulb("desk")], still)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    full = rig.wled.at(rig.time.now())[0]
    changed = rig.time.now()
    await rig.room.change_lamps(check([strip(strength=0.5), bulb(strength=0.2), {**bulb("door"), "light": "light.lounge"}]))
    await rig.time.advance(3)
    assert rig.wled.at(rig.time.now())[0] == pytest.approx(full / 2, abs=1) and rig.wled.open_ports == [4048]
    assert [data["brightness"] for _, _, data in rig.bulbs.of("light.sofa", changed)] == [round(255 * level(0.2 * (200 / 255) ** 2))]
    assert rig.hass.states.get("light.desk").attributes["brightness"] == 90, "a lamp that is gone from the settings is given back"
    assert rig.bulbs.of("light.lounge", changed) and rig.states() == {"shelf": PLAYING, "sofa": PLAYING, "door": PLAYING}
    await rig.room.change_lamps([])
    assert not rig.wled.live and rig.hass.states.get("light.lounge").attributes["brightness"] == 44
    await rig.time.advance(3)
    assert rig.scenes.saved == {} and rig.states() == {}


async def test_a_lamp_that_comes_back_into_the_settings_was_given_back_first(rig: Rig) -> None:
    """Otherwise the show's light would be saved as the room's."""
    await rig.start([bulb()], still)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    go_on = asyncio.Event()

    async def slow(service_call: Any) -> None:
        await go_on.wait()
        await rig.scenes._handle(service_call)

    rig.hass.services.async_register("scene", "turn_on", slow)
    both = [asyncio.create_task(rig.room.change_lamps(check(lamps))) for lamps in ([], [bulb()])]
    await rig.time.advance(2)
    go_on.set()
    await asyncio.gather(*both)
    await rig.time.advance(3)
    assert rig.states() == {"sofa": PLAYING}
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").attributes["brightness"] == 90


async def test_the_end_of_a_shorter_strip_gets_dark(rig: Rig) -> None:
    """WLED keeps the last colour of a pixel that nobody sends any more."""
    await rig.start([strip()], still)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    await rig.room.change_lamps(check([{**strip(), "wled": {"host": HOST, "pixels": 3}}]))
    await rig.time.advance(1)
    shown = rig.wled.at(rig.time.now())
    assert all(shown[3 * n] for n in range(3)) and not any(shown[9:])


async def test_settings_before_the_first_song(rig: Rig) -> None:
    await rig.start([])
    await rig.room.change_lamps(check([strip(), bulb()]))
    await rig.time.advance(1)
    assert rig.wled.packets == [] and rig.bulbs.calls == []
    rig.runner.play(0.0)
    await rig.time.advance(2)
    assert set(rig.states().values()) == {PLAYING}


async def test_after_the_end_for_good_nothing_starts_again(rig: Rig) -> None:
    await rig.start([strip(), bulb()])
    rig.runner.play(0.0)
    await rig.time.advance(2)
    await rig.room.stop()
    sent = len(rig.wled.packets), len(rig.bulbs.calls)
    (await rig.next_show()).play(0.0)
    await rig.room.change_lamps(check([strip(), bulb("desk")]))
    await rig.time.advance(3)
    assert (len(rig.wled.packets), len(rig.bulbs.calls)) == sent


# ------------------------------------------------------------------ somebody else
async def call(rig: Rig, service: str, target: dict[str, Any]) -> Context:
    who = Context(user_id="somebody")
    await rig.hass.services.async_call("light", service, target, blocking=True, context=who)
    return who


async def test_a_lamp_that_somebody_switches_off_is_his_until_the_next_song(rig: Rig) -> None:
    await rig.start([bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4.1)
    await call(rig, "turn_off", {"entity_id": "light.sofa"})
    taken_at = rig.time.now()
    await rig.time.advance(4)
    rig.runner.pause()
    await rig.time.advance(3)
    rig.runner.play(9.0)
    await rig.time.advance(4)
    assert rig.states() == {"sofa": TAKEN, "desk": PLAYING}
    assert len(rig.bulbs.of("light.sofa", taken_at)) == 1 and len(rig.bulbs.of("light.desk", taken_at)) > 10

    def as_he_left_it() -> bool:
        state = rig.hass.states.get("light.sofa")
        return (state.state, state.attributes["brightness"]) == ("off", None)

    rig.runner.end()
    await rig.time.advance(3)
    assert as_he_left_it()
    begins = rig.time.now()
    (await rig.next_show(beats=BEATS)).play(0.0)
    await rig.time.advance(5)
    assert rig.states()["sofa"] == PLAYING and len(rig.bulbs.of("light.sofa", begins)) > 10
    await rig.room.stop()
    assert as_he_left_it(), "his light is what the lamp returns to now"
    assert rig.scenes.saved == {}


async def test_lamps_that_are_switched_off_during_a_pause_come_back_with_the_music(rig: Rig) -> None:
    """Order (owner, 2027-01-01): pause, switch everything off, press play, and the lights play from the first beat. A lamp that he switched off while the
    music still played is another matter."""
    await rig.start([bulb(), bulb("desk"), bulb("door")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4.1)
    await call(rig, "turn_off", {"entity_id": "light.door"})
    await rig.time.advance(2)
    rig.runner.pause()
    await rig.time.advance(0.5)  # the lamps still have the show's light
    for name in ("sofa", "desk"):
        await call(rig, "turn_off", {"entity_id": f"light.{name}"})
    await rig.time.advance(5)
    assert all(rig.hass.states.get(f"light.{name}").state == "off" for name in ("sofa", "desk"))
    rig.runner.play(0.0)
    played = rig.time.now()
    await rig.time.advance(3)
    assert rig.states() == {"sofa": PLAYING, "desk": PLAYING, "door": TAKEN}
    assert rig.bulbs.of("light.sofa", played)[0][0] - played < 0.15


async def test_a_lamp_that_is_taken_while_a_command_is_on_its_way_stays_his(rig: Rig) -> None:
    """How the command ends says nothing about whose lamp it is, neither when it failed nor when the lamp answers again."""
    slow = asyncio.Event()

    async def on_its_way(service_call: Any) -> None:
        if service_call.context.user_id is None:
            await slow.wait()
            raise HomeAssistantError("no answer")

    await rig.start([bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    rig.room._bulbs["light.sofa"]._failed = rig.room._bulbs["light.desk"]._failed = 3  # the next one counts as not reached
    rig.hass.services.async_register("light", "turn_on", on_its_way)
    await rig.time.advance(1)
    await call(rig, "turn_on", {"entity_id": "light.sofa", "brightness": 50})
    assert rig.states()["sofa"] == TAKEN
    slow.set()
    await rig.time.advance(1)
    assert rig.states() == {"sofa": TAKEN, "desk": NOT_REACHED}


async def test_a_lamp_that_answers_again_after_it_was_taken_stays_his(rig: Rig) -> None:
    slow = asyncio.Event()

    async def on_its_way(service_call: Any) -> None:
        if service_call.context.user_id is None:
            await slow.wait()

    await rig.start([bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    rig.room._bulbs["light.sofa"]._failed = 4
    rig.hass.services.async_register("light", "turn_on", on_its_way)
    await rig.time.advance(1)
    await call(rig, "turn_on", {"entity_id": "light.sofa", "brightness": 50})
    slow.set()
    await rig.time.advance(1)
    assert rig.states() == {"sofa": TAKEN}


async def test_a_lamp_switched_off_at_the_wall_is_left_alone(rig: Rig) -> None:
    """A Zigbee button bound to the lamp: Home Assistant only learns that it is off, and gives that the context of the last beat."""
    await rig.start([bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(6.1)
    rig.bulbs.report("light.sofa", False)
    sent = len(rig.bulbs.calls)
    await rig.time.advance(5)
    assert rig.states() == {"sofa": TAKEN} and len(rig.bulbs.calls) == sent
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").state == "off"


async def test_a_lamp_that_somebody_switches_on_is_normal_light_until_he_switches_it_off(rig: Rig) -> None:
    """The owner on 2026-12-30, before a party: "so that I don't end up unable to switch a normal light on or off"."""
    await rig.start([strip(), bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await call(rig, "turn_on", {"entity_id": "light.sofa", "brightness": 200, "color_temp_kelvin": 4000})
    rig.wled.bri = 200
    his = rig.time.now()
    await rig.time.advance(3)
    assert rig.states() == {"shelf": TAKEN, "sofa": TAKEN, "desk": PLAYING} and rig.room.normal_light() == ["shelf", "sofa"]
    rig.runner.end()
    (await rig.next_show(beats=BEATS)).play(0.0)
    await rig.time.advance(5)
    assert rig.states() == {"shelf": TAKEN, "sofa": TAKEN, "desk": PLAYING}, "also in the next song"
    assert len(rig.bulbs.of("light.sofa", his)) == 1 and not rig.wled.live and rig.hass.states.get("light.sofa").attributes["brightness"] == 200
    await call(rig, "turn_off", {"entity_id": "light.sofa"})
    rig.wled.on = False
    await rig.time.advance(5)
    assert rig.states() == {"shelf": PLAYING, "sofa": PLAYING, "desk": PLAYING} and rig.wled.live and rig.room.normal_light() == [], "and it plays along again"
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").state == "off", "that is what it returns to"


async def test_normal_light_goes_out_with_the_whole_room(rig: Rig) -> None:
    await rig.start([strip(), bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await call(rig, "turn_on", {"entity_id": "light.sofa", "brightness": 200})
    await rig.time.advance(3)
    await call(rig, "turn_off", {"entity_id": "all"})
    rig.wled.on = False
    await rig.time.advance(8)
    assert set(rig.states().values()) == {TAKEN} and not rig.wled.live and rig.hass.states.get("light.sofa").state == "off"
    rig.runner.end()
    (await rig.next_show(beats=BEATS)).play(0.0)
    await rig.time.advance(3)
    assert set(rig.states().values()) == {PLAYING}


async def test_a_button_takes_lamps_out_before_it_switches_them_on(rig: Rig) -> None:
    """A strip that was on as white light before the song looks the same to its controller when somebody switches it on again."""
    await rig.start([strip(), bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await rig.room.hand_over({"shelf", "sofa"})
    assert rig.states() == {"shelf": TAKEN, "sofa": TAKEN, "desk": PLAYING} and not rig.wled.live
    await rig.time.advance(20)
    assert rig.states() == {"shelf": TAKEN, "sofa": TAKEN, "desk": PLAYING}, "both are on"
    rig.wled.on = False
    await rig.time.advance(5)
    assert rig.states()["shelf"] == PLAYING
    await rig.room.hand_over({"shelf"})
    await rig.time.advance(3)
    assert rig.states()["shelf"] == TAKEN, "it gets a moment to be switched on"
    rig.wled.on = True
    await rig.time.advance(20)
    assert rig.states()["shelf"] == TAKEN


async def test_a_strip_passes_from_normal_light_into_the_show(rig: Rig) -> None:
    """The owner on 2026-12-31: "first the normal light goes out, it is dark for a moment, and then the ambilight jumps in"."""
    await rig.start([strip()], red)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    await rig.room.hand_over({"shelf"})
    rig.wled.on, rig.wled.bri = True, 200
    await rig.time.advance(4)
    assert rig.states() == {"shelf": TAKEN} and not rig.wled.live
    back = rig.time.now()
    await rig.room.hand_back({"shelf"})
    await rig.time.advance(0.4)
    rig.wled.on = False  # below the stream
    await rig.time.advance(12)
    assert rig.states() == {"shelf": PLAYING} and rig.wled.live, "nobody takes that for a hand on the strip"
    way = [picture[:3] for when, picture in rig.wled.shown if when >= back]
    assert way[0][1] > 150 and 50 < way[8][1] < 150 and way[-1][1] == 0 and min(p[0] for p in way) > 100, "from white to red, and never dark"
    rig.wled.on = True
    await rig.time.advance(3)
    assert rig.states() == {"shelf": TAKEN}, "later it counts again"
    rig.runner.pause()
    await rig.time.advance(3)
    await rig.room.hand_back({"shelf"})
    assert rig.states() == {"shelf": TAKEN}, "nothing plays, so there is nothing to join"


async def test_normal_light_stays_his_while_the_lamp_is_not_in_the_list(rig: Rig) -> None:
    """The television leaves lamps out that are on, and a song after it must not take them."""
    await rig.start([strip(), bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await rig.room.hand_over({"shelf", "sofa"})
    lamps = rig.room.lamps
    await rig.room.change_lamps([{**lamp, "enabled": lamp["id"] == "desk"} for lamp in lamps])
    await rig.time.advance(10)
    assert rig.room.normal_light() == ["shelf", "sofa"]
    await rig.room.change_lamps(lamps)
    await rig.time.advance(5)
    assert rig.states() == {"shelf": TAKEN, "sofa": TAKEN, "desk": PLAYING}


async def test_a_group_and_all_lights_count_for_their_lamps(rig: Rig) -> None:
    rig.hass.states.async_set("light.corner", "on", {"entity_id": ["light.sofa", "light.other"]})
    await rig.start(THREE, beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    await call(rig, "turn_on", {"entity_id": ["light.corner"], "brightness": 20})
    await rig.time.advance(1)
    assert rig.states() == {"sofa": TAKEN, "desk": PLAYING, "door": PLAYING}
    await call(rig, "turn_off", {"entity_id": "all"})
    await rig.time.advance(1)
    assert set(rig.states().values()) == {TAKEN}


async def test_an_action_for_a_room_is_seen_in_the_lamps_state(rig: Rig) -> None:
    """Such a call names an area and no lamp. Home Assistant gives its context to the state of each lamp that it changes."""
    await rig.start([bulb(), bulb("desk")], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    who = Context()  # an automation: no person's name on it
    rig.hass.bus.async_fire("call_service", {"domain": "light", "service": "turn_on", "service_data": {"area_id": ["corner"]}}, context=who)
    rig.hass.states.async_set("light.sofa", "on", {**rig.hass.states.get("light.sofa").attributes, "brightness": 77}, context=who)
    await rig.time.advance(1)
    assert rig.states() == {"sofa": TAKEN, "desk": PLAYING}


async def test_the_other_lamps_go_on_when_somebody_takes_the_strip(rig: Rig) -> None:
    await rig.start([strip(), bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(4)
    rig.wled.on = False
    await rig.time.advance(2)
    assert rig.states() == {"shelf": TAKEN, "sofa": PLAYING} and not rig.wled.live
    rig.runner.play(10.0)
    sent = len(rig.wled.packets)
    await rig.time.advance(3)
    assert len(rig.wled.packets) == sent and rig.states()["shelf"] == TAKEN


# ------------------------------------------------------------------ what does not work
@pytest.mark.parametrize(
    ("prepare", "says"),
    [
        (lambda rig: rig.bulbs.add("light.sofa", ["onoff"]), "cannot be dimmed"),
        (lambda rig: rig.hass.states.async_remove("light.sofa"), "does not exist"),
    ],
)
async def test_a_light_that_cannot_play_is_named(rig: Rig, prepare: Any, says: str) -> None:
    prepare(rig)
    await rig.start([bulb(), bulb("desk")])
    rig.runner.play(0.0)
    await rig.time.advance(3)
    assert not rig.bulbs.of("light.sofa") and rig.bulbs.of("light.desk")
    assert rig.room.status()[0]["state"] == FAILED and says in rig.room.status()[0]["problem"]


async def test_the_light_of_a_curtains_board_is_refused(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The curtain shows its pictures through it (docs/adr/013)."""
    monkeypatch.setattr("custom_components.curtain_studio.bulbs.curtain_lights", lambda hass: {"light.sofa": SimpleNamespace(title="Window")})
    await rig.start([bulb()])
    rig.runner.play(0.0)
    await rig.time.advance(3)
    assert rig.bulbs.calls == [] and "the curtain Window" in rig.room.status()[0]["problem"]


async def test_a_lamp_without_power_joins_the_song_when_it_is_back(rig: Rig) -> None:
    await rig.start([bulb()], still)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    attributes = rig.hass.states.get("light.sofa").attributes
    rig.hass.states.async_set("light.sofa", "unavailable")
    await rig.time.advance(3)
    assert rig.states() == {"sofa": NOT_REACHED} and len(rig.bulbs.calls) == 1
    rig.hass.states.async_set("light.sofa", "on", {**attributes, "brightness": 254})
    await rig.time.advance(1)
    assert rig.states() == {"sofa": PLAYING} and len(rig.bulbs.calls) == 2 and "xy_color" in rig.bulbs.calls[1][3]


async def test_a_lamp_that_is_away_at_the_start_joins_later(rig: Rig) -> None:
    rig.hass.states.async_set("light.sofa", "unavailable")
    await rig.start([bulb()], still)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    assert rig.states() == {"sofa": NOT_REACHED}
    rig.bulbs.add("light.sofa")
    await rig.time.advance(11)
    assert rig.states() == {"sofa": PLAYING} and rig.bulbs.calls


async def test_commands_that_fail_are_told_and_tried_again_later(rig: Rig) -> None:
    await rig.start([strip(), bulb()], beats=BEATS)
    rig.runner.play(0.0)
    await rig.time.advance(3)
    rig.bulbs.fail = HomeAssistantError("no route to the lamp")
    await rig.time.advance(3)
    assert rig.states() == {"shelf": PLAYING, "sofa": NOT_REACHED} and "no route to the lamp" in rig.room.status()[1]["problem"]
    tried = len(rig.bulbs.calls)
    await rig.time.advance(5)
    assert len(rig.bulbs.calls) == tried
    rig.bulbs.fail = None
    await rig.time.advance(6)
    assert rig.states()["sofa"] == PLAYING and len(rig.bulbs.calls) > tried


# ------------------------------------------------------------------ Home Assistant goes on
async def test_a_slow_lamp_holds_up_neither_the_strip_nor_the_other_lamps(rig: Rig) -> None:
    async def slow(service_call: Any) -> None:
        await rig.bulbs._handle(service_call)
        if service_call.data["entity_id"] == "light.sofa":
            await rig.time.sleep(1.2)

    rig.hass.services.async_register("light", "turn_on", slow)
    await rig.start([strip(), bulb(), bulb("desk")], beats=BEATS)
    zero = rig.runner.play(0.0)
    await rig.time.advance(12)
    assert far([t - zero for t in peaks(rig, "desk", zero + 2)], BEATS) <= 1 / 30
    assert far([t - zero for t in peaks(rig, "sofa", zero + 2)], BEATS) <= 0.08 + 1 / 30, "a beat that is over is not made up for"
    changes = [t for (_, a), (t, b) in pairwise(rig.wled.shown) if a != b]
    assert len(changes) > 40


async def test_the_plan_is_made_in_a_thread_while_the_strip_plays(rig: Rig) -> None:
    worked = []

    async def work(func: Any, *args: Any) -> Any:
        worked.append(rig.time.now())
        result = func(*args)
        await rig.time.sleep(0.8)
        return result

    rig.time.work = work
    await rig.start([strip(), bulb()], pulse)
    begun = rig.time.now()
    rig.runner.play(0.0)
    await rig.time.advance(0.7)
    assert worked == [begun] and rig.bulbs.calls == [] and len(rig.wled.shown) >= 3
    await rig.time.advance(1)
    assert rig.bulbs.calls


async def test_a_picture_for_long_strips_takes_little_time(rig: Rig) -> None:
    """It is drawn 30 times a second in Home Assistant's event loop."""
    lights = [{"id": name, "kind": "strip", "cells": 100} for name in ("shelf", "floor", "hall")]
    lamps = [{"id": each["id"], "wled": {"host": HOST, "pixels": 300, "first": 300 * n}} for n, each in enumerate(lights)]
    room = await rig.start(lamps, lambda name, cell, t: (cell, round(t * 3) % 256, 9), lights=lights, fps=10)
    rig.runner.play(1.05)
    controller, = room._controllers.values()
    begun = real.perf_counter()
    for _ in range(20):
        controller.draw()
    assert (real.perf_counter() - begun) / 20 < 0.005


# ------------------------------------------------------------------ nothing left to give back
@contextmanager
def no_endless_loop(seconds: float = 5.0) -> Iterator[None]:
    """A loop that never waits would stop the test run as it stopped Home Assistant. This ends it from outside."""

    def stop(*_: Any) -> None:
        raise AssertionError("the event loop was blocked")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


@pytest.mark.parametrize("left", [[], [{**strip(), "enabled": False}]])
async def test_a_room_without_a_lamp_left_does_not_block_home_assistant(rig: Rig, left: list[dict[str, Any]]) -> None:
    """2026-12-29: the owner saved the settings without a connected lamp while a song played, and his Home Assistant stopped answering. The way back of
    no lamps at all is over before the task for it is known, so the room waited for a finished task again and again without ever pausing."""
    await rig.start([strip()])
    rig.runner.play(0.0)
    await rig.time.advance(2)
    with no_endless_loop():
        await rig.room.change_lamps(check(left))
        await rig.room.give_back(rig.runner)
        rig.room.poke("resume")
        await rig.time.advance(2)
        assert not rig.wled.live
        await rig.room.change_lamps(check([strip()]))
        await rig.next_show()
        rig.runner.play(0.0)
        await rig.time.advance(2)
    assert rig.wled.live
