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
    """In the timing of firmware/esphome (signal.h)."""
    assert round(1 / wired.seconds(bytes(1200))) == 30
    assert round(1 / wired.seconds(bytes([255]) * 1200)) == 9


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


def test_a_song_is_as_bright_as_it_can_be_without_being_dimmed() -> None:
    """A picture over the limit is dimmed as a whole, so the curtain would pulse with a bright cover."""
    far = bytes(900) + b"\x78" * 300
    pictures = [bytes([120]) * 1200, bytes([30]) * 1200, far]
    lit = wired.as_bright_as_fits(pictures, bytes)
    assert 0.97 * wired.DEVICE.most_load < max(map(wired.load, lit)) <= wired.DEVICE.most_load
    assert lit[0][0] / lit[1][0] == pytest.approx(4, rel=0.05)
    assert wired.load(far) > 2 * sum(far)


def test_a_dark_song_gets_no_level_over_255() -> None:
    [lit] = wired.as_bright_as_fits([bytes([9, 0, 0]) + bytes(1197)], bytes)
    assert lit[0] == 255


def test_the_distance_counts_along_the_strands_and_not_down_them() -> None:
    """The pictures come in rows. Read as strands, a bright right side looked like light spread over the curtain."""
    import tools.try_by_wire as by_wire  # noqa: PLC0415

    left = b"".join((b"\xff" * 15 + bytes(45)) for _ in range(20))  # the five strands on the left; strand 1 is on the right
    [far] = wired.as_bright_as_fits([left], by_wire.strands)
    [near] = wired.as_bright_as_fits([by_wire.mirrored(left)], by_wire.strands)
    assert far[0] < 0.5 * max(near)


def test_pictures_follow_each_other_as_fast_as_the_device_can_send_them() -> None:
    """2026-12-25: a song with a dark cover was made brighter, but its pictures still followed each other as fast as the darker ones."""
    grey = [(0.3, 0.5, 0.4)] * 400
    shown = wired.song(lambda _t: grey, moves.Rhythm([]), 0, 10, 150, bytes, bytes)
    gap = (shown[-1][0] - shown[0][0]) / (len(shown) - 1)
    longest = max(wired.on_the_way(picture) for _, picture in shown)
    assert longest < gap < longest + 0.005


def test_the_times_and_limits_of_a_device_are_those_of_the_firmware() -> None:
    zero, one = wired.Device().bits
    assert zero == pytest.approx(3.5e-6) and one == pytest.approx(12.0e-6, rel=0.01)
    assert wired.Device().top_level == pytest.approx(104, abs=0.5) and wired.Device().most_load == 68_000
    # The owner's curtain, 2026-12-25: shorter breaks, longer 0s and a second pair of wires
    zero, one = wired.Device(breaks=0.8, zero_power=3.5, max_current=800, feeds=2).bits
    assert zero == pytest.approx(4.3e-6) and one == pytest.approx(9.0e-6, rel=0.01)


def test_with_a_second_pair_of_wires_the_far_strands_may_be_brighter() -> None:
    far = bytes(900) + b"\x78" * 300
    assert wired.load(far) > 1.25 * wired.load(far, wired.Device(feeds=2)) > 1.5 * sum(far)
