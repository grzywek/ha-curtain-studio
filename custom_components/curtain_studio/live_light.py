"""Light for the room while a show plays, from what its curtain shows: for songs without a lights file (docs/adr/033).

A lights file is made ahead and knows the whole song. A scene, an album's colours, a drawing or the singing app's colours are known only when they are
there. `LiveLight` takes the place of a `LightsFile` for them: it has the lamps of the settings and all three modes. Its look is that of the worker's
automatic light (`choreography/auto_lights.py` there), without what needs the future or the whole song.

- **Normal:** the picture flows out of the curtain. Each cell shows what its place on the curtain showed when the light left it: 12.8 m a second, or
  6.4 m a beat if the beats are known.
- **Calm:** two colours of the picture drift slowly through the room. The brightness stays above CALM_LEAST and has no jumps.
- **Party:** a light runs through the room on each beat, and the first beat of a bar hits everything. Without beats, the picture flows with more
  contrast.
- **Darkness** (docs/adr/034): in normal and party, the lamps play only while the picture is bright for this song, and are dark otherwise. Nobody knows
  what is still to come, so `_Room` learns from the last half minute what bright means. It opens and closes the room on the first beat of a bar.

No cell flashes more than three times in any second, in party either: a rise that comes too soon is held back (`_Limit`). The bursts beyond that, which
docs/adr/033 allows for party, need somebody who designs them.

Values are those of a lights file until the end: 0 to 1 for a byte of 0 to 255, and their square is the light. This is plain Python, because Home
Assistant has no numpy, and it runs in the event loop: 139 cells take about 0.1 ms on a fast computer.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from .clock import REAL_TIME, TimeSource
from .darkness import BLACK as DARK_FROM, GLOW, LEAST_S as LEAST_STRETCH_S, LONGEST_DARK_S, MOST_DARK
from .lamp_plan import MOST_FLASHES
from .lamps import WHITE
from .party import small, small_share
from .lights_file import CALM, NORMAL, PARTY, SPOT, STRIP, Light

SIDE = 20
ROW = SIDE * 3
PICTURE_BYTES = SIDE * ROW
WIDE = 7  # columns of the curtain that light one place
PLACES = SIDE + 1 - WIDE
PALE = 0.8  # so much of its white is taken out of a colour: on a wall, pale colours all look like the same grey

SPEED = 12.8  # metres a second
BEAT_WAY = 6.4  # metres a beat
BEAT_S = (0.3, 0.75)  # and a beat counts as no shorter and no longer than this
KEEP_S = 3.0
BLEND_S = 0.1  # a new picture takes so long to follow the one before, on its way through the room
LEAST = 0.01 * 255 * PICTURE_BYTES  # a picture with less light is dark, and not a full one in a dark song
FORGET_S = 30.0  # until a bright picture does not count any more for what is bright

SLOW_S = 4.0  # the time constant of the calm colours
WATCH_S = 0.1  # how often their picture is looked at
HUE_S = 2.0  # how long a hue counts
SHARED = 0.05  # a second colour has at least so much of the picture: less than one of its 14 places
CALM_LEAST, CALM_MORE = 0.45, 0.35
COMES_S = 3.0  # calm light that begins later than the show fades in

FORCE_S = 1.5
LEARNS_S = 25.0  # how fast the limit between a bright and a dark picture moves
CLEARLY = 0.02  # above the limit or below it, before the room opens or closes
OPENS_S = {NORMAL: 0.6, PARTY: 0.05}
CLOSES_S = {NORMAL: 2.0, PARTY: 0.4}
TAIL_M = 1.5  # the light that runs through the room in party
HIT_S = 0.22
FLASH = 0.1  # of the lamp's light: a smaller rise is no flash (WCAG 2.3.1)

Colour = tuple[float, float, float]
BLACK: Colour = (0.0, 0.0, 0.0)
Beats = Callable[[], tuple[Sequence[float], Sequence[float]]]  # all beats and the first ones of the bars, in seconds of the song


def _clear(r: float, g: float, b: float) -> Colour:
    """A colour at full light and without most of its white."""
    white = PALE * min(r, g, b)
    top = max(r, g, b) - white
    return BLACK if top < 1e-9 else ((r - white) / top, (g - white) / top, (b - white) / top)


def _hue(colour: Colour) -> int:
    """Which of 12 hues a clear colour has."""
    r, g, b = colour
    high, spread = max(colour), max(max(colour) - min(colour), 1e-6)
    turn = (g - b) / spread % 6 if high == r else (b - r) / spread + 2 if high == g else (r - g) / spread + 4
    return int(turn * 2 + 0.5) % 12


class _Cells(NamedTuple):
    """Where a lamp's cells are."""

    offset: float  # seconds that the lamp gets its light earlier
    far: list[float]  # metres from the curtain
    seconds: list[float]  # how much later the picture is there
    beats: list[float]  # the same in beats. The lamp begins on a beat or between two
    place: list[int]  # which place of the curtain it continues
    drift: list[float]  # where it is in the wave of the calm colours


