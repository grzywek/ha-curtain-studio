"""The countdown to the New Year (countdown.py, countdown_art.py, docs/adr/046). Time is virtual."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.curtain_studio import countdown_art as art
from custom_components.curtain_studio import countdown_bluetooth as bluetooth
from custom_components.curtain_studio import countdown_sound as sound
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.countdown import DIMMED, Countdown
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.ws_countdown import COUNTDOWN_WS

from .fakes import FakeLink
from .test_choreography_plays import lane, rig, wired  # noqa: F401 - fixtures
from .test_config_flow import board  # noqa: F401 - a fixture
from .test_tv import RED, curtain, home, strip  # noqa: F401 - home is a fixture
from .test_wired_player import play_show

HOUR = 3600
GARAGE = "AA:BB:CC:DD:EE:02"


def lit(data: bytes) -> int:
    return sum(max(data[n : n + 3]) > 12 for n in range(0, len(data), 3))


# ---------------------------------------------------------------- the pictures
@pytest.mark.parametrize("left", [23.9 * HOUR, 11 * HOUR + 5, 6 * HOUR, 5 * HOUR - 0.5, 3601, 3600, 1234.5, 61, 60, 33.3, 10.01, 10, 5.5, 0.01, 0, -0.01, -13, -30, -59.9, -60, -200, -299, -300, -700])
def test_every_moment_has_a_picture_that_the_curtain_can_show(left: float) -> None:
    data = art.picture(left, 2027)
    assert len(data) == 1200 and sum(data) <= 68_000  # docs/curtain-by-wire-pictures.md
    if left <= art.ENDS:
        assert lit(data) == 0
    elif left > 1:
        assert lit(data) > 15


def test_the_numbers_are_those_of_the_clock() -> None:
    def shows(left: float, figures) -> bool:
        data = art.picture(left, 2027)
        return all(max(data[3 * (y * 20 + x) : 3 * (y * 20 + x) + 3]) > 40 for x, y in figures)

    assert shows(11 * HOUR + 38 * 60 - 5, art.in_a_narrow_line(11, 38, 6)[0])
    assert shows(5 * HOUR + 59 * 60 + 30, art.in_a_line(6, 0, 6)[0]) and shows(2 * HOUR + 60, art.in_a_line(2, 1, 6)[0])
    assert shows(12 * 60 + 34, art.number("12", 0, 8, 9, 2, 2)) and shows(12 * 60 + 34, art.number("34", 11, 8, 9, 2, 2))
    assert shows(42.0, art.number("42", 1, 9, 18, 3, 2)) and shows(7.0, art.number("7", 1, 13, 18, 4, 0))
    year = next(each.at for each in art.score() if each.shape == "year") + 0.03
    assert shows(-year, art.number("20", 0, 8, 9, 2, 2)) and shows(-year, art.number("27", 11, 8, 9, 2, 2))


def test_the_evening_gets_livelier_and_the_glass_fuller() -> None:
    def moves(left: float) -> float:
        a, b = art.picture(left, 2027), art.picture(left - 0.2, 2027)
        return sum(abs(x - y) for x, y in zip(a, b, strict=True))

    evening = [5.5 * HOUR, 2.5 * HOUR, 1000.3, 100.3, 30.3]
    lively = [sum(moves(left - k * 0.9) for k in range(8)) for left in evening]
    assert lively == sorted(lively) and lively[-1] > 3 * lively[0]
    assert [round(art.level(left)) for left in (6 * HOUR, 3 * HOUR, 0)] == [19, 10, 1]


@pytest.mark.parametrize("left", [2 * HOUR + 0.9, 2591.95, 2591.4, 2591.05, 41.95, 41.05, 7.95])
def test_the_figures_stand_out(left: float) -> None:
    """The owner's photo of 2026-12-31: the dim background shone nearly as much as the figures, and they ran into each other."""
    whole = -int(-left // 1)
    minutes, seconds = divmod(whole, 60)
    if left > HOUR:
        figures = art.in_a_line(*divmod(-int(-left // 60), 60), 6)[0]
    elif left > 60:
        figures = art.number(f"{minutes:02d}", 0, 8, 9, 2, 2) | art.number(f"{seconds:02d}", 11, 8, 9, 2, 2)
    else:
        figures = art.number(f"{whole:02d}", 1, 9, 18, 3, 2) if left > 10 else art.number(str(whole), 1, 13, 18, 4, 0)
    data = art.picture(left, 2027)
    light = {(n % 20, n // 20): max(data[3 * n : 3 * n + 3]) for n in range(400)}
    beside = {(x + dx, y + dy) for x, y in figures for dx in (-1, 0, 1) for dy in (-1, 0, 1)} & light.keys() - figures
    around = [light[each] for each in light.keys() - beside - figures]
    assert min(light[each] for each in figures) > 60 and sum(light[each] > 0 for each in beside) <= (30 if left < 10 else 0)
    assert sum(around) / len(around) < 0.15 * sum(light[each] for each in figures) / len(figures)


def _room(file, start: float, seconds: float) -> list[float]:
    """The light of all lamps, each as a share of what it can give, moment by moment."""
    mode, out = file.modes["party"], []
    for n in range(round((art.SHOW + start) * mode.fps), round((art.SHOW + start + seconds) * mode.fps)):
        out.append(sum(max(sum((v / 255) ** 2 for v in mode.moment(n, light)[c::3]) / light.cells for c in range(3)) for light in mode.lights) / len(mode.lights))
    return out


LAMPS = [{"id": "shelf", "wled": {}, "cells": 8}, {"id": "a"}, {"id": "b"}]


def test_midnight_is_dark_between_the_blows() -> None:
    """The owner on 2026-12-31: "not enough punch, and too bright; any song has better lights than our fireworks". They gave the room seven times the light of a song in Party."""
    file = art.lights(LAMPS)
    minute, fireworks = _room(file, 0, 60), _room(file, 60, 210)
    for light, most, dark, strongest in ((minute, 0.11, 0.5, 0.95), (fireworks, 0.06, 0.65, 0.6)):
        assert max(light) > strongest and sum(light) / len(light) < most and sum(value < 0.05 for value in light) / len(light) > dark
    assert max(_room(file, -10, 10)) == 0


def test_white_does_not_light_the_room() -> None:
    """The owner on the same day, after the second version: "white comes on for quite long at times and lights the room too much, but the idea is nice"."""
    mode = art.lights(LAMPS).modes["party"]
    white = []
    for n in range(round(art.SHOW * mode.fps), round((art.SHOW + 270) * mode.fps)):
        moments = [(light, [(v / 255) ** 2 for v in mode.moment(n, light)]) for light in mode.lights]
        white.append(sum(sum(min(m[i : i + 3]) for i in range(0, len(m), 3)) / light.cells for light, m in moments) / len(moments))
    minute, fireworks = white[: 60 * mode.fps], white[60 * mode.fps :]
    assert sum(minute) / len(minute) < 0.04 and sum(fireworks) / len(fireworks) < 0.012
    lit = [value > 0.2 for value in white]
    assert not any(all(lit[n : n + 5]) for n in range(len(lit))), "not longer than a sixth of a second"


def test_a_home_without_the_warning_gets_no_fast_flashes() -> None:
    """More than three flashes a second can trigger seizures. The warning of Party says so, and nobody has confirmed it here."""
    def most(fast: bool) -> int:
        light = _room(art.lights(LAMPS, fast=fast), -110, 409)
        rises = [n for n, (a, b) in enumerate(zip(light, light[1:], strict=False)) if a < 0.2 <= b]
        return max(sum(n <= other < n + 30 for other in rises) for n in rises)

    assert most(False) <= 3 < most(True) <= 10


def test_the_lamps_are_dark_then_wild_then_have_the_fireworks_of_the_curtain() -> None:
    file, out = art.lights(LAMPS, seconds=art.SHOW + art.MADNESS + 20), []

    def most(at: float, light: str) -> float:
        file.modes["party"].shares(art.SHOW + at, out, file.by_id[light])
        return max(out)

    beats = [max(most(-at + k / 30, "shelf") for k in range(30)) for at in (118, 60, 14)]
    assert beats == sorted(beats) and beats[0] < 0.3 < 0.5 < beats[-1], "it beats with the seconds, stronger and stronger"
    assert all(most(-at, light) == 0 for at in (9.9, 5, 0.1) for light in file.by_id)
    assert min(most(0.04, light) for light in file.by_id) > 0.8
    assert sum(max(most(at + k / 10, "a") for k in range(10)) > 0.3 for at in range(60)) > 25
    first = art.shells()[0].bursts
    assert max(most(first - 0.1, light) for light in file.by_id) < 0.05 < 0.5 < max(most(first + 0.05, light) for light in file.by_id)


def test_over_bluetooth_a_picture_changes_no_more_than_one_message_holds() -> None:
    """79 changed LEDs (docs/adr/010). Only large figures may need a second message."""
    for start, seconds, large in ((11.4 * HOUR, 60, 0), (3 * HOUR + 20, 60, 0), (1900, 60, 1), (58, 45, 8), (-10, 120, 0), (-3 * HOUR, 60, 0)):
        shown, many, moving = None, 0, 0
        for n in range(round(seconds / bluetooth.STEP_S)):
            frame = bluetooth.step(shown, start - n * bluetooth.STEP_S, 2027)
            changed = sum(a != b for a, b in zip(frame, shown, strict=True)) if shown else 0
            shown, many, moving = frame, many + (changed > bluetooth.MOST), moving + (changed > 0)
        assert many <= large and moving > 20, (start, many, moving)
    five = bluetooth.step(None, 5.0, 2027)
    assert {(n % 20, n // 20) for n in range(400) if five[n] != 254} == art.number("5", 1, 13, 18, 4, 0)


# ---------------------------------------------------------------- the switch and the clock
MADE: dict[str, object] = {}  # the lamps' light, which takes seconds to make, for all tests of one kind
real_lights = art.lights


def lights_once(lamps, **more):
    key = repr(([(lamp["id"], lamp.get("cells")) for lamp in lamps], more))
    return MADE.setdefault(key, None) or MADE.__setitem__(key, real_lights(lamps, **more)) or MADE[key]


@pytest.fixture
async def party(hass: HomeAssistant, home, monkeypatch):  # noqa: F811
    """The home of the television's tests, with a countdown. `to(left)` sets the clock to so many seconds before midnight."""
    monkeypatch.setattr(art, "lights", lights_once)
    await hass.config.async_set_time_zone("Europe/Warsaw")
    home.countdown = Countdown(hass, home.lighting, home.time)
    hass.data[DOMAIN]["countdown"] = home.countdown
    home.lighting.party_accepted = True

    def to(left: float) -> None:
        midnight = datetime(2027, 1, 1, tzinfo=dt_util.get_time_zone("Europe/Warsaw")).astimezone(UTC)
        home.time._utc0 = midnight - timedelta(seconds=left) - timedelta(seconds=home.time.now() - home.time._mono0)  # noqa: SLF001

    home.to = to
    to(5 * HOUR)
    home.countdown.start()
    await home.time.advance(1)
    yield home
    task = asyncio.get_running_loop().create_task(home.countdown.shutdown())
    await home.time.advance(5)
    assert task.done()


async def after(home, seconds: float, work) -> None:  # noqa: F811
    task = asyncio.get_running_loop().create_task(work)
    await home.time.advance(seconds)
    await task


async def test_it_covers_a_dark_curtain_and_leaves_it_dark(hass: HomeAssistant, party) -> None:
    assert hass.states.get(party.board.entity_id).state == "off"
    await after(party, 3, party.countdown.set(on=True))
    assert party.countdown.phase == "counting" and hass.states.get(party.board.entity_id).state == "on" and lit(party.board.rows(-1)) > 60
    before = len(party.board.packets)
    await party.time.advance(2)
    assert 27 <= len(party.board.packets) - before <= 31  # 15 a second
    await after(party, 3, party.countdown.set(on=False))
    assert party.countdown.phase == "off" and hass.states.get(party.board.entity_id).state == "off"


async def test_the_music_goes_on_below_it(hass: HomeAssistant, party) -> None:
    """The owner: an overlay that he switches on and off during the party."""
    start = await play_show(hass, party, lane((0, party.look)))
    await party.time.run_until(start + 3)
    serial, runner = party.engine.job_serial, party.runner
    assert party.lighting.runner is runner
    await after(party, 5, party.countdown.set(on=True))
    assert party.engine.link.cover is not None and party.engine.job_serial == serial and not runner.done
    assert party.lighting.runner is runner and party.engine.running
    shown = bytes(party.board.rows(-1))
    assert shown == art.picture(party.countdown.left() + (party.time.now() - party.board.times[-1]), 2027)
    await after(party, 2, party.countdown.set(on=False))
    assert party.engine.link.cover is None and party.engine.job_serial == serial and not runner.done
    from custom_components.curtain_studio.color import frame_light

    assert party.board.rows(-1) == frame_light(party.engine.last_frame)


async def test_it_covers_a_choreography_that_the_board_plays_by_itself(hass: HomeAssistant, party) -> None:
    """The board has 20 seconds of the song. It has to let go of them for the countdown, and gets them again afterwards."""
    party.board.player.firmware = True
    start = await play_show(hass, party, lane((0, party.look)))
    for _ in range(60):
        await party.time.advance(1)
        if party.engine.link.plays_itself:
            break
    assert party.engine.link.plays_itself and party.time.now() - start < 60
    await after(party, 1.2, party.countdown.set(on=True))
    assert not party.engine.link.plays_itself and party.board.times[-1] > party.time.now() - 0.1
    assert party.board.rows(-1) == art.picture(party.countdown.left() + (party.time.now() - party.board.times[-1]), 2027)
    await party.time.advance(8)
    assert not party.engine.link.plays_itself and not party.runner.done
    await after(party, 15, party.countdown.set(on=False))
    assert party.engine.link.plays_itself and not party.runner.done


async def test_the_schedule_and_other_jobs_change_only_what_is_below(hass: HomeAssistant, party) -> None:
    await after(party, 3, party.countdown.set(on=True))
    await after(party, 3, party.engine.set_color(0, 100))
    assert party.engine.link.cover is not None and party.board.rows(-1) == art.picture(party.countdown.left() + (party.time.now() - party.board.times[-1]), 2027)
    await after(party, 3, party.engine.turn_off(origin="show"))
    assert hass.states.get(party.board.entity_id).state == "on" and party.engine.link.cover is not None
    await after(party, 3, party.engine.set_color(0, 100))
    await after(party, 3, party.countdown.set(on=False))
    rows = party.board.rows(-1)
    assert hass.states.get(party.board.entity_id).state == "on" and rows == rows[:3] * 400 and rows[0] > rows[2]


async def test_whoever_switches_the_board_off_ends_it_and_a_restart_does_not(hass: HomeAssistant, party) -> None:
    await after(party, 3, party.countdown.set(on=True))
    party.board.report("unavailable")
    await party.time.advance(5)
    party.board.report("off")
    await party.time.advance(5)
    assert party.countdown.on and party.countdown.phase == "counting" and hass.states.get(party.board.entity_id).state == "on"
    party.board.report("off")
    await party.time.advance(3)
    assert not party.countdown.on and hass.states.get(party.board.entity_id).state == "off"


async def test_midnight_takes_all_lamps_and_gives_them_back(hass: HomeAssistant, party) -> None:
    """Ten seconds of darkness, a minute of everything, fireworks. The television has the lamps before and after."""
    party.projector.show(RED)
    party.to(140)
    await after(party, 10, party.countdown.set(on=True))
    assert party.lighting.runner is party.tv.show and strip(party)[0] > 3 and party.countdown.phase == "counting"
    party.to(12)
    party.countdown._changed.set()  # noqa: SLF001 - the test has moved the clock
    await party.time.advance(1)
    assert party.countdown.phase == "final" and party.lighting.held is not None
    await party.time.advance(4)
    assert party.countdown.phase == "dark" and party.wled.live and strip(party) == (0, 0, 0)
    assert party.lighting.held is not None and party.engine.link.cover is not None
    await party.time.advance(7.1)
    seen = []
    for _ in range(40):
        await party.time.advance(0.05)
        seen.append(max(strip(party)))
    assert party.countdown.phase == "midnight" and max(seen) > 150 and min(seen) < 10
    assert any(service == "turn_on" and data.get("brightness", 0) > 150 for _at, service, data in party.bulbs.of("light.sofa", party.time.now() - 3))
    party.to(-61)
    party.countdown._changed.set()  # noqa: SLF001
    await party.time.advance(1)
    assert party.countdown.phase == "fireworks"
    party.to(-299)
    party.countdown._changed.set()  # noqa: SLF001
    await party.time.advance(8)
    assert party.countdown.phase == "off" and not party.countdown.on and party.lighting.held is None and party.engine.link.cover is None
    assert party.lighting.runner is party.tv.show and strip(party)[0] > 50 and strip(party)[1] == 0


async def test_a_show_that_begins_meanwhile_gets_the_lamps_afterwards(hass: HomeAssistant, party) -> None:
    party.to(20)
    await after(party, 15, party.countdown.set(on=True))
    held = party.lighting.held
    assert held is not None
    start = await play_show(hass, party, lane((0, party.look)))
    await party.time.run_until(start + 3)
    assert party.lighting.runner is held and party.lighting.show is party.runner
    await after(party, 3, party.countdown.set(on=False))
    assert party.lighting.held is None and party.lighting.runner is party.runner


async def test_a_lamp_that_was_normal_light_goes_dark_too_and_is_on_again_afterwards(hass: HomeAssistant, party) -> None:
    start = await play_show(hass, party, lane((0, party.look)))
    await party.time.run_until(start + 3)
    await after(party, 3, hass.services.async_call("light", "turn_on", {"entity_id": "light.sofa", "brightness": 200}, blocking=True))
    assert "sofa" in party.lighting.room.normal_light()
    party.to(15)
    await after(party, 8, party.countdown.set(on=True))
    assert party.countdown.phase == "dark" and (hass.states.get("light.sofa").state == "off" or hass.states.get("light.sofa").attributes["brightness"] <= 2)
    await after(party, 10, party.countdown.set(on=False))
    assert hass.states.get("light.sofa").state == "on" and hass.states.get("light.sofa").attributes["brightness"] == 200


async def test_it_comes_by_itself_five_minutes_before_midnight_but_only_once(party) -> None:
    party.to(310)
    party.countdown._changed.set()  # noqa: SLF001
    await party.time.advance(5)
    assert not party.countdown.on
    await party.time.advance(10)
    assert party.countdown.on and party.countdown.phase == "counting"
    await after(party, 60, party.countdown.set(on=False))
    assert not party.countdown.on
    party.countdown.by_itself, party.countdown._came = False, None  # noqa: SLF001
    await party.time.advance(60)
    assert not party.countdown.on


async def test_the_clock_follows_the_television(party) -> None:
    """The television's picture comes seconds late. The owner taps when its clock reaches a whole minute."""
    now = party.time.utcnow().timestamp()
    await party.countdown.set(minute_at=now - now % 60 + 7.4)
    assert party.countdown.late == pytest.approx(7.4) and party.countdown.left() == pytest.approx(5 * HOUR - 1 + 7.4, abs=0.1)
    await party.countdown.set(minute_at=now - now % 60 + 57)
    assert party.countdown.late == pytest.approx(-3)
    await party.countdown.set(move=-1)
    assert party.countdown.late == pytest.approx(-4)
    with pytest.raises(ValueError, match="up to 120"):
        await party.countdown.set(late=500)
    with pytest.raises(ValueError, match="more than a minute"):
        await party.countdown.set(minute_at=now + 500)


async def test_the_midnight_of_the_television_counts_also_after_it(party) -> None:
    party.countdown.late = 20.0
    party.to(-15)
    assert party.countdown.year == 2027 and party.countdown.left() == pytest.approx(5, abs=0.1)
    party.to(-15 - 310)
    assert party.countdown.year == 2028


async def test_it_can_be_switched_on_all_day(party) -> None:
    party.to(26 * HOUR)
    await after(party, 5, party.countdown.set(on=True))
    assert party.countdown.phase == "waiting" and party.engine.link.cover is None
    party.to(24 * HOUR + 2)
    party.countdown._changed.set()  # noqa: SLF001
    await party.time.advance(5)
    assert party.countdown.phase == "counting" and party.engine.link.cover is not None


async def test_it_shows_itself_around_every_half_hour(hass: HomeAssistant, party) -> None:
    """The owner: every half hour, for 20 seconds."""
    party.to(2.5 * HOUR + 15)
    await after(party, 1, party.countdown.set(half_hours=True))
    seen = []
    for _ in range(40):
        await party.time.advance(1)
        seen.append(party.engine.link.cover is not None)
    assert sum(seen) == pytest.approx(20, abs=1) and not seen[0] and not seen[-1] and seen[14]
    assert not party.countdown.on and hass.states.get(party.board.entity_id).state == "off"
    await party.time.advance(1800 - 25)
    assert party.engine.link.cover is not None
    await after(party, 1, party.countdown.set(half_hours=False))
    assert party.engine.link.cover is None


async def test_other_lights_get_dimmer_and_come_back(hass: HomeAssistant, party) -> None:
    """The owner: when it shows, also by itself, other lights that are on get dimmer."""
    party.bulbs.add("light.kitchen", on=True, brightness=200)
    party.bulbs.add("light.hall", on=False)
    party.bulbs.add("light.touched", on=True, brightness=100)
    lights = lambda name: (s := hass.states.get(name)).state == "on" and s.attributes["brightness"]  # noqa: E731
    await party.countdown.set(lights=["light.kitchen", "light.hall", "light.touched"])
    await after(party, 5, party.countdown.set(on=True))
    assert (lights("light.kitchen"), lights("light.hall"), lights("light.touched")) == (round(200 * DIMMED), False, round(100 * DIMMED))
    party.bulbs.report("light.touched", True, brightness=250)
    await after(party, 5, party.countdown.set(on=False))
    assert (lights("light.kitchen"), lights("light.hall"), lights("light.touched")) == (200, False, 250)


async def test_all_lights_go_out_for_the_show_but_one_can_be_switched_on(hass: HomeAssistant, party) -> None:
    """The owner: from two minutes before midnight, the show has all lights until five minutes after it. He can switch on normal light meanwhile."""
    hass.states.async_set("light.relay", "on", {"supported_color_modes": ["onoff"], "color_mode": "onoff"})
    party.bulbs.add("light.kitchen", on=True, brightness=200)
    await party.countdown.set(lights=["light.kitchen", "light.relay"])
    party.to(130)
    await after(party, 5, party.countdown.set(on=True))
    assert hass.states.get("light.relay").state == "on" and hass.states.get("light.kitchen").attributes["brightness"] == round(200 * DIMMED)
    await party.time.advance(8)
    assert party.countdown.phase == "final" and party.lighting.held is not None
    assert hass.states.get("light.relay").state == "off" and hass.states.get("light.kitchen").state == "off"
    await after(party, 1, hass.services.async_call("light", "turn_on", {"entity_id": "light.relay"}, blocking=True))
    await party.time.advance(60)
    assert hass.states.get("light.relay").state == "on" and hass.states.get("light.kitchen").state == "off"
    party.to(-299)
    party.countdown._changed.set()  # noqa: SLF001
    await party.time.advance(8)
    assert party.countdown.phase == "off" and hass.states.get("light.relay").state == "on" and hass.states.get("light.kitchen").attributes["brightness"] == 200


async def test_lamps_that_play_get_dimmer_without_leaving_the_show(hass: HomeAssistant, party) -> None:
    party.projector.show(RED)
    await party.time.advance(10)
    before = strip(party)[0]
    await after(party, 5, party.countdown.set(on=True))
    assert 0 < strip(party)[0] < 0.75 * before and party.lighting.runner is party.tv.show
    await after(party, 5, party.countdown.set(on=False))
    assert strip(party)[0] == before


async def test_the_strips_get_dimmer_evenly_also_at_full_brightness(hass: HomeAssistant, party) -> None:
    """2026-12-31: in calm, the owner's strips stand at 100 %. The countdown took its share from that setting and not from the light, so the strip over the sofa fell
    from all its light to almost nothing in half a second, and jumped back."""
    await party.lighting.set_mode("calm")
    await party.lighting.set_levels("calm", strips=100, lamps=100)
    await play_show(hass, party, lane((0, party.look)))
    await party.time.advance(6)
    before = max(party.wled.pixels)
    assert before > 30

    async def way(on: bool) -> list[int]:
        task, seen = asyncio.get_running_loop().create_task(party.countdown.set(on=on)), []
        for _ in range(75):
            await party.time.advance(1 / 30)
            seen.append(max(party.wled.pixels))
        await task
        return seen

    down, up = await way(True), await way(False)
    assert down[-1] == pytest.approx(0.25 * before, rel=0.15) and up[-1] == pytest.approx(before, rel=0.1)
    for seen in (down, up):
        eye = [(value / before) ** (1 / 2.2) for value in seen]
        assert max(abs(a - b) for a, b in zip(eye, eye[1:], strict=False)) < 0.06, "no step that the eye could see"


async def test_after_a_test_of_midnight_the_countdown_goes_on(hass: HomeAssistant, party) -> None:
    """With the countdown on, the lamps have to go back to the music when the test is over, and not wait for the real midnight."""
    party.bulbs.add("light.kitchen", on=True, brightness=200)
    await after(party, 1, party.countdown.set(on=True, lights=["light.kitchen"]))
    await play_show(hass, party, lane((0, party.look)))
    await party.time.advance(5)
    await after(party, 3, party.countdown.test("ten"))
    assert party.lighting.held is not None and hass.states.get("light.kitchen").state == "off"
    await party.time.advance(20)
    assert party.countdown.phase == "counting" and party.lighting.held is None and party.lighting.runner is party.runner
    assert hass.states.get("light.kitchen").attributes["brightness"] == round(200 * DIMMED)
    await after(party, 3, party.countdown.set(on=False))
    assert hass.states.get("light.kitchen").attributes["brightness"] == 200


async def test_the_tests_play_a_part_and_give_everything_back(hass: HomeAssistant, party) -> None:
    await after(party, 3, party.countdown.test("midnight"))
    assert party.countdown.phase == "final" and 14 < party.countdown.left() < 17 and not party.countdown.on
    assert party.countdown.left() % 1 == pytest.approx(party.countdown.left(real=True) % 1, abs=0.01), "its seconds are those of the clock"
    await party.time.advance(10)
    assert party.countdown.phase == "dark" and party.lighting.held is not None
    await party.time.advance(10)
    assert party.countdown.phase == "midnight"
    await party.time.advance(80)
    assert party.countdown.phase == "off" and party.lighting.held is None and not party.wled.live
    assert hass.states.get(party.board.entity_id).state == "off"
    await after(party, 3, party.countdown.test("visit"))
    assert party.countdown.phase == "counting" and party.countdown.left() > 4 * HOUR
    await party.time.advance(20)
    assert party.countdown.phase == "off"
    await after(party, 3, party.countdown.test("fireworks"))
    assert party.countdown.phase == "fireworks" and party.lighting.held is not None
    await after(party, 3, party.countdown.test(None))
    assert party.countdown.phase == "off" and party.lighting.held is None


# ---------------------------------------------------------------- the ticking
class FakeSpeaker:
    """A speaker of Music Assistant that takes 2.4 s to start. `stubborn`: it does not obey its volume."""

    def __init__(self, hass: HomeAssistant, time, *, stubborn: bool = False) -> None:
        self.hass, self.time, self.stubborn, self.calls = hass, time, stubborn, []
        self.began = None
        self.level = 0.76
        for service in ("play_media", "media_stop", "volume_set"):
            hass.services.async_register("media_player", service, self._serve)
        self.report("idle")

    def report(self, state: str, title: str | None = None) -> None:
        more = {} if title is None else {"media_title": title, "media_content_id": f"library://track/{title}", "media_position": 0, "media_position_updated_at": self.began}
        self.hass.states.async_set(SPEAKER, state, {"friendly_name": "Bedroom", "mass_player_type": "player", "volume_level": self.level, **more})

    async def _serve(self, call) -> None:
        self.calls.append((round(self.time.now(), 2), call.service, call.data.get("volume_level")))
        if call.service == "play_media":
            await self.time.sleep(2.4)
            self.began = self.time.utcnow()
            self.report("playing", sound.NAME)
        elif call.service == "media_stop":
            self.report("idle")
        elif self.hass.states.get(SPEAKER).state == "playing" and not self.stubborn:  # one that plays nothing ignores it
            self.level = call.data["volume_level"]
            self.report("playing", sound.NAME)


SPEAKER = "media_player.bedroom"


@pytest.fixture
def speaker(hass: HomeAssistant, party, monkeypatch):
    monkeypatch.setattr(sound, "get_url", lambda *_args, **_more: "http://192.0.2.1:8123")
    return FakeSpeaker(hass, party.time)


def heard(party, seconds: float) -> list[tuple[float, bool]]:
    """What the stream sends for the next seconds: when each piece is heard, as time to midnight, and whether there is a tick at its beginning."""
    ticks, out = party.countdown.ticks, []
    sample = round((party.time.now() - ticks.heard_at(0)) * sound.RATE)
    end = sample + seconds * sound.RATE
    while sample < end:
        piece = ticks.piece(sample)
        out.append((party.countdown.left_at(ticks.heard_at(sample)), any(piece[: 2 * 400])))
        sample += len(piece) // 2
    return out


async def test_it_ticks_all_the_time_and_only_the_volume_changes(party, speaker) -> None:
    """The owner: switching it on and off changes the volume, so that nobody waits for a connection."""
    await after(party, 8, party.countdown.set_ticks(player=SPEAKER, on=True))
    assert [service for _at, service, _level in speaker.calls] == ["play_media", "volume_set"] and speaker.level == 0
    assert party.countdown.ticks.line == "ready"
    began = party.time.now()
    await after(party, 1, party.countdown.set(on=True))
    assert speaker.level == 0.3 and speaker.calls[-1][0] - began < 0.2
    await after(party, 1, party.countdown.set_ticks(volumes={"evening": 50, "last": 90}))
    assert speaker.level == 0.5
    party.to(61)
    await party.time.advance(3)
    assert speaker.level == 0.9, "the last minute has a volume of its own"
    party.to(4 * HOUR)
    await party.time.advance(2)
    await after(party, 1, party.countdown.set(on=False))
    assert speaker.level == 0 and [service for _at, service, _level in speaker.calls].count("play_media") == 1
    await after(party, 3, party.countdown.set_ticks(on=False))
    assert speaker.calls[-2][1:] == ("media_stop", None) and speaker.calls[-1][1:] == ("volume_set", 0.76)


async def test_nothing_ticks_before_the_speaker_is_silent(hass: HomeAssistant, party, speaker) -> None:
    """Incident 2026-12-31: a HomePod that played nothing ignored its volume, and a test that should have been silent ticked at 76 %."""
    speaker.stubborn = True
    task = asyncio.get_running_loop().create_task(party.countdown.set_ticks(player=SPEAKER, on=True))
    await party.time.advance(3.5)
    await task
    assert party.countdown.ticks.plays and not any(tick for _left, tick in heard(party, 5))
    await party.time.advance(8)
    assert party.countdown.ticks.obeys is False and not any(tick for _left, tick in heard(party, 5)), "it does not obey, so the ticks wait for the countdown"
    await after(party, 1, party.countdown.set(on=True))
    assert any(tick for _left, tick in heard(party, 5))


async def test_every_tick_falls_on_a_second_of_the_countdown(party, speaker) -> None:
    await after(party, 8, party.countdown.set_ticks(player=SPEAKER, on=True))
    ticks = [left for left, tick in heard(party, 20) if tick]
    assert len(ticks) >= 18 and all(abs(left - round(left)) < 0.021 for left in ticks)
    await party.countdown.set(late=3.37)
    ticks = [left for left, tick in heard(party, 20) if tick]
    assert len(ticks) >= 18 and all(abs(left - round(left)) < 0.021 for left in ticks)
    before = party.countdown.ticks.heard_at(0)
    await party.countdown.set_ticks(move=0.1)
    assert party.countdown.ticks.heard_at(0) == pytest.approx(before + 0.1)


async def test_each_part_has_its_own_sound_and_midnight_is_silent(party, speaker) -> None:
    assert [sound.stage_of(n) for n in (3600, 61, 60, 1)] == ["evening", "evening", "last", "last"]
    party.to(30)
    await after(party, 8, party.countdown.set_ticks(player=SPEAKER, on=True))
    late = heard(party, 26)
    assert all(tick for left, tick in late if 1 <= round(left) <= 20) and not any(tick for left, tick in late if left < 0.5)
    party.to(-4)
    party.countdown._changed.set()  # noqa: SLF001
    await party.time.advance(3)
    assert speaker.calls[-2][1] == "media_stop" and speaker.level == 0.76 or speaker.calls[-1][1:] == ("volume_set", 0.76)


async def test_a_test_begins_at_once_also_with_the_ticking(party, speaker) -> None:
    """The owner on 2026-12-31: the tests did not work, or only after a while. They waited nine seconds for the ticks that were on their way to the speaker."""
    await after(party, 8, party.countdown.set_ticks(player=SPEAKER, on=True))
    await after(party, 0.5, party.countdown.test("ten"))
    assert party.countdown.phase == "final" and speaker.level == 0.6 and 19 < party.countdown.left() < 22 and party.countdown.left() % 1 == pytest.approx(party.countdown.left(real=True) % 1, abs=0.01)
    ticks = [left for left, tick in heard(party, 25) if tick]
    assert all(abs(left - round(left)) < 0.021 for left in ticks) and {round(left) for left in ticks} >= set(range(1, 13))
    await party.time.advance(26)
    assert party.countdown.phase == "off" and speaker.level == 0
    await after(party, 0.5, party.countdown.test("fireworks"))
    assert party.countdown.phase in ("midnight", "fireworks") and party.countdown.left() < -57 and speaker.level == 0


async def test_a_speaker_in_use_is_left_alone(party, speaker) -> None:
    speaker.report("playing", "somebody-elses-song")
    await after(party, 5, party.countdown.set_ticks(player=SPEAKER, on=True))
    assert speaker.calls == [] and party.countdown.ticks.line == "busy"
    with pytest.raises(ValueError, match="no speaker"):
        await party.countdown.set_ticks(player="media_player.nobody")


async def test_music_on_pause_does_not_keep_the_speaker(party, speaker) -> None:
    """2026-12-31: music from the phone stood on pause on the owner's HomePod, and the ticking waited for it for ever."""
    speaker.report("playing", "somebody-elses-song")
    await after(party, 5, party.countdown.set_ticks(player=SPEAKER, on=True))
    speaker.report("paused", "somebody-elses-song")
    await party.time.advance(5)
    assert speaker.calls == [] and party.countdown.ticks.line == "busy", "it may only be the gap between two songs"
    speaker.report("playing", "her-next-song")
    await party.time.advance(20)
    assert speaker.calls == []
    speaker.report("paused", "her-next-song")
    await party.time.advance(18)
    assert [service for _at, service, _level in speaker.calls] == ["play_media", "volume_set"] and party.countdown.ticks.line == "ready"


async def test_a_speaker_on_pause_is_free_at_once(party, speaker) -> None:
    speaker.report("paused", "somebody-elses-song")
    await after(party, 5, party.countdown.set_ticks(player=SPEAKER, on=True))
    assert party.countdown.ticks.line == "ready" and speaker.level == 0


def test_an_owner_can_bring_his_own_sounds(tmp_path) -> None:
    import wave

    def write(name: str, rate: int = sound.RATE, seconds: float = 3.4) -> None:
        with wave.open(str(tmp_path / name), "wb") as file:
            file.setnchannels(2), file.setsampwidth(2), file.setframerate(rate)
            file.writeframes(b"\x10\x00\x20\x00" * round(rate * seconds))

    write("curtain-studio-evening.wav")
    write("curtain-studio-last.wav", rate=48000)
    sounds, wrong = sound.load(tmp_path)
    assert len(sounds["evening"]) == 3 * sound.RATE and set(sounds["evening"]) == {24} and len(wrong) == 1 and "curtain-studio-last.wav" in wrong[0]
    assert sounds["last"] == sound.made("last") and set(sounds) == {"evening", "last"}
    assert all(max(map(abs, sound.made(stage)[:400])) > 1000 for stage in sound.STAGES)


async def test_a_curtain_on_bluetooth_shows_it_all_the_time(hass: HomeAssistant, party) -> None:
    """The owner: the garage shows the countdown all the time, and fireworks after midnight without an end."""
    link = FakeLink(party.time, GARAGE)
    garage = CurtainEngine(hass, link, "Garage")
    garage.time = party.time
    hass.data[DOMAIN]["engines"][GARAGE] = garage
    assert party.countdown.status()["curtains"] == [{"address": GARAGE, "name": "Garage", "always": False}]
    with pytest.raises(ValueError, match="no curtain on Bluetooth"):
        await party.countdown.set(always=["AA:AA:AA:AA:AA:AA"])
    await after(party, 5, party.countdown.set(always=[GARAGE]))
    assert garage.running and not party.countdown.on and party.engine.link.cover is None
    read = art.in_a_line(4, 59, 6)[0] | art.in_a_line(5, 0, 6)[0]
    assert sum(garage.last_frame[y * 20 + x] == 253 for x, y in read) > 30
    before = len(link.sent)
    await party.time.advance(10)
    assert len(link.sent) > before
    await after(party, 3, party.countdown.test("ten"))  # it takes part in the tests
    assert party.countdown.phase == "dark" and {n for n, led in enumerate(garage.last_frame) if led == 255} <= {y * 20 + x for x, y in art.number("10", 1, 9, 18, 3, 2)}
    await after(party, 2, party.countdown.test(None))
    await after(party, 5, garage.set_color(0, 100))  # the schedule, for example
    assert garage.running and garage.showing == "picture"
    party.to(-2 * HOUR)
    shown = []
    for _ in range(6):
        await party.time.advance(2)
        shown.append(list(garage.last_frame))
    assert garage.running and all(4 < sum(led != 254 for led in frame) < 120 for frame in shown) and shown[0] != shown[-1]
    await after(party, 5, party.countdown.set(always=[]))
    assert not garage.running


async def test_the_settings_survive_a_restart(hass: HomeAssistant, party) -> None:
    await after(party, 3, party.countdown.set(on=True, by_itself=False, half_hours=True, lights=["light.kitchen", "switch.no"]))
    await party.countdown.set(late=3.4)
    await party.countdown.set_ticks(volumes={"last": 44}, move=0.3)
    again = Countdown(hass, party.lighting, party.time)
    await again.async_load()
    assert (again.on, again.by_itself, again.late, again.half_hours, again.lights) == (True, False, 3.4, True, ["light.kitchen"])
    assert (again.ticks.on, again.ticks.volumes["last"], again.ticks.shift) == (False, 44, 0.3)
    old = {**(await party.countdown._store.async_load()), "ticks": {"on": False, "player": None, "volume": 70, "shift": 0.1}}  # noqa: SLF001 - as 2.42.0 saved it
    await again._store.async_save(old)  # noqa: SLF001
    await again.async_load()
    assert again.ticks.volumes == {"evening": 70, "last": 70}
    old["ticks"] = {"on": False, "player": None, "volumes": {"evening": 20, "minute": 50, "last": 90}, "shift": 0.1}  # and 2.43.0
    await again._store.async_save(old)  # noqa: SLF001
    await again.async_load()
    assert again.ticks.volumes == {"evening": 20, "last": 90}


async def test_the_card_talks_to_it(hass: HomeAssistant, party, hass_ws_client) -> None:
    from homeassistant.components import websocket_api

    for command in COUNTDOWN_WS:
        websocket_api.async_register_command(hass, command)
    client = await hass_ws_client(hass)

    async def ask(**message) -> dict:
        await client.send_json_auto_id(message)
        answer = await client.receive_json()
        while answer["type"] != "result":
            answer = await client.receive_json()
        return answer

    said = (await ask(type="curtain_studio/countdown"))["result"]
    assert said["phase"] == "off" and said["midnight"] - said["now"] == pytest.approx(said["left"], abs=0.01)
    assert (await ask(type="curtain_studio/countdown/subscribe"))["success"]
    assert (await ask(type="curtain_studio/countdown/set", move=2.5))["result"]["late"] == 2.5
    assert not (await ask(type="curtain_studio/countdown/set", move=1, late=2))["success"]
    assert (await ask(type="curtain_studio/countdown/ticks", volumes={"last": 12}))["result"]["ticks"]["volumes"]["last"] == 12
    assert not (await ask(type="curtain_studio/countdown/ticks", volumes={"other": 12}))["success"]
    assert "Choose the speaker" in (await ask(type="curtain_studio/countdown/ticks", on=True))["error"]["message"]
    assert not (await ask(type="curtain_studio/countdown/test", what="nothing"))["success"]
    assert (await ask(type="curtain_studio/countdown/test"))["result"]["test"] is None
    assert (await ask(type="curtain_studio/countdown/set", late=500))["error"]["message"].startswith("The countdown can be moved")
