"""A board that shows a song's choreography by its own clock (docs/adr/032).

The order (owner, 2026-12-28): "let's try it if it takes load off the other systems and makes the picture smoother"."""

from __future__ import annotations

import random
import struct
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.ahead import AHEAD_S, STEER_S, SURE_S
from custom_components.curtain_studio.choreography import FPS
from custom_components.curtain_studio.view import CurtainView
from custom_components.curtain_studio.wire import EFFECT
from custom_components.curtain_studio.wired_player import START_FADE_S, WiredEngine
from custom_components.curtain_studio.ws import ws_curtain_board_save

from .fakes import SONG, FakeScenes, set_player
from .test_choreography import file
from .test_choreography_plays import Switch, in_mode, lane, number, rig, wired  # noqa: F401 - fixtures
from .test_curtain_playback import COMPILER, Board, program  # noqa: F401 - program is a fixture
from .test_wired_player import play_show
from .wire_fakes import BOARD, FakePlayer

STEP = 1 / FPS


@pytest.fixture
def player(rig) -> FakePlayer:  # noqa: F811
    rig.board.player.firmware = True
    return rig.board.player


def seen(rig, since: float) -> list[tuple[float, int]]:  # noqa: F811
    """Every picture of the choreography that the curtain showed, whoever sent it."""
    rig.board.player.go_on()
    live = [(at, number(rig.board.rows(k))) for k, at in enumerate(rig.board.times) if at >= since]
    return sorted(live + [(at, number(rig.board.player.rows(k))) for k, (at, _n, _p) in enumerate(rig.board.player.shown) if at >= since])


def off(rig, start: float, pictures: list[tuple[float, int]], rate: float = 1.0) -> float:  # noqa: F811
    """The farthest a picture was from its moment in the song. `rate`: seconds of the choreography in one second of the song."""
    return max(abs(n * STEP - (at - start + rig.engine.ahead) * rate) for at, n in pictures)


async def test_the_board_takes_over_and_nobody_sees_it(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 50)
    pictures = seen(rig, start + START_FADE_S + 0.1)
    numbers = [n for _at, n in pictures]
    assert off(rig, start, pictures) < 0.6 * STEP
    assert {b - a for a, b in zip(numbers, numbers[1:], strict=False)} == {1}  # none left out, none twice
    taken_over = player.shown[0][0]
    assert taken_over - start < START_FADE_S + SURE_S + 0.5 and max(rig.board.times) < taken_over  # and then Home Assistant sends none, not even repeats
    gaps = [b - a for (a, _), (b, _) in zip(pictures, pictures[1:], strict=False) if a >= taken_over]
    assert max(gaps) - min(gaps) < 0.01  # it follows how long the curtain needs for a picture, which each message says a little better
    assert rig.engine.status["fps"] == pytest.approx(15, abs=0.6) and player.missed == 0 and rig.runner.late == []


async def test_the_pictures_are_there_long_before_their_time(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 20)
    player.go_on()
    first, count, *_ = player.parts[-1]
    assert (first + count - player.last) * STEP == pytest.approx(AHEAD_S, abs=2)


async def test_the_pictures_do_not_come_all_at_once(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """2026-12-31: when the countdown had left the curtain, 20 seconds of pictures went to the board at once, and the strip over the sofa flickered."""
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 20)
    parts = [at for at, message in player.log if message[:1] == b"\x03"]
    busiest = max(sum(at <= other < at + 1 for other in parts) for at in parts)
    assert len(parts) >= 20 and busiest <= 9, "a second has the first four messages and five more"


async def test_a_board_takes_only_as_much_as_it_has_room_for(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """Pictures that hardly get smaller: three seconds of them fill the board. The fake refuses more than fits."""
    chance = random.Random(4)
    await rig.choreographies.store(file(SONG, body=b"".join(chance.randbytes(1200) for _ in range(900))))
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 30)
    player.go_on()
    assert player.missed == 0 and len(player.shown) > 26 * FPS and max(rig.board.times) < start + 4


async def test_a_slow_first_answer_does_not_make_the_board_early(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """Found with a real connection on 2026-12-28: the first answer about the time took 300 ms, so the board's clock was thought to be 150 ms off."""
    player.slow_s = 0.3
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 20)
    assert off(rig, start, seen(rig, start + 3)) < 0.6 * STEP and rig.engine.link.plays_itself and max(rig.board.times) < start + 4


