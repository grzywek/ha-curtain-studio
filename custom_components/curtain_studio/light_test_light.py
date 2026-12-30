"""What the lights do in the light test (docs/adr/041): made from the notes of `light_test_score.py`, for the lamps that a room has.

First, everything is dark. Then one lamp after another has its turn of two bars while the rest of the room is dark:

- **four notes:** red, green, blue, white (first warm, then cold). On a strip and on the curtain, each colour runs in from one end to the other, so that
  the direction and every pixel can be checked;
- **a wave:** all steps of brightness, up and down again;
- **four short chords:** as fast as the lamp can.

After that, the whole room plays the song: the curtain shows the notes like the keys of a piano, the melody jumps along the strips, and the
ceiling lamps take the drum. So whoever listens can tell for each lamp whether it is in time.

Light here is linear, 0 to 1 for red, green and blue. Pure Python, for an executor: about a second for a room.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from . import light_test_score as song
from .choreography import FPS, PICTURE_BYTES
from .lights_file import PARTY, SPOT, STRIP, LightsFile
from .light_test_score import BEAT_S, BEATS_PER_BAR, LAMPS, LOOP_S

RATE = 30  # moments of the lamps a second
SIDE = 20
MADE = "2026-12-30T00:00:00+00:00"

Colour = tuple[float, float, float]
BLACK: Colour = (0.0, 0.0, 0.0)
WARM, COLD = (1.0, 0.62, 0.28), (0.75, 0.88, 1.0)
WHITE: Colour = (1.0, 0.9, 0.75)
AMBER: Colour = (1.0, 0.4, 0.05)
COLOURS: tuple[Colour, ...] = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
CHORD: dict[str, tuple[Colour, Colour]] = {  # the colour of a chord and the one of the melody above it
    "Am": ((0.05, 0.15, 1.0), (0.0, 0.9, 0.9)),
    "F": ((1.0, 0.0, 0.35), (1.0, 0.45, 0.0)),
    "C": ((1.0, 0.35, 0.0), (1.0, 0.85, 0.2)),
    "G": ((0.0, 1.0, 0.4), (0.4, 0.5, 1.0)),
    "E": ((1.0, 0.05, 0.0), (1.0, 0.6, 0.1)),
}
FLASH = 0.2  # beats: three moments of the lamps, and two pictures of the curtain
CURTAIN_WHOLE = 165  # red, green and blue of an LED together, when all of them are lit (docs/curtain-by-wire-pictures.md)
LOW_KEY, HIGH_KEY = 38, 84


class Turn(NamedTuple):
    """Two bars at the beginning."""

    name: str
    who: frozenset[str]  # ids of lamps, and "curtain"


CURTAIN = "curtain"


def turns(lamps: Sequence[dict[str, Any]]) -> list[Turn]:
    """Who has which of the turns. If there are more lamps than turns, the last ones share theirs; if there are fewer, the whole room has the rest."""
    all_of_them = [Turn("Curtain", frozenset({CURTAIN})), *(Turn(lamp["name"], frozenset({lamp["id"]})) for lamp in lamps)]
    while len(all_of_them) > LAMPS:
        a, b = all_of_them[-2:]
        all_of_them[-2:] = [Turn(f"{a.name}, {b.name}", a.who | b.who)]
    everything = Turn("All lights", frozenset().union(*(turn.who for turn in all_of_them)))
    return all_of_them + [everything] * (LAMPS - len(all_of_them))


def says(lamps: Sequence[dict[str, Any]], at: float) -> str:
    """What the page says is on, at second `at` of the loop."""
    number = _turn(at / BEAT_S)
    return "All lights off" if number < 0 else turns(lamps)[number].name if number < LAMPS else "All lights, with the music"


def _turn(beat: float) -> int:
    """The number of the turn at this beat of the loop: -1 in the dark before the first one, LAMPS and more when all play."""
    return math.floor((beat - song.bar(song.INTRO)) / (2 * BEATS_PER_BAR)) if beat >= song.bar(song.INTRO) else -1


def _dim(colour: Colour, share: float) -> Colour:
    return colour[0] * share, colour[1] * share, colour[2] * share


def _most(a: Colour, b: Colour) -> Colour:
    return max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2])


# ------------------------------------------------------------------ one lamp's turn
def _solo(u: float, x: float, lines: bool) -> Colour:
    """A place of a light `u` beats into its turn. `x`: where it is along the light, 0 to 1. `lines`: it has more than one place."""
    if u < 4:
        n, way = int(u), u % 1
        if way > 0.85:
            return BLACK
        if lines and x > way / 0.6:  # the colour runs in
            return BLACK
        return COLOURS[n] if n < 3 else WARM if way < 0.42 else COLD
    if u < 6:
        return _dim(AMBER, math.sin(math.pi * (u - 4) / 2) ** 4)
    return WHITE if u % 0.5 < FLASH else BLACK


# ------------------------------------------------------------------ the whole room
class _Score:
    """The notes and hits, to be asked for a moment."""

    def __init__(self) -> None:
        self.notes = [n for n in song.notes() if n.at >= song.bar(song.TOGETHER)]
        self.kicks, self.claps = [h.at for h in song.kicks()], [h.at for h in song.claps()]
        self.melody = [n for n in self.notes if n.voice == "melody"]
        self._at = {id(notes): [n.at for n in notes] for notes in (self.notes, self.melody)}

    @staticmethod
    def since(hits: list[float], beat: float) -> tuple[int, float]:
        """The number of the last hit and how many beats ago it was."""
        n = bisect.bisect_right(hits, beat + 1e-6) - 1
        return n, beat - hits[n] if n >= 0 else math.inf

    def ringing(self, notes: list[song.Note], beat: float, long: float) -> list[tuple[song.Note, float]]:
        """The notes that began within the last `long` beats, with how long ago."""
        at = self._at[id(notes)]
        return [(n, beat - n.at) for n in notes[bisect.bisect_left(at, beat - long) : bisect.bisect_right(at, beat + 1e-6)]]


def _chord(beat: float) -> tuple[Colour, Colour]:
    return CHORD[song.NAMES[int(beat / BEATS_PER_BAR) - song.TOGETHER]]


def _end(beat: float) -> float:
    """The last chord: everything at once, and gone within two beats. -1 before it."""
    since = beat - song.bar(song.BARS - 1)
    return max(0.0, 1 - since / 2) ** 3 if since >= -1e-6 else -1.0


def _strip(score: _Score, beat: float, places: list[float]) -> list[Colour]:
    if (last := _end(beat)) >= 0:
        return [_dim(WHITE, last)] * len(places)
    bar, (own, over) = beat / BEATS_PER_BAR, _chord(beat)
    clap = score.since(score.claps, beat)[1] < FLASH
    if song.C <= bar < song.D:  # all of the strip strikes with every beat. A light that runs along it with the beat is what the owner cannot bear (docs/adr/038)
        return [WHITE if clap else _dim(own, math.exp(-(beat % 1) / 0.18))] * len(places)
    out = [BLACK] * len(places)
    for note, ago in score.ringing(score.melody, beat, 1.2):
        middle, light = min(1.0, max(0.0, (note.pitch - 64) / 20)), math.exp(-ago / 0.3) * note.force
        for k, x in enumerate(places):
            if (near := 1 - abs(x - middle) / 0.14) > 0:
                out[k] = _most(out[k], _dim(over, light * near))
    if clap:
        out = [WHITE if x < 0.12 or x > 0.88 else c for x, c in zip(places, out, strict=True)]
    return out


def _spot(score: _Score, beat: float, number: int, count: int) -> Colour:
    if (last := _end(beat)) >= 0:
        return _dim(WHITE, last)
    bar, (own, over) = beat / BEATS_PER_BAR, _chord(beat)
    hit, ago = score.since(score.kicks, beat)
    if ago < FLASH and (hit % count == number or (song.C <= bar < song.D and beat % BEATS_PER_BAR < 1)):
        return own if bar < song.B else over
    return BLACK


def _keys(score: _Score, beat: float) -> bytearray:
    """The curtain: a column for each note, as high as it is loud, which sinks while the note fades."""
    picture = bytearray(PICTURE_BYTES)

    def put(column: int, row: int, colour: Colour, most: float) -> None:
        if 0 <= column < SIDE and 0 <= row < SIDE:
            at = 3 * (row * SIDE + column)
            for c in range(3):
                picture[at + c] = max(picture[at + c], int(most * colour[c]))

    if (last := _end(beat)) >= 0:
        size = 14 * last ** 0.5
        for row in range(SIDE):
            for column in range(SIDE):
                if math.hypot(row - 9.5, column - 9.5) < size:
                    put(column, row, WHITE, 30 + 70 * last * (abs(math.hypot(row - 9.5, column - 9.5) - size) < 2))
        return picture
    own, over = _chord(beat)
    for note, ago in score.ringing(score.notes, beat, 2.5):
        high = 17 * note.force * math.exp(-ago / 0.8)
        column = round((note.pitch - LOW_KEY) / (HIGH_KEY - LOW_KEY) * (SIDE - 1))
        colour, most = (over, 235) if note.voice == "melody" else (own, 120)
        for k in range(math.ceil(high)):
            for side in (0, 1):
                put(column + side, SIDE - 1 - k, colour, most * min(1.0, high - k) * (1 if k > high - 2 else 0.45))
    if score.since(score.kicks, beat)[1] < FLASH:
        for column in range(SIDE):
            put(column, SIDE - 1, WHITE, 150)
    return picture


# ------------------------------------------------------------------ the two files
def pictures(lamps: Sequence[dict[str, Any]]) -> bytes:
    """The curtain's pictures for one loop: FPS a second, linear light in rows from the top left."""
    score, who, out = _Score(), turns(lamps), []
    for n in range(round(LOOP_S * FPS)):
        beat = n / FPS / BEAT_S + 1e-9
        turn = _turn(beat)
        if turn >= LAMPS:
            out.append(bytes(_keys(score, beat)))
            continue
        if turn < 0 or CURTAIN not in who[turn].who:
            out.append(bytes(PICTURE_BYTES))
            continue
        u, row = (beat - song.bar(song.INTRO)) % (2 * BEATS_PER_BAR), bytearray()
        for column in range(SIDE):
            colour = _solo(u, column / (SIDE - 1), True)
            most = min(255.0, CURTAIN_WHOLE / max(1.0, sum(colour) / max(1e-9, max(colour))))
            row += bytes(int(most * value) for value in colour)
        out.append(bytes(row) * SIDE)
    return b"".join(out)


