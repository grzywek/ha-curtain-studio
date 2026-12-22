"""Another app's soft picture as curtain pictures (ground.py, docs/adr/010)."""

from __future__ import annotations

import base64

import pytest

from custom_components.curtain_studio.const import OFF, PIXELS, WHITE
from custom_components.curtain_studio.ground import STEPS, Ground, drift
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE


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


def test_the_drift_reaches_the_whole_picture_and_comes_back() -> None:
    picture = Ground.from_dict(ground(halves))
    reds = [sum(1 for p in picture.frame(step) if p < 5 or 175 < p <= 180) for step in range(STEPS)]
    assert min(reds) < 60 and max(reds) > 250
    start, round_later = picture.frame(0), picture.frame(STEPS)
    moved = sum(a != b for a, b in zip(start, round_later, strict=True))
    assert moved < 0.6 * PIXELS  # the same window; only the scatter has moved on


def test_each_step_fits_one_pixel_message_and_changes_something() -> None:
    frames = drift(Ground.from_dict(ground(halves)), 60)
    changes = [sum(a != b for a, b in zip(x, y, strict=True)) for x, y in zip(frames, frames[1:], strict=False)]
    assert max(changes) <= PIXELS_PER_MESSAGE
    assert min(changes) > 0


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