async def test_an_older_board_gets_its_pictures_one_by_one(hass: HomeAssistant, rig) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 30)
    pictures = seen(rig, start + START_FADE_S + 0.1)
    assert len(pictures) > 28 * FPS and off(rig, start, pictures) < 0.6 * STEP
    assert rig.board.player.opened == 1 and rig.engine.snapshot()["board_plays"] == {"on": True, "can": False, "now": False}


async def test_after_a_jump_the_right_pictures_come_at_once(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    for position in (40.0, 8.0):
        jumped = rig.time.now()
        set_player(hass, rig.time, position=position)
        await rig.time.advance(8)
        pictures = seen(rig, jumped + 0.1)
        assert off(rig, jumped - position, pictures) < 0.6 * STEP and len(pictures) > 7.8 * FPS
        assert rig.engine.link.plays_itself and player.shown[-1][0] > jumped + 7.9  # the board has them again
        await rig.time.advance(3)


async def test_a_pause_stops_the_board(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 8)
    set_player(hass, rig.time, "paused", position=8.0)
    await rig.time.advance(1)
    shown = len(player.shown)
    await rig.time.advance(15)
    player.go_on()
    assert len(player.shown) == shown and not player.playing
    set_player(hass, rig.time, "playing", position=8.0)
    resumed = rig.time.now()
    await rig.time.advance(6)
    assert off(rig, resumed - 8, seen(rig, resumed + 1)) < 0.6 * STEP and rig.engine.link.plays_itself


async def test_a_gap_in_the_network_is_not_seen(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 12)
    player.online = False
    await rig.time.advance(9)
    player.online = True
    await rig.time.advance(20)
    pictures = seen(rig, start + START_FADE_S + 0.1)
    numbers = [n for _at, n in pictures]
    assert {b - a for a, b in zip(numbers, numbers[1:], strict=False)} == {1} and off(rig, start, pictures) < 0.6 * STEP
    assert player.opened > 1 and max(rig.board.times) < start + 4


async def test_when_the_board_runs_dry_the_pictures_come_one_by_one(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 5)
    player.online = False
    await rig.time.run_until(start + 40)
    player.go_on()
    live = [at for at in rig.board.times if at > start + 5]
    assert live and live[0] == pytest.approx(player.shown[-1][0], abs=1.5) and len(live) > 10 * FPS
    assert off(rig, start, seen(rig, start + 30)) < 0.6 * STEP


async def test_a_board_that_restarts_gets_the_song_again(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    rig.board.report("unavailable")
    player.go_on()
    player.restart()
    await rig.time.advance(0.5)
    rig.board.report("off")
    back = rig.time.now()
    await rig.time.advance(12)
    assert off(rig, start, seen(rig, back + 6)) < 0.6 * STEP and rig.engine.link.plays_itself
    assert rig.engine.running


async def test_a_choreography_from_a_faster_recording_keeps_to_the_song(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """On 2026-12-29, the lights ran ahead of a song because its choreography came from a recording that is 0.39 % faster. The board shows most pictures."""
    rate = 1 / 1.0039
    start = await play_show(hass, rig, lane((0, {**rig.look, "rate": rate})))
    await rig.time.run_until(start + 50)
    pictures = seen(rig, start + START_FADE_S + 0.1)
    assert off(rig, start, pictures, rate) < 0.6 * STEP < off(rig, start, pictures)
    assert player.shown[-1][0] > start + 49 and max(rig.board.times) < start + 4  # Home Assistant showed only the first ones


async def test_messages_that_come_unevenly_do_not_change_the_count(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """The page said 13 pictures a second while the board showed 15 (2026-12-29)."""
    chance, told = random.Random(7), []
    player.pause = lambda: chance.uniform(0.4, 1.4)
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 8)
    for _ in range(80):
        await rig.time.advance(0.5)
        told.append(rig.engine.status["fps"])
    assert set(told) == {15.0} and rig.engine.link.plays_itself


async def test_pictures_that_the_board_left_out_are_counted(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    player.go_on()
    del player.shown[-10:]  # the board was busy when these were due
    player.missed += 10
    told = []
    for _ in range(12):
        await rig.time.advance(0.5)
        told.append(rig.engine.status["fps"])
    assert min(told) == pytest.approx(10, abs=1.5) and told[-1] == 15.0


async def test_a_small_correction_is_not_seen(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    rig.runner.set_player_offset(0.06)
    await rig.time.advance(8)
    pictures = seen(rig, start + 9)
    gaps = [b - a for (a, _), (b, _) in zip(pictures, pictures[1:], strict=False)]
    assert STEP < max(gaps) <= STEP + STEER_S + 0.001 and len(set(n for _at, n in pictures)) == len(pictures)
    assert off(rig, start + 0.06, [p for p in pictures if p[0] > start + 15]) < 0.1 * STEP and max(rig.board.times) < start + 4


async def test_another_picture_size_or_mirror_shows_at_once(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    half = b"".join((bytes((90, 0, 0)) * 10 + bytes(30)) * 20 for _ in range(900))
    await rig.choreographies.store(file(SONG, body=half))
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    player.go_on()
    assert player.rows() == (bytes((90, 0, 0)) * 10 + bytes(30)) * 20
    rig.engine.view = CurtainView(mirror=True)
    await rig.time.advance(1.2)
    player.go_on()
    assert player.rows() == (bytes(30) + bytes((90, 0, 0)) * 10) * 20 and rig.engine.link.plays_itself


async def test_the_beat_light_is_in_the_pictures(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    FakeScenes(hass)
    await rig.store.save_settings({"beat_light": True})
    start = await play_show(hass, rig, lane((0, rig.look)))
    runner = next(iter(rig.manager.runners.values()))
    runner.set_bars([0.3 + 2 * n for n in range(30)])
    await rig.time.run_until(start + 20)
    player.go_on()
    lit = [round((n * STEP - 0.3) % 2, 3) for _at, n, picture in player.shown if player.board and _white(picture)]
    assert len(lit) == 18 and all(t < 2 / 15 or t > 2 - STEP for t in lit)
    assert max(rig.board.times) < start + 6
    await rig.store.save_settings({"beat_light": False})
    await rig.time.advance(1.5)
    after = len(player.shown)
    await rig.time.advance(5)
    player.go_on()
    assert not any(_white(picture) for _at, _n, picture in player.shown[after:]) and len(player.shown) > after + 4 * FPS


def _white(picture: bytes) -> bool:
    """Whether the LED in the top left corner is on: with the first strand on the right, that is the last strand's first. A bright picture is dimmed as a
    whole for it, so its light is not always the same."""
    led = picture[19 * 20 * 3 : 19 * 20 * 3 + 3]
    return any(led) and led != picture[:3]


async def test_something_else_on_the_curtain_ends_it(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    await rig.engine.stop()
    player.go_on()
    shown = len(player.shown)
    await rig.engine.send([0] * 400)
    await rig.time.advance(5)
    player.go_on()
    assert len(player.shown) == shown and not player.playing and len([at for at in rig.board.times if at > start + 10]) >= 5  # its repeats


async def test_a_board_without_a_connection_is_stopped_later(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    player.online = False
    await rig.time.advance(5)
    await rig.engine.stop()
    player.online = True
    assert player.playing
    await rig.time.advance(1.5)
    assert not player.playing


async def test_a_board_that_was_told_to_stop_starts_again(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """The end of an earlier choreography can arrive late, after a gap in the network."""
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    player.arrived(struct.pack("<BBH", 5, 0, 0))
    await rig.time.advance(6)
    pictures = seen(rig, start + 11.5)
    assert player.playing and off(rig, start, pictures) < 0.6 * STEP and len(pictures) > 4 * FPS


async def test_the_person_who_takes_the_light_wins(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    sent, calls = len(rig.board.packets), len(rig.board.calls)
    rig.board.report("on", "Rainbow", 255)
    await rig.time.advance(5)
    assert not rig.engine.running and len(rig.board.packets) == sent and len(rig.board.calls) == calls and not player.playing


async def test_the_owner_can_switch_it_off(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    rig.engine.set_board_plays(False)
    await rig.time.advance(3)
    assert not player.playing and off(rig, start, seen(rig, start + 10.5)) < 0.6 * STEP and len(rig.board.times) > 2 * FPS
    rig.engine.set_board_plays(True)
    await rig.time.advance(4)
    assert player.playing


async def test_the_page_sees_what_the_board_shows(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    pushed: list[tuple[float, int]] = []
    remove = rig.engine.add_listener(lambda: pushed.append((rig.time.now(), number(bytes(rig.engine.snapshot()["frame"])))))
    await rig.time.run_until(start + 10)
    late = [p for p in pushed if p[0] > start + 5]
    assert len(late) >= 45 and all(abs(n * STEP - (at - start + rig.engine.ahead)) < 1.5 * STEP for at, n in late)
    remove()
    before = len(pushed)
    await rig.time.advance(5)
    assert len(pushed) == before


async def test_a_board_that_talks_nonsense_is_left_alone(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    player.tell(77, b"what")
    await rig.time.advance(10)
    assert off(rig, start, seen(rig, start + 12)) < 0.6 * STEP and rig.engine.link.player.can is False
    assert not rig.engine.link.plays_itself and rig.engine.status["error"] is None


async def test_the_last_picture_stays_at_the_end(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 59.9)
    player.go_on()
    assert player.last >= 897 and max(rig.board.times) < start + 4


@pytest.mark.skipif(COMPILER is None, reason="needs a C++ compiler")
async def test_the_real_board_shows_the_same_as_the_one_in_these_tests(hass: HomeAssistant, rig, player, program: Path) -> None:  # noqa: F811
    """What Home Assistant sent goes through the board's own code: a start, a jump, a gap in the network and a changed picture."""
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 8)
    set_player(hass, rig.time, position=20.0)
    await rig.time.advance(8)
    player.online = False
    await rig.time.advance(4)
    player.online = True
    await rig.time.advance(3)
    rig.engine.view = CurtainView(mirror=True)
    await rig.time.advance(4)
    player.go_on()
    until = player.clock()
    board, shown, log = Board(program, player.size), [], list(player.log)
    at = log[0][0]
    while at < until:
        while log and log[0][0] <= at:
            data = log.pop(0)[1]
            assert board.ask("connect") == "ok" if not data else board.take(data), data[:20]
        answer: Any = board.ask(f"due {int(at * 1e6)}")
        if answer != "none":
            shown.append(at)
        at += 0.002
    state = board.state()
    board.run.stdin.close()
    assert board.run.wait(10) == 0
    ours = [when - player.STARTED for when, _n, _p in player.shown]
    assert len(shown) == len(ours) > 15 * FPS and max(abs(a - b) for a, b in zip(shown, ours, strict=True)) < 0.0025
    assert (state["missed"], state["taken"], state["freed"], state["last"]) == (player.missed, player.taken, player.freed, player.last)


def test_the_board_and_home_assistant_speak_the_same_language() -> None:
    from custom_components.curtain_studio import ahead  # noqa: PLC0415

    header = (Path(__file__).parent.parent / "firmware/esphome/components/hello_fairy_curtain/playback.h").read_text()
    for line in (f"PLAYBACK_VERSION = {ahead.VERSION};", f"PLAYBACK_PORT = {ahead.PORT};", f"PART_PICTURES = {ahead.PART};", f"STATE_BYTES = {ahead._STATE.size};",
                 "ASK_TIME = 1, SET_CLOCK = 2, PICTURES = 3, FORGET_FROM = 4, END = 5, HELLO = 128, TELL_TIME = 129, STATE = 130"):
        assert line in header
    source = (Path(__file__).parent.parent / "firmware/esphome/components/hello_fairy_curtain/curtain.cpp").read_text()
    assert f'PICTURES_EFFECT = "{EFFECT}"' in source
    assert struct.calcsize("<BBH") == 4


async def test_the_setting_goes_through_the_websocket_and_is_kept(hass: HomeAssistant, rig, hass_ws_client) -> None:  # noqa: F811
    websocket_api.async_register_command(hass, ws_curtain_board_save)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "curtain_studio/curtain_board/save", "curtain": BOARD, "plays": False})
    reply = await client.receive_json()
    assert reply["success"] and reply["result"] == {"curtain": BOARD, "plays": False}
    assert rig.entry.options["board_plays"] is False and rig.engine.snapshot()["board_plays"]["on"] is False
    assert WiredEngine(hass, rig.link, "Living room", rig.entry.entry_id).board_plays is False


async def test_another_lighting_mode_reaches_a_board_that_plays_by_itself(hass: HomeAssistant, rig, player) -> None:  # noqa: F811
    """The board has 20 s of pictures. After a change of the mode it gets others, and the light passes over instead of jumping."""
    rig.key = await rig.choreographies.store(file(SONG, body=bytes([160]) * 1200 * round(SONG["duration"] * FPS)))
    rig.manager.lighting = Switch()
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 12)
    in_mode(rig, "calm")
    await rig.time.run_until(start + 16)
    player.go_on()
    assert rig.engine.link.plays_itself and max(rig.board.times) < start + 11
    lit = [player.rows(k)[0] for k, (at, _n, _p) in enumerate(player.shown) if at >= start + 11.5]
    assert lit[0] == 160 and lit[-1] == 160 * 11 // 16
    assert all(0 <= a - b <= 8 for a, b in zip(lit, lit[1:], strict=False)) and player.missed == 0
