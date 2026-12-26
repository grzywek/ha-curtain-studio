"""How bright the ESPHome component makes each LED (firmware/esphome/components/hello_fairy_curtain/levels.h)."""

from __future__ import annotations

import itertools
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
COMPILER = shutil.which("c++")

pytestmark = pytest.mark.skipif(COMPILER is None, reason="needs a C++ compiler")


@pytest.fixture(scope="module")
def probe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    program = tmp_path_factory.mktemp("levels") / "probe"
    source = HERE / "firmware" / "levels_probe.cpp"
    subprocess.run([str(COMPILER), "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O1", "-o", str(program), str(source)], check=True)
    return program


def run(probe: Path, max_current: int, colours: list[tuple[int, int, int]], boost: float = 1, lit: int = 400, brightness: float = 1, first: int = 0, feeds: int = 1) -> list[list[int]]:
    lines = "\n".join(" ".join(map(str, (*c, first, first + lit - 1))) for c in colours)
    out = subprocess.run([str(probe), str(max_current), str(boost), str(brightness), str(feeds)], input=lines, capture_output=True, text=True, check=True, timeout=30).stdout
    return [[int(v) for v in line.split()[:1200]] for line in out.splitlines()]


def current(levels: list[int]) -> float:
    """In mA, as measured on another curtain: 17 mA for a white LED at level 255."""
    return 130 + sum(levels) * 5.7 / 255


def test_a_slow_fade_passes_from_led_to_led(probe: Path) -> None:
    """2026-12-25: with 31 levels for the whole curtain at once, a change of colour flickered finely."""
    fade = run(probe, 600, [(v, 0, 0) for v in range(256)])
    reds = [levels[0::3] for levels in fade[20:]]  # below 4 levels, all LEDs change together
    for v, (before, after) in enumerate(itertools.pairwise(reds), 21):
        assert sum(a != b for a, b in zip(before, after, strict=True)) <= 0.25 * 400
        assert all(0 <= b - a <= 1 for a, b in zip(before, after, strict=True))
        assert max(after) - min(after) <= 1
        assert abs(sum(after) / 400 - v * 52.57 / 255) < 0.03


def test_the_leds_that_go_first_are_spread_over_the_curtain(probe: Path) -> None:
    [levels] = run(probe, 600, [(27, 0, 0)])  # 5.57 levels
    reds = levels[0::3]
    for x, y in itertools.product(range(0, 20, 5), repeat=2):
        higher = sum(reds[(x + dx) * 20 + y + dy] == 6 for dx in range(5) for dy in range(5))
        assert 11 <= higher <= 17


@pytest.mark.parametrize("boost", [1, 1.5, 3])
@pytest.mark.parametrize("max_current", [300, 600, 1000, 2000])
def test_the_curtain_never_takes_more_than_it_may(probe: Path, max_current: int, boost: float) -> None:
    colours = [(r, g, b) for r in (0, 90, 255) for g in (0, 90, 255) for b in (0, 90, 255)]
    pictures = run(probe, max_current, colours, boost)
    assert max(current(p) for p in pictures) <= max_current * 1.01
    for lit in (20, 100, 200):
        assert max(current(p) for p in run(probe, max_current, colours, boost, lit)) <= max_current * 1.01
    for c, picture in zip(colours, pictures, strict=True):
        if max(c) == 255:  # at full brightness, every colour uses what there is
            assert current(picture) >= max_current * 0.98


def test_dimming_keeps_the_colour(probe: Path) -> None:
    [levels] = run(probe, 600, [(255, 120, 60)])
    r, g, b = (sum(levels[c::3]) for c in range(3))
    assert g / r == pytest.approx(120 / 255, abs=0.01) and b / r == pytest.approx(60 / 255, abs=0.01)


def test_black_is_dark_and_enough_current_gives_the_leds_full_level(probe: Path) -> None:
    dark, white = run(probe, 7000, [(0, 0, 0), (255, 255, 255)])
    assert set(dark) == {0} and set(white) == {255}


def test_a_dim_colour_stays_lit_and_keeps_its_hue(probe: Path) -> None:
    """2026-12-25: at 2 % brightness the curtain went out, and a pink at 10 % turned red. Each LED had rounded down alone."""
    faint, one_percent, pink = run(probe, 600, [(5, 0, 0), (3, 0, 0), (26, 8, 12)])
    assert sum(v > 0 for v in faint[0::3]) > 0.95 * 400
    assert sum(v > 0 for v in one_percent[0::3]) > 0.5 * 400
    r, g, b = (sum(pink[c::3]) for c in range(3))
    assert g / r == pytest.approx(8 / 26, abs=0.02) and b / r == pytest.approx(12 / 26, abs=0.02)


def test_a_dim_change_of_colour_never_goes_dark(probe: Path) -> None:
    """2026-12-25: at 3 % brightness, the curtain went out on the way from one colour to another."""
    for levels in run(probe, 600, [(8 - v, v, 0) for v in range(9)]):
        assert all(r + g > 0 for r, g in zip(levels[0::3], levels[1::3], strict=True))
        assert sum(levels) / 400 == pytest.approx(8 * 52.57 / 255, abs=0.7)  # 1 or 2 whole levels


COLOURS = [(255, 255, 255), (255, 150, 60), (255, 120, 0), (255, 40, 90), (120, 0, 255), (0, 255, 200)]


