"""Who shows the beat in party, and what the strips do while the room is dark (docs/adr/038).

The owner on 2026-12-30, after the version in which light shot along the strips on every beat: "these swings in time with the beat make me sick, they are
boring by half of the song. The beat can be shown in other ways, with brightness for example, and one light can mark it while the others complement it."
On 78 to 91 % of the beats of a song in party, a light had run along his strips; the designs did that on 15 to 30 %. So:

- **The beat is brightness** (`beaten`). Light that stands is brightest on the beat. Nothing moves because of a beat that the design does not move.
- **One part of the room marks it, the other breathes** (`roles`). If the curtain's or the lamps' design carries the beat already, the other side only
  breathes. If neither does, they take turns with the parts of the song. In the strongest part, both mark it.
- **A dark room is the end of the picture** (`Glow`). The strips have the colours that the curtain's nearer edge had a moment ago, weak and slow, and
  are dark when nothing is there. A strip that continues the picture itself (the file's `wings`) plays on, only weaker.

Everything is a function of the song's time. The values are the bytes of a lights file: the root of the light. `frontend/room_dark.js` does the same.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from .choreography import FPS, PICTURE_BYTES
from .lights_file import PARTY, SPOT, ModeLight

KEEPS = (6, 30)  # moments that a beat takes at least and at most
FALL_S = 0.35  # how fast the light falls after a beat
WEAKER = 0.8  # of its light is there on the beats that do not begin a bar
SLOW_BEAT_S = 1.2  # longer than any beat: here the beats stop for a while
LEAST_GAP_S = 0.34  # at most three pulses a second (WCAG 2.3.1)
BREATHES = 0.85  # how far light falls that only breathes with the beat
MARKS, DEEPER = 0.6, 0.35  # and light that marks it, at Darkness 0 and how much more at 100
ALONE = 0.4  # of that way the curtain falls less while the room is dark: there, it is the only light
CARRIES = 0.4  # a design whose light changes this much within a beat shows the beat already
WIDE = 7  # columns of the curtain that a strip continues
DRIFTS_S, EASES = 1.2, 0.12  # the glow takes this long to the end of a strip, and follows the picture by this share with each of its pictures
IN_PARTY = 0.4  # of the glow in normal: in party, the same share is much more light
UNKNOWN_BEAT_S = 1.0  # where nobody knows the beats
STEPS = 16  # of brightness


class Run(NamedTuple):
    """How a strip lies to the curtain."""

    back: bool = False  # its last cell is the nearer end
    side: float = 0.5  # which part of the curtain it continues, from 0 at its left edge to 1


def run_of(way: Sequence[float], side: Sequence[float]) -> Run:
    """From a lamp's settings: how far its first and last cell are from the curtain, and beside which part of it."""
    back = way[1] < way[0] - 0.1
    return Run(back, side[1 if back else 0])


def _whole(value: float) -> int:
    """The nearest whole number, as JavaScript rounds it."""
    return math.floor(value + 0.5)


_DIMMED = [bytes(_whole(value * step / STEPS) for value in range(256)) for step in range(STEPS + 1)]


# ------------------------------------------------------------------ the beat
def pulse_beats(beats: Sequence[float]) -> list[float]:
    """The beats that pulse: in a fast song, every second one."""
    return [beat for n, beat in enumerate(beats) if not (n % 2 and beat - beats[n - 1] < LEAST_GAP_S)]


def level(since: float, gap: float, strong: bool, low: float) -> float:
    """How much of its light standing light has `since` seconds after a beat, in light. `gap`: until the next beat. `low`: how far it falls."""
    share = low + ((1.0 if strong else WEAKER) - low) * max(0.0, 1 - since / FALL_S)
    if gap > SLOW_BEAT_S:  # nobody knows a beat for a while: the light comes back
        share = max(share, low + (1 - low) * min(1.0, max(0.0, since - FALL_S)))
    return share


