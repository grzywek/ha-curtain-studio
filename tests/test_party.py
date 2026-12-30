"""Who shows the beat in party, and how (docs/adr/038).

What they do in a whole song is in tests/test_darkness.py."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio.party import BREATHES, Beats, Role, Run, level, pulse_beats, roles, run_of, spread

BEATS = [n * 0.5 for n in range(40)]


def test_light_is_brightest_on_the_beat_and_falls_until_the_next_one() -> None:
    values = [level(n / 30, 0.5, True, 0.15) for n in range(15)]
    assert values[0] == 1 and values == sorted(values, reverse=True) and values[-1] == pytest.approx(0.15)
    assert level(0, 0.5, False, 0.15) == pytest.approx(0.8), "a beat that begins no bar is weaker"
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


def test_how_a_strip_lies_to_the_curtain() -> None:
    assert run_of((0, 2.1), (0, 0)) == Run(False, 0)
    assert run_of((3.1, 1.0), (0.4, 1)) == Run(True, 1), "its last cell is the nearer one"
    assert run_of((3.2, 3.2), (0, 1)) == Run(False, 0)


def test_the_room_opens_from_the_curtain() -> None:
    assert spread(0.1, 0.2, False) > 0.9 and spread(0.9, 0.2, False) == 0 and spread(0.9, 0.2, True) > 0.9
    assert spread(0.95, 1.0, False) == 1


def pulse(depth: float, rate: float) -> list[float]:
    """20 seconds of light that falls by `depth` within each beat."""
    return [100 * (1 - depth * (n / rate % 0.5) / 0.5) for n in range(int(20 * rate))]


def test_who_shows_the_beat_already_goes_on_and_the_other_breathes() -> None:
    beats, still, beating = Beats(BEATS, BEATS[::4]), pulse(0, 30), pulse(0.9, 30)
    parts = [(0, 4, "A", True), (4, 8, "B", True), (8, 12, "A", True), (12, 16, "C", True), (16, 20, "D", False)]
    by_lamps = roles(parts, still, 30, beating, 30, beats, 0.5, "C")
    assert [(r.curtain, r.lamps) for r in by_lamps[:3]] == [(BREATHES, 1.0)] * 3
    assert by_lamps[3].curtain == by_lamps[3].lamps < 0.5, "both in the strongest part"
    assert by_lamps[4] == Role(16, 20, BREATHES, BREATHES)
    by_curtain = roles(parts, beating, 30, still, 30, beats, 0.5, "C")
    assert [(r.curtain, r.lamps) for r in by_curtain[:3]] == [(1.0, BREATHES)] * 3
    in_turn = roles(parts, still, 30, still, 30, beats, 0.5, "C")
    assert in_turn[0].curtain < 0.5 < in_turn[0].lamps and in_turn[1].lamps < 0.5 < in_turn[1].curtain
    assert (in_turn[2].curtain, in_turn[2].lamps) == (in_turn[0].curtain, in_turn[0].lamps), "the same part, the same role"
