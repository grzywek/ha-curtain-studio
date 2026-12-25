"""The movements tried out in time with a song (tools/beat_preview): on the beat, and within one Bluetooth message."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "tools" / "beat_preview"))
import moves  # noqa: E402
import wired  # noqa: E402

from custom_components.curtain_studio.const import OFF, WARM_WHITE, WHITE  # noqa: E402
from custom_components.curtain_studio.ground import FRAME_S, Ground  # noqa: E402
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE  # noqa: E402

BLUE = Ground(4, 4, bytes((20, 60, 200)) * 8 + bytes((190, 30, 90)) * 8)
CREAM = Ground(4, 4, bytes((230, 217, 185)) * 8 + bytes((120, 122, 118)) * 8)
SLOW = {"beats": [2 + 0.75 * i for i in range(33)], "bars": list(range(0, 33, 4))}
FAST = {"beats": [2 + 0.35 * i for i in range(65)], "bars": list(range(1, 65, 4))}


@pytest.mark.parametrize("name", ["steps", "waves", "sparks"])
@pytest.mark.parametrize("ground", [BLUE, CREAM], ids=["blue", "cream"])
@pytest.mark.parametrize("run", [SLOW, FAST], ids=["slow", "fast"])
def test_every_style_fits_the_curtain_and_moves_every_cover(name: str, ground: Ground, run: dict) -> None:
    rhythm = moves.Rhythm([run])
    shown = list(moves.play(getattr(moves.Moves(ground, rhythm), name), rhythm, 0, 24))
    times = [t for t, _frame, _late in shown]
    assert all(b - a > FRAME_S - 1e-6 for a, b in itertools.pairwise(times))
    assert {t for t in run["beats"] if t < 24} <= set(times)  # a picture lands on every beat
    changed = [sum(p != q for p, q in zip(a, b, strict=True)) for (_, a, _), (_, b, _) in itertools.pairwise(shown)]
    assert 0 < max(changed) <= PIXELS_PER_MESSAGE
    assert not any(late for _t, _frame, late in shown)


def test_without_beats_the_colours_flow_as_they_do_today() -> None:
    styles = moves.Moves(BLUE, moves.Rhythm([SLOW]))
    for style in (styles.steps, styles.waves, styles.sparks):
        assert style(1.0) == BLUE.frame(1.0) and style(60.0) == BLUE.frame(60.0)


def test_a_fast_song_steps_on_every_second_beat_with_the_one_among_them() -> None:
    """At 171 beats a minute, a step a beat would be more than the curtain and the eye can follow."""
    rhythm = moves.Rhythm([FAST])
    steps = [rhythm.step(t + 0.01) for t in FAST["beats"][1:9]]
    assert [s.gone < 0.1 for s in steps] == [True, False] * 4
    assert [s.first for s in steps[::2]] == [True, False, True, False]


def test_a_wave_and_a_spark_stand_out_from_the_cover() -> None:
    assert moves._lighter(115) == 93 and moves._lighter(15) == moves._lighter(38) == 30  # blue to cyan; warm hues to yellow, not to lime
    styles = moves.Moves(BLUE, moves.Rhythm([SLOW]))
    i = BLUE.still().index(OFF)
    assert styles._struck(i, OFF) != OFF
    assert (styles._struck(0, 115), styles._struck(0, 15), styles._struck(0, WHITE)) == (WHITE, WARM_WHITE, WARM_WHITE)


def test_a_picture_by_wire_takes_as_long_as_its_bits() -> None:
    """The numbers of the WLED issue for this curtain: 25 dark pictures a second, 11 all white ones."""
    assert round(1 / wired.seconds(bytes(1200))) == 25
    assert round(1 / wired.seconds(bytes([255]) * 1200)) == 10


@pytest.mark.parametrize("name", ["flow", "steps", "waves", "sparks"])
@pytest.mark.parametrize("ground", [BLUE, CREAM], ids=["blue", "cream"])
@pytest.mark.parametrize("run", [SLOW, FAST], ids=["slow", "fast"])
def test_by_wire_a_picture_starts_when_the_one_before_is_out(name: str, ground: Ground, run: dict) -> None:
    rhythm = moves.Rhythm([run])
    shown = list(wired.play(getattr(wired.Wired(ground, rhythm), name), rhythm, 0, 12))
    assert all(b - a >= wired.seconds(picture) for (a, _), (b, picture) in itertools.pairwise(shown))
    assert {t for t in run["beats"] if t < 12} <= {t for t, _picture in shown}
    assert all(len(picture) == 1200 and max(picture) <= wired.TOP for _t, picture in shown)
    assert any(a != b for (_, a), (_, b) in itertools.pairwise(shown))


def test_by_wire_a_spark_fades_and_the_cover_keeps_its_pale_colours() -> None:
    lights = wired.Wired(CREAM, moves.Rhythm([SLOW]))
    beat = SLOW["beats"][4]
    ahead = [sum(sum(c) for c in lights.sparks(beat + s)) - sum(sum(c) for c in lights.flow(beat + s)) for s in (0.0, 0.2, 0.4)]
    assert ahead[0] > 1.5 * ahead[1] > 2 * ahead[2] > 0
    r, g, b = lights.flow(1.0)[0]
    assert r > g > b > 0.5 * r  # cream, which over Bluetooth needs LEDs of two whites next to each other
