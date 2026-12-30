"""The music of the light test: a piano piece of 64 seconds that begins again without a gap (docs/adr/041).

The owner on 2026-12-30: "a test of the light, about a minute long, that shows all lamps in the room one after another with what they can do, and then in
time with music. But not only beep, beep, beep: you could compose something with a piano. It goes on until I switch it off."

This is the score, and the only place where the piece is written down. `tools/light_test/render.py` makes the sound from it, which lies in `sounds/`, and
`light_test.py` makes the light from it. So the two cannot drift apart.

A beat is 8 pictures of the curtain and 16 of the strips long, so nothing has to be rounded.

- **Bars 0 to 13:** seven times two bars for one lamp. Four notes for its colours, a wave up and down for its brightness, four short chords for how fast it
  is.
- **Bars 14 to 29:** the whole room. A song that grows: first the piano with a soft drum, then the full beat, then everything, and one last chord.

Times are beats from the start. A pitch is a MIDI number: 60 is the middle C.
"""

from __future__ import annotations

from typing import NamedTuple

BEAT_S = 8 / 15
BPM = 60 / BEAT_S  # 112.5
BEATS_PER_BAR = 4
BARS = 30
LAMPS = 7  # turns of two bars at the beginning, one lamp each
TOGETHER = 2 * LAMPS  # the bar in which the whole room begins
LOOP_S = BARS * BEATS_PER_BAR * BEAT_S  # 64.0

A, B, C, D = 14, 18, 22, 26  # the bars in which the parts of the second half begin


class Note(NamedTuple):
    at: float
    long: float
    pitch: int
    force: float  # 0 to 1
    voice: str = "melody"  # melody, chord, bass, wave or short


class Hit(NamedTuple):
    at: float
    force: float


# Four notes for the colours of a lamp, and the two under them.
TURNS = (
    ((69, 72, 76, 81), (45, 52)),  # A minor
    ((69, 72, 77, 81), (41, 48)),  # F
    ((67, 72, 76, 79), (48, 55)),  # C
    ((67, 71, 74, 79), (43, 50)),  # G
    ((65, 69, 74, 77), (38, 45)),  # D minor
    ((69, 72, 76, 81), (41, 48)),  # F with its seventh
    ((68, 71, 76, 80), (40, 47)),  # E, which wants to go home
)
AM, F, C_, G, E = (45, (69, 72, 76)), (41, (69, 72, 77)), (48, (67, 72, 76)), (43, (67, 71, 74)), (40, (68, 71, 76))
CHORDS = (AM, F, C_, G) * 3 + (AM, F, G, E)  # a bar each, from TOGETHER on: the bass and the chord above it
NAMES = ("Am", "F", "C", "G") * 3 + ("Am", "F", "G", "E")

# The melody: (beat in the bar, length, pitch).
_FIRST = (
    ((0, 1, 76), (1, 0.5, 81), (1.5, 0.5, 79), (2, 1, 76), (3, 0.5, 74), (3.5, 0.5, 72)),
    ((0, 1.5, 72), (1.5, 0.5, 74), (2, 2, 76)),
    ((0, 1, 76), (1, 0.5, 79), (1.5, 0.5, 76), (2, 1, 74), (3, 1, 72)),
    ((0, 1.5, 74), (1.5, 0.5, 71), (2, 2, 74)),
)
_SECOND = (*_FIRST[:3], ((0, 1, 74), (1, 0.5, 76), (1.5, 0.5, 74), (2, 1, 71), (3, 1, 67)))
_HIGH = (
    ((0, 0.5, 81), (0.5, 0.5, 84), (1, 0.5, 83), (1.5, 0.5, 81), (2, 1, 76), (3, 1, 81)),
    ((0, 0.5, 81), (0.5, 0.5, 84), (1, 0.5, 83), (1.5, 0.5, 81), (2, 1, 77), (3, 1, 81)),
    ((0, 0.5, 79), (0.5, 0.5, 84), (1, 0.5, 83), (1.5, 0.5, 79), (2, 1, 76), (3, 1, 79)),
    ((0, 1, 83), (1, 0.5, 81), (1.5, 0.5, 79), (2, 2, 74)),
)
_LAST = (_FIRST[0], _FIRST[1], ((0, 1, 74), (1, 0.5, 76), (1.5, 0.5, 74), (2, 1, 71), (3, 1, 74)), ((0, 4, 76),))
MELODY = _FIRST + _SECOND + _HIGH + _LAST


