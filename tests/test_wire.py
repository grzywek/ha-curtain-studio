"""What leaves for a curtain by wire (docs/adr/014): the packet, the colours, the movements, and the link to the board."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.curtain_studio.ble import CurtainLinkError
from custom_components.curtain_studio.color import COOL_LIGHT, WARM_LIGHT, frame_light
from custom_components.curtain_studio.effects import simulate_movement
from custom_components.curtain_studio.view import CurtainView, to_curtain
from custom_components.curtain_studio.wire import (
    EFFECT,
    PICTURE_S,
    REFUSED,
    REPEAT_S,
    TakenOver,
    dimmed,
    load,
    moved,
    on_the_wire,
    open_port,
    packet,
    strands,
    tinted,
)

from .fakes import FakeTime, frame_of
from .test_runner import run_out
from .wire_fakes import HOST, FakeBoard

OFF = 254
F = ("####", "#...", "###.", "#...", "#...")
LETTER = {(x + 1, y + 1) for y, row in enumerate(F) for x, dot in enumerate(row) if dot == "#"}  # at the top left


def letter() -> list[int]:
    return [0 if (i % 20, i // 20) in LETTER else OFF for i in range(400)]


def rgb(*color: int) -> bytes:
    return bytes(color) * 400


@pytest.fixture
async def rig(hass: HomeAssistant):
    time = FakeTime()
    board = FakeBoard(hass, time)
    link = board.link()
    link.start()
    yield link, board, time
    await link.stop()


# ------------------------------------------------------------------ pictures
@pytest.mark.parametrize("first", ["right", "left"])
def test_the_letter_f_reads_correctly_with_the_first_strand_on_either_side(first: str) -> None:
    """The wire starts at the first strand and runs down it, then down the next one."""
    sent = packet(frame_light(letter()), first)
    assert sent[:2] == bytes((2, 255))  # DRGB, and the picture stays
    seen = set()
    for i in range(400):
        strand, y = divmod(i, 20)
        if sent[2 + i * 3]:
            seen.add((19 - strand if first == "right" else strand, y))
    assert seen == LETTER


def test_the_view_mirrors_apart_from_the_side_of_the_first_strand() -> None:
    placed, _ = to_curtain(letter(), "still", CurtainView(mirror=True))
    sent = strands(frame_light(placed), "right")
    assert {(19 - i // 20, i % 20) for i in range(400) if sent[i * 3]} == {(19 - x, y) for x, y in LETTER}


def test_every_colour_byte_gives_the_same_light_and_a_full_curtain_fits_the_boards_limit() -> None:
    for value in (*range(181), 253, 255):
        light = frame_light([value] * 400)
        assert sum(light[:3]) == 170, value
        assert sum(light) <= 68_000  # what the board shows without dimming it (docs/curtain-by-wire-pictures.md)
    assert set(frame_light([OFF] * 400)) == {0}


def test_colours_keep_their_hue_in_light() -> None:
    def light(value: int) -> tuple[int, ...]:
        return tuple(frame_light([value] * 400)[:3])

    assert (light(0), light(60), light(120)) == ((170, 0, 0), (0, 170, 0), (0, 0, 170))
    assert light(30) == (85, 85, 0)
    assert light(15) == (140, 30, 0)  # orange as a screen shows it: a fifth of the green, not half
    assert light(255) == COOL_LIGHT and light(253) == WARM_LIGHT
    assert light(200) == light(20)  # 181 to 252 repeat the hues (docs/adr/012)
    assert WARM_LIGHT[0] > COOL_LIGHT[0] and WARM_LIGHT[2] < COOL_LIGHT[2]


def test_a_picture_of_red_green_and_blue_is_sent_as_it_is() -> None:
    picture = bytes(i % 256 for i in range(1200))
    assert frame_light(picture) == picture
    with pytest.raises(ValueError, match="400 colour bytes or 1200"):
        frame_light([0] * 399)


def test_brightness_takes_the_same_share_from_every_led() -> None:
    assert dimmed(rgb(170, 100, 10), 50)[:3] == bytes((85, 50, 5))
    assert dimmed(rgb(170, 100, 10), 100)[:3] == bytes((170, 100, 10))


def test_a_colour_with_less_saturation_gets_paler() -> None:
    assert tinted(0, 100)[:3] == bytes((170, 0, 0))
    assert tinted(0, 0)[:3] == bytes(COOL_LIGHT)
    assert tinted(0, 50)[:3] == bytes((117, 21, 32))


def test_the_time_on_the_wire() -> None:
    dark, white, red = (on_the_wire(strands(rgb(*c))) for c in ((0, 0, 0), COOL_LIGHT, (170, 0, 0)))
    assert dark == pytest.approx(0.034, abs=0.002)
    assert dark < red < white <= 0.07
    # A second pair of wires lets strands far from the cable shine brighter.
    far = bytes(900) + bytes((170, 0, 0)) * 100
    assert load(far, feeds=1) > load(far, feeds=2) > sum(far)
    assert load(strands(rgb(170, 0, 0)), feeds=1) == pytest.approx(68_000)


# ------------------------------------------------------------------ placing red, green and blue
def test_shrinking_red_green_and_blue_mixes_light() -> None:
    red_and_blue = bytes(v for i in range(400) for v in ((200, 0, 0) if i % 2 else (0, 0, 100)))
    placed, _ = to_curtain(red_and_blue, "still", CurtainView(x=5, y=5, width=10, height=10))
    assert len(placed) == 1200
    lit = {(i % 20, i // 20): tuple(placed[i * 3 : i * 3 + 3]) for i in range(400) if any(placed[i * 3 : i * 3 + 3])}
    assert lit == {(x, y): (100, 0, 50) for x in range(5, 15) for y in range(5, 15)}


def test_shrinking_to_a_size_that_does_not_divide_keeps_the_light_even() -> None:
    placed, _ = to_curtain(rgb(60, 90, 120), "still", CurtainView(width=15, height=15))
    assert {tuple(placed[i * 3 : i * 3 + 3]) for i in range(400) if i % 20 < 15 and i // 20 < 15} == {(60, 90, 120)}


def test_red_green_and_blue_are_mirrored_and_turned_like_colour_bytes() -> None:
    view = CurtainView(mirror=True, flip_vertical=True)
    from_bytes, movement = to_curtain(letter(), "loop_left", view)
    from_light, same = to_curtain(frame_light(letter()), "loop_left", view)
    assert bytes(from_light) == frame_light(from_bytes)
    assert (movement, same) == ("loop_right", "loop_right")


# ------------------------------------------------------------------ movements
@pytest.mark.parametrize("movement", ["loop_left", "loop_right", "loop_up", "loop_down", "left", "right", "up", "down"])
def test_a_movement_goes_the_way_the_page_shows_it(movement: str) -> None:
    preview = simulate_movement(letter(), movement)
    rows = frame_light(letter())
    assert [moved(rows, movement, 100, k / 15) for k in range(len(preview))] == [frame_light(f) for f in preview]


def test_a_slide_stays_where_it_arrives_and_a_loop_goes_round() -> None:
    rows = frame_light(letter())
    assert moved(rows, "up", 100, 60) == rows
    assert moved(rows, "loop_up", 100, 20 / 15) == rows != moved(rows, "loop_up", 100, 21 / 15)


def test_speed_sets_the_pace_of_a_loop() -> None:
    rows = frame_light(letter())
    assert moved(rows, "loop_left", 0, 3) == moved(rows, "loop_left", 100, 3 / 15)


def test_blinking_stays_below_three_flashes_a_second() -> None:
    """WCAG 2.3.1, for the whole curtain at the highest speed."""
    lit = [any(moved(rgb(170, 0, 0), "blink", 100, k / 60)) for k in range(600)]
    assert sum(1 for a, b in zip(lit, lit[1:], strict=False) if b and not a) / 10 <= 3
    assert lit[0]


def test_breathing_changes_the_light_and_never_stops_it() -> None:
    light = [sum(moved(rgb(170, 0, 0), "breathe", 50, k / 15)) for k in range(60)]
    assert light[0] == max(light) == 68_000
    assert 0 < min(light) < 10_000


# ------------------------------------------------------------------ the link
async def test_the_first_picture_switches_the_light_on_with_our_effect(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    assert link.available and link.state["power"] is False
    await run_out(time, link.show(rgb(9, 8, 7)))
    assert board.calls == [("turn_on", {"effect": EFFECT, "brightness": 255})]
    assert board.opened == [(HOST, 21324)]
    assert board.packets[0][1][:5] == bytes((2, 255, 9, 8, 7))
    assert link.state["power"] is True
    await run_out(time, link.show(rgb(1, 1, 1)))
    assert len(board.calls) == 1 and len(board.opened) == 1


async def test_a_light_that_already_takes_pictures_is_left_alone(hass: HomeAssistant, rig) -> None:
    """After a restart of Home Assistant the curtain still shows its picture; starting the effect again could interrupt it."""
    link, board, time = rig
    board.report("on", EFFECT, 255)
    await run_out(time, link.show(rgb(9, 8, 7)))
    assert board.calls == [] and len(board.packets) == 1


async def test_a_still_picture_is_sent_again_once_a_second(hass: HomeAssistant, rig) -> None:
    """A lost packet would otherwise leave a wrong picture for as long as it stays."""
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    start = board.times[0]
    await time.run_until(start + 5.5)
    assert board.times == pytest.approx([start + k * REPEAT_S for k in range(6)])
    assert len({data for _at, data in board.packets}) == 1


async def test_pictures_never_leave_faster_than_fifteen_a_second(hass: HomeAssistant, rig) -> None:
    link, board, time = rig

    async def hurry() -> None:
        for k in range(40):
            await link.show(rgb(k, 0, 0))

    await run_out(time, hurry())
    gaps = [b - a for a, b in zip(board.times, board.times[1:], strict=False)]
    assert min(gaps) >= PICTURE_S - 1e-9


async def test_a_movement_is_drawn_until_the_next_picture(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    rows = frame_light(letter())
    await run_out(time, link.show(rows, movement="loop_left", speed=100))
    start = board.times[0]
    await time.run_until(start + 1)
    assert [set(board.lit(k)) for k in range(4)] == [{((x - k) % 20, y) for x, y in LETTER} for k in range(4)]
    assert 14 <= len([t for t in board.times if t < start + 1]) <= 15
    await run_out(time, link.show(rows))
    sent = len(board.packets)
    await time.advance(0.7)
    assert len(board.packets) == sent and set(board.lit()) == LETTER


async def test_a_slide_ends_as_a_still_picture(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(frame_light(letter()), movement="up", speed=100))
    await time.advance(3)
    assert set(board.lit()) == LETTER
    sent = len(board.packets)
    await time.advance(5)
    assert len(board.packets) - sent in (4, 5, 6)


async def test_dimming_keeps_a_movement_going(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(frame_light(letter()), movement="loop_left", speed=100))
    start = board.times[0]
    await time.run_until(start + 0.5)
    await run_out(time, link.dim(50))
    dim = next(k for k, (_at, data) in enumerate(board.packets) if max(data[2:]) == 85)
    steps = round((board.times[dim] - start) * 15)
    assert steps > 5 and set(board.lit(dim)) == {((x - steps) % 20, y) for x, y in LETTER}


# ------------------------------------------------------------------ somebody else, and trouble
@pytest.mark.parametrize(("state", "effect", "power"), [("off", None, False), ("on", "Rainbow", True)])
async def test_the_link_lets_go_when_somebody_takes_the_light(hass: HomeAssistant, rig, state: str, effect: str | None, power: bool) -> None:
    link, board, time = rig
    taken = []
    link.on_taken = lambda why: taken.append((link.state["power"], why))
    await run_out(time, link.show(rgb(9, 8, 7)))
    board.report(state, effect, 200)
    await time.settle()
    sent = len(board.packets)
    await time.advance(5)
    assert taken == [(power, None)]
    assert len(board.packets) == sent and len(board.calls) == 1  # nothing is sent, and the light stays as they left it
    assert link.available and link.last_error is None


async def test_a_picture_that_waits_its_turn_does_not_take_the_light_back(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(1, 0, 0)))
    waiting = [asyncio.ensure_future(link.show(rgb(k, 0, 0))) for k in (2, 3)]
    await time.settle()
    board.report("off")
    await time.advance(1)
    assert all(isinstance(w.exception(), TakenOver) for w in waiting)
    assert len(board.packets) == len(board.calls) == 1


async def test_a_brightness_somebody_sets_on_the_light_is_not_a_takeover(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    board.report("on", EFFECT, 120)
    await run_out(time, link.show(rgb(1, 1, 1)))
    assert len(board.packets) == 2 and len(board.calls) == 1


async def test_a_refused_packet_makes_the_curtain_unavailable_until_the_board_takes_one(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    seen = []
    link.add_listener(lambda: seen.append(link.available))
    board.deaf = True
    await run_out(time, link.show(rgb(9, 8, 7)))
    assert not link.available and link.last_error == REFUSED
    with pytest.raises(CurtainLinkError, match="does not accept pictures"):
        await link.show(rgb(1, 1, 1))
    board.deaf = False
    await time.advance(2.5)
    assert link.available and link.last_error is None
    assert seen[-1] is True
    assert board.packets[0][1][2:5] == bytes((9, 8, 7))  # the picture it had refused


async def test_a_board_that_is_offline(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    board.report("unavailable")
    await time.settle()
    assert not link.available and "not connected" in link.last_error
    board.report("on", EFFECT, 255)  # Wi-Fi was away for a moment: the picture is still wanted
    await time.settle()
    sent = len(board.packets)
    await time.advance(1.1)
    assert link.available and len(board.packets) > sent


async def restarts(board: FakeBoard, time: FakeTime) -> None:
    """The board loses its power for a moment. Its light is off when it comes back (restore_mode in curtain.yaml)."""
    board.report("unavailable")
    await time.advance(8)
    board.report("off")
    await time.settle()


async def test_a_board_that_restarts_gets_its_picture_back(hass: HomeAssistant, rig) -> None:
    """Nobody switched the light off, so a short power cut must not leave the curtain dark."""
    link, board, time = rig
    taken = []
    link.on_taken = lambda why: taken.append(why)
    await run_out(time, link.show(rgb(9, 8, 7)))
    sent = len(board.packets)
    await restarts(board, time)
    await time.advance(1.5)
    assert taken == [] and link.showing and link.available
    assert board.takes_pictures and len(board.packets) > sent
    assert board.packets[-1][1][2:5] == bytes((9, 8, 7))
    assert link.state["power"] is True and link.state["picture"] is True
    await time.advance(90)
    await restarts(board, time)  # another power cut later is no different
    await time.advance(1.5)
    assert taken == [] and board.takes_pictures


async def test_a_board_that_keeps_restarting_is_left_alone(hass: HomeAssistant, rig) -> None:
    """A curtain that takes too much current restarts its board whenever it lights up. That must not go round in circles."""
    link, board, time = rig
    taken = []
    link.on_taken = lambda why: taken.append(why)
    await run_out(time, link.show(rgb(9, 8, 7)))
    await restarts(board, time)
    await time.advance(3)
    calls = len(board.calls)
    await restarts(board, time)
    await time.advance(30)
    assert len(board.calls) == calls and not board.takes_pictures
    assert len(taken) == 1 and "restarted twice" in taken[0]
    assert not link.showing


async def test_a_light_that_does_not_come_back_is_reported_and_tried_again(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7), movement="left", speed=100))
    tries = []

    async def fails(call) -> None:
        tries.append(time.now())
        raise HomeAssistantError("the board did not answer")

    hass.services.async_register("light", "turn_on", fails)
    await restarts(board, time)
    await time.advance(5)
    assert 4 <= len(tries) <= 7  # once a second, also for a picture that moves
    assert not link.available and "the board did not answer" in link.last_error
    board.listen()
    await time.advance(2)
    assert board.takes_pictures and link.available and link.last_error is None


async def test_a_curtain_switched_off_while_its_board_is_away_stays_off(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    board.report("unavailable")
    with pytest.raises(CurtainLinkError, match="not connected"):
        await run_out(time, link.set_power(False))
    board.report("off")
    await time.advance(5)
    assert len(board.calls) == 1 and not board.takes_pictures


async def test_an_offline_board_gives_a_reason_instead_of_a_picture(hass: HomeAssistant, rig) -> None:
    link, board, _time = rig
    board.report("unavailable")
    with pytest.raises(CurtainLinkError, match="not connected"):
        await link.show(rgb(9, 8, 7))


async def test_a_light_that_does_not_start_its_effect(hass: HomeAssistant, rig) -> None:
    link, board, time = rig

    async def ignore(_call) -> None:
        pass

    hass.services.async_register("light", "turn_on", ignore)
    with pytest.raises(CurtainLinkError, match="did not start its effect"):
        await run_out(time, link.show(rgb(9, 8, 7)))
    assert board.packets == []


async def test_off_and_on_again_brings_the_picture_back(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    await run_out(time, link.set_power(False))
    assert board.calls[-1] == ("turn_off", {}) and link.state["power"] is False
    sent = len(board.packets)
    await time.advance(3)
    assert len(board.packets) == sent
    await run_out(time, link.set_power(True))
    assert board.packets[-1][1][2:5] == bytes((9, 8, 7)) and link.state["power"] is True


async def test_a_new_address_of_the_board_is_used(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    hass.config_entries.async_update_entry(board.entry, data={**board.entry.data, "host": "192.0.2.8"})
    await run_out(time, link.show(rgb(1, 1, 1)))
    assert board.opened == [(HOST, 21324), ("192.0.2.8", 21324)] and board.closed == 1


async def test_a_new_address_that_does_not_answer_is_tried_once_a_second(hass: HomeAssistant, rig) -> None:
    """Without a port the picture is always overdue. Trying again without a pause would stop Home Assistant."""
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7)))
    board.unreachable = True
    hass.config_entries.async_update_entry(board.entry, data={**board.entry.data, "host": "192.0.2.8"})
    await time.advance(5)
    assert 4 <= len(board.opened) <= 7
    assert not link.available and "cannot be reached: no route to host" in link.last_error
    board.unreachable = False
    sent = len(board.packets)
    await time.advance(2.5)
    assert link.available and len(board.packets) > sent


async def test_a_renamed_light_is_followed_and_a_removed_one_reported(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    registry = er.async_get(hass)
    registry.async_update_entity(board.entity_id, new_entity_id="light.window")
    hass.states.async_remove(board.entity_id)
    board.entity_id = "light.window"
    board.report("off")
    await hass.async_block_till_done()
    assert link.available and link.entity_id == "light.window"
    await run_out(time, link.show(rgb(9, 8, 7)))
    assert len(board.packets) == 1
    registry.async_remove("light.window")
    await hass.async_block_till_done()
    assert not link.available and "Reconfigure" in link.last_error


async def test_stopping_ends_the_repeats_and_closes_the_port(hass: HomeAssistant, rig) -> None:
    link, board, time = rig
    await run_out(time, link.show(rgb(9, 8, 7), movement="loop_left"))
    await link.stop()
    sent = len(board.packets)
    await time.advance(5)
    assert len(board.packets) == sent and board.closed == 1
    assert hass.states.get(board.entity_id).state == "on"  # the curtain keeps its picture


async def test_a_port_nobody_listens_on_is_noticed(hass: HomeAssistant, socket_enabled) -> None:
    """The whole rule of the refused packet rests on this: a connected UDP socket hears it. Only this computer is involved."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    errors: list[Exception] = []
    heard = asyncio.Event()

    def refused(err: Exception) -> None:
        errors.append(err)
        heard.set()

    port = await open_port("127.0.0.1", free, refused)
    try:
        port.sendto(b"x")
        async with asyncio.timeout(2):
            await heard.wait()
    finally:
        port.close()
    assert isinstance(errors[0], ConnectionRefusedError)
