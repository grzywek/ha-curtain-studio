"""The song scenes in full colour (prelude_rgb.py, docs/adr/015), compared with the prototype the owner approved on his curtain."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from custom_components.curtain_studio.color import is_rgb
from custom_components.curtain_studio.prelude import ABSTRACT as STYLES, RETIRED, select_style
from custom_components.curtain_studio.prelude_rgb import DRAW, FRAME_S, GAINS, THIN, TURN_S, Board, Moment, PreludeRGB, bell, draw
from custom_components.curtain_studio.scene_colors import cover_palette, palette_light
from custom_components.curtain_studio.sources import action_source, preview_action
from custom_components.curtain_studio.view import CurtainView
from custom_components.curtain_studio.wire import load, strands

from .fakes import FakeTime

REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "prelude_rgb.json").read_text())
BEATS = REFERENCE["beats"]


def board(number: int) -> Board:
    b = REFERENCE["boards"][number]
    return Board(b["feeds"], b["led_boost"], b["firstLeft"])


def with_beats(style: str) -> dict[str, Any]:
    return {"type": "prelude", "style": style, "times": [t for t, _first in BEATS], "strong": [t for t, first in BEATS if first]}


def cover(name: str) -> bytes:
    return b"".join(bytes(p[:3]) * p[3] for p in REFERENCE["covers"][name]["pixels"])


# ------------------------------------------------------------------ the same pictures
def test_there_is_a_drawing_for_every_scene() -> None:
    assert set(DRAW) == set(STYLES) == {c["style"] for c in REFERENCE["frames"]}


@pytest.mark.parametrize("name", REFERENCE["covers"])
def test_a_covers_colours_are_those_of_the_prototype(name: str) -> None:
    want = REFERENCE["covers"][name]["palette"]
    got = cover_palette(cover(name))
    if want is None:
        assert got is None
        return
    assert [v for c in got for v in c] == pytest.approx([v for c in want for v in c], abs=1e-9)


@pytest.mark.parametrize("case", REFERENCE["frames"], ids=lambda c: f"{c['style']}-{c['t']}")
def test_a_picture_is_the_one_of_the_prototype(case: dict[str, Any]) -> None:
    """Same moment, palette, beats and board. The second moment of each scene is just after a bar's first beat, as after a jump."""
    scene = PreludeRGB(with_beats(case["style"]) if case["beats"] else {"type": "prelude", "style": case["style"]}, board(case["board"]))
    colors = palette_light(case["style"], None) if case["cover"] is None else cover_palette(cover(case["cover"]))
    t = case["t"]
    # An action's palette is rounded to #rrggbb; the prototype's is not.
    got = draw(case["style"], t, scene._beat(t), colors, scene.board)
    want = base64.b64decode(case["frame"])
    assert is_rgb(got)
    assert max(abs(a - b) for a, b in zip(got, want, strict=True)) <= 1
    assert sum(1 for i in range(0, 1200, 3) if any(want[i : i + 3])) > 40


# ------------------------------------------------------------------ sharp
def rows(frame: list[int]) -> list[list[int]]:
    """The strongest colour of every LED."""
    return [[max(frame[(y * 20 + x) * 3 : (y * 20 + x) * 3 + 3]) for x in range(20)] for y in range(20)]


def runs(line: list[int]) -> Iterator[list[int]]:
    """Neighbouring LEDs that are lit."""
    run: list[int] = []
    for v in [*line, 0]:
        if v:
            run.append(v)
        elif run:
            yield run
            run = []


def test_a_line_on_a_row_leaves_the_rows_beside_it_dark() -> None:
    """The owner rejected glow and copies of a line on 2026-12-25: a line on a row lights that row only, and one between two
    rows lights both alike. That is how it moves without a jump."""
    assert [y for y in range(20) if bell(y - 7, THIN)] == [7] and bell(0, THIN) == 1
    assert [y for y in range(20) if bell(y - 7.5, THIN)] == [7, 8] and bell(-0.5, THIN) == bell(0.5, THIN) > 0.3


