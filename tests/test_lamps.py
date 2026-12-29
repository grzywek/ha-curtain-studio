"""The lamps' settings, how bright they get in each mode, and cells on pixels."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio.lamps import Spread, brightest, check, mean

SHELF = {"id": "shelf", "wled": {"host": "192.0.2.20", "pixels": 60}, "cells": 28}
SOFA = {"id": "sofa", "light": "light.sofa"}


def test_missing_settings_are_filled_in() -> None:
    shelf, sofa = check([SHELF, SOFA])
    assert shelf["wled"] == {"host": "192.0.2.20", "port": 80, "first": 0, "pixels": 60, "reversed": False}
    assert (shelf["name"], shelf["strength"], shelf["party"], shelf["offset_ms"], shelf["enabled"]) == ("shelf", 0.12, None, 0, True)
    assert (sofa["cells"], sofa["budget"]) == (1, 4.0)
    assert check(check([SHELF, SOFA])) == [shelf, sofa]


@pytest.mark.parametrize(
    ("lamps", "says"),
    [
        ([{"id": "x"}], "either wled or light"),
        ([{**SHELF, "light": "light.shelf"}], "either wled or light"),
        ([SOFA, SOFA], "same id"),
        ([SOFA, {**SOFA, "id": "other"}], "same light"),
        ([{**SOFA, "light": "switch.sofa"}], "an entity like light.shelf"),
        ([{**SHELF, "wled": {"host": "http://192.0.2.20", "pixels": 60}}], "without http"),
        ([{**SHELF, "wled": {"host": "192.0.2.20", "pixels": 0}}], "wled → pixels"),
        ([{**SHELF, "wled": {"host": "192.0.2.20", "pixels": 60, "first": 8190}}], "behind pixel"),
        ([SHELF, {**SHELF, "id": "screen", "wled": {"host": "192.0.2.20", "first": 59, "pixels": 10}}], "share pixels"),
        ([{**SOFA, "strength": 1.5}], "1 → strength"),
        ([{**SOFA, "strength": True}], "a number"),
        ([{**SOFA, "party": -0.1}], "party"),
        ([{**SOFA, "offset_ms": 6000}], "offset_ms"),
        ([{**SOFA, "colour": "red"}], "colour"),
    ],
)
def test_wrong_settings_are_refused_with_their_place(lamps: list, says: str) -> None:
    with pytest.raises(ValueError, match=says):
        check(lamps)


def test_two_strips_can_share_a_controller() -> None:
    lamps = check([SHELF, {**SHELF, "id": "screen", "wled": {"host": "192.0.2.20", "first": 60, "pixels": 60}}])
    assert [lamp["wled"]["first"] for lamp in lamps] == [0, 60]


def test_how_bright_a_lamp_gets_follows_the_format_document() -> None:
    lamp, wild = check([{**SOFA, "strength": 0.15}, {**SHELF, "strength": 0.4}])
    assert [brightest(lamp, mode) for mode in ("calm", "normal", "party")] == pytest.approx([0.105, 0.15, 0.75])
    assert brightest(wild, "party") == 1.0
    assert brightest(check([{**SOFA, "party": 0.3}])[0], "party") == 0.3


def of(spread: Spread, cells: list[float], top: float = 1.0) -> list[int]:
    """The red of each pixel for these shares of red."""
    return list(spread.light([share for red in cells for share in (red, 0.0, 0.0)], top)[0::3])


def test_as_many_pixels_as_cells_get_the_cells() -> None:
    assert of(Spread(3, 3), [1.0, 0.0, 1.0]) == [255, 0, 255]


def test_more_pixels_than_cells_get_colours_in_between() -> None:
    values = of(Spread(2, 6), [0.0, 1.0])
    assert values[0] == values[1] == 0 and values[4] == values[5] == 255
    assert 80 <= values[2] <= 90 and 165 <= values[3] <= 175


def test_a_strip_can_run_the_other_way() -> None:
    assert of(Spread(3, 3, backwards=True), [1.0, 0.0, 0.0]) == [0, 0, 255]


def test_no_cell_gets_lost_on_a_strip_with_fewer_pixels() -> None:
    """A narrow light that runs along the strip gives the same light on every one of its cells."""
    spread = Spread(28, 20)
    for cell in range(28):
        assert sum(of(spread, [float(n == cell) for n in range(28)])) == pytest.approx(255 * 20 / 28, abs=2)
    assert of(spread, [1.0] * 28) == [255] * 20


def test_a_slow_fade_goes_from_pixel_to_pixel() -> None:
    """The chip has 8 bits. Between two of its steps, some pixels are on the next one already, in the right share."""
    spread = Spread(1, 100)
    values = of(spread, [10.3 / 255])
    assert set(values) == {10, 11} and sum(values) == pytest.approx(1030, abs=15)
    assert set(of(spread, [0.3 / 255])) == {0}, "close to dark, single pixels would stand out"


def test_a_lamp_with_one_colour_gets_the_mean() -> None:
    assert mean([1.0, 0.0, 0.5, 0.0, 1.0, 0.5]) == (0.5, 0.5, 0.5)
