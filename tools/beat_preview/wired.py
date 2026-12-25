"""The same ways to move in time with a song, for a curtain an ESP32 drives over its own two wires, without Bluetooth.

What others measured on this curtain (https://github.com/wled/WLED/issues/6012,
https://github.com/Sp0Q1/action-smart-led-curtain-2wire): every picture holds all 400 LEDs in red, green and blue, one
bit after the other, and a 1 takes longer than a 0. So an LED can be pale, dark or fade, and how long a picture takes
depends on what is in it. Nobody has measured the owner's curtain yet.

`play` keeps to that: the levels of red, green and blue are those the curtain's own controller uses, which is today's
brightness, and a picture starts when the one before has gone out.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from moves import BAND, EASE_S, EDGE, MIDDLE, SPARKS, SPARKS_ON_ONE, Moment, Rhythm, moments

from custom_components.curtain_studio.const import HEIGHT, PIXELS, WIDTH
from custom_components.curtain_studio.ground import ROUND_S, SWAY, SWAY_S, WAVE_S, WINDOW, Ground, _scatter, _scatter_kinds

Colour = tuple[float, float, float]  # light, 0 to 1
Levels = bytes  # red, green and blue of every LED, 0 to TOP

TOP = 30  # the highest level the curtain's own controller sends; the LEDs take up to 255
FRAME_BITS = 16 + PIXELS * 24 + 8  # a header, the LEDs and a few bits to end with
PAUSE_S = 50e-6
SPARE_S = 0.004  # what Wi-Fi and the ESP32 may take on top; an assumption, not measured

BASE = 0.66  # the lightest part of the cover shines this bright, which leaves room for what the beat does
DARK = 0.09  # and the darkest part this much of that
SOFT = 0.75  # below 1, the parts in between come nearer to the lightest
GLOW = 0.16  # how much the slow waves lift and lower the light
TINT = 0.16  # and how much they turn a colour to the warm and the cool side
FINE = 8  # colours are looked up at this many points along a cell's side

BANDS = 0.5  # how much the bands of `steps` lift and lower the light
BANDS_TINT = 0.22
RING = 0.9  # a wave's width in front, in LEDs
TAIL = 2.2  # and behind it
PALE = 0.4  # a spark shows the LED's own colour with so much white in it
RING_PALE = 0.12  # and a wave with so much
SPARK_FADE_S = 0.35  # a spark has a third of its light left after this long


@dataclass(frozen=True)
class Device:
    """The settings of an ESP32 at a curtain (firmware/esphome/curtain.yaml): times in us, the current in mA."""

    breaks: float = 1.0
    zero_power: float = 2.5
    one_power: float = 6.5
    max_current: int = 750
    led_boost: float = 1.5
    feeds: int = 1

    @property
    def ways(self) -> list[float]:
        """How far the current goes to each strand (levels.h)."""
        return [n if self.feeds == 1 else n * (40 - n) / 40 for n in range(1, 21)]

    @property
    def bits(self) -> tuple[float, float]:
        """How long a 0 and a 1 take, in seconds. A 1 gives as much light as a 0 in the same time (signal.h)."""
        lost = 0.54 + 0.040 * self.max_current / 1000 * sum(self.ways) / 20
        zero = self.breaks + self.zero_power
        return zero * 1e-6, (self.one_power - lost) * zero / (self.zero_power - lost) * 1e-6

    @property
    def top_level(self) -> float:
        """What the device makes of 255."""
        return min(255, (self.max_current - 130) / 5.7 * 255 / 400 * self.led_boost)

    @property
    def most_load(self) -> float:
        """The sum of a picture's values above which the device dims it."""
        return 1200 * 255 / 3 / self.led_boost


DEVICE = Device()


def seconds(picture: Levels, device: Device = DEVICE) -> float:
    """How long the curtain takes to receive a picture. A 1 takes longer than a 0."""
    ones = sum(_ONES[v] for v in picture)
    zero_s, one_s = device.bits
    return (FRAME_BITS - ones) * zero_s + ones * one_s + PAUSE_S


