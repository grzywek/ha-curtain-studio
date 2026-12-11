"""Beat grid and sections from Music Assistant's BPM and 1800-bin energy curve (docs/adr/002).

The curves are synthetic: a beat train with stronger downbeats inside quiet and
loud sections, plus noise, averaged into 1800 RMS bins the way Music Assistant
stores `rms_energy`. The truth is known, so the fit can be measured.
"""

from __future__ import annotations

import math
import random
import time

import pytest

from custom_components.curtain_studio.analysis import (
    AnalysisError,
    analyse_music_assistant,
    beat_times,
    downsample,
    fit_beat_grid,
)

BINS = 1800


def synth_energy(
    bpm: float,
    phase: float,
    duration: float,
    *,
    sections: list[tuple[float, float]] | None = None,
    downbeat_every: int = 4,
    noise: float = 0.05,
    seed: int = 7,
) -> list[float]:
    """RMS per bin of an amplitude envelope sampled every millisecond.

    sections: (start second, level) pairs; level scales the whole signal.
    """
    rng = random.Random(seed)
    sections = sections or [(0.0, 1.0)]
    period = 60.0 / bpm
    step = 0.001
    samples = int(duration / step)
    amp = [0.0] * samples
    t = phase
    k = 0
    while t < duration:
        strength = 1.0 if k % downbeat_every == 0 else 0.6
        start = int(t / step)
        for i in range(start, min(samples, start + 400)):
            amp[i] += strength * math.exp(-((i - start) * step) / 0.06)
        t += period
        k += 1
    level_at = []
    j = 0
    for i in range(samples):
        while j + 1 < len(sections) and i * step >= sections[j + 1][0]:
            j += 1
        level_at.append(sections[j][1])
    out = []
    for b in range(BINS):
        # Exact bin edges: an integer number of samples per bin would shrink the
        # time scale (199.8 s instead of 200 s), and the fit would follow it.
        lo, hi = round(b * samples / BINS), round((b + 1) * samples / BINS)
        acc = 0.0
        for i in range(lo, hi):
            a = level_at[i] * (0.35 + amp[i]) + rng.gauss(0, noise)
            acc += a * a
        out.append(math.sqrt(acc / (hi - lo)))
    peak = max(out)
    return [v / peak for v in out]


def circular_error(a: float, b: float, period: float) -> float:
    d = (a - b) % period
    return min(d, period - d)


@pytest.mark.parametrize(
    ("bpm", "phase", "duration"),
    [(120.0, 0.23, 200.0), (92.0, 0.61, 240.0), (140.0, 0.10, 210.0), (174.0, 0.05, 220.0)],
)
def test_grid_lands_on_the_beats(bpm: float, phase: float, duration: float) -> None:
    """Beats from the fitted grid stay within 30 ms of the true beats, to the end of the song."""
    energy = synth_energy(bpm, phase, duration)
    grid = fit_beat_grid(bpm, energy, duration)
    period = 60.0 / bpm
    assert circular_error(grid["phase"], phase, period) < 0.03
    fitted = beat_times(grid["bpm"], grid["phase"], duration)
    true = beat_times(bpm, phase, duration)
    last = min(len(fitted), len(true)) - 1
    assert abs(fitted[last] - true[last]) < 0.03
    assert grid["confidence"] > 0.3


@pytest.mark.parametrize(
    ("true_bpm", "reported", "phase", "duration"),
    [(120.0, 119.5, 0.31, 200.0), (76.0, 75.7, 0.40, 260.0), (128.0, 129.0, 0.20, 240.0), (92.0, 92.6, 0.61, 240.0)],
)
def test_slightly_wrong_bpm_is_corrected(true_bpm: float, reported: float, phase: float, duration: float) -> None:
    """Music Assistant's BPM may be off by up to about 1 %: 119.5 for a 120 BPM song would leave the grid 0.7 s late after 3 minutes."""
    energy = synth_energy(true_bpm, phase, duration)
    grid = fit_beat_grid(reported, energy, duration)
    assert abs(grid["bpm"] - true_bpm) < 0.02
    assert circular_error(grid["phase"], phase, 60.0 / true_bpm) < 0.03
    fitted = beat_times(grid["bpm"], grid["phase"], duration)
    true = beat_times(true_bpm, phase, duration)
    last = min(len(fitted), len(true)) - 1
    assert abs(fitted[last] - true[last]) < 0.03


