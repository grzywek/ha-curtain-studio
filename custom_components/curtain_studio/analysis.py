"""Song analysis from Music Assistant's data: beat grid and sections (docs/adr/002).

Music Assistant 2.10 gives API clients a tempo (``audio_metadata.bpm`` on a track)
and an energy curve of 1800 RMS bins over the whole track
(``audio_analysis/wave_form``, normalised 0-1). It stores beat positions but does
not expose them. This module fits a beat grid to what is exposed:

- the tempo comes from the BPM, corrected by how the beat phase drifts from one
  part of the song to the next (at most 2 %), so a long song stays on the grid;
- the phase (where the beats fall) is the one whose modelled beat pulses, averaged
  into the same bins as the curve, correlate best with it;
- the first downbeat is the beat position within the bar whose bins rise most;
- sections start at bars where the energy of the following bars differs most from
  the energy of the bars before.

The time scale. Music Assistant's 1800 bins cover the analysed audio, whose exact
length the API does not give (``analysis.duration`` in its Smart Fades code). The
track's duration is in whole seconds, so it can be up to a second off, and every
time read from the bins scales with it: on a 4-minute song a 0.5 s error moves the
middle by 0.25 s. Music Assistant's BPM is the mean beat spacing over long stretches
of the song (``calculate_overall_bpm``), precise to about 0.05 % for steady music.
So when the tempo fitted on the given duration differs from the reported BPM by no
more than the duration's rounding allows (``duration_step``), the difference is taken
as a duration error: the grid keeps the reported BPM and the duration is corrected.
A larger difference means the BPM itself is off, and the fitted tempo stays. Neither
assumption has been measured on real songs yet.

Pure Python: Home Assistant does not ship numpy, and 1800 bins are little work.
Run it in an executor all the same (about a second on a slow host).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

MIN_BINS = 100
PHASE_STEPS = 64
WINDOW_SECONDS = 24.0  # tempo drift is measured window by window
WINDOW_MIN_SCORE = 0.25  # windows with a weaker beat do not vote on the tempo
MAX_TEMPO_CORRECTION = 0.02  # never move Music Assistant's BPM by more than 2 %
# Last pass: tempo in 0.01 % steps, phase in 2 ms steps, around the best estimate.
# A 0.02 BPM error alone moves the start of a 3-minute song by 40 ms.
FINEST_TEMPO_STEP = 0.0001
FINEST_TEMPO_REACH = 8
FINEST_PHASE_WINDOW = 0.012
FINEST_PHASE_STEP = 0.002
PULSE_DECAY = 0.08  # seconds: how fast a modelled beat's energy fades
SECTION_WINDOW_BARS = 4
SECTION_MIN_BARS = 8
SECTION_MIN_JUMP = 0.12  # share of the track's energy range
ENERGY_POINTS = 360


class AnalysisError(ValueError):
    """The data cannot give a grid (no tempo, too few bins, no duration)."""


# ----------------------------------------------------------------- helpers
def _moving_average(values: Sequence[float], half: int) -> list[float]:
    """Centred moving average over 2*half+1 values, shrinking at the edges."""
    n = len(values)
    prefix = [0.0]
    for v in values:
        prefix.append(prefix[-1] + v)
    out = []
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        out.append((prefix[hi] - prefix[lo]) / (hi - lo))
    return out


def _high_pass(values: Sequence[float], half: int) -> list[float]:
    smooth = _moving_average(values, half)
    return [v - s for v, s in zip(values, smooth, strict=True)]


def _correlation(a: Sequence[float], b: Sequence[float]) -> float:
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    cov = va = vb = 0.0
    for x, y in zip(a, b, strict=True):
        dx, dy = x - ma, y - mb
        cov += dx * dy
        va += dx * dx
        vb += dy * dy
    if va <= 0 or vb <= 0:
        return 0.0
    return cov / math.sqrt(va * vb)


def _pulse_bins(period: float, phase: float, duration: float, bins: int, lo: int = 0, hi: int | None = None) -> list[float]:
    """Mean of a train of decaying beat pulses over each bin in [lo, hi).

    Each beat at t_k adds exp(-(t - t_k) / PULSE_DECAY) for t >= t_k. Its mean over
    a bin [b0, b1) is integrated exactly, so the model blurs like the real RMS bins.
    """
    hi = bins if hi is None else hi
    dt = duration / bins
    out = [0.0] * (hi - lo)
    tau = PULSE_DECAY
    reach = 5 * tau
    start = lo * dt - reach
    t = phase + max(0, math.ceil((start - phase) / period)) * period
    end = hi * dt
    while t < end:
        first = max(lo, int(t / dt))
        last = min(hi - 1, int((t + reach) / dt))
        for i in range(first, last + 1):
            b0 = max(t, i * dt)
            b1 = (i + 1) * dt
            if b1 <= b0:
                continue
            out[i - lo] += tau * (math.exp(-(b0 - t) / tau) - math.exp(-(b1 - t) / tau)) / dt
        t += period
    return out


def _phase_score(
    target_hp: list[float], period: float, phase: float, duration: float, half: int, lo: int = 0, hi: int | None = None
) -> float:
    hi = len(target_hp) if hi is None else hi
    model = _pulse_bins(period, phase, duration, len(target_hp), lo, hi)
    return _correlation(target_hp[lo:hi], _high_pass(model, half))


def _best_phase(target_hp, period, duration, half, lo=0, hi=None) -> tuple[float, float]:
    best = (0.0, -2.0)
    for step in range(PHASE_STEPS):
        phase = period * step / PHASE_STEPS
        score = _phase_score(target_hp, period, phase, duration, half, lo, hi)
        if score > best[1]:
            best = (phase, score)
    return best


def _tempo_from_drift(target_hp, bpm, duration, half) -> float:
    """Correct the BPM from how the beat phase drifts across the song.

    With a slightly wrong period P, the true beats seem to slide by (1 - P/P')
    seconds per second. Each window measures the phase; a line through the
    unwrapped phases gives the slide, and P' = P / (1 - slope).
    """
    bins = len(target_hp)
    dt = duration / bins
    period = 60.0 / bpm
    windows = max(3, round(duration / WINDOW_SECONDS))
    points = []
    for w in range(windows):
        lo, hi = w * bins // windows, (w + 1) * bins // windows
        phase, score = _best_phase(target_hp, period, duration, half, lo, hi)
        if score >= WINDOW_MIN_SCORE:
            points.append(((lo + hi) / 2 * dt, phase))
    if len(points) < 3:
        return bpm
    unwrapped = [points[0][1]]
    for (_t, phase), (_tp, previous) in zip(points[1:], points, strict=False):
        step = (phase - previous + period / 2) % period - period / 2
        unwrapped.append(unwrapped[-1] + step)
    times = [t for t, _ in points]
    mt, mp = sum(times) / len(times), sum(unwrapped) / len(unwrapped)
    var = sum((t - mt) ** 2 for t in times)
    slope = sum((t - mt) * (p - mp) for t, p in zip(times, unwrapped, strict=True)) / var if var else 0.0
    corrected = 60.0 / (period / (1 - slope))
    if abs(corrected / bpm - 1) > MAX_TEMPO_CORRECTION:
        return bpm
    return corrected


# ----------------------------------------------------------------- beat grid
def fit_beat_grid(bpm: float, energy: Sequence[float], duration: float) -> dict[str, float]:
    """Tempo and phase that fit the energy curve best.

    Returns {"bpm", "phase", "confidence"}: phase is the time of the first beat
    (0 <= phase < one beat), confidence the correlation of the fit (0-1; under
    about 0.2 the curve shows no steady beat and the grid is a guess).
    """
    if not bpm or bpm <= 0:
        raise AnalysisError("the track has no tempo (BPM) yet")
    if duration is None or duration <= 0:
        raise AnalysisError("the track has no duration")
    if len(energy) < MIN_BINS:
        raise AnalysisError(f"the energy curve has {len(energy)} points, needs at least {MIN_BINS}")
    bins = len(energy)
    dt = duration / bins
    period = 60.0 / bpm
    # Remove everything slower than a beat: verses, choruses, fades.
    half = max(1, round(period / dt))
    target = _high_pass([float(v) for v in energy], half)

    best_bpm = _tempo_from_drift(target, bpm, duration, half)
    best_phase, best_score = _best_phase(target, 60.0 / best_bpm, duration, half)

    # Last pass around a beat in the middle of the song: a new tempo then turns
    # the grid around the middle instead of dragging every later beat away.
    centre_bpm = best_bpm
    anchor = best_phase + round((duration / 2 - best_phase) / (60.0 / best_bpm)) * (60.0 / best_bpm)
    steps = round(FINEST_PHASE_WINDOW / FINEST_PHASE_STEP)
    centre_anchor = anchor
    for k in range(-FINEST_TEMPO_REACH, FINEST_TEMPO_REACH + 1):
        candidate = centre_bpm * (1 + k * FINEST_TEMPO_STEP)
        cand_period = 60.0 / candidate
        for j in range(-steps, steps + 1):
            phase = (centre_anchor + j * FINEST_PHASE_STEP) % cand_period
            score = _phase_score(target, cand_period, phase, duration, half)
            if score > best_score:
                best_bpm, best_phase, best_score = candidate, phase, score
    return {"bpm": best_bpm, "phase": best_phase, "confidence": max(0.0, best_score)}


def beat_times(bpm: float, phase: float, duration: float) -> list[float]:
    period = 60.0 / bpm
    count = max(0, math.ceil((duration - phase) / period))
    return [phase + k * period for k in range(count)]


def fit_bar_offset(beats: Sequence[float], energy: Sequence[float], duration: float, beats_per_bar: int = 4) -> int:
    """Which beat (0..beats_per_bar-1) starts the bars.

    Downbeats usually carry the strongest rise in energy: the kick, a chord change.
    """
    bins = len(energy)
    dt = duration / bins
    rises = [0.0] + [max(0.0, energy[i] - energy[i - 1]) for i in range(1, bins)]
    sums = [0.0] * beats_per_bar
    counts = [0] * beats_per_bar
    for k, t in enumerate(beats):
        i = int(t / dt)
        if i >= bins:
            break
        # The bin of the beat and the next one, because RMS bins lag a beat.
        rise = rises[i] + (rises[i + 1] if i + 1 < bins else 0.0)
        sums[k % beats_per_bar] += rise
        counts[k % beats_per_bar] += 1
    means = [s / c if c else 0.0 for s, c in zip(sums, counts, strict=True)]
    return max(range(beats_per_bar), key=lambda r: means[r])


# ------------------------------------------------------------------ sections
def find_sections(energy: Sequence[float], duration: float, bar_starts: Sequence[float]) -> list[dict[str, Any]]:
    """Split the song at bars where the energy changes most.

    Returns sections with start, end (seconds), energy (0-1 within this track)
    and level ("low", "mid", "high").
    """
    bins = len(energy)
    dt = duration / bins
    starts = [t for t in bar_starts if 0 <= t < duration]
    if len(starts) < 2 * SECTION_WINDOW_BARS:
        return [_section(energy, dt, 0.0, duration)]
    edges = [*starts, duration]
    bar_energy = []
    for a, b in zip(edges, edges[1:], strict=False):
        lo, hi = int(a / dt), max(int(a / dt) + 1, int(b / dt))
        chunk = energy[lo:min(hi, bins)] or [energy[min(lo, bins - 1)]]
        bar_energy.append(sum(chunk) / len(chunk))
    span = (max(bar_energy) - min(bar_energy)) or 1.0
    w = SECTION_WINDOW_BARS
    novelty = [0.0] * len(bar_energy)
    for j in range(w, len(bar_energy) - w + 1):
        before = sum(bar_energy[j - w:j]) / w
        after = sum(bar_energy[j:j + w]) / w
        novelty[j] = abs(after - before) / span
    cuts: list[int] = []
    for j in sorted(range(len(novelty)), key=lambda j: novelty[j], reverse=True):
        if novelty[j] < SECTION_MIN_JUMP:
            break
        if j < SECTION_MIN_BARS // 2 or len(bar_energy) - j < SECTION_MIN_BARS // 2:
            continue
        if all(abs(j - c) >= SECTION_MIN_BARS for c in cuts):
            cuts.append(j)
    times = [0.0, *sorted(starts[j] for j in cuts), duration]
    sections = [_section(energy, dt, a, b) for a, b in zip(times, times[1:], strict=False)]
    lo = min(s["energy_raw"] for s in sections)
    hi = max(s["energy_raw"] for s in sections)
    for s in sections:
        raw = s.pop("energy_raw")
        s["energy"] = round((raw - lo) / (hi - lo), 3) if hi > lo else 0.5
        s["level"] = "low" if s["energy"] < 0.33 else "high" if s["energy"] > 0.66 else "mid"
    return sections


def _section(energy: Sequence[float], dt: float, start: float, end: float) -> dict[str, Any]:
    lo, hi = int(start / dt), max(int(start / dt) + 1, int(end / dt))
    chunk = energy[lo:hi] or [0.0]
    raw = sum(chunk) / len(chunk)
    return {"start": round(start, 3), "end": round(end, 3), "energy_raw": raw, "energy": 0.5, "level": "mid"}


def downsample(values: Sequence[float], points: int = ENERGY_POINTS) -> list[float]:
    """Average pooling to `points` values, for the editor and the AI prompt."""
    n = len(values)
    if n <= points:
        return [round(float(v), 4) for v in values]
    out = []
    for p in range(points):
        lo, hi = p * n // points, max(p * n // points + 1, (p + 1) * n // points)
        out.append(round(sum(values[lo:hi]) / (hi - lo), 4))
    return out


# ------------------------------------------------------------------ together
def fit_time_scale(grid: dict[str, float], bpm: float, duration: float, duration_step: float) -> tuple[dict[str, float], float]:
    """Correct the duration from the reported BPM when the duration is only known to `duration_step` seconds.

    `grid` was fitted with `duration`. If the true length were D', every fitted time
    would be off by D'/duration, so the fitted tempo is the true one times
    duration/D'. Taking the reported BPM as true gives D' = duration * fitted / reported.
    Returns the grid on the corrected time scale and the corrected duration; both
    unchanged when D' is further than `duration_step` from `duration`.
    """
    if duration_step <= 0 or not bpm:
        return grid, duration
    implied = duration * grid["bpm"] / bpm
    if abs(implied - duration) > duration_step:
        return grid, duration
    scale = implied / duration
    return {"bpm": bpm, "phase": grid["phase"] * scale, "confidence": grid["confidence"]}, implied


MIN_RELAY_BEATS = 8


def apply_exact_beats(
    analysis: dict[str, Any], energy: Sequence[float] | None, beats: Sequence[tuple[float, bool]]
) -> dict[str, Any]:
    """The analysis with exact beats (song seconds, downbeat flag) in place of the fitted grid.

    The beats come from Music Assistant's MilkDrop Visualizer relay (milkdrop.py), which sends the
    beats still ahead in the song. Earlier beats, and later ones when the relay's list ends early,
    are extended at the median beat spacing. Bars start on the flagged downbeats; the beats per bar
    are the most common count between them. Sections are found again on these bars; without an
    energy curve (a song's first play) there are none.
    """
    duration = analysis.get("duration")
    if not duration:
        raise AnalysisError("the analysis has no duration")
    times = sorted({round(t, 4): d for t, d in beats if 0 <= t < duration}.items())
    if len(times) < MIN_RELAY_BEATS:
        raise AnalysisError(f"only {len(times)} beats fall inside the song; at least {MIN_RELAY_BEATS} are needed")
    gaps = sorted(b[0] - a[0] for a, b in zip(times, times[1:], strict=False))
    period = gaps[len(gaps) // 2]
    if not 60.0 / 300 <= period <= 60.0 / 20:
        raise AnalysisError(f"the beats are {period:.3f} s apart, outside 20-300 BPM")
    downs = [i for i, (_t, d) in enumerate(times) if d]
    counts = [b - a for a, b in zip(downs, downs[1:], strict=False)]
    per_bar = max(set(counts), key=counts.count) if counts else int(analysis.get("beats_per_bar") or 4)
    per_bar = max(1, min(12, per_bar))

    first, last = times[0][0], times[-1][0]
    before = [first - k * period for k in range(int(first / period), 0, -1)]
    after = [last + k * period for k in range(1, int((duration - last) / period) + 1) if last + k * period < duration]
    exact = [t for t, _d in times]
    every = [*before, *exact, *after]
    anchor_index = len(before) + (downs[0] if downs else 0)
    if not downs and analysis.get("first_downbeat") is not None:
        # No flags: keep the fitted bar position, on the nearest exact beat.
        anchor_index = min(range(len(every)), key=lambda i: abs(every[i] - analysis["first_downbeat"]))
    bars = [every[i] for i in range(anchor_index % per_bar, len(every), per_bar)]

    out = dict(analysis)
    out.update(
        beat_source="milkdrop",
        bpm=round(60.0 / period, 3),
        phase=round(every[0], 4),
        beats=[round(t, 4) for t in every],
        bars=[round(t, 4) for t in bars],
        first_downbeat=round(bars[0], 4),
        beats_per_bar=per_bar,
        beats_exact=len(exact),
        sections=find_sections(energy, duration, bars) if energy else [],
    )
    return out


def analyse_music_assistant(
    bpm: float | None,
    energy: Sequence[float] | None,
    duration: float | None,
    *,
    beats_per_bar: int = 4,
    duration_step: float = 0.0,
) -> dict[str, Any]:
    """The show model's analysis block from Music Assistant's BPM and energy curve.

    `duration_step`: how far the duration may be off (1.0 for Music Assistant's whole
    seconds; 0 when it is exact). See the module's note on the time scale.

    Raises AnalysisError when the track has not been analysed yet (Music Assistant
    analyses a streamed song while it plays for the first time), or when the curve is
    not what Music Assistant documents (values 0-1).
    """
    if energy is None:
        raise AnalysisError("Music Assistant has no energy curve for this track yet")
    if any(not 0.0 <= v <= 1.0 for v in energy):
        raise AnalysisError(
            f"the energy curve ranges from {min(energy):g} to {max(energy):g}, "
            "but Music Assistant documents it as normalised to 0-1"
        )
    reported = duration or 0.0
    grid = fit_beat_grid(bpm or 0.0, energy, reported)
    grid, duration = fit_time_scale(grid, bpm or 0.0, reported, duration_step)
    beats = beat_times(grid["bpm"], grid["phase"], duration)
    offset = fit_bar_offset(beats, energy, duration, beats_per_bar)
    bar_starts = beats[offset::beats_per_bar]
    curve = downsample(energy)
    return {
        "source": "music_assistant",
        "beat_source": "fitted",
        "bpm": round(grid["bpm"], 3),
        "bpm_reported": bpm,
        "phase": round(grid["phase"], 4),
        "confidence": round(grid["confidence"], 3),
        "beats_per_bar": beats_per_bar,
        "bar_offset": offset,
        "first_downbeat": round(bar_starts[0], 4) if bar_starts else None,
        "sections": find_sections(energy, duration, bar_starts),
        "energy": curve,
        "energy_rate": round(len(curve) / duration, 4),
        "duration": round(duration, 3),
        "duration_reported": reported,
    }