class Wired:
    """The styles, each the light of all LEDs at a second of the song."""

    def __init__(self, ground: Ground, rhythm: Rhythm) -> None:
        self.ground = ground
        self.rhythm = rhythm
        self._seen: dict[tuple[int, int], Colour] = {}
        self._top = max((max(c) for c in ground._cells), default=0.0) or 1.0

    def _colour(self, x: float, y: float) -> Colour:
        """The cover at a point: its own colour, with the dark parts lifted off black."""
        g = self.ground
        key = (round(min(max(x, 0.0), g.width) * FINE), round(min(max(y, 0.0), g.height) * FINE))
        found = self._seen.get(key)
        if found is None:
            c = g._at(key[0] / FINE, key[1] / FINE)
            most = max(c)
            light = BASE * (DARK + (1 - DARK) * (most / self._top) ** SOFT)
            found = self._seen[key] = tuple(v / most * light for v in c) if most else (0.0, 0.0, 0.0)  # type: ignore[assignment]
        return found

    def flow(self, t: float) -> list[Colour]:
        """The cover's colours on the path `Ground.frame` takes, with slow waves of light and warmth."""
        g = self.ground
        side = min(g.width, g.height) * WINDOW
        turn = 2 * math.pi * t / ROUND_S
        left = (g.width - side) * (0.5 + 0.5 * math.sin(turn))
        top = (g.height - side) * (0.5 + 0.5 * math.sin(2 * turn))
        across, down = (2 * math.pi * t / s for s in SWAY_S)
        wave_x, wave_y, wave_z = (2 * math.pi * t / s for s in WAVE_S)
        out = []
        for y in range(HEIGHT):
            for x in range(WIDTH):
                colour = self._colour(
                    left + side * ((x + 0.5) / WIDTH + SWAY * math.sin(across + y * 0.24 + x * 0.11)),
                    top + side * ((y + 0.5) / HEIGHT + SWAY * math.sin(down + x * 0.21)),
                )
                light = (math.sin(wave_x + x * 0.3) + math.sin(wave_y - y * 0.27) + math.sin(wave_z + (x + y) * 0.19)) / 3
                warm = (math.sin(wave_y + x * 0.22 + y * 0.13) + math.sin(wave_z - y * 0.31)) / 2
                out.append(_turned(colour, 1 + GLOW * light, TINT * warm))
        return out

    def steps(self, t: float) -> list[Colour]:
        """Soft bands of light move on with every beat and rest in between."""
        out = self.flow(t)
        now = self.rhythm.step(t)
        if now is None:
            return out
        moved = now.count + 1 - (1 - min(1.0, now.gone / EASE_S)) ** 3
        for i, colour in enumerate(out):
            y, x = divmod(i, WIDTH)
            band = math.sin(BAND[0] * x + BAND[1] * y - moved * math.pi / 2)
            out[i] = _turned(colour, 1 + BANDS * band, BANDS_TINT * band)
        return out

    def waves(self, t: float) -> list[Colour]:
        """A soft ring of light runs from the middle to the edges, one a bar, and leaves a tail."""
        out = self.flow(t)
        now = self.rhythm.wave(t)
        if now is None:
            return out
        reach = (EDGE + TAIL) * now.gone / now.length
        for i, colour in enumerate(out):
            y, x = divmod(i, WIDTH)
            ahead = math.dist((x, y), MIDDLE) - reach
            lift = math.exp(-((ahead / (RING if ahead > 0 else TAIL)) ** 2))
            if lift > 0.02:
                out[i] = _lit(colour, lift * (0.95 - 0.35 * now.gone / now.length), RING_PALE)
        return out

    def sparks(self, t: float) -> list[Colour]:
        """Single LEDs light up on every beat and fade out, twice as many on the first beat of a bar."""
        out = self.flow(t)
        for beat in self._beats(t):
            left = math.exp(-beat.gone / SPARK_FADE_S)
            share = SPARKS_ON_ONE if beat.first else SPARKS
            for i, colour in enumerate(out):
                y, x = divmod(i, WIDTH)
                if (_scatter(x, y) * 7 + 0.618034 * beat.count + 0.37 * _scatter_kinds(x, y)) % 1.0 < share:
                    out[i] = _lit(colour, left, PALE)
        return out

    def _beats(self, t: float) -> list[Moment]:
        """The last beats whose sparks have not faded, the oldest first."""
        found: list[Moment] = []
        at = t
        while (beat := self.rhythm.step(at)) is not None and t - at + beat.gone < 4 * SPARK_FADE_S:
            gone = t - at + beat.gone
            found.append(Moment(beat.count, gone, beat.length, beat.first))
            at = t - gone - 1e-6
        return found[::-1]


