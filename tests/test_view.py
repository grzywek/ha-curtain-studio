"""Where a picture lands on the curtain: visible area, size, position and mirroring (docs/adr/009).

The owner's home curtain hangs in a window. From the road only part of it shows, and everything reads
mirrored, because the curtain faces into the room. `to_curtain` is the one rule that turns what a source
draws into what the LEDs get."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio.view import (
    CurtainView,
    audience_view,
    merge_place,
    resample,
    to_curtain,
    validate_place,
)

OFF = 254
RED = 0
BLUE = 120


def frame_from(points: dict[tuple[int, int], int], *, width: int = 20, height: int = 20) -> list[int]:
    frame = [OFF] * (width * height)
    for (x, y), color in points.items():
        frame[y * width + x] = color
    return frame


def lit(frame: list[int], width: int = 20) -> set[tuple[int, int]]:
    return {(i % width, i // width) for i, c in enumerate(frame) if c != OFF}


def inside(view: CurtainView) -> set[tuple[int, int]]:
    return {(x, y) for x in range(view.x, view.x + view.width) for y in range(view.y, view.y + view.height)}


WINDOW = CurtainView(x=3, y=5, width=15, height=15)


def test_a_curtain_without_area_or_mirror_gets_every_frame_unchanged() -> None:
    frame = [(i * 7) % 181 for i in range(400)]
    assert to_curtain(frame, "loop_left", CurtainView()) == (frame, "loop_left")


def test_mirror_reverses_each_row_so_text_reads_right_from_the_road() -> None:
    view = CurtainView(mirror=True)
    frame, movement = to_curtain(frame_from({(0, 0): RED, (5, 7): BLUE}), "still", view)
    assert lit(frame) == {(19, 0), (14, 7)}
    assert movement == "still"
    # The stage's view from the road turns it back.
    assert audience_view(frame, view) == frame_from({(0, 0): RED, (5, 7): BLUE})


@pytest.mark.parametrize(
    ("movement", "expected"),
    [("left", "right"), ("loop_left", "loop_right"), ("right", "left"), ("loop_right", "loop_left"), ("up", "up"), ("blink", "blink")],
)
def test_mirror_swaps_the_curtains_own_left_and_right_movements(movement: str, expected: str) -> None:
    """Loop left moves the LEDs leftwards; seen from behind that is rightwards, so scrolling text would run backwards."""
    assert to_curtain(frame_from({}), movement, CurtainView(mirror=True))[1] == expected


def test_upside_down_reverses_the_rows_and_swaps_up_and_down() -> None:
    view = CurtainView(flip_vertical=True)
    frame, movement = to_curtain(frame_from({(2, 0): RED}), "loop_up", view)
    assert lit(frame) == {(2, 19)}
    assert movement == "loop_down"
    assert to_curtain(frame_from({}), "left", view)[1] == "left"


def test_pixels_outside_the_visible_area_stay_off() -> None:
    whole = [RED] * 400
    frame, _ = to_curtain(whole, "still", WINDOW, {"size": "original"})
    assert lit(frame) == inside(WINDOW)


def test_fit_shrinks_a_full_picture_to_fill_the_area() -> None:
    frame, _ = to_curtain([RED] * 400, "still", WINDOW)
    assert lit(frame) == inside(WINDOW)


def test_fit_keeps_a_square_picture_square_in_a_wide_area() -> None:
    wide = CurtainView(x=2, y=4, width=16, height=12)
    frame, _ = to_curtain([RED] * 400, "still", wide)
    # 12×12, centred in the 16 columns.
    assert lit(frame) == {(x, y) for x in range(4, 16) for y in range(4, 16)}


@pytest.mark.parametrize("side", range(10, 20))
def test_shrinking_keeps_every_one_pixel_line(side: int) -> None:
    """Pixel art is drawn with one-pixel lines; plain nearest-neighbour sampling drops every fourth one at 20→15."""
    for column in range(20):
        vertical = frame_from({(column, y): BLUE for y in range(20)})
        horizontal = frame_from({(x, column): BLUE for x in range(20)})
        assert lit(resample(vertical, 20, 20, side, side), side), column
        assert lit(resample(horizontal, 20, 20, side, side), side), column


@pytest.mark.parametrize("side", range(10, 20))
def test_shrinking_down_to_half_size_keeps_every_single_pixel(side: int) -> None:
    """A star's sparkle is a single pixel; none may vanish in any area from 10×10 up. An earlier version split
    each pixel's weight over the new pixels it overlapped, and lost up to 216 of the 400 at 11×11."""
    lost = [
        (x, y) for x in range(20) for y in range(20) if not lit(resample(frame_from({(x, y): RED}), 20, 20, side, side), side)
    ]
    assert lost == []


def test_growing_a_small_picture_leaves_no_holes() -> None:
    assert resample([RED] * 25, 5, 5, 12, 12) == [RED] * 144


def test_shrinking_keeps_the_colours_as_they_are() -> None:
    """Colour bytes are hues: averaging two of them would invent a third colour."""
    half = frame_from({(x, y): (RED if x < 10 else BLUE) for x in range(20) for y in range(20)})
    assert set(resample(half, 20, 20, 15, 15)) == {RED, BLUE}


