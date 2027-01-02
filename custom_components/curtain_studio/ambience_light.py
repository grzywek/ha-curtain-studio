"""The moods of the ambience (docs/adr/050): what is in their files, and what the curtain and the lamps show of them.

`tools/ambience/make.py` draws a mood ahead and writes it into `ambience/<id>.csam`:

| Bytes | Content |
|---|---|
| 0-3 | `CSAM` |
| 4 | the version, 1 |
| 5-8 | the header length in bytes, big-endian |
| next | the header, JSON in UTF-8: `id`, `name`, `about`, `colours` (for its button), `seconds`, `repeats`, `curtain_fps`, `lamps_fps`, `cells` |
| the rest | compressed with zlib: the curtain's pictures, then the moments of the lamps |

- **`repeats`** is the second at which the mood begins again after its end: 0 for a loop, and later for Dawn, which stays a bright morning. It is null for
  Dusk, which ends in the dark.
- **A picture** has red, green and blue of 20 × 20 LEDs, as the curtain gets them (docs/choreography-format.md).
- **A moment** of the lamps has red, green and blue for each of `cells` places along one long way, and then for SPOTS lamps. Like in a lights file, a
  byte *b* is (*b* / 255)² of a lamp's light.

Nobody knows the room when a mood is drawn. So the strips are windows onto the same way: each begins where its distance from the curtain says, and those
on the other side of the room begin further along. Single lamps on the curtain's left side are warm, because people sit in their light; those on the right
side have the colours of the mood. In the owner's room, the sofa is on the left.

Between two pictures, a player mixes the bytes of both. Pure Python: 1,200 values take about 0.1 ms.
"""

from __future__ import annotations

import json
import math
import zlib
from pathlib import Path
from typing import Any

from .clock import REAL_TIME, TimeSource
from .live_light import LiveLight
from .lights_file import NORMAL

FOLDER = Path(__file__).parent / "ambience"
MAGIC, VERSION = b"CSAM", 1
PICTURE_BYTES = 20 * 20 * 3
WARM, FIRST, SECOND = range(3)  # the lamps of a moment
SPOTS = 3
CELLS_A_METRE = 14  # along the way
ACROSS = 23  # cells from a strip on one side of the room to one on the other
COLOURED_FROM = 0.6  # of the way from the curtain's left side to its right one
LIGHT = [(b / 255) ** 2 for b in range(256)]


class Mood:
    """A file that was read."""

    def __init__(self, data: bytes) -> None:
        """Raises ValueError."""
        if data[:4] != MAGIC or data[4] != VERSION:
            raise ValueError("This is no mood of this version.")
        size = int.from_bytes(data[5:9], "big")
        head = json.loads(data[9 : 9 + size])
        self.id, self.name, self.about = str(head["id"]), str(head["name"]), str(head["about"])
        self.seconds, self.repeats = float(head["seconds"]), head["repeats"]
        self.curtain_fps, self.lamps_fps, self.cells = float(head["curtain_fps"]), float(head["lamps_fps"]), int(head["cells"])
        body = memoryview(zlib.decompress(data[9 + size :]))
        self.pictures, self.moments = round(self.seconds * self.curtain_fps), round(self.seconds * self.lamps_fps)
        self._moment = 3 * (self.cells + SPOTS)
        if len(body) != self.pictures * PICTURE_BYTES + self.moments * self._moment:
            raise ValueError(f"The mood {self.id} does not have the length that it says.")
        self._curtain, self._lamps = body[: self.pictures * PICTURE_BYTES], body[self.pictures * PICTURE_BYTES :]

    def over(self, t: float) -> bool:
        return self.repeats is None and t >= self.seconds

    def _between(self, t: float, fps: float, count: int) -> tuple[int, int, float]:
        t = max(0.0, t)
        if self.repeats is None:
            first = min(int(t * fps), count - 1)
            return first, min(first + 1, count - 1), t * fps - math.floor(t * fps)
        if t >= self.seconds:
            t = self.repeats + (t - self.repeats) % (self.seconds - self.repeats)
        first = min(int(t * fps), count - 1)
        return first, first + 1 if first + 1 < count else round(self.repeats * fps), t * fps - math.floor(t * fps)

    def picture(self, t: float) -> list[float]:
        """The curtain at second `t` of the mood: red, green and blue of every LED, 0 to 255."""
        first, second, share = self._between(t, self.curtain_fps, self.pictures)
        a, b = (self._curtain[n * PICTURE_BYTES : (n + 1) * PICTURE_BYTES] for n in (first, second))
        return [x + (y - x) * share for x, y in zip(a, b, strict=True)]

    def light(self, t: float, cells: list[int], out: list[float]) -> None:
        """Put the light of these places at second `t` into `out`, as shares of what the lamp gives. Places from `cells` on are the single lamps."""
        first, second, share = self._between(t, self.lamps_fps, self.moments)
        a, b = first * self._moment, second * self._moment
        lamps = self._lamps
        out.clear()
        for cell in cells:
            for n in range(3 * cell, 3 * cell + 3):
                now = lamps[a + n]
                out.append(((now + (lamps[b + n] - now) * share) / 255) ** 2 if share else LIGHT[now])