class _Beat(NamedTuple):
    number: int
    way: float  # to the next one, 0 to 1
    gap: float
    hit: float  # 1 on the first beat of a bar, then less


class _Limit:
    """No more than MOST_FLASHES in any second for each cell. A flash is a rise by FLASH after a fall by as much.

    In normal, they are evenly spaced. In party they may be closer together, so that the first beat of a bar can hit a lamp right after the light of the
    beat before has passed it."""

    def __init__(self, cells: int) -> None:
        self.cells = cells
        self._rises = [False] * cells
        self._turn = [0.0] * cells  # the last extreme: the highest light of a rise, the lowest one of a fall
        self._rose_at = [[-1e9] * round(MOST_FLASHES) for _ in range(cells)]  # the last ones

    def put(self, out: list[float], now: float, *, evenly: bool) -> None:
        rises, turn, rose_at = self._rises, self._turn, self._rose_at
        which, apart = (-1, 1 / MOST_FLASHES - 1e-6) if evenly else (0, 1.0 - 1e-6)
        for n, top in enumerate(map(max, out[0::3], out[1::3], out[2::3])):
            if rises[n]:
                if top > turn[n]:
                    turn[n] = top
                elif top < turn[n] - FLASH:
                    rises[n], turn[n] = False, top
            elif top < turn[n]:
                turn[n] = top
            elif top > turn[n] + FLASH:
                if now - rose_at[n][which] >= apart:
                    rises[n], turn[n] = True, top
                    rose_at[n] = [*rose_at[n][1:], now]
                else:
                    less = (turn[n] + FLASH) / top
                    out[3 * n : 3 * n + 3] = [value * less for value in out[3 * n : 3 * n + 3]]


class _Room:
    """Whether the lamps play now: only for the brightest part of a song, as large as the setting Darkness leaves it."""

    def __init__(self) -> None:
        self._limit = 0.5  # of the picture's force: below it, the room is dark
        self._open = False
        self._turned_at = -1e9
        self._at: float | None = None
        self._bar = -1
        self._gate = 0.0
        self._mode = ""

    def gate(self, now: float, force: float, bar: int | None, mode: str, dark: float) -> float:
        """How much of their light the lamps give now. `force`: how strong the picture is, 0 to 1. `bar`: which bar of the song it is, or None if nobody
        knows. `dark`: the setting, 0 to 1."""
        if not dark:
            self._at = None
            return 1.0
        if self._at is None or mode != self._mode:
            self._open, self._mode, self._gate = force > self._limit, mode, 1.0 if self._at is None else self._gate
            self._at, self._turned_at = now, now
        since, self._at = min(1.0, now - self._at), now
        # The limit rises while the picture is above it, and falls while it is below, in such steps that it is below for the wanted share of the time.
        self._limit = min(0.98, max(0.02, self._limit + since / LEARNS_S * (MOST_DARK * dark - (force < self._limit))))
        new_bar, self._bar = bar is None or bar != self._bar, -1 if bar is None else bar
        opens = force > self._limit + (-CLEARLY if self._open else CLEARLY) or (not self._open and now - self._turned_at > LONGEST_DARK_S)
        if opens != self._open and new_bar and now - self._turned_at >= LEAST_STRETCH_S:
            self._open, self._turned_at = opens, now
        way = since / (OPENS_S if self._open else CLOSES_S)[mode]
        self._gate = min(1.0, self._gate + way) if self._open else max(0.0, self._gate - way)
        left = GLOW * max(0.0, 1 - dark / DARK_FROM[mode]) ** 2
        return left + (1 - left) * self._gate * self._gate


