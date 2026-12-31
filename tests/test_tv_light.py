"""What the lights show of a television picture (tv_light.py, docs/adr/044)."""

from __future__ import annotations

import colorsys

import pytest

from custom_components.curtain_studio import lamps
from custom_components.curtain_studio.tv_light import BARS_S, COLS, ROWS, SIDE, Bars, Colours, Points, TvCurtain, TvLight, curtain_looks, glow, looks, shrink
from custom_components.curtain_studio.tv_pictures import Picture
from custom_components.curtain_studio.wled_protocol import WHITE_WORTH, with_dim_white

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


def settled(seen, lamp: str) -> list[tuple[float, float, float]]:
    """The cells of a lamp, once they show the picture."""
    class Clock:
        at = 0.0

        def now(self) -> float:
            return self.at

    clock, out = Clock(), []
    light = TvLight(lambda: seen, LAMPS, lambda: ROOM, time=clock)
    for clock.at in (0.0, 60.0):
        light.put("normal", clock.at, out, lamp)
    return list(zip(out[::3], out[1::3], out[2::3], strict=True))


def news(x: float, y: float) -> tuple[int, int, int]:
    """A news channel: dark blue, a yellow bar at the bottom, a white one above it, and somebody in the middle."""
    if x > 0.2 and 0.8 < y < 0.97:
        return 215, 205, 40
    if x > 0.2 and 0.7 < y < 0.8:
        return 230, 230, 248
    return (150, 110, 95) if 0.35 < x < 0.65 and 0.2 < y < 0.7 else (18, 30, 120)


def hue(colour) -> float:
    return 360 * colorsys.rgb_to_hsv(*colour[:3])[0]


def test_no_light_shows_a_colour_that_is_not_in_the_picture() -> None:
    """The owner on 2026-12-30, with a photo of the news: "where does the pink come from? there is nothing like it on the screen". It was what is left of blue and yellow together
    without their white."""
    seen = Colours(shrink(painted(news)))
    there = [hue(colour) for colour in ((18, 30, 120), (215, 205, 40), (150, 110, 95))]
    curtain = TvCurtain(ROOM)
    for now in (0.0, 60.0):
        leds = [value / 170 for value in curtain.picture(seen, now, "normal", 1.0)]
    cells = [cell for lamp in ("below", "hall", "sofa") for cell in settled(seen, lamp)] + list(zip(leds[::3], leds[1::3], leds[2::3], strict=True))
    for cell in cells:
        if max(cell) > 0.08:  # where two colours meet, it is nearly dark
            assert min(abs(hue(cell) - each) for each in there) < 25, cell
    below = settled(seen, "below")
    assert abs(hue(below[0]) - there[0]) < 25 and abs(hue(below[-1]) - there[1]) < 25  # each where it is on the screen


def test_two_colours_that_are_equally_strong_do_not_make_a_light_jump() -> None:
    """Noise in the picture decides which one is stronger at the moment."""
    points = Points(looks(ROOM, "sofa", 1))
    shown = set()
    for n in range(40):
        middle = 0.5 + 0.03 * (-1) ** n
        light = points.follow(Colours(shrink(painted(lambda x, _y, m=middle: BLUE if x < m else (255, 255, 0)))), n / 5, "normal")[0]
        if n > 5:
            shown.add(round(hue(light) / 30))
    assert len(shown) == 1
    for n in range(40, 60):
        last = points.follow(Colours(shrink(painted(lambda x, _y: BLUE if x < 0.1 else (255, 255, 0)))), n / 5, "normal")[0]
    assert abs(hue(last) - 60) < 10  # and one that is clearly stronger still wins


@pytest.mark.parametrize("strength", [0.04, 0.1, 0.3, 1.0])
def test_the_white_leds_of_a_strip_stay_dark_beside_colours(strength: float) -> None:
    """The owner on 2026-12-30: "as if the colours let the white shine through, those extra white LEDs". Every colour had at least one step of white, and a dim strip has only a few
    steps of colour."""
    colours = [(60, 120, 45), (188, 160, 145), (90, 120, 60), (200, 60, 70), (20, 24, 90), (215, 205, 40)]
    for shift in range(6):
        picture = shrink(painted(lambda x, _y, s=shift: colours[(int(6 * x) + s) % 6]))
        cells = [value for cell in settled(Colours(picture), "below") for value in cell]
        sent = with_dim_white(lamps.Spread(26, 26).light(cells, strength))
        assert max(sent) > 0
        for n in range(0, len(sent), 4):
            assert sent[n + 3] * 10 <= max(sent[n : n + 3])
            assert sent[n + 3] or min(sent[n : n + 3]) == 0  # else WLED adds the white by itself (Dual)