def read(mood: str) -> Mood:
    """For an executor. Raises OSError and ValueError."""
    return Mood((FOLDER / f"{mood}.csam").read_bytes())


def heads() -> list[dict[str, Any]]:
    """What the page and Home Assistant show of all moods, in the order of `ambience/order.json`. For an executor."""
    found = []
    for mood in json.loads((FOLDER / "order.json").read_text(encoding="utf-8")):
        with (FOLDER / f"{mood}.csam").open("rb") as file:
            head = json.loads(file.read(int.from_bytes(file.read(9)[5:9], "big")))
        minutes = None if head["repeats"] == 0 else round(head["seconds"] / 60)
        found.append({"id": head["id"], "name": head["name"], "about": head["about"], "colours": head["colours"], "minutes": minutes})
    return found


def places(lamps: list[dict[str, Any]], cells: int) -> dict[str, list[int]]:
    """Which places of the way each lamp shows. `cells`: how many the mood has."""
    out, coloured = {}, 0
    for lamp in lamps:
        (near, far), (start, end) = lamp["way"], lamp["side"]
        if "wled" not in lamp:
            right = (start + end) / 2 > COLOURED_FROM
            out[lamp["id"]] = [cells + ((FIRST, SECOND)[coloured % 2] if right else WARM)] * lamp["cells"]
            coloured += right
            continue
        first, step = round(min(near, far) * CELLS_A_METRE + start * ACROSS), -1 if far < near else 1
        along = range(first, first + lamp["cells"])[::step]
        out[lamp["id"]] = [_back(n, cells) for n in along]
    return out


def _back(place: int, cells: int) -> int:
    """Beyond its end, the way comes back: a longer strip shows no seam."""
    place %= 2 * cells
    return place if place < cells else 2 * cells - 1 - place


class AmbienceLight(LiveLight):
    """The lamps, in the place of a song's lights file. A mood looks the same in all lighting modes, and has a brightness of its own."""

    bright_as = NORMAL

    def __init__(self, mood: Mood, since: float, lamps: list[dict[str, Any]], *, time: TimeSource = REAL_TIME) -> None:
        """`since`: when the mood began, in the time of the room."""
        self.mood, self.since = mood, since
        self._places: dict[str, list[int]] = {}
        super().__init__(lambda: None, lamps, beats=lambda: ((), ()), time=time)

    def arrange(self, lamps: list[dict[str, Any]]) -> None:
        super().arrange(lamps)
        self._places = places(lamps, self.mood.cells)

    def put(self, mode: str, t: float, out: list[float], lamp: str) -> None:
        self.mood.light(t - self.since, self._places[lamp], out)


# A dim light has only a few steps. If all LEDs took the next one together, a slow change would be seen as a jump. So each rounds at a place of its own.
ROUNDS = [(x * 0.7548777 + y * 0.5698403 + 0.5) % 1.0 for y in range(20) for x in range(20) for _ in range(3)]


def on_curtain(mood: Mood, t: float, share: float) -> list[int]:
    """The curtain's picture at second `t` of a mood, with this share of its light."""
    out = []
    for value, at in zip(mood.picture(t), ROUNDS, strict=True):
        value *= share
        out.append(int(value + (at if value >= 2 else 0.5)))  # close to dark, single LEDs would stand out
    return out


__all__ = ["AmbienceLight", "Mood", "heads", "on_curtain", "places", "read"]
