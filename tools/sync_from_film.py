#!/usr/bin/env python3
"""Measures from a film how much later a curtain's light arrives than a speaker's sound.

A speaker plays clicks and an LED curtain flashes on each one. First write the sound to play:

    .venv/bin/python tools/sync_from_film.py --make clicks.wav

The curtain has to flash at the times in `CLICKS`. Film both with a phone from your seat for 20 seconds, then run:

    .venv/bin/python tools/sync_from_film.py film.mov

It prints how many milliseconds the light comes after or before the sound, how certain that is, and whether they drift apart
during the film.

The clicks come at uneven intervals, so even a delay of a second or more cannot be matched to the wrong click. They also fall
at different points between film frames, so the average is more precise than one frame.

- Included in the result: every delay between the player and your seat, also the sound's way through the room (3 ms a metre).
- Not detected: a phone that records sound slightly early or late compared with its picture.
- Requires ffmpeg.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

LEAD_S = 2.0
# Uneven steps between 0.62 and 1.37 s; no two neighbours are alike.
STEPS = (0.83, 1.19, 0.71, 1.07, 0.92, 1.31, 0.67, 1.13, 0.79, 0.97, 1.37, 0.73, 1.01, 0.89, 1.23, 0.62, 1.09, 0.77, 1.27)
CLICKS = tuple(round(LEAD_S + sum(STEPS[:n]), 3) for n in range(len(STEPS) + 1))
RATE = 48000
SAME_S = 0.045  # differences this close belong to the same delay
LONGEST_S = 6.0  # delays looked for, either way
FEWEST = 6  # matched pairs below which there is no result


@dataclass(frozen=True)
class Result:
    late_ms: float  # above 0: the light comes after the sound
    sure_ms: float  # the standard error of that
    pairs: int
    clicks: int
    flashes: int
    drift_ms: float  # a minute


def make(path: Path) -> None:
    """The clicks as a WAV file: short tones of 1.4 kHz, which stand out from voices and traffic."""
    sound = np.zeros(int((CLICKS[-1] + 1.5) * RATE))
    t = np.arange(int(0.05 * RATE)) / RATE
    click = 0.9 * np.sin(2 * math.pi * 1400 * t) * np.exp(-t / 0.010)
    for at in CLICKS:
        first = round(at * RATE)
        sound[first : first + len(click)] += click
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes((sound * 32767).astype("<i2").tobytes())


def _run(command: list[str]) -> bytes:
    done = subprocess.run(command, capture_output=True, check=False)
    if done.returncode:
        raise SystemExit(f"{command[0]} cannot read the film: {done.stderr.decode(errors='replace').strip()[-300:]}")
    return done.stdout


def clicks_in(sound: np.ndarray, rate: int = RATE) -> np.ndarray:
    """When each click starts: where the tone between 1.1 and 1.7 kHz rises steeply out of what is there."""
    step = rate // 1000
    size = rate // 100
    window = np.hanning(size)
    starts = np.arange(0, len(sound) - size, step)
    bins = np.fft.rfftfreq(size, 1 / rate)
    band = (bins >= 1100) & (bins <= 1700)
    level = np.empty(len(starts))
    for at in range(0, len(starts), 4096):
        rows = sound[starts[at : at + 4096, None] + np.arange(size)[None, :]] * window
        level[at : at + 4096] = np.linalg.norm(np.fft.rfft(rows, axis=1)[:, band], axis=1)
    quiet = np.median(level)
    loud = np.percentile(level, 99.5)
    if loud < 6 * max(quiet, 1e-9):
        return np.array([])
    out: list[float] = []
    k = 0
    while k < len(level):
        if level[k] > quiet + 0.35 * (loud - quiet):
            top = level[k : k + 12].max()
            first = k
            while first > 0 and level[first - 1] > quiet + 0.25 * (top - quiet):
                first -= 1
            # The tone passes the threshold while only the end of the window has reached it, 2 ms before its middle does.
            out.append((starts[first] + size / 2) / rate + 0.002)
            k += 300  # echoes of the room
        else:
            k += 1
    return np.array(out)


def flashes_in(light: np.ndarray, times: np.ndarray) -> np.ndarray:
    """When each flash starts. `light` holds a small grey picture per time; only the places that flash count."""
    flat = light.reshape(len(light), -1).astype(float)
    swing = np.percentile(flat, 98, axis=0) - np.percentile(flat, 30, axis=0)
    places = swing >= max(np.sort(swing)[-max(4, len(swing) // 30)], 12.0)
    if not places.any():
        return np.array([])
    level = flat[:, places].mean(axis=1)
    low, high = np.percentile(level, 30), np.percentile(level, 98)
    out: list[float] = []
    k = 1
    while k < len(level):
        before = level[k - 1]
        top = level[k : k + 3].max()
        if top - before > 0.45 * (high - low) and level[k] - before > 0.08 * (high - low):
            # The picture in which the light comes on is partly dark: the share says how early in it that was.
            share = min(1.0, (level[k] - before) / (top - before))
            out.append(times[k] + (1 - share) * (times[k] - times[k - 1]))
            k = int(np.searchsorted(times, times[k] + 0.3))
        else:
            k += 1
    return np.array(out)


def compare(clicks: np.ndarray, flashes: np.ndarray) -> Result:
    """The delay on which most pairs of a click and a flash agree."""
    if not len(clicks) or not len(flashes):
        raise ValueError(f"the film has {len(clicks)} clicks and {len(flashes)} flashes that can be told apart")
    pairs = flashes[None, :] - clicks[:, None]
    near = np.sort(pairs[np.abs(pairs) <= LONGEST_S])
    if not len(near):
        raise ValueError("no flash comes within 6 seconds of a click")
    counts = np.searchsorted(near, near + SAME_S, side="right") - np.arange(len(near))
    best = near[counts.argmax()] + SAME_S / 2
    found = [(c, row[np.abs(row - best).argmin()]) for c, row in zip(clicks, pairs) if np.abs(row - best).min() <= SAME_S]
    if len(found) < FEWEST or len(found) < 0.5 * min(len(clicks), len(flashes)):
        raise ValueError(f"only {len(found)} of {len(clicks)} clicks have a flash at the same distance")
    at, late = np.array(found).T
    late_mean = float(late.mean())
    drift = float(np.polyfit(at, late, 1)[0]) if at.max() - at.min() > 5 else 0.0
    return Result(1000 * late_mean, 1000 * float(late.std(ddof=1)) / math.sqrt(len(late)), len(late), len(clicks), len(flashes), 60_000 * drift)


def measure(film: Path) -> Result:
    """Sound and pictures of the film on one clock, the film's own."""
    sound = np.frombuffer(
        _run(["ffmpeg", "-v", "error", "-i", str(film), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(RATE),
              "-f", "s16le", "-"]), "<i2").astype(float) / 32768
    probe = json.loads(_run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "json", str(film)]))
    times = np.array([float(f["pts_time"]) for f in probe["frames"] if "pts_time" in f])
    width, height = 64, 64
    raw = _run(["ffmpeg", "-v", "error", "-i", str(film), "-map", "0:v:0", "-fps_mode", "passthrough", "-vf", f"scale={width}:{height}:flags=area,format=gray",
                "-f", "rawvideo", "-"])
    light = np.frombuffer(raw, np.uint8).reshape(-1, height, width)
    n = min(len(light), len(times))
    return compare(clicks_in(sound), flashes_in(light[:n], times[:n]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("film", type=Path, nargs="?")
    parser.add_argument("--make", type=Path, help="write the clicks to this WAV file")
    args = parser.parse_args()
    if args.make:
        make(args.make)
        print(f"{args.make}: {len(CLICKS)} clicks in {CLICKS[-1] + 1.5:.0f} s")
    if not args.film:
        return 0 if args.make else parser.error("give a film, or --make")
    try:
        r = measure(args.film)
    except ValueError as err:
        print(f"No result: {err}. Film the curtain so that it fills a good part of the picture, with the speaker loud enough to hear.", file=sys.stderr)
        return 1
    side = "after" if r.late_ms >= 0 else "before"
    print(f"The light comes {abs(r.late_ms):.0f} ms {side} the sound (give or take {2 * r.sure_ms:.0f} ms, from {r.pairs} clicks).")
    if abs(r.drift_ms) > 20:
        print(f"They drift apart by {r.drift_ms:.0f} ms a minute.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
