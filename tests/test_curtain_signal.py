"""The signal of the ESPHome component for a curtain by wire (firmware/esphome/components/hello_fairy_curtain/signal.h).

The rules come from measurements on another curtain with the same controller: https://github.com/wled/WLED/issues/6012.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).parent
FIRMWARE = HERE.parent / "firmware" / "esphome"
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


def light(symbols: list[tuple[int, int]]) -> float:
    """The light of the curtain for its time: each time with power gives none for its first 0.54 us (by eye, 2026-12-25)."""
    return sum(power - 5.4 for _cut, power in symbols) / sum(cut + power for cut, power in symbols)


def test_the_curtain_is_as_bright_whatever_the_picture_holds(probe: Path) -> None:
    """2026-12-25: with the power on for the same share of a 1 and of a 0, pictures with one bright side flickered."""
    lights = [light(run(probe, f"show {level}", "run 60000")[20000:]) for level in (0, 1, 16, 31, 255)]
    assert max(lights) / min(lights) < 1.01


@pytest.mark.parametrize(("load", "least", "most"), [(0.75 * 8.0, 5.0, 5.5), (0.75 * 17.2, 6.6, 6.8), (0.37 * 17.2, 4.8, 5.3)])
def test_the_breaks_are_those_that_did_not_flicker_on_the_curtain(probe: Path, load: float, least: float, most: float) -> None:
    """By eye, 2026-12-25: half white and half red, then only the five farthest strands lit, at 750 and at 370 mA."""
    symbols = run(probe, f"load {load * 10:.0f}", "show 300", "run 40000")[12000:]
    [(zero, _), (one, _)] = sorted({(cut, power) for cut, power in symbols if cut}, key=lambda bit: bit[1])
    assert zero == 10 and least <= one / 10 <= most


def test_each_picture_keeps_its_own_breaks_to_its_end(probe: Path) -> None:
    symbols = run(probe, "load 0", "show 300", "run 20000", "load 150", "show 400", "run 30000")
    pictures, breaks = [], set()
    for cut, power in symbols:
        if cut == 0:
            pictures.append(breaks)
            breaks = set()
        elif power == 65:
            breaks.add(cut)
    assert all(len(breaks) == 1 for breaks in pictures)
    assert len({cut for breaks in pictures[1:] for cut in breaks}) == 2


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
def test_other_breaks_keep_the_picture_and_the_equal_light(probe: Path, steps: int) -> None:
    symbols = run(probe, f"break {steps}", "show 300", "run 40000")
    assert frames(symbols)[1] == bytes((0, 1)) + picture(300) + b"\0"
    zero, one = (light([bit]) for bit in sorted({(cut, power) for cut, power in symbols[12000:] if cut}, key=lambda bit: bit[1]))
    assert one / zero == pytest.approx(1, abs=0.01)


@pytest.mark.parametrize(("zero", "one"), [(20, 65), (30, 60), (35, 55), (42, 50), (25, 80)])
@pytest.mark.parametrize("cut", [5, 10])
def test_other_times_with_power_keep_the_picture_and_the_equal_light(probe: Path, zero: int, one: int, cut: int) -> None:
    symbols = run(probe, f"break {cut}", f"zeropower {zero}", f"onepower {one}", "show 300", "run 40000")
    assert frames(symbols)[1] == bytes((0, 1)) + picture(300) + b"\0"
    bits = sorted({bit for bit in symbols[12000:] if bit[0]}, key=lambda bit: bit[1])
    assert [power for _cut, power in bits] == [zero, one] and bits[0][0] == cut
    assert light([bits[1]]) / light([bits[0]]) == pytest.approx(1, abs=0.015)


@pytest.mark.parametrize("load", [0, 50, 200, 500])
def test_no_load_makes_the_breaks_too_long_or_too_short(probe: Path, load: int) -> None:
    symbols = run(probe, "zeropower 20", "break 50", f"load {load}", "show 300", "run 40000")
    assert frames(symbols)[1] == bytes((0, 1)) + picture(300) + b"\0"
    assert max(cut for cut, _power in symbols) <= 250


@pytest.mark.parametrize("zero", [5, 10, 15, 50])
@pytest.mark.parametrize("one", [5, 15, 40, 100])
def test_a_1_can_have_breaks_of_its_own(probe: Path, zero: int, one: int) -> None:
    """2026-12-25: a picture with only its far side bright flickered as often as it was sent."""
    symbols = run(probe, f"onebreak {one}", f"break {zero}", "show 300", "run 40000")
    assert frames(symbols)[1] == bytes((0, 1)) + picture(300) + b"\0"
    assert {(cut, power) for cut, power in symbols[12000:] if cut} == {(zero, 25), (one, 65)}


def test_0_brings_the_automatic_breaks_back(probe: Path) -> None:
    automatic, back = (run(probe, *first, "show 300", "run 40000")[12000:] for first in ([], ["onebreak 100", "onebreak 0"]))
    assert set(automatic) == set(back)


def test_an_update_stays_when_the_board_restarts() -> None:
    """2026-12-25: a board on the curtain's own supply lost power right after each update, and ESPHome brought the old version back every time.
    The board was already mounted, so USB was no way out."""
    settings = yaml.safe_load((FIRMWARE / "curtain.yaml").read_text())
    assert settings["esp32"]["framework"]["advanced"]["enable_ota_rollback"] is False
    assert "safe_mode" not in settings  # ESPHome's own protection stays as it is