def bar(number: int) -> float:
    return float(number * BEATS_PER_BAR)


def _turn(number: int) -> list[Note]:
    """Two bars for one lamp."""
    (first, second, third, fourth), bass = TURNS[number]
    start, chord = bar(2 * number), (first, second, third)
    out = [Note(start, 3.8, pitch, 0.55, "bass") for pitch in bass]
    out += [Note(start + n, 1.4, pitch, 0.72, "melody") for n, pitch in enumerate((first, second, third, fourth))]
    way = (first - 12, second - 12, third - 12, first, second, third, fourth, fourth, third, second, first, third - 12, second - 12, first - 12)
    for n, pitch in enumerate(way):  # up within a beat and down again
        out.append(Note(start + 4 + n / 7, 0.6, pitch, 0.25 + 0.55 * (1 - abs(n - 6.5) / 6.5), "wave"))
    out += [Note(start + 6 + n / 2, 0.22, pitch, 0.8 if n % 2 == 0 else 0.62, "short") for n in range(4) for pitch in chord]
    return [*out, Note(start + 4, 1.9, bass[0], 0.4, "bass"), Note(start + 6, 1.6, bass[0], 0.5, "bass")]


def notes() -> list[Note]:
    out = [note for number in range(LAMPS) for note in _turn(number)]
    for number, ((bass, chord), melody) in enumerate(zip(CHORDS, MELODY, strict=True)):
        start, part = bar(TOGETHER + number), TOGETHER + number
        last, loud = part == BARS - 1, 0.62 if part < B else 0.72 if part < C else 0.85 if part < D else 0.66
        out += [Note(start + at, long, pitch, loud, "melody") for at, long, pitch in melody]
        if part >= C and part < D:
            out += [Note(start + at, long, pitch - 12, 0.5, "melody") for at, long, pitch in melody]
        if last:
            out += [Note(start, 4, pitch, 0.9, "chord") for pitch in (*chord, chord[0] - 12)] + [Note(start, 4, bass, 0.9, "bass"), Note(start, 4, bass - 12, 0.8, "bass")]
            continue
        rhythm = (0, 1.5, 3) if part < B or part >= D else (0, 0.75, 1.5, 2.5, 3.25)
        out += [Note(start + at, 0.45, pitch, 0.42 if at else 0.55, "chord") for at in rhythm for pitch in chord]
        out += [Note(start + at, long, bass + up, 0.6, "bass") for at, long, up in ((0, 1.4, 0), (1.5, 0.5, 12), (2, 1.4, 0), (3.5, 0.5, 7))]
    return sorted(out)


def kicks() -> list[Hit]:
    out = [Hit(bar(number) + at, 0.75) for number in range(A, B) for at in (0, 2)]
    out += [Hit(bar(number) + at, 1.0 if number >= C and number < D else 0.88) for number in range(B, BARS - 1) for at in range(4)]
    return [*out, Hit(bar(BARS - 1), 1.0)]


def claps() -> list[Hit]:
    return [Hit(bar(number) + at, 0.8 if number < C else 1.0) for number in range(B, BARS - 1) for at in (1, 3)]


def hats() -> list[Hit]:
    """A quiet pulse from the beginning on, so that nobody loses the beat while single lamps have their turn."""
    out = [Hit(n / 2, 0.35 if n % 2 else 0.2) for n in range(TOGETHER * 8)]
    out += [Hit(n / 2, 0.5 if n % 2 else 0.25) for n in range(TOGETHER * 8, (BARS - 1) * 8)]
    return sorted([*out, *(Hit(bar(C) + n / 4, 0.3) for n in range((D - C) * 16) if n % 2)])


def beats() -> list[float]:
    """When each beat is, in seconds."""
    return [n * BEAT_S for n in range(BARS * BEATS_PER_BAR)]
