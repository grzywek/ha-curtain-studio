"""What the lamps do in party while the room is open (docs/adr/034).

The owner on 2026-12-30: "it was not about limiting the colours, but the amount of light, and to have it work more in flashes, with more shifts, slides and
other animations of the LEDs". The ceiling lamps may blink with the music."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio import party
from custom_components.curtain_studio.lights_file import SHARES, LightsFile
from custom_components.curtain_studio.party import SLIDES

from .lamp_fakes import header, mode_bytes

BEAT_S, FPS, SECONDS = 0.5, 30, 24
BEATS = [n * BEAT_S for n in range(int(SECONDS / BEAT_S) + 1)]
BARS = BEATS[::4]
CELLS = 12
LIGHTS = [
    {"id": "shelf", "kind": "strip", "cells": CELLS}, {"id": "screen", "kind": "strip", "cells": CELLS},
    *({"id": f"spot {n}", "kind": "spot", "cells": 1} for n in range(3)),
]


def played(colour, beats=BEATS, bars=BARS, share: float = 0.7, number: int = 0):
    """The design and what party makes of it: for each moment, the colours of every light by its id."""
    song = {"title": "Neon Harbour", "artist": "Nobody", "duration": SECONDS, "uris": []}
    design = LightsFile(header(LIGHTS, [{"id": "party", "fps": FPS}], song=song), mode_bytes(LIGHTS, SECONDS, FPS, colour)).modes["party"]
    made = design.lit(memoryview(party.play(design, 0, design.count, beats, bars, share, number)))
    assert made.count == design.count

    def moments(mode):
        return [{light.id: [tuple(mode.moment(n, light)[k : k + 3]) for k in range(0, light.size, 3)] for light in mode.lights} for n in range(mode.count)]

    return moments(design), moments(made)


def rainbow(_light: str, cell: int, t: float) -> tuple[int, int, int]:
    """A gradient that stands still, as on the owner's strip: all of it shines all the time."""
    return [(240, 20, 0), (0, 200, 40), (20, 0, 220), (200, 0, 160)][(cell // 3 + int(t / 2)) % 4]


def light_of(cells) -> float:
    return sum(SHARES[max(cell)] for cell in cells) / len(cells)


def test_every_colour_of_the_design_stays() -> None:
    design, made = played(rainbow)
    seen = set()
    for before, after in zip(design, made, strict=True):
        for one, two in zip(before["shelf"], after["shelf"], strict=True):
            if max(two) > 60:
                share = max(two) / max(one)
                assert two == pytest.approx(tuple(value * share for value in one), abs=2)
                seen.add(one)
    assert len(seen) == 4


def test_a_strip_that_only_shines_starts_to_move_with_much_less_light() -> None:
    design, made = played(rainbow)
    before, after = (sum(light_of(moment["shelf"]) for moment in moments) / len(moments) for moments in (design, made))
    assert 0.05 * before < after < 0.35 * before
    between = [moment["shelf"] for n, moment in enumerate(made) if n / FPS % 2 >= BEAT_S]  # not on the first beat of a bar
    assert sum(sum(max(cell) > 40 for cell in cells) for cells in between) / len(between) < 0.6 * CELLS
    lit = [max(range(CELLS), key=lambda n, cells=cells: max(cells[n])) for cells in between]
    assert len(set(lit)) == CELLS  # the light comes to every place


def test_the_first_beat_of_a_bar_hits_and_goes_out() -> None:
    _, made = played(rainbow)
    for bar in BARS[1:-1]:
        hit = made[round(bar * FPS)]
        assert all(max(cell) > 180 for light in ("shelf", "screen") for cell in hit[light])
        assert light_of(made[round((bar + 0.45) * FPS)]["shelf"]) < 0.3 * light_of(hit["shelf"])


def test_a_movement_that_was_designed_keeps_its_way() -> None:
    def stripe(_light: str, cell: int, t: float) -> tuple[int, int, int]:
        return (0, 220, 60) if cell == int(t * 6) % CELLS else (0, 0, 0)

    design, made = played(stripe)
    for before, after in zip(design, made, strict=True):
        assert [max(cell) > 0 for cell in after["shelf"]] == [max(cell) > 0 for cell in before["shelf"]]


def test_the_spots_take_turns_and_flash_together_on_the_first_beat_of_a_bar() -> None:
    _, made = played(rainbow)

    def on(beat: int, late: float = 0.02) -> list[int]:
        return [n for n in range(3) if max(made[round((beat * BEAT_S + late) * FPS)][f"spot {n}"][0]) > 100]

    assert [on(beat) for beat in range(8)] == [[0, 1, 2], [1], [2], [0], [0, 1, 2], [2], [0], [1]]
    assert all(on(beat, 0.3) == [] for beat in range(8))  # dark before the next one


@pytest.mark.parametrize("number", range(3))
def test_the_room_never_flashes_more_than_ten_times_a_second(number: int) -> None:
    """docs/adr/033. With a fast song of 180 beats a minute."""
    beats = [n / 3 for n in range(SECONDS * 3 + 1)]
    _, made = played(rainbow, beats, beats[::4], 1.0, number)
    level = [sum(light_of(cells) for cells in moment.values()) for moment in made]
    step, rises, low, high, up = 0.25 * max(level), [], level[0], level[0], False
    for n, value in enumerate(level):
        if up:
            high = max(high, value)
            up = value > high - step
            low = value
        else:
            low = min(low, value)
            if value >= low + step:
                up, high = True, value
                rises.append(n / FPS)
    assert rises and max(sum(start <= t < start + 1 for t in rises) for start in rises) <= 10


def test_the_movements_change_during_a_song() -> None:
    assert len({str(played(rainbow, number=number)[1][200]["shelf"]) for number in range(len(SLIDES) // 2)}) == len(SLIDES) // 2


def test_neighbouring_strips_run_against_each_other() -> None:
    _, made = played(rainbow)

    def place(light: str, t: float) -> int:
        cells = made[round(t * FPS)][light]
        return max(range(CELLS), key=lambda n: max(cells[n]) / 255)

    assert place("shelf", 0.75) != place("screen", 0.75)


def test_without_beats_there_is_still_movement() -> None:
    design, made = played(rainbow, [], [])
    before, after = (sum(light_of(moment["shelf"]) for moment in moments) for moments in (design, made))
    assert 0 < after < 0.4 * before


def test_an_empty_phrase_is_nothing() -> None:
    file = LightsFile(header(LIGHTS, [{"id": "party", "fps": FPS}]), mode_bytes(LIGHTS, header(LIGHTS, [])["song"]["duration"], FPS, rainbow))
    assert party.play(file.modes["party"], 5, 5, BEATS, BARS, 0.7, 0) == b""
