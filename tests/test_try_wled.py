"""The tool for a new strip (tools/try_wled.py) against the fake controller."""

from __future__ import annotations

import asyncio
import importlib.util
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import pytest

from .fakes import FakeTime
from .lamp_fakes import HOST, FakeWled

TOOL = Path(__file__).resolve().parent.parent / "tools/try_wled.py"
_spec = importlib.util.spec_from_file_location("try_wled", TOOL)
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


class Bench:
    def __init__(self, pixels: int = 60) -> None:
        self.time = FakeTime()
        self.wled = FakeWled(self.time, pixels)
        self.said: list[str] = []
        self.stop_at = 1e9

    def get(self, path: str) -> dict:
        return asyncio.run(self.wled.fetch(path))

    def sleep(self, seconds: float) -> None:
        self.time._now += seconds
        if self.time.now() > self.stop_at:
            raise KeyboardInterrupt

    def run(self, *argv: str) -> None:
        args = tool.arguments(["--host", HOST, *argv])
        tool.run(args, self.get, self.wled.arrived, now=self.time.now, sleep=self.sleep, say=self.said.append)


def test_the_dot_runs_along_the_whole_strip_and_marks_its_ends() -> None:
    bench = Bench()
    bench.run("--pixels", "40", "--first", "20", "--test", "dot", "--brightness", "100")
    pictures = [picture for _, picture in bench.wled.shown[1:]]
    white = [next(p for p in range(60) if picture[3 * p : 3 * p + 3] == b"\xff\xff\xff") for picture in pictures]
    assert white == sorted(white) and set(white) == set(range(20, 60))
    middle = pictures[len(pictures) // 2]
    assert middle[60:63] == b"\xff\x00\x00" and middle[-3:] == b"\x00\x00\xff" and not any(middle[:60])


def test_all_three_tests_keep_an_even_pace_and_give_the_strip_back() -> None:
    bench = Bench()
    bench.run("--pixels", "60")
    at = [when for when, _ in bench.wled.shown]
    assert max(b - a for a, b in pairwise(at)) == pytest.approx(1 / 30, abs=1e-6)
    assert not bench.wled.live and bench.wled.packets[-1][1:] == (21324, bytes((2, 0)))
    first = {picture[:3] for _, picture in bench.wled.shown}
    assert {b"\x33\x00\x00", b"\x00\x33\x00", b"\x00\x00\x33", b"\x33\x33\x33"} <= first, "a fifth of the light unless the owner wants more"
    assert max(max(picture) for _, picture in bench.wled.shown) == 0x33


def test_the_beat_stays_below_three_flashes_a_second() -> None:
    bench = Bench()
    bench.run("--pixels", "60", "--test", "beat")
    rises = [when for (_, a), (when, b) in pairwise(bench.wled.shown) if b[0] > a[0]]
    assert len(rises) == 20
    assert min(b - a for a, b in pairwise(rises)) >= 1 / 3


def test_the_strip_gets_its_light_back_when_the_owner_stops_the_tool() -> None:
    bench = Bench()
    bench.stop_at = bench.time.now() + 2
    with pytest.raises(KeyboardInterrupt):
        bench.run("--pixels", "60")
    assert not bench.wled.live


def test_a_strip_that_needs_several_packets() -> None:
    bench = Bench(900)
    bench.run("--pixels", "900", "--test", "colours", "--brightness", "100")
    assert (b"\xff\x00\x00" * 900) in [picture for _, picture in bench.wled.shown]


def test_settings_that_do_not_fit_are_named_first() -> None:
    bench = Bench()
    bench.wled.config["if"]["live"]["maxbri"] = False
    bench.run("--pixels", "80", "--test", "beat")
    assert bench.said[0] == "WLED 16.1.0 with 60 LEDs."
    assert any("need 80" in line for line in bench.said) and any("Force max brightness" in line for line in bench.said)


def test_something_else_at_the_address_gets_no_light() -> None:
    bench = Bench()
    args = tool.arguments(["--host", HOST, "--pixels", "5"])
    with pytest.raises(tool.Trouble, match="like a WLED controller"):
        tool.run(args, lambda path: {"name": "a printer"}, bench.wled.arrived)
    assert bench.wled.packets == []


@pytest.mark.parametrize("argv", [["--pixels", "0"], ["--pixels", "5", "--brightness", "101"], ["--pixels", "x"], ["--pixels", "5", "--first", "-1"]])
def test_numbers_that_make_no_sense_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        tool.arguments(["--host", HOST, *argv])


def test_it_runs_without_home_assistant() -> None:
    """The owner starts it with the computer's own Python."""
    done = subprocess.run([sys.executable, "-I", "-S", str(TOOL), "--help"], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and "--pixels" in done.stdout
