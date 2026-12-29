"""Few commands for a lamp that cannot follow every moment: which ones, and how long the lamp glides after each (docs/adr/033).

A lights file has 30 moments a second, and a lamp behind Zigbee takes about four commands. A command says a colour and a time to get there, and the
lamp glides on its own meanwhile. So the plan for a whole song is made ahead, in three steps:

1. **Jumps.** Wherever the light changes a lot within a moment (a beat, a flash, a sudden dark), the lamp gets a command at exactly that time and
   goes there at once. A flash that falls back takes a second command. If two jumps are too close for the lamp, the one on a beat goes first, then
   the larger one (`budget.fit_units`).
2. **Glides.** Between the jumps, the lamp gets a command wherever a straight glide would leave the file's light by more than a little. Where the light
   stands still, there are none.
3. **The time of each glide.** The lamp takes the whole way to the next command, or arrives earlier and waits there: whatever stays closer to the file.

Colours are levels here, 0 to 1 for red, green and blue: what a lamp's brightness setting means, which is not proportional to its light (`level`).
Making a plan takes about a tenth of a second for a song, so it belongs in an executor.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from typing import NamedTuple

from .budget import fit_units
from .lamps import mean
from .lights_file import SHARES, Light, ModeLight

DIMMING = 1.8  # a lamp at half its brightness gives 0.5 to the power of this of its light (as in the room preview, frontend/room_view.js)

JUMP_S = 0.1  # a change that takes no longer is a jump
LONGEST_JUMP_S = 0.35  # and one that goes on rises to the beat's full light within this time
JUMP = 0.1  # of the lamp's levels in this mode
NEAR_S = 0.06  # so near to a beat, a jump is the beat
CLOSE = 0.045  # how far a glide may leave the file, in the same share
SAME = 0.008  # a smaller change is not worth a command
APART_S = 0.5  # glides need no more than this: what Zigbee can carry is for the beats
SHORT_GLIDES_S = (0.1, 0.2, 0.4)  # what a lamp can do besides gliding all the way to its next command
LONGEST_GLIDE_S = 8.0  # a lost command is made good after this time at the latest
MOST_FLASHES = 3.0  # a second: more can trigger seizures (WCAG 2.3.1, docs/adr/005)

Level = tuple[float, float, float]


class Step(NamedTuple):
    """One command: at second `t` of the file, go to `to` within `seconds`."""

    t: float
    seconds: float
    to: Level
    jump: bool = False

    @property
    def end(self) -> float:
        return self.t + self.seconds


def level(share: float) -> float:
    """What a lamp has to be set to for this share of its full light."""
    return max(0.0, share) ** (1 / DIMMING)


def light(level: float) -> float:
    """The share of its full light that a lamp gives at a level."""
    return max(0.0, level) ** DIMMING


def levels(mode: ModeLight, lamp: Light | None, brightest: float) -> list[Level]:
    """The lamp's levels at every moment of a mode. A lamp that the file does not have stays dark."""
    if lamp is None:
        return [(0.0, 0.0, 0.0)]
    if lamp.cells == 1:
        table = [level(share * brightest) for share in SHARES]
        return [(table[r], table[g], table[b]) for r, g, b in (mode.moment(n, lamp) for n in range(mode.count))]
    out = []
    for n in range(mode.count):
        r, g, b = mean([SHARES[value] for value in mode.moment(n, lamp)])
        out.append((level(r * brightest), level(g * brightest), level(b * brightest)))
    return out


class _Jump(NamedTuple):
    t: float
    seconds: float
    first: int  # the last moment before it
    last: int  # the moment it is over
    size: float
    rises: bool


def _apart(a: Level, b: Level) -> float:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _jumps(curve: list[Level], fps: float, least: float) -> list[_Jump]:
    """Where the light changes by `least` or more within JUMP_S."""
    window, longest = max(1, round(JUMP_S * fps)), max(1, round(LONGEST_JUMP_S * fps))
    bright = [max(c) for c in curve]
    out: list[_Jump] = []
    n, count = 0, len(curve)
    while n < count - 1:
        ahead = curve[min(count - 1, n + window)]
        size = _apart(curve[n], ahead)
        if size < least:
            n += 1
            continue
        first = n
        while first + 1 < min(count - 1, n + window) and _apart(curve[n], curve[first + 1]) < size / 4:
            first += 1  # it has not begun yet
        last = first + 1
        rises = bright[min(count - 1, n + window)] >= bright[first]
        while last + 1 < count and last - first < longest and (bright[last + 1] - bright[last]) * (1 if rises else -1) > least / 20:
            last += 1
        size = max(size, _apart(curve[first], curve[last]))
        quick = last - first <= window
        # Halfway between the moment before and the one after, the light is in the middle of a sudden change.
        out.append(_Jump((first + 0.5) / fps if quick else first / fps, 0.0 if quick else (last - first) / fps, first, last, size, rises))
        n = last
    return out