@pytest.mark.parametrize("strength", [0.04, 0.1, 0.3, 1.0])
def test_a_strip_gets_as_much_white_as_the_light_has(strength: float) -> None:
    cells = [value for cell in settled(Colours(shrink(painted(lambda *_: WHITE))), "below") for value in cell]
    asked = lamps.Spread(26, 26).light(cells, strength)
    sent = with_dim_white(asked)
    for n in range(26):
        red, green, blue, white = sent[4 * n : 4 * n + 4]
        assert min(red, green, blue) + WHITE_WORTH * white == min(asked[3 * n : 3 * n + 3]) and white > 0


@pytest.mark.parametrize("size", [(64, 36), (128, 72), (512, 288), (16, 9), (1, 1), (7, 5)])
def test_a_picture_of_any_size_becomes_the_same_fields(size) -> None:
    red, green, blue = shrink(painted(lambda *_: (255, 188, 0), *size))
    assert len(red) == COLS * ROWS
    assert min(red) == max(red) == 1 and min(green) == max(green) == pytest.approx(0.5, abs=0.01) and max(blue) == 0  # 188 on a screen is half the light


def test_the_strip_under_the_screen_shows_its_bottom_edge_from_left_to_right() -> None:
    cells = settled(Colours(shrink(painted(lambda x, y: thirds(x, y) if y > 0.7 else WHITE))), "below")
    strongest = [max(range(3), key=cell.__getitem__) for cell in cells]
    assert strongest == sorted(strongest) and strongest[:7] == [0] * 7 and strongest[-7:] == [2] * 7 and strongest[13] == 1


def test_the_hallway_shows_the_right_side_and_the_curtain_the_left_one() -> None:
    fields = Colours(shrink(painted(thirds)))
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
    assert max(glow(0.005, 0.002, 0, 0.004)) == 0  # the black of a film
    dim = glow(0.1, 0.05, 0.02)
    assert 0.15 < max(dim) < 0.4 and dim[0] > dim[1] > dim[2] == dim[3] == 0  # and the colour is stronger than on the screen
    assert max(glow(0.0061, 0, 0)) < 0.02  # no jump where the black ends
    assert glow(1, 0, 0) == pytest.approx((1, 0, 0, 0))


def pale(colour) -> float:
    return min(colour) / max(colour)


@pytest.mark.parametrize(("name", "colour", "least", "most"), [("skin", (188, 160, 145), 0, 0.2), ("sky", (150, 180, 220), 0, 0.1), ("studio", (196, 203, 218), 0.3, 0.75), ("snow", (230, 235, 243), 0.7, 0.95)])
def test_a_pale_colour_stays_a_colour_and_only_what_is_nearly_white_becomes_white(name: str, colour, least: float, most: float) -> None:
    """The owner on 2026-12-30, on the first evening: "there is too much white". Most of what is on television is pale."""
    shown = settled(Colours(shrink(painted(lambda *_: colour))), "below")[5]
    assert least <= pale(shown) <= most, (name, shown)
    assert sorted(range(3), key=shown.__getitem__) == sorted(range(3), key=colour.__getitem__)  # and it is the colour of the picture


def diner(x: float, y: float) -> tuple[int, int, int]:
    """A film: a white table in the sun, brown wood above it, and black bars."""
    if not 0.12 < y < 0.88:
        return DARK
    return (240, 233, 222) if y > 0.7 else (110, 70, 45)


def test_a_white_table_in_the_sun_gives_warm_white() -> None:
    """The owner on 2026-12-31, with a photo of a film: "now the white is missing". The strip under a white table glowed in amber."""
    bars, picture = Bars(), shrink(painted(diner))
    bars.cut(picture, 0.0)
    red, green, blue = settled(Colours(bars.cut(picture, 3.0)), "below")[13]
    assert red > green > blue > 0.6 * red and 0.3 < red < 0.65  # half the light of a colour


def test_white_is_softer_than_a_colour_and_a_colour_in_it_counts() -> None:
    white, grey, colourful = (settled(Colours(shrink(painted(lambda *_, c=c: c))), "below")[5] for c in (WHITE, (120, 120, 120), RED))
    assert 0.45 < max(white) < 0.55 and pale(white) > 0.99 and 0.1 < max(grey) < 0.3 and max(colourful) > 0.99
    mixed = settled(Colours(shrink(painted(lambda x, _y: BLUE if int(20 * x) % 4 == 0 else WHITE))), "sofa")[0]  # a quarter is blue
    assert mixed[2] > 2 * mixed[0]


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
    points, bright = Points(looks(ROOM, "below", 1)), Colours(shrink(painted(lambda *_: RED)))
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
            leds = curtain.picture(Colours(shrink(painted(lambda *_, c=colour: c))), now, "normal", 1.0)
        light = sum(leds) / 400
        assert 80 <= light <= 90 if colour is WHITE else 168 <= light <= 172  # what the board shows without dimming the whole picture (color.LED_LIGHT)
