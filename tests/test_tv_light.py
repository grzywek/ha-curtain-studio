"""What the lights show of a television picture (tv_light.py, docs/adr/044)."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio import lamps
from custom_components.curtain_studio.tv_light import BARS_S, COLS, ROWS, SIDE, Bars, Points, TvCurtain, TvLight, clear, curtain_looks, glow, looks, shrink
from custom_components.curtain_studio.tv_pictures import Picture
from custom_components.curtain_studio.wled_protocol import with_white

# As in a living room: the screen on the wall at z = 3, seen from the sofa at z = 0. The window with the curtain is on the left, the hallway on the right.
ROOM = {
    "version": 1, "spaces": [],
    "lights": [
        {"id": "tv", "kind": "screen", "at": [5.0, 1.9, 3.0], "right": [-2.0, 0, 0], "down": [0, -1.2, 0]},
        {"id": "curtain", "kind": "curtain", "at": [6.0, 2.4, 0.8], "right": [0, 0, 1.9], "down": [0, -1.9, 0]},
        {"id": "below", "kind": "strip", "from": [5.0, 0.6, 3.0], "to": [3.0, 0.6, 3.0]},
        {"id": "hall", "kind": "strip", "from": [2.8, 2.5, 0.2], "to": [2.8, 2.5, 5.2]},
        {"id": "sofa", "kind": "spot", "at": [4.0, 2.5, 0.2]},
    ],
}
LAMPS = lamps.check([
    {"id": "below", "wled": {"host": "192.0.2.1", "pixels": 26}, "cells": 26},
    {"id": "hall", "wled": {"host": "192.0.2.2", "pixels": 64}, "cells": 64},
    {"id": "sofa", "light": "light.sofa"},
])
RED, GREEN, BLUE, WHITE, DARK = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (0, 0, 0)


def painted(colour, width: int = 64, height: int = 36) -> Picture:
    """`colour`: of a pixel, by its place from 0 to 1."""
    return Picture(width, height, b"".join(bytes(colour((x + 0.5) / width, (y + 0.5) / height)) for y in range(height) for x in range(width)))


def thirds(x: float, _y: float) -> tuple[int, int, int]:
    return RED if x < 1 / 3 else GREEN if x < 2 / 3 else BLUE


def settled(fields, lamp: str) -> list[tuple[float, float, float]]:
    """The cells of a lamp, once they show the picture."""
    class Clock:
        at = 0.0

        def now(self) -> float:
            return self.at

    clock, out = Clock(), []
    light = TvLight(lambda: fields, LAMPS, lambda: ROOM, time=clock)
    for clock.at in (0.0, 60.0):
        light.put("normal", clock.at, out, lamp)
    return list(zip(out[::3], out[1::3], out[2::3], strict=True))


@pytest.mark.parametrize("strength", [0.04, 0.1, 0.3, 1.0])
def test_the_white_leds_of_a_strip_stay_dark(strength: float) -> None:
    """The owner on 2026-12-30: "as if the colours let the white shine through, those extra white LEDs". Every colour had at least one step of white, and a dim strip has only a few
    steps of colour."""
    colours = [(196, 203, 218), (188, 160, 145), WHITE, (90, 120, 60), (200, 60, 70), (20, 24, 40)]
    for shift in range(6):
        picture = shrink(painted(lambda x, _y, s=shift: colours[(int(6 * x) + s) % 6]))
        cells = [value for cell in settled(clear(picture), "below") for value in cell]
        sent = with_white(lamps.Spread(26, 26).light(cells, strength))
        assert max(sent[3::4]) == 0 and max(sent) > 0
        assert all(min(sent[n : n + 3]) == 0 for n in range(0, len(sent), 4))  # else WLED adds the white by itself (Dual)


@pytest.mark.parametrize("size", [(64, 36), (128, 72), (512, 288), (16, 9), (1, 1), (7, 5)])
def test_a_picture_of_any_size_becomes_the_same_fields(size) -> None:
    red, green, blue = shrink(painted(lambda *_: (255, 188, 0), *size))
    assert len(red) == COLS * ROWS
    assert min(red) == max(red) == 1 and min(green) == max(green) == pytest.approx(0.5, abs=0.01) and max(blue) == 0  # 188 on a screen is half the light


def test_the_strip_under_the_screen_shows_its_bottom_edge_from_left_to_right() -> None:
    cells = settled(clear(shrink(painted(lambda x, y: thirds(x, y) if y > 0.7 else WHITE))), "below")
    strongest = [max(range(3), key=cell.__getitem__) for cell in cells]
    assert strongest == sorted(strongest) and strongest[:7] == [0] * 7 and strongest[-7:] == [2] * 7 and strongest[13] == 1


def test_the_hallway_shows_the_right_side_and_the_curtain_the_left_one() -> None:
    fields = shrink(painted(thirds))
    near = settled(fields, "hall")[36]  # beside the screen
    assert near[2] > 3 * near[0]
    curtain = TvCurtain(ROOM)
    for now in (0.0, 60.0):
        leds = curtain.picture(fields, now, "normal", 1.0)
    beside, away = leds[3 * 199 : 3 * 200], leds[3 * 180 : 3 * 181]  # the middle row: its right end is next to the screen
    assert beside[0] > 3 * beside[2] and beside[0] > away[0]


def test_the_further_a_light_is_away_the_softer_and_slower_it_is() -> None:
    below, hall = looks(ROOM, "below", 4), looks(ROOM, "hall", 16)
    assert max(look.wide for look in below) < min(look.wide for look in hall)
    assert hall[0].slow > hall[9].slow > below[0].slow and hall[0].wide > hall[9].wide
    left, right = curtain_looks(ROOM)[0], curtain_looks(ROOM)[SIDE - 1]
    assert left.wide > right.wide


def test_without_a_room_file_every_light_shows_the_whole_picture() -> None:
    assert len(set(looks(None, "below", 4))) == 1 and len(curtain_looks(None)) == SIDE * SIDE


def test_a_black_picture_is_a_dark_room_and_dim_ones_are_lifted() -> None:
    assert glow(0.005, 0.005, 0.005) == (0, 0, 0)  # the black of a film
    dim = glow(0.1, 0.05, 0.02)
    assert 0.15 < max(dim) < 0.4 and dim[0] > dim[1] > dim[2] == 0  # and the colour is stronger than on the screen
    assert max(glow(0.0061, 0, 0)) < 0.02  # no jump where the black ends
    assert glow(1, 0, 0) == pytest.approx((1, 0, 0))


@pytest.mark.parametrize(("name", "colour"), [("studio", (196, 203, 218)), ("skin", (188, 160, 145)), ("snow", (230, 235, 243)), ("sky", (150, 180, 220))])
def test_pale_pictures_give_colour_and_not_white(name: str, colour) -> None:
    """The owner on 2026-12-30, on the first evening: "there is too much white". Most of what is on television is pale."""
    red, green, blue = settled(clear(shrink(painted(lambda *_: colour))), "below")[5]
    assert min(red, green, blue) < 0.4 * max(red, green, blue), name
    order = sorted(range(3), key=colour.__getitem__)
    assert sorted(range(3), key=(red, green, blue).__getitem__) == order  # and it is the colour of the picture


def test_white_gives_no_light_and_a_little_colour_in_it_counts() -> None:
    white, grey, colourful = (settled(clear(shrink(painted(lambda *_, c=c: c))), "below")[5] for c in (WHITE, (120, 120, 120), RED))
    assert max(white) == max(grey) == 0 and max(colourful) > 0.99
    mixed = settled(clear(shrink(painted(lambda x, _y: BLUE if int(20 * x) % 4 == 0 else WHITE))), "sofa")[0]  # a quarter is blue
    assert mixed[2] > 3 * mixed[0]


def film(x: float, y: float) -> tuple[int, int, int]:
    """Red, between black bars above and below, with a white subtitle in the lower one."""
    if 0.13 < y < 0.87:
        return RED
    return WHITE if y > 0.9 and 0.3 < x < 0.7 else DARK


def test_the_bars_of_a_film_do_not_darken_the_strip_under_the_screen() -> None:
    bars, picture = Bars(), shrink(painted(film))
    assert bars.cut(picture, 0.0) is picture  # a dark scene has dark edges too, so not at once
    cut = bars.cut(picture, BARS_S)
    assert min(cut[0]) > 0.99 and max(cut[1]) == 0
    whole = shrink(painted(lambda *_: GREEN))
    assert bars.cut(whole, BARS_S + 0.1) is whole  # where there is a picture is no bar any more


def test_old_channels_have_bars_at_the_sides() -> None:
    bars, picture = Bars(), shrink(painted(lambda x, _y: BLUE if 0.125 < x < 0.875 else DARK))
    bars.cut(picture, 0.0)
    assert min(bars.cut(picture, 3.0)[2]) > 0.99


def test_a_black_picture_changes_nothing_about_the_bars() -> None:
    bars, picture = Bars(), shrink(painted(film))
    bars.cut(picture, 0.0)
    bars.cut(picture, 3.0)
    bars.cut(shrink(painted(lambda *_: DARK)), 4.0)
    assert min(bars.cut(picture, 4.1)[0]) > 0.99


@pytest.mark.parametrize(("mode", "after_a_second"), [("calm", (0.35, 0.7)), ("normal", (0.0, 0.1)), ("party", (0.0, 0.02))])
def test_in_calm_nothing_goes_dark_suddenly(mode: str, after_a_second: tuple[float, float]) -> None:
    points, bright = Points(looks(ROOM, "below", 1)), shrink(painted(lambda *_: RED))
    for now in (0.0, 60.0):
        points.follow(bright, now, mode)
    seen = [points.follow(None, 60 + n / 30, mode)[0][0] for n in range(31)]
    assert after_a_second[0] <= seen[-1] <= after_a_second[1]
    if mode == "calm":
        assert max(a - b for a, b in zip(seen, seen[1:], strict=False)) < 0.04


def test_every_clear_colour_gives_the_curtain_the_same_light_and_none_too_much() -> None:
    for colour in (RED, GREEN, BLUE, WHITE):
        curtain = TvCurtain(ROOM)
        for now in (0.0, 60.0):
            leds = curtain.picture(shrink(painted(lambda *_, c=colour: c)), now, "normal", 1.0)
        light = sum(leds) / 400
        assert light == 0 if colour is WHITE else 168 <= light <= 172  # what the board shows without dimming the whole picture (color.LED_LIGHT)
