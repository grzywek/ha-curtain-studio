"""A WS2805 strip on an ESP32 with ESPHome (firmware/esphome/components/curtain_studio_strip) understands what Curtain Studio sends to WLED, and answers
its questions as WLED does (docs/adr/042). The component's own code runs here, against the code that sends and asks."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio import wled_protocol
from custom_components.curtain_studio.lamps import PLAYING, TAKEN
from custom_components.curtain_studio.wled import WledStream

from .fakes import FakeTime

HERE = Path(__file__).parent
COMPILER = shutil.which("c++")

pytestmark = pytest.mark.skipif(COMPILER is None, reason="needs a C++ compiler")


@pytest.fixture(scope="module")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    built = tmp_path_factory.mktemp("strip") / "probe"
    subprocess.run([str(COMPILER), "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O1", "-o", str(built), str(HERE / "firmware" / "strip_probe.cpp")], check=True)
    return built


class Board:
    """The component's code in a process of its own."""

    def __init__(self, program: Path, pieces: int = 4, order: str = "0 1 2 3 4", most_ma: int = 0) -> None:
        self._process = subprocess.Popen([str(program)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._last = 0  # when the last packet came
        assert self.ask(f"strip {pieces} {order} {most_ma}") == "ok"

    def ask(self, command: str) -> str:
        assert self._process.stdin and self._process.stdout
        self._process.stdin.write(command + "\n")
        self._process.stdin.flush()
        return self._process.stdout.readline().strip()

    def ddp(self, packet: bytes, ms: int = 1000) -> bool:
        self._last = ms
        return self.ask(f"ddp {ms} {packet.hex()}") == "1"

    def wled(self, packet: bytes) -> bool:
        return self.ask(f"wled {packet.hex()}") == "1"

    @property
    def chips(self) -> list[tuple[int, ...]] | None:
        """The five bytes of each piece when the last picture is reached, or None while the strip shows its own light."""
        return self.at(self._last + 34)

    def at(self, ms: int) -> list[tuple[int, ...]] | None:
        answer = self.ask(f"chips {ms}")
        if answer == "own":
            return None
        data = bytes.fromhex(answer)
        return [tuple(data[at : at + 5]) for at in range(0, len(data), 5)]

    def page(self, command: str) -> dict[str, Any]:
        return json.loads(self.ask(command))

    def close(self) -> None:
        self._process.communicate(timeout=10)


@pytest.fixture
def board(program: Path) -> Any:
    boards: list[Board] = []

    def make(*args: Any, **more: Any) -> Board:
        boards.append(Board(program, *args, **more))
        return boards[-1]

    yield make
    for each in boards:
        each.close()


Make = Callable[..., Board]
RED, WHITE, DARK = bytes((255, 0, 0)), bytes((200, 200, 200)), bytes(3)


def test_each_piece_gets_its_own_colour_and_its_own_white(board: Make) -> None:
    strip = board()
    assert strip.chips is None
    (packet,) = wled_protocol.packets(RED + WHITE + DARK + bytes((0, 20, 40)), 1, white=True)
    assert strip.ddp(packet)
    assert strip.chips == [(255, 0, 0, 0, 0), (0, 0, 0, 200, 200), (0, 0, 0, 0, 0), (0, 20, 40, 0, 0)]


def test_the_bytes_go_out_in_the_strips_own_order(board: Make) -> None:
    strip = board(1, "1 0 2 4 3")
    strip.ddp(wled_protocol.packets(bytes((10, 20, 30)), 1)[0])
    assert strip.chips == [(20, 10, 30, 0, 0)]


def test_a_long_strip_shows_a_picture_only_when_all_of_it_is_there(board: Make) -> None:
    strip = board(800)
    picture = bytes(range(1, 201)) * 12
    first, second, third = wled_protocol.packets(picture, 1, white=True)
    assert [strip.ddp(each) for each in (first, second, third)] == [False, False, True]
    shown = strip.chips
    expected = wled_protocol.with_white(picture)
    assert shown == [(*expected[at : at + 4], expected[at + 3]) for at in range(0, len(expected), 4)]


def test_colours_beyond_the_end_of_the_strip_are_left_out(board: Make) -> None:
    strip = board(2)
    assert strip.ddp(wled_protocol.packets(RED * 5, 1)[0])
    assert strip.chips == [(255, 0, 0, 0, 0)] * 2


def test_a_packet_that_the_network_overtook_is_left_out(board: Make) -> None:
    strip = board(1)
    late = wled_protocol.packets(RED, 15)[0]
    assert strip.ddp(wled_protocol.packets(DARK, 14)[0]) and strip.ddp(wled_protocol.packets(WHITE, 1, white=True)[0])
    assert not strip.ddp(late)
    assert strip.chips == [(0, 0, 0, 200, 200)]


def test_after_a_restart_of_home_assistant_the_numbers_may_start_again(board: Make) -> None:
    strip = board(1)
    assert strip.ddp(wled_protocol.packets(DARK, 9)[0])
    assert strip.ddp(wled_protocol.packets(RED, 1)[0])


@pytest.mark.parametrize("packet", [b"", b"\x41", bytes(10), bytes((0x43, 1, 0x0B, 1, 0, 0, 0, 0, 0, 0)), wled_protocol.packets(RED * 4, 1)[0][:-1]])
def test_what_is_no_whole_picture_changes_nothing(board: Make, packet: bytes) -> None:
    strip = board()
    assert not strip.ddp(packet)
    assert strip.chips is None


def test_the_strip_returns_to_its_own_light_at_the_end_of_a_song(board: Make) -> None:
    strip = board()
    strip.ddp(wled_protocol.packets(RED * 4, 1)[0])
    assert not strip.wled(bytes((2, 1, 255, 0, 0)))  # a picture in one of WLED's own kinds is no end
    assert strip.wled(wled_protocol.END)
    assert strip.chips is None
    assert not strip.wled(wled_protocol.END)  # the second one, which Curtain Studio sends in case the first gets lost


def test_the_strip_returns_to_its_own_light_when_home_assistant_fails(board: Make) -> None:
    strip = board()
    strip.ddp(wled_protocol.packets(RED * 4, 1)[0], 1000)
    assert strip.ask("silent 3400") == "0" and strip.chips is not None
    assert strip.ask("silent 3500") == "1" and strip.chips is None
    assert strip.ask("silent 9000") == "0"


def test_nothing_of_the_song_before_is_left_when_a_stream_begins(board: Make) -> None:
    strip = board(2)
    strip.ddp(wled_protocol.packets(RED * 2, 7)[0])
    strip.wled(wled_protocol.END)
    strip.ddp(wled_protocol.packets(RED, 1)[0])
    assert strip.chips == [(255, 0, 0, 0, 0), (0, 0, 0, 0, 0)]


def test_the_strip_goes_over_from_one_picture_to_the_next(board: Make) -> None:
    """The owner on 2026-12-30: "you can see that the changes stutter, they are not as smooth as on the two other controllers, like 15 against 60 pictures a
    second". On his strip of 5 m, a light that runs along jumps by half a metre from one picture to the next."""
    strip = board(1)
    strip.ddp(wled_protocol.packets(bytes((200, 0, 0)), 1)[0], 1000)
    assert strip.at(1000) == [(200, 0, 0, 0, 0)], "the first one is there at once"
    strip.ddp(wled_protocol.packets(bytes((0, 100, 0)), 2)[0], 1100)
    seen = [strip.at(ms)[0][:2] for ms in range(1100, 1141, 8)]  # type: ignore[index]
    assert seen[0] == (200, 0) and seen[-1] == (0, 100)
    assert all(a[0] > b[0] and a[1] < b[1] for a, b in zip(seen, seen[1:], strict=False)), "in even steps"
    assert strip.ask("settled 1120") == "0" and strip.ask("settled 1134") == "1"


def test_a_picture_that_comes_early_goes_on_from_what_the_strip_shows(board: Make) -> None:
    """Over Wi-Fi, pictures come in bunches. The strip must not jump then."""
    strip = board(1)
    strip.ddp(wled_protocol.packets(DARK, 1)[0], 1000)
    strip.ddp(wled_protocol.packets(bytes((200, 0, 0)), 2)[0], 1100)
    halfway = strip.at(1117)
    strip.ddp(wled_protocol.packets(DARK, 3)[0], 1117)
    assert halfway == strip.at(1117) and halfway is not None and 90 < halfway[0][0] < 110
    assert strip.chips == [(0, 0, 0, 0, 0)]


def test_a_picture_that_needs_too_much_current_is_dimmed_as_a_whole(board: Make) -> None:
    picture = bytes((255, 128, 0)) * 60
    free, limited = board(60, most_ma=3000), board(60, most_ma=720)
    for strip in (free, limited):
        strip.ddp(wled_protocol.packets(picture, 1)[0])
    assert free.chips == [(255, 128, 0, 0, 0)] * 60  # 1.44 A
    assert limited.chips == [(127, 63, 0, 0, 0)] * 60
    assert sum(map(sum, limited.chips or [])) * 16 / 255 <= 720


def test_curtain_studio_finds_nothing_to_correct_in_the_settings(board: Make) -> None:
    strip = board(64, most_ma=3500)
    config, info = strip.page("cfg"), strip.page("info 4000000 1 30 120 65535")
    assert wled_protocol.advice(info, config, pixels=64) == []
    assert wled_protocol.takes_white(config)
    assert info["udpport"] == wled_protocol.UDP_PORT and info["uptime"] == 4000000 and info["leds"]["count"] == 64
    assert info["pictures"] == {"came": 30, "longest_ms": 65535} and info["leds"]["fps"] == 120
    assert "need 65" in wled_protocol.advice(info, config, pixels=65)[0]


def test_curtain_studio_sees_every_change_that_somebody_makes(board: Make) -> None:
    strip = board(1000)
    states = [
        "1 255 255 255 255 255 255 65535", "0 255 255 255 255 255 255 65535", "1 40 255 255 255 255 255 65535", "1 255 0 255 255 255 255 65535",
        "1 255 255 0 255 255 255 65535", "1 255 255 255 0 255 255 65535", "1 255 255 255 255 0 255 65535", "1 255 255 255 255 255 0 65535",
        "1 255 255 255 255 255 255 1",
    ]
    seen = [wled_protocol.look(strip.page(f"state {each}")) for each in states]
    assert len(set(seen)) == len(states)
    assert seen[0] == wled_protocol.look(strip.page(f"state {states[0]}"))
    assert not wled_protocol.refuses(strip.page(f"state {states[0]}"))


class Network:
    """The way from Curtain Studio to the board: its ports and its pages."""

    def __init__(self, board: Board, time: FakeTime) -> None:
        self.board, self.time = board, time
        self.light = "0 255 0 0 0 255 127 0"

    async def connect(self, host: str, port: int, refused: Any) -> Any:
        network = self

        class Socket:
            def sendto(self, data: bytes) -> None:
                if port == 4048:
                    network.board.ddp(data, round(1000 * network.time.now()))
                else:
                    assert port == 21324
                    network.board.wled(data)

            def close(self) -> None:
                pass

        return Socket()

    async def fetch(self, path: str) -> dict[str, Any]:
        return self.board.page({"/json/state": f"state {self.light}", "/json/info": f"info {int(self.time.now())} 1 30 120 40", "/json/cfg": "cfg"}[path])


async def test_a_song_plays_on_it_like_on_wled(hass: HomeAssistant, board: Make) -> None:
    """The whole way with Curtain Studio's own stream: colours and white arrive, and a change of the light by somebody ends the show on this strip."""
    time, strip = FakeTime(), board(2, most_ma=3500)
    network = Network(strip, time)
    stream = WledStream(hass, "192.0.2.10", time=time, connect=network.connect, fetch=network.fetch)
    stream.start(lambda: RED + WHITE)
    await time.advance(3)
    assert stream.state == PLAYING
    assert strip.chips == [(255, 0, 0, 0, 0), (0, 0, 0, 200, 200)]
    network.light = "1 255 0 0 0 255 127 0"  # somebody switches the light on
    await time.advance(2)
    assert stream.state == TAKEN
    assert strip.chips is None
    await stream.stop()
