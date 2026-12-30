"""The two rules for the lamps in party: standing light pulses with the beat, and light leaves the curtain along the strips (docs/adr/036).

What they do in a whole song is in tests/test_darkness.py."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio.choreography import FPS, PICTURE_BYTES
from custom_components.curtain_studio.party import Beats, Run, level, part_colours, pulse_beats, run_of, wave

BEATS = [n * 0.5 for n in range(40)]


def test_light_is_brightest_on_the_beat_and_falls_until_the_next_one() -> None:
    values = [level(n / 30, 0.5, True, 0.15) for n in range(15)]
    assert values[0] == 1 and values == sorted(values, reverse=True) and values[-1] == pytest.approx(0.15)
    assert level(0, 0.5, False, 0.15) == pytest.approx(0.7), "a beat that begins no bar is weaker"
    assert level(1.35, 8.0, True, 0.15) == 1, "where the beats stop, the light comes back"


def test_a_fast_song_pulses_on_every_second_beat() -> None:
    """At most three times a second (WCAG 2.3.1)."""
    assert pulse_beats([n * 0.3 for n in range(6)]) == [0, 0.6, 1.2]
    assert pulse_beats(BEATS) == BEATS


def test_the_place_between_two_beats() -> None:
    beats = Beats([1.0, 1.5, 2.0, 9.0], [1.0, 9.0])
    assert beats.at(1.6) == (1, pytest.approx(0.1), 0.5)
    assert [beats.starts_bar(k) for k in range(4)] == [True, False, False, True]
    assert beats.at(5.2)[0] > 1000 and beats.at(5.2)[1:] == (pytest.approx(0.2), 1.0), "one a second while nobody knows"
    k, since, gap = Beats([], []).at(7.25)
    assert (k, since, gap) == (7, pytest.approx(0.25), 1.0)


@pytest.mark.parametrize("tail", [0.8, 0.35])
def test_a_wave_shoots_out_on_the_beat_and_is_gone_at_its_end(tail: float) -> None:
    def light(way: float) -> float:
        return sum(wave((cell + 0.5) / 20, way, tail) for cell in range(20))

    assert light(0) > 1 and light(0.999) < 0.1
    assert max(light(n / 20) for n in range(20)) == max(light(n / 20) for n in range(6)), "brightest in the first quarter of the beat"
    heads = [max(range(20), key=lambda cell, way=n / 20: wave((cell + 0.5) / 20, way, tail)) for n in range(12)]
    assert heads == sorted(heads)


def test_how_a_strip_lies_to_the_curtain() -> None:
    assert run_of((0, 2.1), (0, 0)) == Run(False, 0)
    assert run_of((3.1, 1.0), (0.4, 1)) == Run(True, 1), "its last cell is the nearer one"
    assert run_of((3.2, 3.2), (0, 1)) == Run(False, 0)


def test_the_colours_of_a_side_of_the_curtain() -> None:
    picture = bytes([200, 0, 0] * 6 + [200, 160, 0] * 4 + [0, 0, 200] * 10) * 20
    pictures = picture * (4 * FPS)
    assert len(picture) == PICTURE_BYTES
    main, other = part_colours(pictures, 0, 4, 0.0)
    assert main == (1, 0, 0) and other == pytest.approx((1, 0, 0), abs=0.01), "a yellow of one column of seven is too little"
    assert part_colours(pictures, 0, 4, 1.0) == ((0, 0, 1), (0, 0, 1))
    main, other = part_colours(pictures, 0, 4, 0.4)
    assert main == pytest.approx((1, 0.8, 0), abs=0.05) and other == (0, 0, 1), "the one that stands against it"
    assert part_colours(bytes(len(pictures)), 0, 4, 0.0) is None
    dark_left = (bytes(30) + bytes([0, 90, 0] * 10)) * 20 * (4 * FPS)
    assert part_colours(dark_left, 0, 4, 0.0)[0] == (0, 1, 0), "a dark side takes the colour of the whole curtain"