def _near(times: Sequence[float], t: float) -> bool:
    i = bisect.bisect_left(times, t)
    return any(abs(times[k] - t) <= NEAR_S for k in (i - 1, i) if 0 <= k < len(times))


def _chosen(jumps: list[_Jump], curve: list[Level], fps: float, gap: float, beats: Sequence[float], bars: Sequence[float], flashes: float) -> list[_Jump]:
    """The jumps that the lamp can follow, in order."""

    def weight(jump: _Jump) -> float:
        return jump.size * (1.0 if jump.rises else 0.7) * (2.0 if _near(bars, jump.t) else 1.5 if _near(beats, jump.t) else 1.0)

    def times(jump: _Jump) -> list[float]:
        """With the command that takes it back, if the light falls again at once."""
        top, before, after = max(curve[jump.last]), max(curve[jump.first]), max(curve[min(len(curve) - 1, round((jump.t + gap) * fps))])
        return [jump.t, jump.t + gap] if jump.rises and after < top - (top - before) / 2 else [jump.t]

    ranked = sorted(jumps, key=lambda jump: (-weight(jump), jump.t))
    rising = [jump for jump in ranked if jump.rises]
    too_fast = {rising[i] for i in fit_units([], [[jump.t] for jump in rising], 1 / flashes)[1]}
    ranked = [jump for jump in ranked if jump not in too_fast]
    return sorted((ranked[i] for i in fit_units([], [times(jump) for jump in ranked], gap)[0]), key=lambda jump: jump.t)


class _Line(NamedTuple):
    """A straight glide between two moments of the file."""

    start: float
    end: float
    at: Level
    to: Level


def _farthest(curve: list[Level], fps: float, line: _Line) -> tuple[float, float]:
    """Where the file leaves a straight glide the most, and by how much."""
    first, last = math.ceil(line.start * fps), min(len(curve) - 1, int(line.end * fps))
    span = max(1e-9, (line.end - line.start) * fps)
    (r, g, b), (dr, dg, db) = line.at, [(y - x) / span for x, y in zip(line.at, line.to, strict=True)]
    most, where = 0.0, line.start
    for n in range(first, last + 1):
        x, (cr, cg, cb) = n - line.start * fps, curve[n]
        off = max(abs(cr - r - dr * x), abs(cg - g - dg * x), abs(cb - b - db * x))
        if off > most:
            most, where = off, n / fps
    return where, most


def _knots(curve: list[Level], fps: float, line: _Line, gap: float, close: float) -> list[float]:
    """When the lamp needs a new command on its way along `line`. The first command, at its start, is not among them."""
    apart = max(gap, APART_S)
    out: list[float] = []
    todo = [(line, gap)]
    while todo:
        part, after = todo.pop()
        low, high = part.start + apart, part.end - after
        if low > high + 1e-9:
            continue
        long = part.end - part.start > LONGEST_GLIDE_S
        if long:
            where = (part.start + part.end) / 2
        else:
            where, off = _farthest(curve, fps, part)
            if off <= close:
                continue
        where = min(max(where, low), high)
        there = _at(curve, fps, where)
        out.append(where)
        todo += [(_Line(part.start, where, part.at, there), apart), (_Line(where, part.end, there, part.to), after)]
    return sorted(out)


def _mixed(a: Level, b: Level, share: float) -> Level:
    return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share, a[2] + (b[2] - a[2]) * share


def _at(curve: list[Level], fps: float, t: float) -> Level:
    place = min(max(0.0, t * fps), len(curve) - 1.0)
    n = min(int(place), max(0, len(curve) - 2))
    return _mixed(curve[n], curve[min(n + 1, len(curve) - 1)], place - n)