class Beats:
    """Where the moments of a song are between its beats."""

    def __init__(self, beats: Sequence[float], bars: Sequence[float]) -> None:
        self.marks = pulse_beats(beats)
        self.strong = {_whole(bar * 1000) for bar in bars}

    def at(self, t: float) -> tuple[int, float, float]:
        """The number of the last beat, the seconds since then and until the next one from there. Where nobody knows the beats, there is one a second."""
        k = bisect.bisect_right(self.marks, t) - 1
        if k < 0:
            return -1 - int((self.marks[0] - t) / UNKNOWN_BEAT_S) if self.marks else int(t / UNKNOWN_BEAT_S), t % UNKNOWN_BEAT_S, UNKNOWN_BEAT_S
        since, gap = t - self.marks[k], self.marks[k + 1] - self.marks[k] if k + 1 < len(self.marks) else UNKNOWN_BEAT_S
        if since >= gap or gap > SLOW_BEAT_S and since >= UNKNOWN_BEAT_S:
            return k + 100_000 + int(since / UNKNOWN_BEAT_S), since % UNKNOWN_BEAT_S, UNKNOWN_BEAT_S
        return k, since, min(gap, UNKNOWN_BEAT_S) if gap > SLOW_BEAT_S else gap

    def starts_bar(self, k: int) -> bool:
        return not self.strong or not 0 <= k < len(self.marks) or _whole(self.marks[k] * 1000) in self.strong

    def usual(self, t: float) -> float:
        """How long a beat is around second `t`."""
        k = min(max(bisect.bisect_right(self.marks, t), 1), len(self.marks) - 1)
        return min(1.0, max(0.25, self.marks[k] - self.marks[k - 1])) if len(self.marks) > 1 else 0.5


def _less(moments: Sequence[bytes], beat: int, shares: Sequence[float]) -> list[bytes]:
    """Each moment without a share of the mean light of the `beat` moments up to it: light that stands gets darker by that share, light that has just
    come keeps all it has. A cell gets darker as a whole, so its colour stays.

    Large integers with 16 bits for each cell do a whole moment at once."""
    cells = len(moments[0]) // 3
    ones = int.from_bytes(b"\1\0" * cells, "little")
    guard, low, out, wide, total = ones << 8, ones * 255, [], [], 0
    for n, moment in enumerate(moments):
        tops = bytes(map(max, moment[0::3], moment[1::3], moment[2::3]))
        spread = bytearray(2 * cells)
        spread[::2] = tops
        wide.append(int.from_bytes(spread, "little"))
        total += wide[n] - (wide[n - beat] if n >= beat else 0)
        part = int(256 * shares[n] / beat)  # the sum of the brightest values times this fits in 16 bits
        if not part:
            out.append(moment)
            continue
        rest = (wide[n] | guard) - (((total * part) >> 8) & low)  # the guard bit of a cell is gone if more was taken than there was
        rest &= ((rest >> 8) & ones) * 255
        kept = rest.to_bytes(2 * cells, "little")[::2]
        gains = [_whole(STEPS * left / top) if left else 0 for left, top in zip(kept, tops, strict=True)]
        lit = bytearray(len(moment))
        for c in range(3):
            lit[c::3] = bytes([_DIMMED[gain][value] for gain, value in zip(gains, moment[c::3], strict=True)])
        out.append(bytes(lit))
    return out


def _moments(mode: ModeLight, first: int, last: int) -> list[bytes]:
    size = mode.everything.size
    return [bytes(mode.moments[n * size : (n + 1) * size]) for n in range(first, last)]


def _length(mode: ModeLight, seconds: float) -> int:
    return min(KEEPS[1], max(KEEPS[0], _whole(seconds * mode.fps)))


