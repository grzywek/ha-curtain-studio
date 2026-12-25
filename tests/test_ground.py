"""Another app's soft picture as colours that flow over the curtain (ground.py, docs/adr/010)."""

from __future__ import annotations

import base64
import itertools
import math

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.const import OFF, WARM_WHITE, WHITE
from custom_components.curtain_studio.ground import (
    FRAME_S,
    HUE_PER_S,
    JUMPS_PER_S,
    LONGEST_S,
    NO_HUE,
    ROUND_S,
    WARM_LIGHT,
    Ground,
    _linear,
    white_mix,
)
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE
from custom_components.curtain_studio.sources import preview_action, thumbnail, validate_action


def ground(cell, width: int = 32, height: int = 18) -> dict:
    """A ground whose cells come from `cell(x, y)`, as an app sends it."""
    raw = bytes(v for y in range(height) for x in range(width) for v in cell(x, y))
    return {"width": width, "height": height, "rgb": base64.b64encode(raw).decode()}


def halves(x: int, y: int) -> tuple[int, int, int]:
    """Dark red on the left, dark blue on the right: as dark as the page behind the lyrics."""
    return (90, 0, 0) if x < 16 else (0, 0, 120)


def lit(frame: list[int]) -> list[int]:
    return [p for p in frame if p != OFF]


def test_dark_colours_keep_their_hue_on_the_curtain() -> None:
    frame = Ground.from_dict(ground(lambda x, y: (60, 30, 0))).still()
    assert set(lit(frame)) == {15}  # orange, 30 degrees
    assert len(lit(frame)) > 350  # the lightest part of a picture is almost full


def test_a_darker_part_has_fewer_leds_lit() -> None:
    picture = Ground.from_dict(ground(lambda x, y: (120, 60, 0) if y < 9 else (24, 12, 0)))
    frame = picture.frame(0)
    top, bottom = lit(frame[: 8 * 20]), lit(frame[12 * 20 :])
    assert len(top) > 1.4 * len(bottom) > 0


def mix(*colour: int) -> tuple[float, float, float]:
    """How the lit LEDs of a picture of one colour share it: warm white, cool white, a hue."""
    frame = lit(Ground.from_dict(ground(lambda x, y: colour)).still())
    warm, cool = (frame.count(white) / len(frame) for white in (WARM_WHITE, WHITE))
    return warm, cool, 1 - warm - cool


def test_the_owners_covers_get_the_whites_the_owner_named() -> None:
    """The owner, 2026-12-23: the gold letters of one cover and the cream wall of another are the warm white itself, and
    a third cover's grey wall is the warm white mixed with the cool one. Before, all three were orange or yellow."""
    assert mix(230, 217, 185)[0] > 0.97  # the letters
    warm, cool, hue = mix(227, 206, 152)  # the cream wall
    assert warm > 0.8 and cool == 0 and 0 < hue < 0.2
    warm, cool, hue = mix(160, 170, 152)  # the grey one
    assert warm > 0.15 and cool > 0.5 and hue < 0.05


def test_the_paler_a_colour_the_more_white_leds_it_gets() -> None:
    assert mix(120, 60, 0) == mix(0, 40, 160) == (0, 0, 1)  # full colours have none
    beige, skin, rust = mix(175, 150, 115), mix(175, 128, 101), mix(175, 105, 65)
    assert beige[0] > skin[0] > rust[0] > 0 and beige[2] < skin[2] < rust[2]
    for pale in ((120, 155, 200), (222, 130, 145), (130, 200, 150)):  # blue, pink and green mix with the cool white
        warm, cool, hue = mix(*pale)
        assert warm == 0 and cool > 0.1 and hue > 0.3
    assert mix(66, 66, 66) == (0, 1, 0)


@pytest.mark.parametrize("colour", [(230, 217, 185), (175, 128, 101), (160, 170, 152), (90, 130, 190), (222, 130, 145), (9, 200, 3)])
def test_the_mix_adds_up_to_the_colour(colour: tuple[int, int, int]) -> None:
    light = [_linear(v / 255) for v in colour]
    warm, cool, rest = white_mix(tuple(light))
    assert warm >= 0 and cool >= 0 and min(rest) == pytest.approx(0, abs=1e-6)
    assert [warm * w + cool + r for w, r in zip(WARM_LIGHT, rest, strict=True)] == pytest.approx([v / max(light) for v in light])