def _glide(curve: list[Level], fps: float, line: _Line) -> tuple[float, Level]:
    """How long the lamp should take on this way, and where to: straight to its end, or sooner to where the file is by then."""
    whole = line.end - line.start
    first = math.ceil(line.start * fps)
    last = max(first + 1, math.ceil(line.end * fps))
    moments = range(first, last, max(1, (last - first) // 20))
    best: tuple[float, float, Level] | None = None
    for seconds in (whole, *(s for s in SHORT_GLIDES_S if s < whole - 0.05)):
        to = line.to if seconds == whole else _at(curve, fps, line.start + seconds)
        off = 0.0
        for n in moments:
            share = min(1.0, max(0.0, (n / fps - line.start) / seconds))
            off += _apart(_mixed(line.at, to, share), curve[min(n, len(curve) - 1)]) ** 2
        if best is None or off < best[0] * 0.7 - 1e-9:  # a longer glide is smoother: only a clear difference counts
            best = off, seconds, to
    return best[1], best[2]


def plan(
    curve: list[Level], fps: float, *, top: float = 1.0, gap: float = 0.25, beats: Sequence[float] = (), bars: Sequence[float] = (), flashes: float = MOST_FLASHES
) -> list[Step]:
    """The commands for a lamp that takes one every `gap` seconds, so that it stays close to `curve` (see `levels`).

    `top` is the highest level of the lamp in this mode. `beats` and `bars`: when the song has them, in seconds of the file. The plan begins with a
    command at 0."""
    top = max(top, 1e-6)
    end = (len(curve) - 1) / fps
    jumps = _jumps(curve, fps, JUMP * top)
    times = [jump.t for jump in jumps]
    steps = [Step(0.0, 0.0, curve[0], True)]
    before = steps[0]
    for jump in [*(jump for jump in _chosen(jumps, curve, fps, gap, beats, bars, flashes) if jump.t >= gap), None]:
        if jump is None:
            until, goal = end, curve[-1]
        else:
            # A change that was left out because it came right before this one must not show up as a glide towards it.
            until, goal = jump.t, curve[jumps[bisect.bisect_right(times, max(before.t, jump.t - gap))].first]
        dark = _cut(jumps, curve, before, until, gap)
        if dark is not None:
            before = Step(before.t + gap, 0.0, dark, True)
            steps.append(before)
        steps += _between(curve, fps, before, until, goal, gap, top)
        if jump is not None:
            before = Step(jump.t, jump.seconds, curve[jump.last], True)
            if _apart(steps[-1].to, before.to) > SAME * top:  # else the lamp is there already, because it had no time to fall since the last one
                steps.append(before)
    return _without_flicker(steps, top, 1 / flashes)


def _without_flicker(steps: list[Step], top: float, apart: float) -> list[Step]:
    """Short glides can rise as quickly as a jump. Those that would make one flash more than allowed are left out, and what then changes nothing."""
    out, last = steps[:1], steps[0].t
    for step in steps[1:]:
        if _apart(step.to, out[-1].to) <= SAME * top:
            continue
        if step.seconds < apart and max(step.to) - max(out[-1].to) >= JUMP * top:
            if step.t - last < apart - 1e-6:
                continue
            last = step.t
        out.append(step)
    return out


def _cut(jumps: list[_Jump], curve: list[Level], before: Step, until: float, gap: float) -> Level | None:
    """Where the light goes if it is cut off sooner after a jump than the lamp can follow: the end of a flash. It follows as soon as it can, and at once."""
    if not before.jump or before.t + gap > until - gap + 1e-9:
        return None
    cut = next((jump for jump in jumps if not jump.rises and not jump.seconds and before.t < jump.t < before.t + gap - 1e-9), None)
    return None if cut is None or max(curve[cut.last]) >= max(before.to) else curve[cut.last]


def _between(curve: list[Level], fps: float, before: Step, until: float, goal: Level, gap: float, top: float) -> list[Step]:
    """The glides from one jump to the next. `goal` is the light just before that one."""
    start = max(before.t + gap, before.end)
    if start > until - gap + 1e-9:
        return []
    if _farthest(curve, fps, _Line(before.end, until, before.to, before.to))[1] <= CLOSE * top and _apart(before.to, goal) <= CLOSE * top:
        return []
    out: list[Step] = []
    now = before.to
    times = [start, *_knots(curve, fps, _Line(start, until, now, goal), gap, CLOSE * top), until]
    for a, b in zip(times, times[1:], strict=False):
        seconds, to = _glide(curve, fps, _Line(a, b, now, goal if b == until else _at(curve, fps, b)))
        if _apart(now, to) > SAME * top:
            out.append(Step(a, seconds, to))
            now = to
    return out


def joined(steps: list[Step], curve_at: Level, t: float, gap: float, seconds: float) -> tuple[Step, Step | None]:
    """How a lamp gets into its plan at second `t`, after the song started there or jumped there.

    The first command brings it to the file's light (`curve_at`) within `seconds`. If a glide is under way in the plan, the second one goes on with it."""
    i = bisect.bisect_right([step.t for step in steps], t) - 1
    if i < 0 or steps[i].end <= t + seconds:
        return Step(t, seconds, curve_at if i < 0 else steps[i].to), None
    first = max(gap, seconds)
    left = steps[i].end - t - first
    return Step(t, seconds, curve_at), Step(t + first, left, steps[i].to) if left > 0.1 else None
