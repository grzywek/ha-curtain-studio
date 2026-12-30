"""Party with Darkness above the middle (docs/adr/040).

The owner on 2026-12-30, with every setting he had at its end: "there is still too much light in the room. The lamps at the top should light up only
briefly, quickly and strongly. Now they glow, and add brightness that nobody needs"."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio import darkness, struck
from custom_components.curtain_studio.choreography import FPS, PICTURE_BYTES
from custom_components.curtain_studio.lights_file import SHARES, LightsFile

from .lamp_fakes import header, mode_bytes

LIGHTS = [{"id": "shelf", "kind": "strip", "cells": 4}, {"id": "spot", "kind": "spot", "cells": 1}, {"id": "missing", "kind": "strip", "cells": 6}]
SECONDS, RATE = 20, 30


def mode(colour, name: str = "party"):
    body = mode_bytes(LIGHTS, SECONDS, RATE, lambda light, cell, t: colour(t, light, cell))
    head = header(LIGHTS, [{"id": name, "fps": RATE}], song={"title": "Neon Harbour", "artist": "Nobody", "duration": float(SECONDS), "uris": []})
    return LightsFile(head, body).modes[name]


def fading(strong: int = 120, glow: int = 60):
    """On every beat (0.5 s) a flash that takes the whole beat to fade, on a lamp that glows between them. Every second one is weaker."""
    return lambda t, light, cell: (int(glow + (strong if int(t * 2) % 2 == 0 else strong / 2) * max(0.0, 1 - t % 0.5 * 2)), 0, 0)


def values(lit, light: str, cell: int = 0) -> list[int]:
    place = next(each for each in lit.lights if each.id == light)
    return [max(lit.moment(n, place)[3 * cell : 3 * cell + 3]) for n in range(lit.count)]


def mean_light(lit, names: tuple[str, ...]) -> float:
    lamps = [each for each in lit.lights if each.id in names]
    return sum(sum(SHARES[v] for cell in range(each.cells) for v in values(lit, each.id, cell)) / each.cells / lit.count for each in lamps) / len(lamps)


def test_a_lamp_at_the_top_flashes_and_is_dark_in_between() -> None:
    lit = struck.lamps(mode(fading()), 100)
    spot = values(lit, "spot")
    beats = [spot[n : n + 15] for n in range(15, len(spot), 15)]
    assert all(beat[0] == max(beat) for beat in beats), "at the same time as before"
    assert all(max(beat[5:]) == 0 for beat in beats), "a sixth of a second later nothing is left of it"
    assert beats[1][0] >= 240 and beats[0][0] < 130, "the strong beats get all the light, the weaker ones fall behind"


def test_a_strip_keeps_a_glimmer_and_what_stands_for_seconds_is_no_light() -> None:
    lit = struck.lamps(mode(lambda t, light, cell: (0, 150, 90) if t < 15 else (0, 0, 0)), 100)
    strip, spot = values(lit, "shelf"), values(lit, "spot")
    assert 10 <= min(strip[30:440]) and max(strip[30:440]) <= 25 and max(spot[30:]) == 0
    assert max(strip[455:]) == 0 and max(strip[:2]) > 200, "it still comes with a hit"
    place = next(each for each in lit.lights if each.id == "shelf")
    r, g, b = lit.moment(100, place)[:3]
    assert r == 0 and b == pytest.approx(g * 0.6, abs=1)


def test_every_song_gets_as_dark() -> None:
    """The owner's idea of 2026-12-30: "calculate the whole light at a moment and through the song, as a criterion for a mode"."""
    songs = [mode(colour) for colour in (fading(120, 60), fading(200, 50), fading(60, 90), lambda t, light, cell: (0, 200, 0) if int(t * 4) % 4 == cell else (0, 0, 0))]
    lit = [struck.lamps(song, 100, ("shelf", "spot")) for song in songs]
    before, after = ([mean_light(one, ("shelf", "spot")) for one in all_of_them] for all_of_them in (songs, lit))
    assert max(before) > 1.8 * min(before) and max(after) < 1.2 * min(after) and max(after) < 0.3 * min(before)
    assert all(max(values(one, "shelf")) >= 240 for one in lit), "the strongest hits keep all their light"


def test_only_the_lamps_that_the_room_has_count() -> None:
    """The file knows strips that are not bought yet. Their light would have made his own lamps darker than they should be."""
    def colour(t, light, cell):
        return fading(195 if light == "missing" else 40, 60 if light == "missing" else 0)(t, light, cell)

    all_of_them, his = (struck.lamps(mode(colour), 100, there) for there in ((), ("shelf", "spot")))
    assert mean_light(his, ("shelf", "spot")) >= mean_light(all_of_them, ("shelf", "spot"))


def test_a_little_above_the_middle_changes_a_little() -> None:
    design = mode(fading())
    means = [mean_light(struck.lamps(design, dark), ("shelf", "spot")) for dark in (50, 60, 75, 90, 100)]
    assert struck.lamps(design, 50) is design and struck.lamps(design, 20) is design
    assert means == sorted(means, reverse=True) and means[1] > 0.6 * means[0]


def test_nothing_lights_up_that_was_dark_and_other_modes_stay() -> None:
    def colour(t, light, cell):
        return (180, 40, 0) if 5 <= t < 5.4 and cell == 2 else (0, 0, 0)

    lit = struck.lamps(mode(colour), 100)
    assert max(values(lit, "shelf", 1)) == 0 and max(values(lit, "shelf", 2)[:149]) == 0 and max(values(lit, "shelf", 2)[149:155]) > 200
    song = darkness.Song(b"", [], [], float(SECONDS), as_designed=True)
    calm = mode(fading(), "calm")
    assert darkness.shaped_lamps(calm, song, 100) is calm


def test_the_curtain_gets_darker_between_its_own_hits() -> None:
    """Its pictures stay, and their brightest ones keep all their light."""
    light = [120 if n % 8 == 0 else 60 for n in range(SECONDS * FPS)]
    pictures = b"".join(bytes([value]) * PICTURE_BYTES for value in light)
    out = [struck.curtain(pictures, 100)[n * PICTURE_BYTES] for n in range(len(light))]
    assert all(value == (120 if n % 8 == 0 else 30) for n, value in enumerate(out))
    assert struck.curtain(pictures, 50) is pictures
    still = bytes([90]) * (PICTURE_BYTES * 60)
    assert struck.curtain(still, 100) == still, "a picture without a rhythm of its own stays as bright as it was"
