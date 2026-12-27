"""Which colours a choreography shows, and when they change (docs/adr/010).

For whatever goes with the curtain while a song plays: the background that a singing app shows on a projector, and later the lamps in the room.
`colours_of` reads the finished pictures, so the answer holds for every choreography, whoever made it.
"""

from __future__ import annotations

import colorsys
from collections import Counter
from typing import Any

from .choreography import FPS, PICTURE_BYTES
from .color import ON_SCREEN

EVERY = 5  # one picture in so many is looked at, three a second
STEP_S = 0.5
LOOK_BACK, LOOK_AHEAD = 8, 4  # steps that are compared
SHORTEST = 8  # steps between two changes
CHANGE = 0.4  # the share of the light that has to have other colours
MOST = 4  # colours at a time
LEAST = 0.08  # of the light, for a colour to be named
PALE = 0.3  # less colour than this counts as white
HUES = 12
DARK = 24  # of 255 on a screen: an LED below it shows no colour
_COARSE = bytes((v >> 3 << 3) + 4 for v in range(256))

Tally = dict[int, list[float]]  # a hue (or HUES: white) and its light, with the sum of its red, green and blue


def _tally(pictures: bytes, first: int, last: int) -> Tally:
    """The light of some pictures, by hue."""
    found: Tally = {}
    for n in range(first, last, EVERY):
        seen = pictures[n * PICTURE_BYTES : (n + 1) * PICTURE_BYTES].translate(ON_SCREEN).translate(_COARSE)
        for (r, g, b), count in Counter(zip(seen[::3], seen[1::3], seen[2::3], strict=True)).items():
            most = max(r, g, b)
            if most < DARK:
                continue
            hue, colourful, _ = colorsys.rgb_to_hsv(r, g, b)
            row = found.setdefault(HUES if colourful < PALE else round(hue * HUES) % HUES, [0.0, 0.0, 0.0, 0.0])
            for i, value in enumerate((most, r, g, b)):
                row[i] += value * count
    return found


def _together(steps: list[Tally]) -> Tally:
    total: Tally = {}
    for step in steps:
        for hue, row in step.items():
            into = total.setdefault(hue, [0.0, 0.0, 0.0, 0.0])
            for i, value in enumerate(row):
                into[i] += value
    return total


def _apart(a: Tally, b: Tally) -> float:
    """The share of the light that has other hues: 0 for the same colours, 1 for wholly different ones. A neighbouring hue is half different."""
    if not (one := sum(row[0] for row in a.values())) or not (other := sum(row[0] for row in b.values())):
        return 0.0
    here, there = [0.0] * (HUES + 1), [0.0] * (HUES + 1)
    for tally, total, out in ((a, one, here), (b, other, there)):
        for hue, row in tally.items():
            share = row[0] / total
            if hue == HUES:
                out[hue] += share
            else:
                for near, part in ((hue - 1, 0.25), (hue, 0.5), (hue + 1, 0.25)):
                    out[near % HUES] += part * share
    return sum(abs(x - y) for x, y in zip(here, there, strict=True)) / 2


def _named(tally: Tally) -> list[str]:
    """Its strongest colours as "#rrggbb", at full light, the most common one first."""
    total = sum(row[0] for row in tally.values())
    rows = sorted((row for row in tally.values() if row[0] >= LEAST * total), reverse=True)[:MOST]
    return ["#" + "".join(f"{round(255 * value / max(row[1:])):02x}" for value in row[1:]) for row in rows]


def colours_of(pictures: bytes) -> list[dict[str, Any]]:
    """The colours from each change on: ``at`` (seconds of the song), ``colours`` ("#rrggbb", the most common first, at full light) and ``light`` (0 to
    1: how much light there is, compared with the brightest of these times). Slow enough for an executor."""
    count = len(pictures) // PICTURE_BYTES
    per = STEP_S * FPS
    steps = [_tally(pictures, round(k * per), min(count, round((k + 1) * per))) for k in range(int(count / per) + 1) if round(k * per) < count]
    starts = [0]
    k = SHORTEST
    while k < len(steps) - LOOK_AHEAD:
        before, after = _together(steps[max(starts[-1], k - LOOK_BACK) : k]), _together(steps[k : k + LOOK_AHEAD])
        if _apart(before, after) > CHANGE:
            # The steps ahead have other colours. The change is where the first of them differs most.
            at = max(range(k, k + LOOK_AHEAD), key=lambda n: _apart(before, steps[n]) - _apart(before, steps[n - 1]))
            starts.append(at)
            k = at + SHORTEST
        else:
            k += 1
    out, lights = [], []
    for first, last in zip(starts, [*starts[1:], len(steps)], strict=True):
        found = _together(steps[first:last])
        if not (named := _named(found)):
            continue  # a dark stretch keeps the colours from before
        out.append({"at": round(first * STEP_S, 1), "colours": named})
        lights.append(sum(row[0] for row in found.values()) / (last - first))
    for entry, light in zip(out, lights, strict=True):
        entry["light"] = round(light / max(lights), 2)
    return out
