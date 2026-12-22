"""Another app's soft picture as colours that flow over the curtain (ground.py, docs/adr/010)."""

from __future__ import annotations

import base64
import math

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.const import OFF, WHITE
from custom_components.curtain_studio.ground import FRAME_S, HUE_PER_S, JUMPS_PER_S, LONGEST_S, ROUND_S, Ground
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
    frame = Ground.from_dict(ground(lambda x, y: (60, 30, 0))).frame(0)
    assert set(lit(frame)) == {15}  # orange, 30 degrees
    assert len(lit(frame)) > 350  # the lightest part of a picture is almost full


def test_a_darker_part_has_fewer_leds_lit() -> None:
    picture = Ground.from_dict(ground(lambda x, y: (120, 60, 0) if y < 9 else (24, 12, 0)))
    frame = picture.frame(0)
    top, bottom = lit(frame[: 8 * 20]), lit(frame[12 * 20 :])
    assert len(top) > 1.4 * len(bottom) > 0


def test_grey_is_white_and_sparse_and_black_stays_dark() -> None:
    grey = Ground.from_dict(ground(lambda x, y: (60, 60, 60))).frame(0)
    assert set(lit(grey)) == {WHITE} and 150 < len(lit(grey)) < 260
    assert lit(Ground.from_dict(ground(lambda x, y: (0, 0, 0))).frame(0)) == []


def changes(before: list[int], after: list[int]) -> tuple[int, list[int]]:
    """How many LEDs went on, off, white or coloured, and how far the hues of the others moved."""
    pairs = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    jumps = [p for p in pairs if {OFF, WHITE} & set(p)]
    return len(jumps), [abs((b - a + 90) % 180 - 90) for a, b in pairs if not {OFF, WHITE} & {a, b}]


def test_the_window_reaches_the_whole_picture_and_comes_back() -> None:
    picture = Ground.from_dict(ground(halves))
    reds = [sum(1 for p in picture.frame(at) if p < 5 or 175 < p <= 180) for at in range(int(ROUND_S))]
    assert min(reds) < 60 and max(reds) > 250
    # The same window a round later: the same LEDs are lit, only the hues sway on.
    assert [p == OFF for p in picture.frame(3)] == [p == OFF for p in picture.frame(3 + ROUND_S)]


def test_the_colours_flow_in_small_steps() -> None:
    """On 2026-12-22 the owner found the curtain restless: about 65 LEDs changed at once, 25 of them on or off,
    and then nothing for four seconds. Plasma looked smooth to him: many LEDs, each a little, several times a second."""
    picture = Ground.from_dict(ground(halves))
    frame, moving = picture.frame(0), 0
    for k in range(1, 600):
        following = picture.follow(frame, k * FRAME_S, FRAME_S)
        jumps, steps = changes(frame, following)
        assert jumps <= math.ceil(JUMPS_PER_S * FRAME_S) and max(steps, default=0) <= HUE_PER_S * FRAME_S
        assert jumps + len(steps) <= PIXELS_PER_MESSAGE  # the shortest upload there is: ten a second on "max"
        moving += bool(steps)
        frame = following
        behind, _ = changes(frame, picture.frame(k * FRAME_S))
        assert behind <= 40  # small steps leave no old colours standing
    assert moving > 0.9 * 600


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
    assert seen <= {*range(170, 181), 0}  # up to the red at the end of the circle, not down through blue


def test_an_even_colour_stands_still() -> None:
    """An LED goes on or off only where the picture gets lighter or darker over it: nothing twinkles."""
    picture = Ground.from_dict(ground(lambda x, y: (90, 40, 0)))
    assert all(picture.frame(at) == picture.frame(0) for at in range(0, 60, 7))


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
