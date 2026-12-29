"""A song's pictures that the board shows by its own clock (firmware/esphome/components/hello_fairy_curtain/playback.h, docs/adr/032).

The order (owner, 2026-12-28): the board plays by itself if that takes load off the other systems and gives a smoother picture."""

from __future__ import annotations

import random
import shutil
import struct
import subprocess
import zlib
from collections.abc import Iterator
from pathlib import Path

import pytest

HERE = Path(__file__).parent
COMPILER = shutil.which("c++")
STEP_NS = 66_666_667
S = 1_000_000  # the board's clock counts microseconds

pytestmark = pytest.mark.skipif(COMPILER is None, reason="needs a C++ compiler")


def message(kind: int, body: bytes = b"") -> bytes:
    return struct.pack("<BBH", kind, 0, len(body)) + body


def clock(zero: int, stream: int = 7, step: int = STEP_NS) -> bytes:
    return message(2, struct.pack("<IqI", stream, zero, step))


def shade(number: int) -> int:
    return number % 251


def pictures(first: int, count: int = 15, noise: int = 0) -> bytes:
    """Picture n has the value of `shade(n)` everywhere. `noise`: bytes that do not shrink, put after the pictures."""
    raw = b"".join(bytes([shade(n)]) * 1200 for n in range(first, first + count)) + random.Random(first).randbytes(noise)
    return message(3, struct.pack("<IB", first, count) + zlib.compress(raw, 6))


def forget(first: int) -> bytes:
    return message(4, struct.pack("<I", first))


