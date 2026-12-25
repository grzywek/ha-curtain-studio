"""Instant song scenes, with and without a rhythm."""

import pytest

from custom_components.curtain_studio.const import OFF
from custom_components.curtain_studio.prelude import ABSTRACT, STYLES, Prelude, select_style
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE
from custom_components.curtain_studio.sources import action_source, validate_action


@pytest.mark.parametrize("style", STYLES)
def test_opening_moves_before_beats_then_adds_accents(style):
    scene = Prelude({"style": style})
    timed = Prelude({"style": style, "times": [2, 2.5, 3], "strong": [2]})
    assert scene.frame(0).count(OFF) < 340
    assert scene.frame(0) != scene.frame(1)
    assert scene.frame(1.9) == timed.frame(1.9)
    assert scene.frame(2) != timed.frame(2)
    assert scene.frame(6) == timed.frame(6)
    shown = timed.frame(0)
    for t in [*(k / 10 for k in range(1, 151)), 73, 0.1, 200]:
        current = timed.frame(t, shown)
        assert len(current) == 400
        assert all(0 <= c <= 180 or c in (253, 254, 255) for c in current)
        assert sum(a != b for a, b in zip(current, shown, strict=True)) <= PIXELS_PER_MESSAGE
        if style in ("butterfly", "prism", "kaleidoscope"):
            for y in range(0, 400, 20):
                assert current[y : y + 20] == current[y : y + 20][::-1]
        if style == "kaleidoscope":
            assert all(current[y * 20 + x] == current[x * 20 + y] for x in range(20) for y in range(x))
        shown = current


def test_choice_is_repeatable_and_rate_scales_marks():
    assert select_style("auto", {"title": "Song"}) == select_style("auto", {"title": "song "})
    assert {select_style("auto", {"title": str(i)}) for i in range(100)} == set(ABSTRACT)
    look = {"type": "prelude", "style": "highway", "times": [4]}
    assert Prelude({**look, "rate": 0.8}).frame(5) == Prelude(look).frame(4)
    for wrong in ({"style": "unknown"}, {"rate": 0}, {"times": ["1"]}, {"strong": [float("nan")]}):
        with pytest.raises(ValueError):
            validate_action(None, {**look, **wrong})


async def test_seek_reads_the_player_instead_of_counting_frames():
    look = {"type": "prelude", "style": "saturn"}
    t = 25
    source = action_source(None, look, position=lambda: t)
    try:
        first = await source.__anext__()
        assert first.frame == Prelude(look).frame(25)
        t = 4
        second = await source.__anext__()
        assert second.frame == Prelude(look).frame(4, first.frame)
    finally:
        await source.aclose()
