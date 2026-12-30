"""The music of the light test: a piano piece of 70 seconds that begins again without a gap (docs/adr/041).

The owner on 2026-12-30: "a test of the light, about a minute long, that shows all lamps in the room one after another with what they can do, and then in
time with music. But not only beep, beep, beep: you could compose something with a piano. It goes on until I switch it off."

This is the score, and the only place where the piece is written down. `tools/light_test/render.py` makes the sound from it, which lies in `sounds/`, and
`light_test.py` makes the light from it. So the two cannot drift apart.

A beat is 8 pictures of the curtain and 16 of the strips long, so nothing has to be rounded.

- **Bars 0 to 2:** the piano alone, in the dark. The owner on 2026-12-30: "it should switch everything off before the first sounds". Meanwhile, the
  listener finds where in the piece the sound is, so that the first lamp does not miss its turn.
- **Bars 3 to 16:** seven times two bars for one lamp. Four notes for its colours, a wave up and down for its brightness, four short chords for how fast it
  is.
- **Bars 17 to 32:** the whole room. A song that grows: first the piano with a soft drum, then the full beat, then everything, and one last chord.

Times are beats from the start. A pitch is a MIDI number: 60 is the middle C.
"""

from __future__ import annotations

import hashlib
from typing import NamedTuple

BEAT_S = 8 / 15
BPM = 60 / BEAT_S  # 112.5
BEATS_PER_BAR = 4
BARS = 33
INTRO = 3  # bars in the dark
LAMPS = 7  # then turns of two bars, one lamp each
TOGETHER = INTRO + 2 * LAMPS  # the bar in which the whole room begins
LOOP_S = BARS * BEATS_PER_BAR * BEAT_S  # 70.4

A, B, C, D = (TOGETHER + n for n in (0, 4, 8, 12))  # the bars in which the parts of the second half begin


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
# The left hand: eight notes a bar, up and down again. The first one is the bass.
AM, F, C_, G, E = (
    (45, 52, 59, 60, 64, 60, 59, 52), (41, 48, 52, 57, 60, 57, 52, 48), (48, 55, 62, 64, 67, 64, 62, 55), (43, 50, 57, 59, 62, 59, 57, 50),
    (40, 47, 52, 56, 59, 56, 52, 47),
)
HANDS = (AM, F, C_, G) * 3 + (AM, F, G, AM)  # a bar each, from TOGETHER on
NAMES = ("Am", "F", "C", "G") * 3 + ("Am", "F", "G", "Am")
INTRO_HANDS = (F, C_, E)

# The melody: (beat in the bar, length, pitch).
_INTRO = (((1, 3, 76),), ((0, 1.5, 74), (1.5, 2.5, 79)), ((0, 2, 76), (2, 1, 74), (3, 1, 71)))
_FIRST = (
    ((0, 1.5, 76), (1.5, 0.5, 74), (2, 1.5, 72), (3.5, 0.5, 71)),
    ((0, 2.5, 69), (2.5, 0.5, 71), (3, 1, 72)),
    ((0, 1.5, 76), (1.5, 0.5, 79), (2, 2, 74)),
    ((0, 1.5, 74), (1.5, 0.5, 72), (2, 2, 71)),
)
_SECOND = (
    ((0, 1, 76), (1, 0.5, 81), (1.5, 1, 79), (2.5, 0.5, 76), (3, 1, 74)),
    ((0, 1.5, 72), (1.5, 0.5, 74), (2, 1, 76), (3, 1, 72)),
    ((0, 1, 79), (1, 0.5, 76), (1.5, 1, 74), (2.5, 0.5, 72), (3, 1, 74)),
    ((0, 1.5, 74), (1.5, 0.5, 76), (2, 1, 71), (3, 1, 67)),
)
_HIGH = (
    ((0, 0.75, 81), (0.75, 0.75, 83), (1.5, 1, 84), (2.5, 0.5, 83), (3, 1, 81)),
    ((0, 0.75, 81), (0.75, 0.75, 79), (1.5, 1, 77), (2.5, 0.5, 76), (3, 1, 72)),
    ((0, 0.75, 79), (0.75, 0.75, 81), (1.5, 1, 83), (2.5, 0.5, 81), (3, 1, 79)),
    ((0, 1.5, 79), (1.5, 0.5, 76), (2, 1, 74), (3, 1, 71)),
)
_LAST = (_FIRST[0], _FIRST[1], ((0, 1.5, 74), (1.5, 0.5, 76), (2, 1, 71), (3, 1, 74)), ((0, 4, 76),))
MELODY = _FIRST + _SECOND + _HIGH + _LAST
LAST = (33, 45, 52, 57, 60, 64, 71)  # the chord at the end, under the melody


