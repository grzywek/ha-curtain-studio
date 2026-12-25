"""Ways for the look `ground` to move in time with a song, tried out before one of them goes into the integration.

Every style starts from the picture `Ground.frame` draws, so the cover still decides the colours. What a style adds is
timed by the song's beats. Where the song has no beats, nothing is added and the colours flow as they do today.

`play` turns a style into the pictures a curtain could show: one lands on every beat, no two are closer than FRAME_S,
and none changes more LEDs than one Bluetooth message holds. The flow of today fills that message on its own on a
colourful cover, so next to a beat it has to wait: hues move in fewer, slightly larger steps (LEAST_HUE).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from custom_components.curtain_studio.color import byte_to_rgb
from custom_components.curtain_studio.const import HEIGHT, OFF, PIXELS, WARM_WHITE, WHITE, WIDTH
from custom_components.curtain_studio.ground import (
    FRAME_S,
    NO_HUE,
    WINDOW,
    Frame,
    Ground,
    _light,
    _linear,
    _scatter,
    _scatter_kinds,
)
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE

STEP_S = 0.5  # a step lasts at least this long; in a faster song it takes two beats
WAVE_S = 2.0  # a wave takes at least this long; in a faster song it takes two bars
MIDDLE = ((WIDTH - 1) / 2, (HEIGHT - 1) / 2)
EDGE = math.dist(MIDDLE, (0, 0)) + 1  # a wave has left the curtain at this distance from the middle

BANDS = 10.0  # hue bytes the bands of `steps` turn a hue at most
BAND = (0.30, 0.17)  # their slope: radians from one LED to the next, across and down
EASE_S = 0.32  # how long the bands move after a beat; then they rest until the next
WHITE_BANDS = 0.4  # how far the bands shift the share of warm white among the white LEDs

RING = 0.95  # half a wave's width, in LEDs
RING_HUE = 22  # hue bytes a wave turns the LEDs it passes, towards the lighter side: blue to cyan, orange to yellow

LEAST_HUE = 3  # hue bytes; a smaller change waits, which leaves room in the message for what the beat does

SPARKS = 0.07  # the share of all LEDs that light up on a beat
SPARKS_ON_ONE = 0.14  # and on the first beat of a bar
SPARK_S = 0.3
YELLOW = 30
LIME = 45
WARM_HUES = (165, 40)  # hue bytes, from pink over red to yellow: these spark warm white, the others cool white


@dataclass(frozen=True)
class Moment:
    """Where a second of the song lies between two marks (beats or bar starts)."""

    count: int  # marks so far
    gone: float  # seconds since the last one
    length: float  # seconds from it to the next one
    first: bool  # the last one starts a bar


class Rhythm:
    """The song's beats in runs, as song-metronome stores them: {"beats": [seconds], "bars": [indexes of beats]}."""

    def __init__(self, runs: list[dict]) -> None:
        self.beats = [t for run in runs for t in run["beats"]]
        self._steps = [self._marks(run, STEP_S, bars=False) for run in runs]
        self._waves = [self._marks(run, WAVE_S, bars=True) for run in runs if len(run["bars"]) > 1]

    @staticmethod
    def _marks(run: dict, least: float, *, bars: bool) -> list[tuple[float, bool]]:
        starts = set(run["bars"])
        at = run["bars"] if bars else range(len(run["beats"]))
        marks = [(run["beats"][i], i in starts) for i in at]
        spacing = sorted(b[0] - a[0] for a, b in zip(marks, marks[1:], strict=False))
        if spacing and spacing[len(spacing) // 2] < least:
            # Every second one. Of beats, those counted from the first bar start, so "one" is always among them.
            first = 0 if bars else (run["bars"][0] % 2 if run["bars"] else 0)
            marks = marks[first::2]
        return marks

    @staticmethod
    def _at(runs: list[list[tuple[float, bool]]], t: float) -> Moment | None:
        count = 0
        for marks in runs:
            i = bisect.bisect_right(marks, (t, True)) - 1
            if i >= 0 and i + 1 < len(marks):
                return Moment(count + i, t - marks[i][0], marks[i + 1][0] - marks[i][0], marks[i][1])
            count += len(marks)
        return None

    def step(self, t: float) -> Moment | None:
        return self._at(self._steps, t)

    def wave(self, t: float) -> Moment | None:
        return self._at(self._waves, t)


class Moves:
    """The styles, each a picture for a second of the song."""

    def __init__(self, ground: Ground, rhythm: Rhythm) -> None:
        self.ground = ground
        self.rhythm = rhythm
        self._mix = self._mixes()

    def _mixes(self) -> list[tuple[int, float, float]]:
        """For every LED, lit or not: its hue, the share of coloured LEDs around it and of warm ones among the white."""
        g = self.ground
        side = min(g.width, g.height) * WINDOW
        left, top = (g.width - side) / 2, (g.height - side) / 2
        return [
            g._led(left + (x + 0.5) * side / WIDTH, top + (y + 0.5) * side / HEIGHT)[1:] for y in range(HEIGHT) for x in range(WIDTH)
        ]

    def _own(self, i: int, shift: float = 0.0) -> int:
        """What an LED shows when it is lit; `shift` moves the share of warm white among the white LEDs."""
        hue, coloured, warm = self._mix[i]
        y, x = divmod(i, WIDTH)
        kind = _scatter_kinds(x, y)
        if kind < coloured:
            return hue
        return WARM_WHITE if (kind - coloured) / max(1e-6, 1 - coloured) < warm + shift else WHITE

    def steps(self, t: float) -> Frame:
        """Bands of slightly turned hues move on with every beat and rest in between."""
        now = self.rhythm.step(t)
        if now is None:
            return self.ground.frame(t)
        # The flow moves on with the beat as well, so that between two beats the curtain is still.
        out = self.ground.frame(t - now.gone)
        moved = now.count + 1 - (1 - min(1.0, now.gone / EASE_S)) ** 3
        for i, own in enumerate(out):
            if own == OFF:
                continue
            y, x = divmod(i, WIDTH)
            band = math.sin(BAND[0] * x + BAND[1] * y - moved * math.pi / 2)
            out[i] = self._own(i, WHITE_BANDS * band) if own in NO_HUE else round(own + BANDS * band) % 180
        return out

    def waves(self, t: float) -> Frame:
        """A thin ring runs from the middle to the edges, one a bar, and lights the dark LEDs it passes."""
        now = self.rhythm.wave(t)
        out = self.ground.frame(t)
        if now is None:
            return out
        reach = EDGE * now.gone / now.length
        for i, own in enumerate(out):
            y, x = divmod(i, WIDTH)
            if abs(math.dist((x, y), MIDDLE) - reach) < RING:
                out[i] = _lighter(own) if own not in NO_HUE else self._struck(i, own)
        return out

    def sparks(self, t: float) -> Frame:
        """Single LEDs light up on every beat, twice as many on the first beat of a bar."""
        now = self.rhythm.step(t)
        out = self.ground.frame(t)
        if now is None or now.gone >= min(SPARK_S, now.length * 0.6):
            return out
        share = SPARKS_ON_ONE if now.first else SPARKS
        for i, own in enumerate(out):
            y, x = divmod(i, WIDTH)
            # Other LEDs on every beat, spread over the curtain as evenly as the lit ones.
            if (_scatter(x, y) * 7 + 0.618034 * now.count + 0.37 * _scatter_kinds(x, y)) % 1.0 < share:
                out[i] = self._struck(i, own)
        return out

    def _struck(self, i: int, own: int) -> int:
        """An LED in a wave or a spark: a dark one lights up, a white one changes to the other white, a hue turns white."""
        if own == OFF:
            return self._own(i)
        if own in NO_HUE:
            return WHITE if own == WARM_WHITE else WARM_WHITE
        return WARM_WHITE if own < WARM_HUES[1] or own > WARM_HUES[0] else WHITE


def _lighter(hue: int) -> int:
    """The hue RING_HUE away that looks lighter. Warm hues stop at yellow: a lime wave is not in the cover."""
    if hue < LIME:
        return min(YELLOW, hue + RING_HUE)
    return max(((hue + way) % 180 for way in (RING_HUE, -RING_HUE)), key=lambda b: _light(tuple(_linear(v / 255) for v in byte_to_rgb(b))))


def moments(rhythm: Rhythm, start: float, end: float, gap: float = FRAME_S) -> Iterator[float]:
    """When the pictures land: on every beat, and evenly in between, at least `gap` seconds apart."""
    marks = sorted({start, end, *(t for t in rhythm.beats if start < t < end)})
    for a, b in zip(marks, marks[1:], strict=False):
        parts = max(1, int((b - a) / gap + 1e-6))
        yield from (a + (b - a) * k / parts for k in range(parts))


def play(style: Callable[[float], Frame], rhythm: Rhythm, start: float, end: float) -> Iterator[tuple[float, Frame, int]]:
    """The pictures a curtain could show from `start` to `end`: (second, picture, LEDs that came too late for the beat)."""
    shown = style(start)
    for t in moments(rhythm, start, end):
        wanted = style(t)
        changes = [(_urgency(shown[i], wanted[i]), i) for i in range(PIXELS) if shown[i] != wanted[i]]
        changes = sorted((c for c in changes if c[0] >= LEAST_HUE), reverse=True)
        shown = list(shown)
        for _urgent, i in changes[:PIXELS_PER_MESSAGE]:
            shown[i] = wanted[i]
        yield t, shown, sum(1 for urgent, _i in changes[PIXELS_PER_MESSAGE:] if urgent >= RING_HUE)


def today(ground: Ground, rhythm: Rhythm, start: float, end: float) -> Iterator[tuple[float, Frame, int]]:
    """The colours as Curtain Studio lets them flow now, without the song."""
    shown, t = ground.frame(start), start
    while t < end:
        yield t, shown, 0
        t += FRAME_S
        shown = ground.follow(shown, t, FRAME_S)


def _urgency(now: int, then: int) -> int:
    """On, off and white first: they carry the beat. Then the hues that are furthest behind."""
    return 180 if now in NO_HUE or then in NO_HUE else abs((then - now + 90) % 180 - 90)
