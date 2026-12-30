"""Party with Darkness above the middle: light strikes and is gone (docs/adr/040).

The owner on 2026-12-30, with Party at Darkness 100: "there is still too much light in the room, and turning the lights down does not help, there is just
less of them. The changes have to be larger and the flashes faster. The lamps at the top should light up only briefly, quickly and strongly. Now they
glow." The numbers of twelve songs agreed with him: at 100, the flashes had half of their designed light, and what stood between them stayed.

So Darkness takes away what stands and gives to what strikes:

- **What stands goes** (`lamps`). A cell loses the mean of its light of the last STANDS_S. Light that has just come has nothing before it, so it stays
  whole. Light that stays is gone after that time, however slowly the design lets it fade.
- **What strikes gets strong.** The strongest hits of each lamp in the song become all the light that it gives in party. Weaker ones fall behind.
- **Every song gets as dark** (`_bend`), which was the owner's idea: the light of all lamps in the room is added up over the whole song, and weak hits fall
  so far behind that the sum is right. Before, one song had three times the light of another with the same setting.
- **A strip keeps an ember** of its design, so that nobody thinks it is broken. Spots go dark completely.
- **The curtain** keeps its pictures (`curtain`). Between the hits of its design, they get darker.

The rhythm is the design's: nothing lights up that the designer left dark, and nothing comes at another time. That is why this may also touch songs that
play as they were designed (docs/adr/039).

The values are the bytes of a lights file: the root of the light. `frontend/room_dark.js` does the same, and `tests/fixtures/darkness.json` holds both to
the same result. For an executor.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from itertools import accumulate

from .choreography import FPS, PICTURE_BYTES
from .lights_file import SHARES, SPOT, ModeLight

FROM = 50  # the setting Darkness: up to here, party is as designed or brighter
STANDS_S = 0.17
LEAST = 20  # a hit below this byte is none: 0.6 % of the light
STRONGEST = 0.9  # of a lamp's hits are weaker than the one that gets all its light, and those above it get all of it too
SONG_LIGHT = 0.02  # of their full light, all lamps give on average over a song at Darkness 100
BENDS = [1 + n / 10 for n in range(41)]  # how far weak hits fall behind the strong ones, from not at all
EMBER, FAINT, GLOWS = 0.02, 18, 55  # of a strip's designed light is always there, and at least this byte at Darkness 100: one step above dark. Below, more
NEAR_S = 0.5  # the curtain's light is compared with the brightest picture so close to it


def _whole(value: float) -> int:
    """The nearest whole number, as JavaScript rounds it."""
    return math.floor(value + 0.5)


def share(darkness: int) -> float:
    """How far the setting goes, 0 to 1."""
    return max(0.0, (darkness - FROM) / (100 - FROM))


def _left(tops: bytes, stands: int, much: float) -> list[int]:
    """The brightness of a cell at each moment without `much` of the mean of the `stands` moments before."""
    sums = [0] * stands + list(accumulate(tops, initial=0))
    return [max(0, _whole(top - much * (now - before) / stands)) for top, now, before in zip(tops, sums[stands:], sums, strict=False)]


class _Hits:
    """How often a lamp's cells have each brightness: as designed, and what is left of it when standing light is gone."""

    def __init__(self, tops: list[bytes], left: list[list[int]], much: float) -> None:
        self.count = sum(map(len, tops))
        self.designed, self.left = ([0] * 256 for _ in range(2))
        for value in range(256):
            self.designed[value] = sum(top.count(value) for top in tops)
        for one in left:
            for value in one:
                self.left[value] += 1
        self.least, self.most = LEAST * much, 255.0
        behind = int(STRONGEST * (sum(self.left[LEAST + 1 :]) - 1))
        for value in range(LEAST + 1, 256):
            if self.left[value] and behind < self.left[value]:
                self.most = value
                break
            behind -= self.left[value]
        self.top = 255**much * self.most ** (1 - much)

    def curve(self, bend: float) -> list[int]:
        """What becomes of each brightness: the strongest hits get all the light, and a hit that is hardly there gets none."""
        wide = self.most - self.least
        return [min(255, _whole(self.top * ((value - self.least) / wide) ** bend)) if value > self.least else 0 for value in range(256)]

    @staticmethod
    def light(often: list[int], curve: Sequence[int], count: int) -> float:
        """The mean light over the song, as a share of all that the lamp gives."""
        return sum(n * SHARES[value] for n, value in zip(often, curve, strict=True)) / max(1, count)


def _bend(lamps: list[_Hits], much: float) -> float:
    """How far weak hits have to fall behind, so that the lamps together give no more light in the song than they should."""
    designed = sum(one.light(one.designed, range(256), one.count) for one in lamps) / len(lamps)
    enough = designed ** (1 - much) * min(designed, SONG_LIGHT) ** much
    return next((b for b in BENDS if sum(one.light(one.left, one.curve(b), one.count) for one in lamps) / len(lamps) <= enough), BENDS[-1])


def lamps(mode: ModeLight, darkness: int, there: Collection[str] = ()) -> ModeLight:
    """The light of a mode with only its hits. Its colours stay. `there`: the lamps that the room has. The file may know more; their light does not
    count. None: all of them."""
    if not (much := share(darkness)):
        return mode
    data, size, out = bytes(mode.moments), mode.everything.size, bytearray(mode.moments)
    stands, faint = max(2, _whole(STANDS_S * mode.fps)), FAINT + GLOWS * (1 - much)
    ember = [min(value, max(_whole(faint), _whole(value * math.sqrt(EMBER)))) if value > LEAST else 0 for value in range(256)]
    found = []
    for light in mode.lights:
        cells = [[data[at + c :: size] for c in range(3)] for at in range(light.at, light.at + light.size, 3)]
        tops = [bytes(map(max, *cell)) for cell in cells]
        left = [_left(top, stands, much) for top in tops]
        found.append((light, cells, tops, left, _Hits(tops, left, much)))
    bend = _bend([hits for light, *_rest, hits in found if light.id in there] or [hits for *_rest, hits in found], much)
    for light, cells, tops, left, hits in found:
        curve = hits.curve(bend)
        for place, (cell, top, one) in enumerate(zip(cells, tops, left, strict=True)):
            now = [curve[hit] if light.kind == SPOT else max(curve[hit], ember[was]) for hit, was in zip(one, top, strict=True)]
            for c, values in enumerate(cell):
                out[light.at + 3 * place + c :: size] = bytes([value * new // was if was else 0 for value, was, new in zip(values, top, now, strict=True)])
    return mode.lit(memoryview(bytes(out)))


def curtain(pictures: bytes, darkness: int) -> bytes:
    """The curtain's pictures, darker the further their light is below that of the brightest one around them."""
    if not (much := share(darkness)):
        return pictures
    each = [pictures[at : at + PICTURE_BYTES] for at in range(0, len(pictures), PICTURE_BYTES)]
    light, near = [sum(picture) for picture in each], _whole(NEAR_S * FPS)
    out = []
    for n, picture in enumerate(each):
        most = max(light[max(0, n - near) : n + near + 1])
        gate = (light[n] / most) ** much if most else 1.0
        out.append(picture if gate > 0.995 else picture.translate(bytes(int(value * gate + 0.5) for value in range(256))))
    return b"".join(out)