def bar(number: int) -> float:
    return float(number * BEATS_PER_BAR)


def _turn(number: int) -> list[Note]:
    """Two bars for one lamp."""
    (first, second, third, fourth), bass = TURNS[number]
    start, chord = bar(INTRO + 2 * number), (first, second, third)
    out = [Note(start, 3.8, pitch, 0.55, "bass") for pitch in bass]
    out += [Note(start + n, 1.4, pitch, 0.72, "melody") for n, pitch in enumerate((first, second, third, fourth))]
    way = (first - 12, second - 12, third - 12, first, second, third, fourth, fourth, third, second, first, third - 12, second - 12, first - 12)
    for n, pitch in enumerate(way):  # up within a beat and down again
        out.append(Note(start + 4 + n / 7, 0.6, pitch, 0.25 + 0.55 * (1 - abs(n - 6.5) / 6.5), "wave"))
    out += [Note(start + 6 + n / 2, 0.22, pitch, 0.8 if n % 2 == 0 else 0.62, "short") for n in range(4) for pitch in chord]
    return [*out, Note(start + 4, 1.9, bass[0], 0.4, "bass"), Note(start + 6, 1.6, bass[0], 0.5, "bass")]


def _hand(start: float, hand: tuple[int, ...], loud: float) -> list[Note]:
    """A bar of the left hand. The pedal holds its notes until the bar is over."""
    return [Note(start + n / 2, 4 - n / 2, pitch, loud * (1.25 if n == 0 else 1.0 if n % 2 == 0 else 0.86), "bass" if n == 0 else "chord") for n, pitch in enumerate(hand)]


def notes() -> list[Note]:
    out = [note for number in range(LAMPS) for note in _turn(number)]
    for number, (hand, melody) in enumerate(zip(INTRO_HANDS, _INTRO, strict=True)):
        out += _hand(bar(number), hand, 0.34) + [Note(bar(number) + at, long, pitch, 0.5) for at, long, pitch in melody]
    for number, (hand, melody) in enumerate(zip(HANDS, MELODY, strict=True)):
        start, part = bar(TOGETHER + number), TOGETHER + number
        loud = 0.62 if part < B else 0.72 if part < C else 0.88 if part < D else 0.64
        out += [Note(start + at, long, pitch, loud) for at, long, pitch in melody]
        if C <= part < D:
            out += [Note(start + at, long, pitch - 12, 0.6) for at, long, pitch in melody]
        if part == BARS - 1:
            out += [Note(start, 4, pitch, 0.8, "bass" if pitch < 50 else "chord") for pitch in LAST]
        else:
            out += _hand(start, hand, 0.42 if part < B else 0.5 if part < C or part >= D else 0.6)
    return sorted(out)


def kicks() -> list[Hit]:
    out = [Hit(bar(number) + at, 0.75) for number in range(A, B) for at in (0, 2)]
    out += [Hit(bar(number) + at, 1.0 if number >= C and number < D else 0.88) for number in range(B, BARS - 1) for at in range(4)]
    return [*out, Hit(bar(BARS - 1), 1.0)]


def claps() -> list[Hit]:
    return [Hit(bar(number) + at, 0.8 if number < C else 1.0) for number in range(B, BARS - 1) for at in (1, 3)]


def hats() -> list[Hit]:
    """A quiet pulse from the first turn on, so that nobody loses the beat while single lamps have theirs."""
    out = [Hit(n / 2, 0.35 if n % 2 else 0.2) for n in range(INTRO * 8, TOGETHER * 8)]
    out += [Hit(n / 2, 0.5 if n % 2 else 0.25) for n in range(TOGETHER * 8, (BARS - 1) * 8)]
    return sorted([*out, *(Hit(bar(C) + n / 4, 0.3) for n in range((D - C) * 16) if n % 2)])


def beats() -> list[float]:
    """When each beat is, in seconds."""
    return [n * BEAT_S for n in range(BARS * BEATS_PER_BAR)]


def fingerprint() -> str:
    """The same as long as every note and hit is. The sound says with it which score it was made from."""
    heard = (BEAT_S, BARS, [tuple(note) for note in notes()], [[tuple(hit) for hit in hits] for hits in (kicks(), claps(), hats())])
    return hashlib.sha256(repr(heard).encode()).hexdigest()[:16]
