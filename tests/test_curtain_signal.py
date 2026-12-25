"""The signal of the ESPHome component for a curtain by wire (firmware/esphome/components/hello_fairy_curtain/signal.h).

The rules come from measurements on another curtain with the same controller: https://github.com/wled/WLED/issues/6012.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
FRAME = 2 + 1200 + 1
COMPILER = shutil.which("c++")

pytestmark = pytest.mark.skipif(COMPILER is None, reason="needs a C++ compiler")


@pytest.fixture(scope="module")
def probe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    program = tmp_path_factory.mktemp("signal") / "probe"
    source = HERE / "firmware" / "signal_probe.cpp"
    subprocess.run([str(COMPILER), "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O1", "-o", str(program), str(source)], check=True)
    return program


def run(probe: Path, *commands: str) -> list[tuple[int, int]]:
    out = subprocess.run([str(probe)], input="\n".join(commands), capture_output=True, text=True, check=True, timeout=30).stdout
    return [(int(a), int(b)) for a, b in (line.split() for line in out.splitlines() if line != "busy")]


def frames(symbols: list[tuple[int, int]]) -> list[bytes]:
    """What the curtain reads: a long time with power ends a picture, a longer or shorter one is a 1 or a 0."""
    pictures, bits = [], []
    for cut, power in symbols:
        if cut == 0:
            assert 300 < power <= 500, "the pause must be seen (30 us), and a longer one makes the curtain flicker"
            pictures.append(bits)
            bits = []
            continue
        assert 10 <= power <= 44 or 49 <= power <= 176
        assert 4 <= cut <= (140 if power <= 44 else 290)
        bits.append(int(power >= 49))
    return [bytes(int("".join(map(str, p[i : i + 8])), 2) for i in range(0, len(p) // 8 * 8, 8)) for p in pictures]


def picture(seed: int) -> bytes:
    return bytes((i * 7 + seed) % 32 for i in range(1200))


def test_the_picture_is_sent_again_and_again_without_a_gap(probe: Path) -> None:
    """2026-12-25: the curtain flickered with every change and broke down at 10 % brightness. Each picture was sent once,
    and a curtain at rest is twice as bright and takes twice the current of one that is receiving."""
    seen = frames(run(probe, "show 300", "run 60000"))
    assert seen[0] == bytes((0, 1)) + bytes(1200) + b"\0"  # dark until the first picture; it was not on its way yet
    assert len(seen) >= 5
    assert all(p == bytes((0, 1)) + picture(300) + b"\0" for p in seen[1:])


def test_the_power_is_on_for_the_same_share_whatever_the_picture_holds(probe: Path) -> None:
    def share(level: int) -> float:
        symbols = run(probe, f"show {level}", "run 60000")[20000:]
        on = sum(power for _cut, power in symbols)
        return on / (on + sum(cut for cut, _power in symbols))

    shares = [share(level) for level in (0, 1, 16, 31, 255)]
    assert max(shares) - min(shares) < 0.003
    assert 0.6 < shares[0] < 0.65


def test_a_new_picture_cuts_a_repeat_short(probe: Path) -> None:
    before = 9625 * 2 + 3000  # the dark picture and 300 are through, 300 is being repeated
    symbols = run(probe, "show 300", f"run {before}", "show 400", "run 20000")
    seen = frames(symbols)
    assert seen[1] == bytes((0, 1)) + picture(300) + b"\0"
    cut = seen[2]
    assert len(cut) < FRAME and (len(cut) - 2) % 3 == 0 and cut == (bytes((0, 1)) + picture(300))[: len(cut)]
    assert seen[3] == bytes((0, 1)) + picture(400) + b"\0"
    taken = sum(len(p) * 8 for p in seen[:3])
    assert taken - before < 1024  # within a few milliseconds


def test_a_picture_on_its_way_is_never_cut_or_mixed(probe: Path) -> None:
    """A second new picture waits for the first one's end, and there is no room for a third."""
    out = subprocess.run(
        [str(probe)], input="\n".join(["show 300", "run 12000", "show 400", "show 500", "run 40000"]), capture_output=True, text=True, check=True
    ).stdout
    assert out.count("busy") == 1
    seen = frames([(int(a), int(b)) for a, b in (line.split() for line in out.splitlines() if line != "busy")])
    assert [p[2:5] for p in seen[1:3]] == [picture(300)[:3], picture(400)[:3]]
    assert all(len(p) == FRAME for p in seen[:4])


@pytest.mark.parametrize("steps", [5, 7, 10, 12, 15, 25, 50])
def test_other_breaks_keep_the_picture_and_the_equal_share(probe: Path, steps: int) -> None:
    symbols = run(probe, f"break {steps}", "show 300", "run 40000")
    assert frames(symbols)[1] == bytes((0, 1)) + picture(300) + b"\0"
    for cut, power in symbols:
        if cut:
            assert power / (cut + power) == pytest.approx(25 / (25 + steps), abs=0.005)


@pytest.mark.parametrize("zero", [5, 10, 15, 50])
@pytest.mark.parametrize("one", [5, 15, 40, 100])
def test_a_1_can_have_breaks_of_its_own(probe: Path, zero: int, one: int) -> None:
    """2026-12-25: a picture with only its far side bright flickered as often as it was sent."""
    symbols = run(probe, f"onebreak {one}", f"break {zero}", "show 300", "run 40000")
    assert frames(symbols)[1] == bytes((0, 1)) + picture(300) + b"\0"
    assert {(cut, power) for cut, power in symbols if cut} == {(zero, 25), (one, 65)}


def test_without_a_length_of_its_own_a_1_follows_the_0(probe: Path) -> None:
    symbols = run(probe, "onebreak 60", "onebreak 0", "break 10", "show 300", "run 40000")
    assert {(cut, power) for cut, power in symbols if cut} == {(10, 25), (26, 65)}