def test_downbeat_and_sections() -> None:
    """Quiet intro, loud chorus, quiet verse, loud end: four sections that start on bars."""
    bpm, phase, duration = 120.0, 0.23, 200.0
    truth = [(0.0, 0.35), (40.23, 1.0), (100.23, 0.4), (140.23, 1.0)]
    energy = synth_energy(bpm, phase, duration, sections=truth)
    result = analyse_music_assistant(bpm, energy, duration)
    bar = 4 * 60.0 / bpm

    assert circular_error(result["first_downbeat"], phase, bar) < 0.03
    starts = [s["start"] for s in result["sections"]]
    assert len(starts) == 4
    for found, (expected, _level) in zip(starts[1:], truth[1:], strict=True):
        assert abs(found - expected) <= bar / 2
    assert [s["level"] for s in result["sections"]] == ["low", "high", "low", "high"]
    assert result["sections"][-1]["end"] == duration
    assert result["source"] == "music_assistant"
    assert len(result["energy"]) == 360


def test_a_whole_second_duration_is_corrected_from_the_bpm() -> None:
    """Music Assistant's bins cover the exact audio length; the track says 213 s for 213.6 s of audio.

    Read on 213 s, every time would be 0.3 % early: the last beat 0.6 s off. Music
    Assistant's BPM sets the scale instead."""
    bpm, phase, true_duration = 120.0, 0.31, 213.6
    energy = synth_energy(bpm, phase, true_duration)
    true = beat_times(bpm, phase, true_duration)

    corrected = analyse_music_assistant(bpm, energy, 213.0, duration_step=1.0)
    assert corrected["duration"] == pytest.approx(true_duration, abs=0.05)
    assert corrected["duration_reported"] == 213.0
    assert corrected["bpm"] == bpm
    fitted = beat_times(corrected["bpm"], corrected["phase"], corrected["duration"])
    last = min(len(fitted), len(true)) - 1
    assert abs(fitted[last] - true[last]) < 0.03

    trusting = analyse_music_assistant(bpm, energy, 213.0)  # duration taken as exact
    fitted = beat_times(trusting["bpm"], trusting["phase"], trusting["duration"])
    assert abs(fitted[last] - true[last]) > 0.3


def test_a_bpm_far_from_the_fit_is_not_taken_for_a_duration_error() -> None:
    """129 BPM reported for a 128 BPM song of exactly 240 s would mean a 1.9 s duration error: the BPM is off instead."""
    energy = synth_energy(128.0, 0.20, 240.0)
    result = analyse_music_assistant(129.0, energy, 240.0, duration_step=1.0)
    assert result["duration"] == 240.0
    assert result["bpm"] == pytest.approx(128.0, abs=0.02)
    fitted = beat_times(result["bpm"], result["phase"], 240.0)
    true = beat_times(128.0, 0.20, 240.0)
    last = min(len(fitted), len(true)) - 1
    assert abs(fitted[last] - true[last]) < 0.03


def test_a_curve_without_a_beat_has_low_confidence() -> None:
    rng = random.Random(3)
    noise = [0.5 + rng.gauss(0, 0.05) for _ in range(BINS)]
    assert fit_beat_grid(120.0, noise, 200.0)["confidence"] < 0.2
    assert fit_beat_grid(120.0, [0.5] * BINS, 200.0)["confidence"] == 0.0


@pytest.mark.parametrize(
    ("bpm", "energy", "duration", "message"),
    [
        (None, [0.5] * BINS, 200.0, "no tempo"),
        (0.0, [0.5] * BINS, 200.0, "no tempo"),
        (120.0, [0.5] * 50, 200.0, "needs at least"),
        (120.0, [0.5] * BINS, 0.0, "no duration"),
        (120.0, None, 200.0, "no energy curve"),
    ],
)
def test_missing_data_is_refused(bpm, energy, duration, message) -> None:
    """A song Music Assistant has not analysed yet must not get an invented grid."""
    with pytest.raises(AnalysisError, match=message):
        analyse_music_assistant(bpm, energy, duration)


def test_downsample() -> None:
    assert downsample([1.0] * 1800) == [1.0] * 360
    assert downsample([0.0, 1.0]) == [0.0, 1.0]
    assert downsample(list(range(1800)), 3) == [299.5, 899.5, 1499.5]


def test_runs_fast_enough_for_an_executor() -> None:
    energy = synth_energy(128.0, 0.2, 240.0)
    started = time.perf_counter()
    analyse_music_assistant(128.0, energy, 240.0)
    assert time.perf_counter() - started < 10