class Board:
    def __init__(self, program: Path, size: int) -> None:
        self.size = size
        self.run = subprocess.Popen([str(program), str(size)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def ask(self, line: str) -> str:
        assert self.run.stdin is not None and self.run.stdout is not None
        self.run.stdin.write(line + "\n")
        self.run.stdin.flush()
        answer = self.run.stdout.readline().strip()
        assert answer, "the program has stopped"
        return answer

    def take(self, data: bytes) -> bool:
        return self.ask(f"take {data.hex()}") == "ok"

    def due(self, at: float) -> int | None:
        answer = self.ask(f"due {int(at)}")
        if answer == "none":
            return None
        value, same = answer.split()
        assert same == "1"
        return int(value)

    def state(self) -> dict[str, int]:
        values = struct.unpack("<IIiIIIIB", bytes.fromhex(self.ask("state 1")))
        return dict(zip(("stream", "next", "last", "taken", "freed", "shown", "missed", "flags"), values, strict=True))

    def room(self) -> int:
        now = self.state()
        return self.size - (now["taken"] - now["freed"])


@pytest.fixture(scope="module")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("playback") / "probe"
    subprocess.run(
        [str(COMPILER), "-std=c++20", "-Wall", "-Wextra", "-Werror", "-O1", "-fsanitize=address,undefined", "-fno-sanitize-recover", "-o", str(out),
         str(HERE / "firmware" / "playback_probe.cpp"), "-lz"], check=True,
    )
    return out


@pytest.fixture
def board(program: Path) -> Iterator[Board]:
    one = Board(program, 40_000)
    yield one
    one.run.stdin.close()
    assert one.run.wait(10) == 0  # nothing outside its memory


def test_each_picture_is_shown_once_at_its_time(board: Board) -> None:
    assert board.take(clock(5 * S) + pictures(0) + pictures(15))
    assert board.due(5 * S - 1) is None
    seen = [(at, n) for at in range(5 * S, 7 * S + 100_000, 1000) if (n := board.due(at)) is not None]
    assert [n for _at, n in seen] == list(range(30))
    assert all(0 <= at - (5 * S + n * STEP_NS / 1000) <= 1000 for at, n in seen)
    now = board.state()
    assert (now["shown"], now["missed"], now["last"], now["next"], now["taken"] - now["freed"]) == (30, 0, 29, 30, 0)


def test_a_stream_may_start_in_the_middle_of_a_song(board: Board) -> None:
    assert board.take(clock(0) + pictures(600))
    assert board.due(39 * S) is None and board.due(40 * S + 1) == shade(600)
    assert board.state()["missed"] == 0


def test_the_connection_may_cut_messages_anywhere(board: Board) -> None:
    data = clock(0) + pictures(0) + message(1, struct.pack("<I", 99)) + pictures(15) + forget(20) + pictures(20, 10)
    rng = random.Random(1)
    while data:
        size = rng.choice((1, 2, 3, 7, 200))
        assert board.take(data[:size])
        data = data[size:]
    assert board.ask("asked") == "99" and board.ask("asked") == "none"
    assert [board.due(n * STEP_NS / 1000 + 1) for n in range(30)] == [shade(n) for n in range(30)]


def test_the_buffer_goes_round_for_a_whole_song(board: Board) -> None:
    """More than fits at once, in parts of many sizes: some of them go over the end of the buffer."""
    assert board.take(clock(0))
    sent, rng = 0, random.Random(2)
    for n in range(15 * 180):
        while sent < min(n + 15 * 30, 15 * 180):
            part = pictures(sent, noise=rng.choice((0, 500, 6000)))
            if board.room() < len(part) - 9:
                break
            assert board.take(part)
            sent += 15
        assert board.due(n * STEP_NS / 1000 + 500) == shade(n)
    now = board.state()
    assert now["missed"] == 0 and now["taken"] == now["freed"] > 5 * board.size


def test_pictures_that_come_too_late_are_left_out(board: Board) -> None:
    """The curtain keeps the last picture meanwhile. The song goes on where it is, and not where the pictures stopped."""
    assert board.take(clock(0) + pictures(0))
    assert board.due(14 * STEP_NS / 1000 + 1) == 14
    assert board.due(2 * S) is None
    assert board.take(pictures(15) + pictures(30) + pictures(45))
    assert board.due(3 * S + 1) == 45
    assert board.state()["missed"] == 44 - 14 and board.room() == board.size


def test_a_change_replaces_what_was_not_shown_yet(board: Board) -> None:
    assert board.take(clock(0) + pictures(0) + pictures(15) + pictures(30))
    assert board.due(5 * STEP_NS / 1000 + 1) == 5
    room = board.room()
    assert board.take(forget(10)) and board.state()["next"] == 10 and board.room() > room
    changed = message(3, struct.pack("<IB", 10, 5) + zlib.compress(b"\xc8" * 6000))
    assert board.take(changed)
    assert [board.due(n * STEP_NS / 1000 + 1) for n in range(6, 16)] == [6, 7, 8, 9, *[200] * 5, None]


def test_a_packed_part_can_be_cut_short(board: Board) -> None:
    assert board.take(clock(0) + pictures(0) + pictures(15) + forget(20) + message(3, struct.pack("<IB", 20, 1) + zlib.compress(b"\xc8" * 1200)))
    assert [board.due(n * STEP_NS / 1000 + 1) for n in range(18, 22)] == [18, 19, 200, None]


def test_a_new_clock_moves_what_comes_next(board: Board) -> None:
    assert board.take(clock(0) + pictures(0))
    assert board.due(5 * STEP_NS / 1000 + 1) == 5
    assert board.take(clock(20_000))  # 20 ms later
    assert board.due(6 * STEP_NS / 1000 + 1) is None and board.due(6 * STEP_NS / 1000 + 20_001) == 6
    assert board.take(clock(100_000))
    assert board.due(7 * STEP_NS / 1000 + 1) is None  # it does not go back
    assert board.state()["missed"] == 0


def test_another_stream_forgets_the_last_one(board: Board) -> None:
    assert board.take(clock(0) + pictures(0)) and board.due(1) == 0
    assert board.take(clock(10 * S, stream=8))
    assert board.room() == board.size and board.due(1 * S) is None
    assert board.take(pictures(0)) and board.due(10 * S + 1) == 0
    assert board.state()["stream"] == 8


def test_the_end_stops_it(board: Board) -> None:
    assert board.take(clock(0) + pictures(0)) and board.due(1) == 0 and board.state()["flags"] == 3
    assert board.take(message(5))
    assert board.due(1 * S) is None and board.room() == board.size and board.state()["flags"] == 2


def test_it_plays_on_without_a_connection_and_after_a_new_one(board: Board) -> None:
    part = pictures(15)
    assert board.take(clock(0) + pictures(0) + part[:40])
    assert board.due(3 * STEP_NS / 1000 + 1) == 3
    assert board.ask("connect") == "ok"
    assert board.due(4 * STEP_NS / 1000 + 1) == 4 and board.state()["next"] == 15  # the part that came only by half does not count
    assert board.take(part) and board.due(16 * STEP_NS / 1000 + 1) == 16


def test_pictures_that_cannot_be_unpacked_are_left_out(board: Board) -> None:
    short = message(3, struct.pack("<IB", 15, 15) + zlib.compress(bytes(1200 * 14)))
    broken = message(3, struct.pack("<IB", 30, 15) + b"not packed at all")
    assert board.take(clock(0) + pictures(0) + short + broken + pictures(45))
    assert board.due(1) == 0 and board.due(1 * S + 1) is None and board.due(2 * S + 1) is None and board.due(3 * S + 1) == 45


@pytest.mark.parametrize(
    "nonsense",
    [
        b"GET / HTTP/1.1\r\n\r\n", message(9), message(0), message(2, bytes(15)), message(2, bytes(16)), message(3, bytes(5)), message(4, bytes(16)),
        message(5, b"x"), struct.pack("<BBH", 3, 0, 60_000), message(3, struct.pack("<IB", 0, 0) + b"x"), message(3, struct.pack("<IB", 0, 16) + b"x"),
        message(3, struct.pack("<IB", 2**31, 1) + b"x"), clock(2**62), clock(-(2**62)), pictures(0) + pictures(14),
    ],
)
def test_nonsense_closes_the_connection(board: Board, nonsense: bytes) -> None:
    assert not board.take(nonsense)


def test_more_than_there_is_room_for_closes_the_connection(board: Board) -> None:
    assert board.take(clock(0) + pictures(0, noise=18_000) + pictures(15, noise=18_000))
    assert not board.take(pictures(30, noise=18_000))


def test_only_so_many_parts_fit(board: Board) -> None:
    assert board.take(clock(0) + b"".join(pictures(n, 1) for n in range(64)))
    assert not board.take(pictures(64, 1))


def test_random_bytes_do_no_harm(board: Board) -> None:
    rng = random.Random(3)
    for _ in range(300):
        board.ask("connect")
        good = [clock(rng.randrange(5 * S)), pictures(rng.randrange(100)), forget(rng.randrange(100)), message(5)]
        data = bytearray(b"".join(rng.sample(good, 3)))
        for _ in range(rng.randrange(4)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        board.take(bytes(data))
        board.due(rng.randrange(20 * S))
    assert 0 <= board.room() <= board.size