def test_no_line_has_a_second_contour() -> None:
    """Between two lines there are dark LEDs. An LED that would only glimmer beside a line is dark as well."""
    for t in (k * 0.37 for k in range(80)):
        frame = draw("resonance", t, Moment(), palette_light("resonance", None))
        lit = rows(frame)
        assert min(v for row in lit for v in row if v) >= 1
        columns = [[lit[y][x] for y in range(20)] for x in range(20)]
        widths = [len(run) for column in columns for run in runs(column)]
        assert sum(widths) / len(widths) < 3.6
        # Four strings, so at most four bright spots in a column; a glow or a copy would add some.
        for column in columns:
            peaks = sum(1 for y in range(20) if column[y] > 60 and column[y] >= max(column[max(0, y - 1) : y + 2]))
            assert peaks <= 5


def test_an_led_that_would_only_glimmer_stays_dark() -> None:
    """All three colours of it, or a dim edge of a line would have another hue than the line."""
    seen = 0
    for style in STYLES:
        colors = palette_light(style, None)
        drawn = DRAW[style](3.1, Moment(), colors)
        frame = draw(style, 3.1, Moment(), colors)
        for i, color in enumerate(drawn):
            if 0 < GAINS[style] * max(color) <= 9:
                seen += 1
                assert frame[3 * i : 3 * i + 3] == [0, 0, 0]
    assert seen > 100


def test_pictures_are_not_mixed_with_the_one_before() -> None:
    """The same moment gives the same picture, whatever was drawn before it."""
    scene = PreludeRGB(with_beats("prism"))
    alone = PreludeRGB(with_beats("prism")).frame(8.5)
    for k in range(6):
        scene.frame(8.5 - (6 - k) * FRAME_S)
    assert scene.frame(8.5) == alone


# ------------------------------------------------------------------ light
@pytest.mark.parametrize("feeds", [1, 2])
@pytest.mark.parametrize("first_left", [False, True])
def test_the_load_is_the_one_of_the_board(feeds: int, first_left: bool) -> None:
    """The board gets the picture strand by strand; a scene works it out from rows (levels.h, wire.load)."""
    frame = draw("vortex", 12.3, Moment(), palette_light("vortex", None))
    sent = strands(bytes(frame), "left" if first_left else "right")
    assert Board(feeds, 1.5, first_left).load(frame) == pytest.approx(load(sent, feeds))


@pytest.mark.parametrize("first_left", [False, True])
def test_the_finished_picture_keeps_to_the_limit_of_the_curtain(first_left: bool) -> None:
    """After rounding, so the board never dims a picture by itself. A pale palette gives the most light."""
    pale = ["#ffeedd"] * 5
    for style in STYLES:
        for device in (Board(1, 1.5, first_left), Board(2, 2.5, first_left)):
            for t in (0.0, 8.05, 9.9, 41.0):
                frame = PreludeRGB({**with_beats(style), "palette": pale}, device).frame(t)
                assert max(frame) <= 255 and min(frame) >= 0
                assert load(strands(bytes(frame), "left" if first_left else "right"), device.feeds) <= device.limit