@pytest.mark.parametrize("colour", COLOURS)
def test_a_fade_has_no_coloured_specks(probe: Path, colour: tuple[int, int, int]) -> None:
    """2026-12-26: switching the light on or off showed coloured dots before the colour. A white LED had only some of its three colours."""
    for percent in range(1, 31):
        [levels] = run(probe, 800, [colour], boost=1.5, brightness=percent / 100)
        leds = set(zip(levels[0::3], levels[1::3], levels[2::3], strict=True))
        if max(map(max, leds)) < 4:
            assert len(leds) == 1, f"at {percent} %, LEDs of one colour differ: {leds}"
        if colour == (255, 255, 255):
            assert all(r == g == b for r, g, b in leds)


def test_a_white_curtain_goes_dark_at_once(probe: Path) -> None:
    one, three = (run(probe, 800, [(255, 255, 255)], boost=1.5, brightness=percent / 100)[0] for percent in (1, 3))
    assert set(one) == {0} and set(three) == {1}


def test_the_boost_makes_leds_brighter_while_the_rest_is_dark(probe: Path) -> None:
    """2026-12-25: an LED got level 69 of 255 at most, even with only a few of them lit and most of the current unused."""
    [plain], [boosted] = (run(probe, 750, [(255, 0, 0)], boost, lit=100) for boost in (1, 1.5))
    assert sum(boosted) / sum(plain) == pytest.approx(1.5, abs=0.02)


@pytest.mark.parametrize("colour", [(255, 0, 0), (120, 60, 0), (40, 40, 40), (90, 90, 90)])
def test_the_boost_never_makes_a_picture_darker(probe: Path, colour: tuple[int, int, int]) -> None:
    light = [sum(run(probe, 750, [colour], boost)[0]) for boost in (1, 1.5, 2, 3)]
    assert light == sorted(light)


def test_the_boost_ends_at_the_leds_full_level(probe: Path) -> None:
    [levels] = run(probe, 7000, [(255, 255, 255)], boost=3, lit=20)
    assert max(levels) == 255


@pytest.mark.parametrize("colour", [(255, 255, 255), (255, 0, 0), (255, 120, 60)])
@pytest.mark.parametrize("boost", [1, 1.5, 3])
def test_the_brightness_works_from_the_top_to_the_bottom(probe: Path, colour: tuple[int, int, int], boost: float) -> None:
    """2026-12-25: a white curtain stayed as bright from 100 % down to 16 %, because the current was the limit all the way."""
    full = sum(run(probe, 750, [colour], boost)[0])
    for percent in (80, 50, 20):
        [levels] = run(probe, 750, [colour], boost, brightness=percent / 100)
        assert sum(levels) / full == pytest.approx(percent / 100, rel=0.05)
    dim = [sum(run(probe, 750, [colour], boost, brightness=percent / 100)[0]) for percent in (20, 15, 10, 5)]
    assert dim == sorted(set(dim), reverse=True) and dim[-1] > 0  # whole levels, so not exactly in proportion


def test_the_load_is_the_current_times_the_way_to_the_light(probe: Path) -> None:
    def load(lit: int, colour: str = "255 255 255", feeds: int = 1) -> float:
        out = subprocess.run([str(probe), "750", "1", "1", str(feeds)], input=f"{colour} 0 {lit - 1}", capture_output=True, text=True, check=True, timeout=30).stdout
        return int(out.split()[1200]) / 100

    assert load(400) == pytest.approx(0.75 * 10.5, abs=0.05)
    assert load(400, "0 0 0") == 0
    assert load(20) == pytest.approx((130 + 60 * 69 * 5.7 / 255) / 1000, abs=0.02)  # strand 1, at the highest level without a boost
    assert load(400, feeds=2) == pytest.approx(0.75 * sum(n * (40 - n) / 40 for n in range(1, 21)) / 20, abs=0.05)


@pytest.mark.parametrize(("strands", "least", "most"), [((1, 20), 740, 755), ((2, 6), 740, 755), ((9, 13), 740, 755), ((16, 20), 340, 372)])
def test_strands_far_from_the_cable_get_the_current_that_keeps_the_first_leds_lit(
    probe: Path, strands: tuple[int, int], least: int, most: int
) -> None:
    """2026-12-25: with only strands 16 to 20 white at 750 mA, the first 7 LEDs were dark, and one at 416 mA. At 370 mA, all were lit."""
    first, last = strands
    [levels] = run(probe, 750, [(255, 255, 255)], boost=1.5, lit=(last - first + 1) * 20, first=(first - 1) * 20)
    assert least <= current(levels) <= most


@pytest.mark.parametrize(("strands", "least", "most"), [((1, 20), 790, 805), ((9, 13), 760, 805), ((1, 10), 790, 805), ((16, 20), 450, 500)])
def test_with_power_at_both_ends_the_far_strands_get_more(probe: Path, strands: tuple[int, int], least: int, most: int) -> None:
    """2026-12-25, with a second pair of wires: all LEDs were lit at 850 mA with the whole curtain or strands 9 to 13 white, and at 500 mA with
    16 to 20. There, one blinked at 600 mA."""
    first, last = strands
    [levels] = run(probe, 800, [(255, 255, 255)], boost=1.5, lit=(last - first + 1) * 20, first=(first - 1) * 20, feeds=2)
    assert least <= current(levels) <= most