def test_resampling_to_the_same_size_changes_nothing() -> None:
    frame = [(i * 3) % 181 for i in range(225)]
    assert resample(frame, 15, 15, 15, 15) == frame


def test_original_size_keeps_pixels_one_to_one_and_centres_them_in_the_area() -> None:
    frame, _ = to_curtain(frame_from({(10, 10): RED, (0, 0): BLUE}), "still", WINDOW, {"size": "original"})
    # The 20×20 picture is centred on the 15×15 area: it moves by (3 + (15 - 20) // 2, 5 + (15 - 20) // 2) = (0, 2),
    # and the corner pixel falls outside the area.
    assert lit(frame) == {(10, 12)}


def test_a_position_moves_the_picture_and_the_area_crops_it() -> None:
    frame, _ = to_curtain(frame_from({(6, 5): RED, (1, 1): BLUE}), "still", WINDOW, {"size": "original", "x": -3, "y": 0})
    assert lit(frame) == {(3, 5)}


def test_a_custom_size_and_position_put_a_small_picture_in_a_corner() -> None:
    frame, _ = to_curtain([RED] * 400, "still", WINDOW, {"size": 5, "x": 13, "y": 15})
    assert lit(frame) == {(x, y) for x in range(13, 18) for y in range(15, 20)}


def test_a_picture_drawn_at_the_area_size_is_placed_as_it_is() -> None:
    """Text renders straight at the area's size; it is not shrunk a second time."""
    small = frame_from({(0, 0): RED, (14, 14): BLUE}, width=15, height=15)
    frame, _ = to_curtain(small, "still", WINDOW, size=(15, 15))
    assert lit(frame) == {(3, 5), (17, 19)}


def test_the_area_and_mirror_combine() -> None:
    view = CurtainView(x=3, y=5, width=15, height=15, mirror=True)
    frame, _ = to_curtain(frame_from({(3, 5): RED}), "still", view, {"size": "original", "x": 0, "y": 0})
    # Placed at (3, 5) as seen from the road, which is column 19 - 3 = 16 on the LEDs.
    assert lit(frame) == {(16, 5)}
    assert lit(audience_view(frame, view)) == {(3, 5)}


def test_an_item_can_stay_unmirrored_on_a_mirrored_curtain() -> None:
    """mirror: false on one item reads right from the room; it stays inside the visible area."""
    view = CurtainView(x=0, y=0, width=10, height=20, mirror=True)
    place = {"size": "original", "x": 0, "y": 0}
    mirrored, movement = to_curtain(frame_from({(2, 3): RED}), "loop_left", view, place)
    assert lit(mirrored) == {(17, 3)} and movement == "loop_right"
    plain, movement = to_curtain(frame_from({(2, 3): RED}), "loop_left", view, {**place, "mirror": False})
    # Mirrored inside the area (column 7 as seen from the road), then the whole curtain: column 12 on the LEDs,
    # which is the area's column 2 from the room.
    assert lit(plain) == {(12, 3)} and movement == "loop_left"


def test_an_item_can_be_mirrored_on_a_curtain_that_is_not() -> None:
    view = CurtainView()
    frame, movement = to_curtain(frame_from({(2, 3): RED}), "left", view, {"mirror": True})
    assert lit(frame) == {(17, 3)} and movement == "right"


def test_the_canvas_a_text_renders_on_follows_the_size() -> None:
    assert WINDOW.canvas(None) == (15, 15)
    assert WINDOW.canvas({"size": "original"}) == (20, 20)
    assert WINDOW.canvas({"size": 8}) == (8, 8)
    assert CurtainView(size="original").canvas(None) == (20, 20)


def test_a_view_outside_the_curtain_is_refused() -> None:
    for bad in (
        {"x": 10, "width": 15},
        {"y": -1},
        {"width": 2},
        {"size": "stretch"},
        {"mirror": "yes"},
        {"x": 1.5},
    ):
        with pytest.raises(ValueError):
            CurtainView.from_dict(bad)
    assert CurtainView.from_dict({"x": 3, "y": 5, "width": 15, "height": 15, "mirror": True}) == CurtainView(
        x=3, y=5, width=15, height=15, mirror=True
    )
    saved = CurtainView(x=1, width=19, flip_vertical=True, size="original")
    assert CurtainView.from_dict(saved.as_dict()) == saved


def test_a_placement_is_checked_and_empty_fields_mean_the_curtains_setting() -> None:
    assert validate_place(None) is None
    assert validate_place({}) is None
    assert validate_place({"size": None, "x": None, "mirror": None}) is None
    assert validate_place({"size": "fit", "x": -3, "y": 4, "mirror": False}) == {"size": "fit", "x": -3, "y": 4, "mirror": False}
    assert validate_place({"size": 20}) == {"size": 20}
    for bad in ({"size": 2}, {"size": 21}, {"size": "huge"}, {"x": 20}, {"y": -20}, {"mirror": 1}, {"zoom": 2}, "fit"):
        with pytest.raises(ValueError):
            validate_place(bad)


def test_a_playlist_steps_placement_wins_over_the_items_own() -> None:
    assert merge_place({"size": "original", "x": 0, "y": 0}, {"size": 8}) == {"size": 8, "x": 0, "y": 0}
    assert merge_place({"mirror": True}, None) == {"mirror": True}
    assert merge_place(None, None) is None