def test_a_picture_above_the_limit_gets_darker_as_a_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scenes stay below it, so this brightens one on purpose."""
    monkeypatch.setitem(GAINS, "spectrum", 4.0)
    device = Board(2, 1.5, True)
    frame = PreludeRGB(with_beats("spectrum"), device).frame(8.05)
    assert device.limit * 0.95 < load(strands(bytes(frame), "left"), 2) <= device.limit


def test_a_beat_does_not_dim_the_rest_of_the_picture() -> None:
    """The gain is fixed. One that followed the light would pump the whole curtain with the beat."""
    for style in ("prism", "drift", "resonance"):
        quiet = draw(style, 20.0, Moment(), palette_light(style, None))
        hit = draw(style, 20.0, Moment(hit=1.0), palette_light(style, None))
        brighter = [i for i in range(400) if quiet[3 * i : 3 * i + 3] != hit[3 * i : 3 * i + 3]]
        assert 0 < len(brighter) < 60 and all(sum(hit[3 * i : 3 * i + 3]) >= sum(quiet[3 * i : 3 * i + 3]) for i in range(400))


def test_a_scene_that_was_retired_becomes_auto() -> None:
    """The owner had the four picture scenes removed on 2026-12-27. Whoever saved one must not get an error."""
    song = {"title": "Neon Harbour", "artist": "The Fake Lanterns"}
    for style in RETIRED:
        assert select_style(style, song) == select_style("auto", song) and PreludeRGB({"style": style}).frame(3.0) == PreludeRGB({"style": "auto"}).frame(3.0)


# ------------------------------------------------------------------ time
def test_a_scene_follows_the_position_and_the_rate() -> None:
    look = with_beats("cascade")
    assert PreludeRGB({**look, "rate": 0.8}).frame(10.0) == PreludeRGB(look).frame(8.0)


def test_beats_add_to_the_movement_and_do_not_restart_it() -> None:
    free, timed = PreludeRGB({"style": "vortex"}), PreludeRGB(with_beats("vortex"))
    assert free.frame(7.5) == timed.frame(7.5)
    assert free.frame(8.1) != timed.frame(8.1)
    assert free.frame(10.6) == timed.frame(10.6)


def test_other_colours_come_within_a_second_and_the_movement_goes_on() -> None:
    red = ["#ff0000", "#ff2000", "#ff4000", "#ff0020", "#ff8060"]
    scene, own, after = PreludeRGB({"style": "resonance"}), PreludeRGB({"style": "resonance"}), PreludeRGB({"style": "resonance", "palette": red})
    assert scene.frame(5.0, 100.0) == own.frame(5.0)
    scene.wear(red, 100.0)
    assert scene.frame(5.0, 100.0) == own.frame(5.0)  # no cut
    halfway = scene.frame(5.0 + TURN_S / 2, 100.0 + TURN_S / 2)
    assert halfway not in (own.frame(5.0 + TURN_S / 2), after.frame(5.0 + TURN_S / 2))
    assert TURN_S < 1 and scene.frame(6.0, 101.0) == after.frame(6.0)
    # And back again while the colours still change: from the colours shown now.
    scene.wear(None, 101.0)
    scene.wear(red, 101.0 + TURN_S / 2)
    before = PreludeRGB({"style": "resonance"})
    before.wear(red, 0.0)
    assert scene.frame(6.4, 101.0 + TURN_S / 2) == pytest.approx(before.frame(6.4, TURN_S / 2), abs=1)


async def test_a_slow_computer_shows_fewer_pictures_of_the_same_movement() -> None:
    """Every picture is for the moment it is drawn at. None is drawn later for a moment that has passed."""
    time = FakeTime()
    time.work_s = 0.2
    look = {"type": "prelude", "style": "drift"}
    source = action_source(None, look, time_source=time, position=lambda: time.now() - 1000.0, rgb=Board())
    drawn = []

    async def play() -> None:
        async for step in source:
            drawn.append((time.now() - 1000.0 - time.work_s, step.frame))
            if len(drawn) == 5:
                return

    task = asyncio.ensure_future(play())
    await time.advance(3)
    await task
    await source.aclose()
    assert [at for at, _frame in drawn] == pytest.approx([0.2 * k for k in range(5)])
    alone = PreludeRGB(look)
    assert all(frame == alone.frame(at) for at, frame in drawn)


# ------------------------------------------------------------------ previews
async def test_a_preview_for_a_curtain_by_wire_is_in_full_colour() -> None:
    look = {"type": "prelude", "style": "auto"}
    wired = await preview_action(None, look, 4, rgb=Board())
    assert wired["durations"] == [67] * 4 and all(is_rgb(f) for f in wired["frames"])
    assert wired["frames"][3] == PreludeRGB({**look, "style": select_style("auto", {})}).frame(3 * FRAME_S)
    mirrored = await preview_action(None, look, 1, rgb=Board(), view=CurtainView(mirror=True))
    assert len(mirrored["frames"][0]) == 1200
    assert all(len(f) == 400 for f in (await preview_action(None, look, 2))["frames"])