def swing(light: Sequence[float], rate: float, beats: Beats, start: float, end: float) -> float:
    """How much light changes within a beat between two seconds of the song, 0 to 1: the median of all beats there."""
    found = []
    for beat, following in zip(beats.marks, beats.marks[1:], strict=False):
        if beat < start - 0.01 or following > end + 0.01:
            continue
        inside = light[_whole(beat * rate) : _whole(following * rate)]
        if len(inside) > 2 and (most := max(inside)) > 0:
            found.append(1 - min(inside) / most)
    return sorted(found)[len(found) // 2] if found else 0.0


class Role(NamedTuple):
    """How far light that stands falls after each beat in a part of the song."""

    start: float
    end: float
    curtain: float
    lamps: float


def roles(
    parts: Sequence[tuple[float, float, str, bool]], curtain: Sequence[float], curtain_rate: float, lamps: Sequence[float], rate: float, beats: Beats,
    share: float, strongest: str,
) -> list[Role]:
    """Who marks the beat in each part: (start, end, letter, whether the room is open). The same letter always gets the same role. `curtain`, `lamps`:
    how much light the design gives them at each moment. `share`: the setting Darkness, 0 to 1. `strongest`: the letter of the strongest part.

    In a dark room, the curtain marks the beat in every second of the parts that sound different. In the others nobody does: a beat that is shown
    from the first second to the last is no longer seen."""
    low, turns, decided, quiet, out = MARKS - DEEPER * share, 0, {}, {}, []
    for start, end, letter, is_open in parts:
        if not is_open:
            marked = quiet.setdefault(letter, len(quiet) % 2 == 1)
            out.append(Role(start, end, low + ALONE * (1 - low) if marked else BREATHES, BREATHES))
            continue
        if letter not in decided:
            ours, theirs = swing(curtain, curtain_rate, beats, start, end), swing(lamps, rate, beats, start, end)
            if letter == strongest:
                decided[letter] = low, low
            elif max(ours, theirs) > CARRIES:
                decided[letter] = (1.0, BREATHES) if ours > theirs else (BREATHES, 1.0)
            else:
                decided[letter] = (low, BREATHES) if turns % 2 == 0 else (BREATHES, low)
                turns += 1
        out.append(Role(start, end, *decided[letter]))
    return out


def beaten(mode: ModeLight, first: int, last: int, beats: Beats, low: float) -> bytes:
    """The moments `first` to `last` of a mode, whose standing light falls to `low` after each beat. What moves stays as it is."""
    moments = _moments(mode, first, last)
    if not moments or low >= 1 or not beats.marks:
        return b"".join(moments)
    shares = []
    for n in range(first, last):
        k, since, gap = beats.at(n / mode.fps + 1e-6)
        shares.append(1 - math.sqrt(level(since, gap, beats.starts_bar(k), low)))
    return b"".join(_less(moments, _length(mode, beats.usual(first / mode.fps)), shares))


# ------------------------------------------------------------------ the end of the picture
def small_share(dark: float) -> float:
    """The most light of a strip while the room is dark, as a share of the lamp's in this mode. `dark`: the setting Darkness, 0 to 1."""
    return 0.5 - 0.3 * dark


class Glow:
    """The colours that one side of the curtain had, as light that comes slowly and goes slowly."""

    def __init__(self, pictures: bytes, side: float) -> None:
        first, self.values = 3 * _whole(side * (20 - WIDE)), []
        sums = []
        for at in range(0, len(pictures) - PICTURE_BYTES + 1, PICTURE_BYTES):
            rows = [pictures[row + first : row + first + 3 * WIDE] for row in range(at, at + PICTURE_BYTES, 60)]
            joined = b"".join(rows)
            sums.append((sum(joined[0::3]), sum(joined[1::3]), sum(joined[2::3])))
        most = sorted(max(one) for one in sums)[int(0.95 * (len(sums) - 1))] if sums else 0
        now = (0.0, 0.0, 0.0)
        for one in sums:
            aim = tuple(min(1.0, value / most) if most else 0.0 for value in one)
            now = tuple(a + (b - a) * EASES for a, b in zip(now, aim, strict=True))
            self.values.append(now)

    def at(self, t: float) -> tuple[float, float, float]:
        """In light, 0 to 1."""
        return self.values[min(len(self.values) - 1, max(0, _whole(t * FPS)))] if self.values else (0.0, 0.0, 0.0)


def glowing(mode: ModeLight, first: int, last: int, share: float, runs: Mapping[str, Run], wings: Sequence[str], glows: dict[float, Glow], pictures: bytes, left: bytes) -> bytes:
    """The moments `first` to `last` while the room is dark. `left`: what remains of the designed light, which counts for the lamps in `wings` and for
    spots. The other strips get the end of the picture, from the curtain's edge outwards."""
    out, size, most = bytearray(left), mode.everything.size, small_share(share) * (IN_PARTY if mode.id == PARTY else 1.0)
    for light in mode.lights:
        if light.kind == SPOT or light.id in wings:
            continue
        run = runs.get(light.id, Run())
        if run.side not in glows:
            glows[run.side] = Glow(pictures, run.side)
        glow = glows[run.side]
        places = [(cell + 0.5) / light.cells for cell in range(light.cells)]
        late = [DRIFTS_S * (1 - x if run.back else x) for x in places]
        for n in range(first, last):
            t, at = n / mode.fps, (n - first) * size + light.at
            for cell in range(light.cells):
                for c, value in enumerate(glow.at(t - late[cell])):
                    place = at + 3 * cell + c
                    out[place] = max(out[place], _whole(255 * math.sqrt(value * most)))
    return bytes(out)


def spread(x: float, way: float, back: bool) -> float:
    """How much of its light a place of a strip has while the room opens: the light fills it from the curtain. `way`: from 0 to 1."""
    x = 1 - x if back else x
    return min(1.0, max(0.0, (1 - (1 - way) ** 2) * 1.3 - x) / 0.3)


__all__ = ["Beats", "Glow", "Role", "Run", "beaten", "glowing", "level", "pulse_beats", "roles", "run_of", "small_share", "spread", "swing"]
