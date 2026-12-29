"""Which commands a slow lamp gets for a song's light (lamp_plan.py)."""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from itertools import pairwise

import pytest

from custom_components.curtain_studio.lamp_plan import Level, Step, joined, level, levels, light, plan
from custom_components.curtain_studio.lights_file import read

from .lamp_fakes import lights_file

FPS = 30


def curve(at: Callable[[float], float | Level], seconds: float) -> list[Level]:
    values = [at(n / FPS) for n in range(round(seconds * FPS))]
    return [v if isinstance(v, tuple) else (v, v, v) for v in values]


def shown(steps: list[Step], t: float) -> Level:
    """What a lamp shows at second `t` if it got every command in time."""
    now = steps[0].to
    for i, step in enumerate(steps):
        if step.t > t:
            break
        until = steps[i + 1].t if i + 1 < len(steps) else math.inf
        share = 1.0 if step.seconds <= 0 else min(1.0, (min(t, until) - step.t) / step.seconds)
        now = tuple(a + (b - a) * share for a, b in zip(now, step.to, strict=True))
    return now


def pulse(t: float) -> float:
    """120 beats a minute, each falling away."""
    return 0.3 + 0.7 * math.exp(-(t % 0.5) / 0.1)


def test_light_that_stands_still_needs_one_command() -> None:
    assert plan(curve(lambda t: (0.5, 0.2, 0.0), 60), FPS) == [Step(0.0, 0.0, (0.5, 0.2, 0.0), True)]


def test_every_beat_gets_its_command_in_time() -> None:
    steps = plan(curve(pulse, 20), FPS)
    peaks = [step for step in steps[1:] if step.jump]
    assert len(peaks) == 38, "the lamp is still at its full light from the first beat when the second one comes"
    for beat, step in enumerate(peaks, 2):
        assert step.t == pytest.approx(beat * 0.5, abs=1 / FPS), "the light rises between the moment before the beat and the beat"
        assert step.seconds == 0 and max(step.to) == 1.0
    for step in steps[1:]:
        assert step.jump or step.seconds >= 0.1, "a beat that fades must not end like a strobe"
    assert min(max(shown(steps, n * 0.5 + 0.45)) for n in range(1, 39)) < 0.5, "the lamp gets darker between the beats"


@pytest.mark.parametrize("budget", [1, 2, 4, 10])
def test_two_commands_are_never_closer_than_the_lamp_allows(budget: float) -> None:
    rng = random.Random(3)
    now = [0.5]

    def wild(t: float) -> Level:
        now[0] = min(1.0, max(0.0, now[0] + rng.uniform(-0.15, 0.15)))
        return now[0], pulse(t), float(int(t * 7) % 2)

    steps = plan(curve(wild, 120), FPS, gap=1 / budget)
    assert len(steps) > 60
    assert min(b.t - a.t for a, b in pairwise(steps)) >= 1 / budget - 1e-6


def test_the_beat_goes_before_other_changes() -> None:
    """Something flares up a tenth of a second before each beat. The lamp has time for one of them."""

    def busy(t: float) -> Level:
        return 0.6 if t % 1 > 0.89 else 0.0, 0.5 if t % 1 < 0.4 else 0.0, 0.0

    beats = [float(n) for n in range(10)]
    steps = plan(curve(busy, 10), FPS, beats=beats)
    hits = [step for step in steps if step.jump and step.to[1] == 0.5]
    assert [round(step.t) for step in hits] == list(range(10))
    assert not any(step.to[0] > 0.1 for step in steps if step.t < 9.4), "nor does the lamp glide towards what was left out"


def test_a_flash_is_switched_on_and_off_without_a_glide() -> None:
    steps = plan(curve(lambda t: float(t >= 2 and t % 1 < 0.1), 6), FPS)
    assert [(step.seconds, max(step.to)) for step in steps] == [(0.0, 0.0), *[(0.0, 1.0), (0.0, 0.0)] * 4]
    on, off = steps[1], steps[2]
    assert on.t == pytest.approx(2.0, abs=1 / FPS) and off.t - on.t == pytest.approx(0.25)


