"""The colours of a song's scene: its own and those of the cover (scene_colors.py, docs/adr/015). Invented covers."""

from __future__ import annotations

import colorsys
import itertools
import random

import pytest

from custom_components.curtain_studio.color import hue_to_byte
from custom_components.curtain_studio.const import OFF, WARM_WHITE, WHITE
from custom_components.curtain_studio.prelude import ARRIVE_S, RANK, RECOLOUR_S, STYLES, Prelude
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE
from custom_components.curtain_studio.scene_colors import (
    APART,
    PALETTES,
    ROLES,
    STRENGTHS,
    byte_table,
    cover_palette,
    difference,
    palette_light,
    scene_palette,
    to_hex,
)
from custom_components.curtain_studio.sources import validate_action

ORANGE = bytes((230, 120, 30)) * 60 + bytes((250, 190, 90)) * 25 + bytes((120, 50, 10)) * 15 + bytes((240, 240, 238)) * 20
BLUE = bytes((30, 90, 200)) * 60 + bytes((120, 190, 240)) * 25 + bytes((10, 25, 90)) * 15
GREY = bytes((100, 100, 100)) * 40 + bytes(60)
GREEN = ["#00ff00", "#20ff00", "#00ff30", "#40ff10", "#00ff60"]


def place(role: str) -> int:
    return ROLES.index(role)


# ------------------------------------------------------------------ how much of the cover
@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize(
    ("strength", "from_the_cover"),
    [("cover_light", {"contrast", "light"}), ("cover_medium", {"contrast", "light", "main"}), ("cover_strong", set(ROLES))],
)
def test_the_strength_says_which_colours_the_cover_replaces(style: str, strength: str, from_the_cover: set[str]) -> None:
    palette = scene_palette(style, cover_palette(BLUE), strength)
    assert {role for role in ROLES if palette[place(role)] != PALETTES[style][place(role)]} == from_the_cover


def test_colours_are_replaced_and_not_mixed() -> None:
    """Half neon and half cover is a colour that neither has. Where nothing clashes, the cover's colour arrives as it is."""
    cover = cover_palette(BLUE)
    palette = scene_palette("resonance", cover, "cover_light")  # a scene of reds and yellows
    assert palette[place("contrast")] == to_hex(cover[place("contrast")])
    assert palette[place("main")] == PALETTES["resonance"][place("main")]


def test_without_colours_a_scene_keeps_its_own() -> None:
    assert cover_palette(GREY) is None and cover_palette(b"") is None
    assert scene_palette("prism", None, "cover_strong") is None
    assert scene_palette("prism", cover_palette(ORANGE), "own") is None


def test_a_warm_cover_brings_no_olive() -> None:
    """Keeping colours apart turned the background of an orange cover to a pale yellow, which looks olive when it is dim."""
    brown = bytes((110, 70, 40)) * 70 + bytes((200, 160, 110)) * 30
    for cover, style, strength in itertools.product((ORANGE, brown), STYLES, ("cover_light", "cover_medium", "cover_strong")):
        palette = scene_palette(style, cover_palette(cover), strength)
        for role in STRENGTHS[strength]:
            red, green, blue = bytes.fromhex(palette[role][1:])
            hue = colorsys.rgb_to_hsv(red, green, blue)[0] * 360
            assert not 50 <= hue <= 105, (style, strength, ROLES[role], palette[role])


def test_crossing_shapes_stay_two_shapes_with_any_cover() -> None:
    """A cover with one colour, or with five that look alike, still gives five colours that can be told apart."""
    dice = random.Random(7)
    covers = [ORANGE, BLUE, bytes((200, 20, 20)) * 40, bytes((250, 235, 210)) * 30 + bytes((240, 215, 190)) * 20]
    for _ in range(60):
        covers.append(b"".join(bytes(dice.randrange(256) for _ in range(3)) * dice.randint(1, 60) for _ in range(dice.randint(1, 6))))
    for cover, strength in itertools.product(covers, [s for s in STRENGTHS if s != "own"]):
        found = cover_palette(cover)
        for style in STYLES if found else ():
            colors = palette_light(style, scene_palette(style, found, strength))
            gap = min(difference(a, b) for a, b in itertools.combinations(colors, 2))
            assert gap >= APART - 0.006, (style, strength, cover[:12].hex())  # #rrggbb rounds a little