class LiveMode:
    """What the lamps do in one mode: the part of a `ModeLight` that `RoomLamps` uses."""

    curtain_fps = None

    def __init__(self, light: LiveLight, mode: str) -> None:
        self.id = mode
        self._light = light

    def shares(self, t: float, out: list[float], light: Light) -> None:
        """Put red, green and blue of a lamp's cells at second `t` of the song into `out`, as shares of its light in this mode."""
        self._light.put(self.id, t, out, light.id)

    def picture(self, t: float) -> bytes | None:
        """The curtain keeps its own pictures."""
        return None


class LiveLight:
    """The room's light for one show, from its curtain's pictures."""

    def __init__(
        self, look: Callable[[], bytes | None], lamps: list[dict[str, Any]], *, beats: Beats, time: TimeSource = REAL_TIME,
        dark: Callable[[str], float] = lambda _mode: 0, calm: Callable[[], tuple[float, ...]] = lambda: (0.0, 0.0, 0.0),
    ) -> None:
        """`look`: the picture that the curtain shows now, as linear light in rows from the top left, or None. `lamps`: from `lamps.check`. `dark`: the
        owner's setting Darkness for a mode, 0 to 100. `calm`: how much brighter the calm colours of strips and spots get, and how much of them is white
        (`lamps.fuller`)."""
        self.time = time
        self._look, self._beats, self._dark, self._for_calm = look, beats, dark, calm
        self._turn: dict[str, int] = {}  # which turn each lamp takes among those of its kind
        self._room, self._gate, self._gate_for = _Room(), 1.0, (-1e9, "")
        self.modes = {mode: LiveMode(self, mode) for mode in (CALM, NORMAL, PARTY)}
        self.by_id: dict[str, Light] = {}
        self._cells: dict[str, _Cells] = {}
        self._limits: dict[str, _Limit] = {}
        self._keep_s, self._farthest = KEEP_S, TAIL_M
        # The pictures of the last seconds: when each was there, and its 14 colours from left to right.
        self._at: list[float] = []
        self._colours: list[list[Colour]] = []
        self._picture: bytes | None = None
        self._bright = LEAST
        self._looked_at = -1e9
        # What is slow
        self._level = 0.0  # how bright the picture is, 0 to 1
        self._calm_level = self._force = 0.0
        self._hues = [0.0] * 12
        self._sums = [[0.0, 0.0, 0.0] for _ in range(12)]
        self._aim: tuple[Colour, Colour] | None = None  # the two colours of the picture
        self._one: Colour | None = None  # and those of the calm light, which follow them slowly
        self._two: Colour = BLACK
        self._came_at = -1e9
        self._watched_at: float | None = None
        self.arrange(lamps)

    def arrange(self, lamps: list[dict[str, Any]]) -> None:
        """Take over other settings of the lamps."""
        self.by_id, self._cells, before = {}, {}, self._limits
        self._limits = {}
        at = 0
        for lamp in lamps:
            cells = lamp["cells"]
            self.by_id[lamp["id"]] = Light(lamp["id"], STRIP if "wled" in lamp else SPOT, cells, at)
            at += 3 * cells
            along = [(n + 0.5) / cells for n in range(cells)]
            far = [lamp["way"][0] + (lamp["way"][1] - lamp["way"][0]) * share for share in along]
            side = [lamp["side"][0] + (lamp["side"][1] - lamp["side"][0]) * share for share in along]
            near = min(far)
            first = round(near / BEAT_WAY * 2) / 2
            self._cells[lamp["id"]] = _Cells(
                lamp["offset_ms"] / 1000, far, [way / SPEED for way in far], [first + (way - near) / BEAT_WAY for way in far],
                [min(PLACES - 1, int(share * PLACES)) for share in side], [way * 0.9 + (share - 0.5) * 0.7 for way, share in zip(far, side, strict=True)],
            )
            limit = before.get(lamp["id"])
            self._limits[lamp["id"]] = limit if limit is not None and limit.cells == cells else _Limit(cells)
        for kind in (STRIP, SPOT):
            self._turn.update({name: n for n, name in enumerate(light.id for light in self.by_id.values() if light.kind == kind)})
        ways = [way for cells in self._cells.values() for way in cells.far]
        self._farthest = max(ways, default=0.0) + TAIL_M
        self._keep_s = max(KEEP_S, self._farthest / BEAT_WAY * BEAT_S[1] + 0.5)

    # ---------------------------------------------------------------- the curtain
    def _follow(self, now: float) -> None:
        """Look at the curtain, once for all lamps that ask at the same moment."""
        since, self._looked_at = now - self._looked_at, now
        picture = self._look()
        if picture is not None and picture != self._picture:
            if len(picture) != PICTURE_BYTES:
                raise ValueError(f"the curtain's picture has {len(picture)} bytes, not {PICTURE_BYTES}")
            self._picture = picture
            self._bright = max(LEAST, self._bright * math.exp(-min(since, FORGET_S) / FORGET_S))
            self._add(now, self._edges(picture))
        first = self._watched_at is None
        if first or now - self._watched_at >= WATCH_S - 1e-6:
            self._watch(now)
        self._ease(now, 0.0 if first else since, first)

    def _edges(self, picture: bytes) -> list[Colour]:
        """The clear colour of the curtain at each of its places, times how bright it is there."""
        column = [sum(picture[at::ROW]) for at in range(ROW)]
        whole = sum(column)
        self._bright = max(self._bright, whole)
        self._level = min(1.0, whole / self._bright)
        full = self._bright * WIDE / SIDE
        r, g, b = (sum(column[c : 3 * WIDE : 3]) for c in range(3))
        out = []
        for place in range(PLACES):
            level = min(1.0, (r + g + b) / full) ** 0.8
            x, y, z = _clear(r, g, b)
            out.append((x * level, y * level, z * level))
            if place + 1 < PLACES:
                left, right = 3 * place, 3 * (place + WIDE)
                r, g, b = r + column[right] - column[left], g + column[right + 1] - column[left + 1], b + column[right + 2] - column[left + 2]
        return out

    def _add(self, now: float, colours: list[Colour]) -> None:
        at, kept = self._at, self._colours
        if at and now - at[-1] > BLEND_S:  # the one before stood still until just now
            at.append(now - BLEND_S)
            kept.append(kept[-1])
        at.append(now)
        kept.append(colours)
        old = bisect.bisect_right(at, now - self._keep_s) - 1
        if old > 0:
            del at[:old], kept[:old]

    def _watch(self, now: float) -> None:
        """Find the colour that most of the picture had lately, and the one that stands against it most."""
        since = WATCH_S if self._watched_at is None else now - self._watched_at
        self._watched_at = now
        fade = math.exp(-since / HUE_S)
        self._hues = [weight * fade for weight in self._hues]
        for each in self._sums:
            each[:] = [value * fade for value in each]
        for colour in self._colours[-1] if self._colours else ():
            weight = max(colour) * min(since, HUE_S)
            if weight > 1e-6:
                hue = _hue(colour)
                self._hues[hue] += weight
                each = self._sums[hue]
                each[0], each[1], each[2] = each[0] + colour[0] * weight, each[1] + colour[1] * weight, each[2] + colour[2] * weight
        whole = sum(self._hues)
        if whole < 1e-6:
            return  # a dark picture: the colours stay
        main = max(range(12), key=self._hues.__getitem__)
        away = [min((hue - main) % 12, (main - hue) % 12) if self._hues[hue] > SHARED * whole else 0 for hue in range(12)]
        other = max(range(12), key=lambda hue: self._hues[hue] * away[hue])
        self._aim = _clear(*self._sums[main]), _clear(*self._sums[other if away[other] else main])

    def _ease(self, now: float, since: float, first: bool) -> None:
        """Let what is slow follow the picture."""
        slow, quick = (1.0, 1.0) if first else (1 - math.exp(-since / SLOW_S), 1 - math.exp(-since / FORCE_S))
        self._force += (self._level - self._force) * quick
        self._calm_level += (self._level - self._calm_level) * slow
        if self._aim is None:
            return
        if self._one is None:
            (self._one, self._two), self._came_at = self._aim, -1e9 if first else now
            return
        (r, g, b), (x, y, z), (one, two) = self._one, self._two, self._aim
        self._one = r + (one[0] - r) * slow, g + (one[1] - g) * slow, b + (one[2] - b) * slow
        self._two = x + (two[0] - x) * slow, y + (two[1] - y) * slow, z + (two[2] - z) * slow

    # ---------------------------------------------------------------- the beats
    def _beat(self, t: float) -> _Beat | None:
        """Where second `t` is between the beats, or None if nobody knows."""
        beats, bars = self._beats()
        i = bisect.bisect_right(beats, t) - 1
        if i < 0 or len(beats) < 2:
            return None
        gap = beats[i + 1] - beats[i] if i + 1 < len(beats) else beats[i] - beats[i - 1]
        way = (t - beats[i]) / max(gap, 1e-3)
        if way >= 2:
            return None  # the beats were heard up to here only
        k = bisect.bisect_right(bars, t) - 1
        return _Beat(i + int(way), way % 1, gap, max(0.0, 1 - (t - bars[k]) / HIT_S) if k >= 0 else 0.0)

    def next_bar(self, t: float) -> float | None:
        """The first beat of a bar at or after second `t`."""
        bars = self._beats()[1]
        i = bisect.bisect_left(bars, t)
        return bars[i] if i < len(bars) else None

    # ---------------------------------------------------------------- the lamps
    def put(self, mode: str, t: float, out: list[float], lamp: str) -> None:
        """The light of a lamp in a mode at second `t` of the song, which the lamp's delay has moved already."""
        now = self.time.now()
        if now != self._looked_at:
            self._follow(now)
        cells = self._cells[lamp]
        if mode == CALM:
            strips, spots, white = self._for_calm()
            self._calm(now, out, cells, spots if self.by_id[lamp].kind == SPOT else strips)
            if white:
                out[:] = [value * (1 - white) + white * WHITE[n % 3] for n, value in enumerate(out)]
            return
        if self._gate_for != (now, mode):  # once for all lamps
            bars = self._beats()[1]
            self._gate = self._room.gate(now, self._force, bisect.bisect_right(bars, t + 0.02) if bars else None, mode, self._dark(mode) / 100)
            self._gate_for = now, mode
        beat = self._beat(t)
        if beat is None:
            self._flow(now + cells.offset, out, cells.seconds, 1.0, cells.place)
            if mode == PARTY:
                for _ in range(2):
                    out[:] = [value * value * (3 - 2 * value) for value in out]  # dark gets darker, bright gets brighter
        else:
            self._flow(now + cells.offset, out, cells.beats, min(BEAT_S[1], max(BEAT_S[0], beat.gap)), cells.place)
            if mode == PARTY:
                self._run(out, cells.far, beat)
        gate = self._gate
        out[:] = [(value * value if value < 1 else 1.0) * gate for value in out]
        if gate < 1:
            self._quiet(mode, t, now, out, self.by_id[lamp], beat, 1 - gate)
        self._limits[lamp].put(out, now, evenly=mode != PARTY)

    def _flow(self, now: float, out: list[float], late: list[float], each: float, places: list[int]) -> None:
        """What the curtain showed at each cell's place when the light left it. `late` × `each`: how many seconds ago that was."""
        at, kept = self._at, self._colours
        out.clear()
        if not at:
            out.extend([0.0] * (3 * len(late)))
            return
        put = out.extend
        start = end = math.inf  # of the pictures that the last cell was between: the next cell mostly is there too
        before = after = kept[0]
        part = 0.0
        for n, place in enumerate(places):
            when = now - late[n] * each
            if not start <= when < end:
                i = bisect.bisect_right(at, when) - 1
                if i < 0:
                    start = end = math.inf
                    put(BLACK)  # the light has not come this far yet
                    continue
                start, before = at[i], kept[i]
                end, after = (at[i + 1], kept[i + 1]) if i + 1 < len(at) else (math.inf, before)
                part = 1 / (end - start) if end < math.inf else 0.0
            r, g, b = before[place]
            share = (when - start) * part
            if share:
                x, y, z = after[place]
                put((r + (x - r) * share, g + (y - g) * share, b + (z - b) * share))
            else:
                put((r, g, b))

    def _run(self, out: list[float], far: list[float], beat: _Beat) -> None:
        """Party: over the picture, which gets dim, a light that starts at the curtain on each beat, and a hit on the first beat of a bar."""
        force = 0.25 + 0.75 * self._force
        one, two = self._one or BLACK, self._two
        colour = one if beat.number % 2 == 0 else two
        dim = 0.12 + 0.1 * force
        head = beat.way * self._farthest
        run, hit = 0.35 + 0.65 * force, beat.hit * (0.6 + 0.4 * force)
        r, g, b = colour
        for n, way in enumerate(far):
            behind = head - way
            light = run * (1 - behind / TAIL_M) ** 1.6 if 0 <= behind < TAIL_M else 0.0
            light = max(light, hit)
            k = 3 * n
            out[k], out[k + 1], out[k + 2] = out[k] * dim + r * light, out[k + 1] * dim + g * light, out[k + 2] * dim + b * light

    def _quiet(self, mode: str, t: float, now: float, out: list[float], light: Light, beat: _Beat | None, share: float) -> None:
        """While the room is dark, one small light at a time runs along the strips, as in `party.quiet`: a dark strip looks as if it had died."""
        colour = self._one
        if colour is None:
            return
        spot, bars = light.kind == SPOT, self._beats()[1]
        k = bisect.bisect_right(bars, t) - 1
        if mode == PARTY and not spot:
            number, way = (beat.number, beat.way) if beat is not None else (int(now * 2), now * 2 % 1)
        elif 0 <= k < len(bars) - 1:
            number, way = k, (t - bars[k]) / (bars[k + 1] - bars[k])
        else:
            number, way = int(now / 2), now / 2 % 1
        turns = sum(each.kind == SPOT for each in self.by_id.values()) if spot else 2
        if number % turns != self._turn[light.id] % turns:
            return
        most, tone, back = share * small_share(self._dark(mode) / 100), colour if number % 4 < 2 else self._two, number // 2 % 2 == 1
        for cell in range(light.cells):
            gain = 1 - way if spot else small((cell + 0.5) / light.cells, way, back, light.cells)
            for c in range(3):
                out[3 * cell + c] = max(out[3 * cell + c], tone[c] * tone[c] * gain * gain * most)

    def _calm(self, now: float, out: list[float], cells: _Cells, lift: float = 0.0) -> None:
        """Two colours that pass into each other from place to place, always equally bright: a mix of red and blue would be darker than both."""
        if self._one is None:
            out[:] = [0.0] * (3 * len(cells.drift))
            return
        breath = 0.85 + 0.15 * math.sin(now * math.tau / 16)
        level = (CALM_LEAST + CALM_MORE * self._calm_level * breath) * min(1.0, (now - self._came_at) / COMES_S)
        (r, g, b), (x, y, z) = self._one, self._two
        x, y, z = x - r, y - g, z - b
        light = level ** (2 * (1 - lift))
        out.clear()
        for drift in cells.drift:
            share = 0.5 + 0.5 * math.sin(drift - now * 0.22)
            p, q, s = r + x * share, g + y * share, b + z * share
            top = max(p, q, s, 1e-6)
            most = light / (top * top)
            out.extend((p * p * most, q * q * most, s * s * most))