def test_the_lamp_gets_dark_at_once_when_the_light_goes_out() -> None:
    steps = plan(curve(lambda t: 0.0 if 5 <= t < 6 else 0.8, 10), FPS)
    assert [(round(step.t), step.seconds, max(step.to)) for step in steps] == [(0, 0.0, 0.8), (5, 0.0, 0.0), (6, 0.0, 0.8)]


def test_no_lamp_flashes_more_than_three_times_a_second() -> None:
    """Also one that could: WCAG 2.3.1, docs/adr/005."""
    strobe = curve(lambda t: float(int(t * 16) % 2 == 0), 10)

    def rises(flashes: float) -> list[float]:
        return [b.t for a, b in pairwise(plan(strobe, FPS, gap=0.05, flashes=flashes)) if max(b.to) > max(a.to) + 0.1]

    assert len(rises(3)) > 15
    assert min(b - a for a, b in pairwise(rises(3))) >= 1 / 3 - 1e-6
    assert len(rises(8)) > 2 * len(rises(3))


def test_a_slow_change_takes_few_long_glides_and_stays_close() -> None:
    slow = curve(lambda t: (0.5 + 0.3 * math.sin(t / 3), 0.3, 0.2), 60)
    steps = plan(slow, FPS)
    assert len(steps) <= 25
    assert max(abs(shown(steps, n / FPS)[0] - c[0]) for n, c in enumerate(slow)) < 0.07


def test_a_calm_lamp_with_little_light_follows_as_closely() -> None:
    """What is a small change depends on the light that the lamp has in the mode."""
    slow = curve(lambda t: (0.10 + 0.06 * math.sin(t / 3), 0.0, 0.0), 60)
    steps = plan(slow, FPS, top=0.2)
    assert max(abs(shown(steps, n / FPS)[0] - c[0]) for n, c in enumerate(slow)) < 0.014


def test_a_swell_reaches_the_light_with_the_file() -> None:
    steps = plan(curve(lambda t: min(1.0, max(0.0, (t - 3) / 0.3)), 10), FPS)
    assert steps[1:] == [Step(pytest.approx(3.0, abs=0.04), pytest.approx(0.3, abs=0.05), pytest.approx((1.0,) * 3), True)]


def test_a_lamp_that_joins_in_the_middle_of_a_glide_goes_on_with_it() -> None:
    steps = [Step(0.0, 0.0, (0.0,) * 3, True), Step(1.0, 4.0, (1.0,) * 3)]
    first, rest = joined(steps, (0.5,) * 3, 3.0, 0.25, 0.3)
    assert first == Step(3.0, 0.3, (0.5,) * 3)
    assert rest == Step(3.3, pytest.approx(1.7), (1.0,) * 3)
    first, rest = joined(steps, (0.9,) * 3, 9.0, 0.25, 0.3)
    assert (first, rest) == (Step(9.0, 0.3, (1.0,) * 3), None)


def test_levels_turn_light_into_the_lamps_brightness() -> None:
    assert light(level(0.3)) == pytest.approx(0.3)
    assert level(0.12) == pytest.approx(0.308, abs=0.001), "12 % of its light is a third of its brightness setting"
    lights = [{"id": "shelf", "kind": "strip", "cells": 2}, {"id": "sofa", "kind": "spot", "cells": 1}]
    file = read(lights_file(lights, lambda name, cell, _t: (255 if name == "sofa" or cell else 0, 0, 0), duration=1.0))
    normal = file.modes["normal"]
    assert levels(normal, file.by_id["sofa"], 0.12)[0] == pytest.approx((level(0.12), 0, 0))
    assert levels(normal, file.by_id["shelf"], 0.12)[7] == pytest.approx((level(0.06), 0, 0)), "a lamp with one colour gets the mean of the strip"
    assert levels(normal, None, 0.12) == [(0.0, 0.0, 0.0)]


def test_a_song_of_fifteen_minutes_is_planned_quickly() -> None:
    """Pure Python in a thread holds up Home Assistant's other work, so it must stay short."""
    import time

    rng = random.Random(1)
    long = curve(lambda t: (rng.random(), pulse(t), rng.random()), 900)
    begun = time.perf_counter()
    plan(long, FPS)
    assert time.perf_counter() - begun < 4