def lights(lamps: Sequence[dict[str, Any]], loops: int) -> LightsFile:
    """The lamps' light for so many loops, as a lights file that plays as it is."""
    score, who = _Score(), turns(lamps)
    known = [{"id": lamp["id"], "kind": STRIP if "wled" in lamp else SPOT, "cells": lamp["cells"] if "wled" in lamp else 1} for lamp in lamps]
    spots = [each["id"] for each in known if each["kind"] == SPOT]
    places = {each["id"]: [k / max(1, each["cells"] - 1) for k in range(each["cells"])] for each in known}
    byte: Callable[[float], int] = lambda light: int(255 * math.sqrt(min(1.0, light)) + 0.5)
    out = bytearray()
    for n in range(round(LOOP_S * RATE)):
        beat = n / RATE / BEAT_S + 1e-9
        turn = _turn(beat)
        for each in known:
            if turn < LAMPS:
                on, u = turn >= 0 and each["id"] in who[turn].who, (beat - song.bar(song.INTRO)) % (2 * BEATS_PER_BAR)
                cells = [_solo(u, x, each["kind"] == STRIP) if on else BLACK for x in places[each["id"]]]
            elif each["kind"] == STRIP:
                cells = _strip(score, beat, places[each["id"]])
            else:
                cells = [_spot(score, beat, spots.index(each["id"]), len(spots))]
            out += bytes(byte(value) for cell in cells for value in cell)
    header = {
        "song": {"title": "Light test", "artist": "Curtain Studio", "duration": LOOP_S * loops, "uris": []}, "choreography": MADE, "made": MADE,
        "by": "Curtain Studio", "designer": "automatic", "idea": "One lamp after another, then all in time with the music.",
        "lights": known, "modes": [{"id": PARTY, "fps": RATE}], "as_designed": True,
    }
    return LightsFile(header, bytes(out) * loops)