def test_grey_is_white_and_sparse_and_black_stays_dark() -> None:
    grey = Ground.from_dict(ground(lambda x, y: (60, 60, 60))).frame(0)
    assert set(lit(grey)) == {WHITE} and 150 < len(lit(grey)) < 260
    assert lit(Ground.from_dict(ground(lambda x, y: (0, 0, 0))).frame(0)) == []


def changes(before: list[int], after: list[int]) -> tuple[int, list[int]]:
    """How many LEDs went on, off, white or coloured, and how far the hues of the others moved."""
    pairs = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    jumps = [p for p in pairs if set(NO_HUE) & set(p)]
    return len(jumps), [abs((b - a + 90) % 180 - 90) for a, b in pairs if not set(NO_HUE) & {a, b}]


def test_the_colours_travel_over_the_whole_curtain() -> None:
    picture = Ground.from_dict(ground(halves))
    reds = [sum(1 for p in picture.frame(at) if p < 10 or 170 < p <= 180) for at in range(int(ROUND_S))]
    assert min(reds) < 60 and max(reds) > 250


def test_no_led_blinks_during_a_song() -> None:
    """The owner, 2026-12-22: play with a smooth change of colours; an LED may blink only in time with the music."""
    # A light and a dark half, and a grey corner: the window wanders over all of them.
    picture = Ground.from_dict(ground(lambda x, y: (70, 70, 70) if x < 14 and y < 8 else (160, 110, 60) if x < 16 else (0, 0, 40)))
    first = picture.frame(0)
    assert set(NO_HUE) < set(first)
    for at in range(1, int(ROUND_S)):
        assert changes(first, picture.frame(at))[0] == 0


def test_the_colours_flow_in_small_steps() -> None:
    """On 2026-12-22 the owner found the curtain restless: about 65 LEDs changed at once, 25 of them on or off,
    and then nothing for four seconds. Plasma looked smooth to them: many LEDs, each a little, several times a second."""
    picture = Ground.from_dict(ground(lambda x, y: (120, 3 * x, 0)))  # from red to gold, as soft as a blurred cover
    frame, moving, one_message = picture.frame(0), 0, 0
    for k in range(1, 600):
        following = picture.follow(frame, k * FRAME_S, FRAME_S)
        jumps, steps = changes(frame, following)
        assert jumps == 0 and max(steps, default=0) <= HUE_PER_S * FRAME_S
        one_message += len(steps) <= PIXELS_PER_MESSAGE  # the shortest upload there is: ten a second on "max"
        moving += bool(steps)
        frame = following
    assert moving > 0.9 * 600 and one_message > 0.9 * 600


def test_one_songs_colours_grow_out_of_the_others() -> None:
    old = Ground.from_dict(ground(halves)).frame(0)
    new = Ground.from_dict(ground(lambda x, y: (0, 90, 10) if y < 9 else (0, 20, 2)))
    frame, on_off = old, 0
    for k in range(1, 100):
        following = new.follow(frame, k * FRAME_S, FRAME_S)
        jumps, steps = changes(frame, following)
        assert jumps <= math.ceil(JUMPS_PER_S * FRAME_S) and max(steps, default=0) <= HUE_PER_S * FRAME_S
        frame, on_off = following, on_off + jumps
    assert on_off == changes(old, new.frame(0))[0] > 20  # every LED goes on or off once, and stays so
    assert changes(frame, new.frame(9.9))[0] == 0 and all(50 <= p <= 75 for p in lit(frame))