def levels(light: list[Colour], top: int = TOP) -> Levels:
    """What is sent, `top` for the most light. Neighbours round differently, so that few levels still make a smooth run from dark to light."""
    out = bytearray()
    for i, colour in enumerate(light):
        y, x = divmod(i, WIDTH)
        # Red, green and blue round apart, too: together they would make some LEDs darker instead of a little redder.
        out += bytes(min(top, int(v * top + (_scatter(x, y) + c / 3) % 1.0)) for c, v in enumerate(colour))
    return bytes(out)


def on_the_way(picture: Levels, device: Device = DEVICE) -> float:
    """How long the device sends it, in seconds. It sends the LEDs' levels, which have fewer 1s than the values."""
    return seconds(bytes(int(v * device.top_level / 255 + 0.5) for v in picture), device)


def load(picture: Levels, device: Device = DEVICE) -> float:
    """What a picture asks of the curtain, given strand by strand from the cable. Above its most_load, the device dims all of it."""
    strands = [sum(picture[n * 60 : n * 60 + 60]) for n in range(20)]
    cubes = [way**3 for way in device.ways]  # strands far from the cable count more (levels.h)
    return max(sum(strands), sum(light * cube for light, cube in zip(strands, cubes, strict=True)) / sum(cubes) * 20)


def as_bright_as_fits(pictures: list[Levels], strands: Callable[[Levels], Levels], device: Device = DEVICE) -> list[Levels]:
    """All pictures of a song made brighter or darker by the same factor. If the device dimmed some of them, the curtain would pulse.
    `strands` puts a picture in the order in which it is sent, strand by strand."""
    factor = min(device.most_load / max(max(load(strands(p), device) for p in pictures), 1), 255 / max(max(map(max, pictures)), 1))
    return [bytes(int(v * factor) for v in picture) for picture in pictures]


def play(
    style: Callable[[float], list[Colour]], rhythm: Rhythm, start: float, end: float, top: int = TOP, gap: float | None = None
) -> Iterator[tuple[float, Levels]]:
    """The pictures from `start` to `end`, each with the second it is complete on the curtain. One is on every beat."""
    if gap is None:
        # Some headroom for a picture lighter than those looked at.
        gap = max(seconds(levels(style(start + (end - start) * k / 60))) for k in range(60)) * 1.05 + SPARE_S
    for t in moments(rhythm, start, end, gap):
        yield t, levels(style(t), top)


def song(
    style: Callable[[float], list[Colour]],
    rhythm: Rhythm,
    start: float,
    end: float,
    top: int,
    place: Callable[[Levels], Levels],
    strands: Callable[[Levels], Levels],
    device: Device = DEVICE,
) -> list[tuple[float, Levels]]:
    """The pictures for a real curtain: at one brightness for the whole song, and as many a second as the device can send.

    `place` turns a picture for the curtain it is for, `strands` puts it in the order in which it is sent."""
    gap = None
    shown: list[tuple[float, Levels]] = []
    for _ in range(2):  # the second time with the pace of the slowest picture
        played = list(play(style, rhythm, start, end, top, gap))
        shown = list(zip((t for t, _ in played), as_bright_as_fits([place(p) for _, p in played], strands, device), strict=True))
        gap = max(on_the_way(p, device) for _, p in shown) + SPARE_S
    return shown


def _turned(colour: Colour, light: float, warm: float) -> Colour:
    r, g, b = colour
    return r * light * (1 + warm), g * light, b * light * (1 - warm)


def _lit(colour: Colour, share: float, pale: float) -> Colour:
    """`share` of the way from an LED's colour to its lightest, paler form."""
    most = max(colour) or 1.0
    return tuple(v + ((1 - pale) * v / most + pale - v) * share for v in colour)  # type: ignore[return-value]


_ONES = [v.bit_count() for v in range(256)]