# ------------------------------------------------------------------ in an action
def test_an_action_takes_five_colours_and_nothing_else() -> None:
    look = {"type": "prelude", "style": "prism"}
    assert validate_action(None, {**look, "palette": GREEN})["palette"] == GREEN
    assert "palette" not in validate_action(None, look)
    for wrong in (GREEN[:4], [*GREEN[:4], "green"], [*GREEN[:4], 7], "#00ff00", [*GREEN[:4], "#00ff0g"], [*GREEN[:4], "#000000"]):
        with pytest.raises(ValueError):
            validate_action(None, {**look, "palette": wrong})


# ------------------------------------------------------------------ on Bluetooth
def hue(color: str) -> int:
    return hue_to_byte(colorsys.rgb_to_hsv(*(int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)))[0] * 360)


def test_on_bluetooth_every_colour_goes_to_the_nearest_hue() -> None:
    own = PALETTES["butterfly"]
    table = byte_table("butterfly", GREEN)
    for before, after in zip(own, GREEN, strict=True):
        assert abs((table[hue(before)] - hue(after) + 90) % 180 - 90) <= 1
    # A shade next to a colour stays that much next to it.
    assert (table[hue(own[1]) + 3] - table[hue(own[1])]) % 180 == 3
    # The whites and the dark stay what they are, and so does a colour that is not replaced.
    assert [table[v] for v in (WARM_WHITE, OFF, WHITE)] == [WARM_WHITE, OFF, WHITE]
    light = byte_table("butterfly", [*own[:2], GREEN[2], own[3], own[4]])
    assert light[hue(own[1])] == hue(own[1]) and light[hue(own[2])] != hue(own[2])
    assert byte_table("butterfly", None) == list(range(256))


def test_on_bluetooth_a_pale_colour_becomes_one_of_the_two_whites() -> None:
    """There is no pale colour on this curtain (docs/adr/012)."""
    own = list(PALETTES["prism"])
    warm, cool = byte_table("prism", [*own[:4], "#ffe6c8"]), byte_table("prism", [*own[:4], "#e6f0ff"])
    assert warm[hue(own[4])] == WARM_WHITE and cool[hue(own[4])] == WHITE


def test_on_bluetooth_a_scene_wears_the_palette() -> None:
    scene = Prelude({"style": "prism", "palette": GREEN})
    seen = {c for t in range(10) for c in scene.frame(t) if c <= 180}
    assert seen and all(40 <= c <= 80 for c in seen)


# ------------------------------------------------------------------ changes on Bluetooth
def changes(before: list[int], after: list[int]) -> set[int]:
    return {i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b}


def test_on_bluetooth_a_new_look_arrives_led_by_led_in_a_scattered_order() -> None:
    """An LED there cannot fade. The order is that of the album's colours (ground.TURNS)."""
    shown, scene = [60] * 400, Prelude({"style": "cascade"})
    scene.arrive(50.0)
    seen: set[int] = set()
    for k in range(20):
        at = k / 10
        frame = scene.frame(at, shown, 50.0 + at)
        moved = changes(shown, frame)
        assert len(moved) <= PIXELS_PER_MESSAGE
        assert at >= ARRIVE_S or all(RANK[i] < at / ARRIVE_S + 1e-9 for i in moved)
        seen |= moved
        if k == 7:  # about half of them, all over the curtain
            left = sum(1 for i in range(400) if frame[i] == 60)
            assert 130 < left < 270
            assert all(20 < sum(1 for i in range(400) if frame[i] == 60 and i // 200 == half) for half in (0, 1))
        shown = frame
    assert 60 not in shown


def test_on_bluetooth_other_colours_come_within_a_second() -> None:
    scene, after = Prelude({"style": "prism"}), Prelude({"style": "prism", "palette": GREEN})
    shown = scene.frame(4.0, None, 10.0)
    scene.wear(GREEN, 10.0)
    assert scene.frame(4.0, None, 10.0) == shown
    half = scene.frame(4.0, None, 10.0 + RECOLOUR_S / 2)
    assert half != shown and half != after.frame(4.0)
    assert RECOLOUR_S < 1 and scene.frame(4.0, None, 11.0) == after.frame(4.0)