@pytest.mark.parametrize("new", [(0, 60, 120), (0, 120, 60)])
def test_between_two_songs_the_whole_curtain_turns_one_way(new: tuple[int, int, int]) -> None:
    """Gold to blue: with every LED on its own short way, the curtain was green and pink at once, and LEDs whose two
    ways were about equally long hung in the old gold."""
    old = Ground.from_dict(ground(lambda x, y: (120, 3 * x, 0))).frame(0)
    blue = (3, 3, 30)  # and dark: many LEDs go out
    song = Ground.from_dict(ground(lambda x, y: tuple(round(a + (b - a) * x / 31) for a, b in zip(new, blue, strict=True))))
    turn, frame = song.turn(old, 0.0), old
    leaving = [i for i, (a, b) in enumerate(zip(old, song.frame(0.0), strict=True)) if a != OFF and b == OFF]
    assert len(leaving) > JUMPS_PER_S / 2  # some have to wait until it is their turn to go out
    for k in range(1, 90):
        frame = song.follow(frame, k * FRAME_S, FRAME_S, turn)
        greens, pinks = sum(40 <= p <= 75 for p in frame), sum(140 <= p <= 175 for p in frame)
        assert not (greens > 20 and pinks > 20)
        if k == 20:
            assert all(frame[i] > 25 for i in leaving)  # those that wait have left the old gold with the others
        if k == 60:
            jumps, steps = changes(frame, song.frame(k * FRAME_S))
            assert jumps == 0 and sum(step > 12 for step in steps) <= 20  # six seconds later the new colours are there


def test_within_a_song_the_curtain_shows_no_colours_the_cover_does_not_have() -> None:
    picture = Ground.from_dict(ground(halves))  # red and blue: only purple lies between them
    frame = picture.frame(0)
    for k in range(1, 600):
        frame = picture.follow(frame, k * FRAME_S, FRAME_S)
        assert not {*range(20, 100)} & set(frame)


def test_after_a_pause_the_colours_catch_up_without_a_cut() -> None:
    picture = Ground.from_dict(ground(halves))
    jumps, steps = changes(picture.frame(0), picture.follow(picture.frame(0), 60.0, 60.0))
    assert jumps <= JUMPS_PER_S * LONGEST_S and max(steps, default=0) <= HUE_PER_S * LONGEST_S


def test_hues_take_the_short_way_round() -> None:
    red = Ground.from_dict(ground(lambda x, y: (120, 0, 0)))
    frame, seen = [p if p == OFF else 170 for p in red.frame(0)], set()
    for _ in range(40):
        frame = red.follow(frame, 0.0, FRAME_S)
        seen |= set(lit(frame))
    assert frame == red.frame(0)
    assert seen <= {*range(170, 181), *range(7)}  # up to the red at the end of the circle, not down through blue


def test_a_cover_of_one_colour_moves_too_and_keeps_its_colour() -> None:
    picture = Ground.from_dict(ground(lambda x, y: (90, 40, 0)))  # orange, 27 degrees
    frames = [picture.frame(at) for at in range(0, 60, 7)]
    assert all(changes(a, b)[1] for a, b in itertools.pairwise(frames))
    assert all(abs(p - 13) <= 7 for frame in frames for p in lit(frame))


def test_a_ground_is_an_action_like_any_other() -> None:
    raw = ground(halves)
    assert Ground.from_dict(raw).look() == {"type": "ground", **raw}
    assert validate_action(None, {"type": "ground", **raw})
    assert set(thumbnail(None, {"type": "ground", **raw})) > {OFF}
    with pytest.raises(ValueError, match="must be base64"):
        validate_action(None, {"type": "ground", **raw, "rgb": None})


async def test_the_preview_flows(hass: HomeAssistant) -> None:
    preview = await preview_action(hass, {"type": "ground", **ground(halves)}, 20)
    assert len(preview["frames"]) == 20 and preview["durations"] == [100] * 20 and preview["streamed"]
    assert preview["frames"][0] != preview["frames"][-1]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"width": 1}, "width must be a whole number from 2 to 64"),
        ({"height": True}, "height must be a whole number from 2 to 64"),
        ({"width": 31}, "has 1728 bytes, 31×18 needs 1674"),
        ({"rgb": "no base64!"}, "must be base64"),
        ({"rgb": None}, "must be base64"),
    ],
)
def test_a_ground_that_does_not_fit_is_refused_with_the_reason(change: dict, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        Ground.from_dict({**ground(halves), **change})
