"""When the lamps play and when the room is dark (docs/adr/034).

The owner on 2026-12-29: "the wow moments are those in which a few LEDs on the curtain are left and the rest of the room gets dark"."""

from __future__ import annotations

import colorsys
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from custom_components.curtain_studio import darkness
from custom_components.curtain_studio.choreography import FPS, PICTURE_BYTES
from custom_components.curtain_studio.darkness import LEAST_S, LONGEST_DARK_S, MOST_DARK, Stretch
from custom_components.curtain_studio.lamps import LIFT, brightest, fuller, lift
from custom_components.curtain_studio.lighting import LEVELS, curtain_share
from custom_components.curtain_studio.lights_file import SHARES, LightsFile

from .lamp_fakes import header, mode_bytes

SONG_S = 160
BAR_S = 2.0
BEATS = [n * BAR_S / 4 for n in range(int(SONG_S / BAR_S * 4))]
BARS = BEATS[::4]
STRIP = [{"id": "shelf", "kind": "strip", "cells": 4}, {"id": "spot", "kind": "spot", "cells": 1}]
REFRAINS = ((40, 64), (96, 128))  # twice as bright as the verses


def loud(t: float) -> bool:
    return any(a <= t < b for a, b in REFRAINS)


def song(mode: str = "party", colour=lambda t, light, cell: (200, 200, 200) if loud(t) else (100, 100, 100), fps: int = 30, lights=STRIP):
    song = {"title": "Neon Harbour", "artist": "Nobody", "duration": SONG_S, "uris": []}
    body = mode_bytes(lights, SONG_S, fps, lambda light, cell, t: colour(t, light, cell))
    file = LightsFile(header(lights, [{"id": mode, "fps": fps}], song=song), body)
    pictures = b"".join(bytes([120 if loud(n / FPS) else 60]) * PICTURE_BYTES for n in range(SONG_S * FPS))
    return file.modes[mode], pictures


def light(mode, t: float, cell: int = 0) -> tuple[int, ...]:
    return tuple(mode.moment(round(t * mode.fps), mode.everything)[3 * cell : 3 * cell + 3])


def dark_share(parts: list[Stretch]) -> float:
    return sum(part.end - part.start for part in parts if not part.open) / SONG_S


# ------------------------------------------------------------------ when
def test_the_strongest_parts_open_the_room_on_the_first_beat_of_a_bar() -> None:
    mode, pictures = song()
    parts = darkness.stretches(mode, pictures, BARS, SONG_S, 70)
    opened = [(part.start, part.end) for part in parts if part.open]
    assert all(start in BARS for start, _end in opened)
    for start, end in REFRAINS:
        assert any(a <= start and b >= end - BAR_S for a, b in opened)
    assert parts[0].start == 0 and parts[-1].end == SONG_S and all(a.end == b.start and a.open != b.open for a, b in zip(parts, parts[1:], strict=False))


@pytest.mark.parametrize("dark", [30, 60, 100])
def test_the_setting_says_how_much_of_a_song_is_dark(dark: int) -> None:
    """Every bar is a little different here, as in real songs."""
    mode, pictures = song(colour=lambda t, light, cell: (60 + int(t * 7.3) * 37 % 120 // 8 * 8,) * 3)
    parts = darkness.stretches(mode, pictures, BARS, SONG_S, dark)
    assert dark_share(parts) == pytest.approx(MOST_DARK * dark / 100, abs=0.2)
    assert all(part.end - part.start >= LEAST_S for part in parts)


def test_a_room_is_not_dark_for_too_long() -> None:
    """A quiet beginning of two minutes: somebody who dances would think that the lamps are broken."""
    mode, pictures = song(colour=lambda t, light, cell: (220,) * 3 if t > 130 else (int(40 + t / 4),) * 3)
    parts = darkness.stretches(mode, pictures, BARS, SONG_S, 70)
    assert max(part.end - part.start for part in parts if not part.open) <= LONGEST_DARK_S + LEAST_S


def test_a_song_without_known_beats_opens_the_room_too() -> None:
    mode, pictures = song()
    parts = darkness.stretches(mode, pictures, [], SONG_S, 70)
    assert any(part.open and part.start <= 42 and part.end >= 60 for part in parts)


def test_party_is_cut_into_phrases() -> None:
    bars = [n * 2.0 for n in range(100)]
    parts = darkness.phrases([Stretch(0, 20, False), Stretch(20, 20 + 2 * 24, True), Stretch(68, 80, False), Stretch(80, 90, True)], bars)
    assert [(p.start, p.end) for p in parts if p.open] == [(20, 36), (36, 52), (52, 68), (80, 90)]


# ------------------------------------------------------------------ the light
def shaped(mode, pictures, dark: int):
    return darkness.shaped_lamps(mode, pictures, BEATS, BARS, SONG_S, dark), darkness.shaped_curtain(mode, pictures, BEATS, BARS, SONG_S, dark)


def test_in_party_the_room_is_black_and_then_there_at_once() -> None:
    mode, pictures = song()
    lit, curtain = shaped(mode, pictures, 70)
    assert all(light(lit, t, cell) == (0, 0, 0) for t in (39.1, 39.5, 39.9) for cell in range(5))
    assert min(light(lit, 40)) > 150  # the first beat of the refrain

    def at(t: float) -> int:
        return curtain[round(t * FPS) * PICTURE_BYTES]

    assert at(38) == 60 and at(39.5) <= 7 and at(40) == 120  # the curtain, too, is almost dark for two beats before
    assert len(curtain) == len(pictures) and lit.count == mode.count


def test_a_long_refrain_goes_dark_before_each_phrase() -> None:
    mode, pictures = song()
    lit, curtain = shaped(mode, pictures, 70)
    assert light(lit, 111.5) == (0, 0, 0) and min(light(lit, 112)) > 150
    assert curtain[round(111.6 * FPS) * PICTURE_BYTES] <= 13


def test_normal_plays_with_the_dark_more_slowly_and_leaves_the_curtain_alone() -> None:
    mode, pictures = song("normal")
    lit, curtain = shaped(mode, pictures, 75)
    assert curtain is pictures
    assert all(any(light(lit, 20 + n / 10, cell)[0] < 40 for cell in range(4)) for n in range(40))  # only a glow and one small light
    rise = [light(lit, 40 + n / 30)[0] for n in range(20)]
    assert rise == sorted(rise) and rise[2] < 100 and rise[-1] == 200
    out = [light(lit, 64 + n / 30)[0] for n in range(70)]
    assert out == sorted(out, reverse=True) and out[15] > 50


def test_without_darkness_and_in_calm_everything_stays_as_designed() -> None:
    normal, pictures = song("normal")
    assert shaped(normal, pictures, 0) == (normal, pictures)
    mode, pictures = song()
    assert shaped(mode, pictures, 0)[0] is mode
    calm, pictures = song("calm")
    assert shaped(calm, pictures, 100) == (calm, pictures)


@pytest.mark.parametrize(("name", "longest"), [("party", 1.6), ("normal", 3.5)])
@pytest.mark.parametrize("dark", [80, 100])
def test_the_strips_never_look_dead(name: str, longest: float, dark: int) -> None:
    """2026-12-30: at a Darkness of 79 % the strips were dark for 43 seconds, and the owner thought that they had stopped until he moved the slider."""
    lights = [{"id": "left", "kind": "strip", "cells": 20}, {"id": "right", "kind": "strip", "cells": 20}, {"id": "spot", "kind": "spot", "cells": 1}]
    mode, pictures = song(name, lights=lights)
    lit, _curtain = shaped(mode, pictures, dark)
    for first in (0, 20):
        since = most = 0
        for n in range(lit.count):
            strip = lit.moment(n, lit.everything)[3 * first : 3 * first + 60]
            since = 0 if max(strip) > 60 else since + 1
            most = max(most, since)
        assert most / lit.fps <= longest, "with the two dark beats before a phrase"
    quiet = [lit.moment(n, lit.everything)[:60] for n in range(10 * 30, 30 * 30)]
    assert sum(sum(value > 60 for value in strip[::3]) for strip in quiet) / len(quiet) < 4, "and the room is still dark"


def test_a_strip_that_the_design_leaves_dark_gets_its_small_light_from_the_curtain() -> None:
    mode, _pictures = song(colour=lambda t, light, cell: (200, 200, 200) if loud(t) else (0, 0, 0))
    pictures = bytes([10, 90, 0]) * (400 * SONG_S * FPS)
    lit, _curtain = shaped(mode, pictures, 70)
    seen = [light(lit, 10 + n / 30, cell) for n in range(90) for cell in range(4)]
    assert max(g for _r, g, _b in seen) > 100 and all(b == 0 and r <= g for r, g, b in seen)


# ------------------------------------------------------------------ the pulse of the curtain
def test_the_curtain_pulses_on_every_beat_in_party() -> None:
    """2026-12-30, about a choreography in party: "no rhythm is visible on the curtain at all, it looks like a still picture"."""
    pictures = bytes([100]) * (PICTURE_BYTES * SONG_S * FPS)
    out = darkness.pulsed(pictures, BEATS, BARS, 70)

    def at(t: float) -> int:
        return out[round(t * FPS) * PICTURE_BYTES]

    assert at(20) == 100 and at(20.4) <= 30  # the first beat of a bar
    assert at(20.5) == pytest.approx(70, abs=4) and at(20.9) <= 30
    assert darkness.pulsed(pictures, [], [], 70) == pictures
    softer = darkness.pulsed(pictures, BEATS, BARS, 0)
    assert softer[round(20.4 * FPS) * PICTURE_BYTES] >= 48


def test_a_picture_that_already_pulses_is_not_made_darker() -> None:
    values = [max(20, int(100 - 160 * (n / FPS % 0.5))) for n in range(SONG_S * FPS)]
    pictures = b"".join(bytes([value]) * PICTURE_BYTES for value in values)
    out = darkness.pulsed(pictures, BEATS, BEATS, 70)
    assert all(abs(out[n * PICTURE_BYTES] - values[n]) <= 20 for n in range(len(values)))


def test_the_light_comes_back_where_the_beats_stop() -> None:
    pictures = bytes([100]) * (PICTURE_BYTES * SONG_S * FPS)
    out = darkness.pulsed(pictures, [1.0, 1.5, 2.0, 10.0, 10.5], [1.0, 10.0], 70)
    assert out[round(5 * FPS) * PICTURE_BYTES] == 100 and out[round(2.4 * FPS) * PICTURE_BYTES] < 40


def test_a_fast_song_pulses_at_most_three_times_a_second() -> None:
    pictures, beats = bytes([100]) * (PICTURE_BYTES * SONG_S * FPS), [n * 0.3 for n in range(500)]
    out = darkness.pulsed(pictures, beats, beats[::4], 100)
    values = [out[n * PICTURE_BYTES] for n in range(10 * FPS, 20 * FPS)]
    assert sum(b > a + 10 for a, b in zip(values, values[1:], strict=False)) <= 18


CASES = Path(__file__).parent / "fixtures" / "darkness.json"
CASE_LIGHTS = [
    {"id": "wash", "kind": "strip", "cells": 6}, {"id": "stripes", "kind": "strip", "cells": 6}, {"id": "one", "kind": "spot", "cells": 1},
    {"id": "two", "kind": "spot", "cells": 1},
]


def first_cell(name: str) -> int:
    names = [each["id"] for each in CASE_LIGHTS]
    return sum(each["cells"] for each in CASE_LIGHTS[: names.index(name)])


def make_case(name: str, dark: int) -> dict[str, Any]:
    """What becomes of a song that tests/frontend/room_dark.mjs can make too. After a change of the rules, `python -m tests.test_darkness` writes the
    file again."""
    def colour(t: float, light: str, cell: int) -> tuple[int, int, int]:
        level = 30 + (int(t / BAR_S) * 53 % 97) + (90 if loud(t) else 0)
        if light == "stripes" and (cell + int(t * 6)) % 4 >= 2:
            return 0, 0, 0
        return (level, 0, int(level * 0.7)) if (int(t * 2) + cell) % 2 else (0, level // 2, level)

    mode, pictures = song(name, colour, 10, CASE_LIGHTS)
    parts = darkness.stretches(mode, pictures, BARS, SONG_S, dark)
    if name == "party":
        parts = darkness.phrases(parts, BARS)
    lit, curtain = shaped(mode, pictures, dark)
    return {
        "mode": name, "dark": dark, "parts": [[p.start, p.end, p.open] for p in parts],
        "lamps": [list(lit.moment(n, lit.everything)) for n in range(0, lit.count, 23)],
        "curtain": [curtain[n * PICTURE_BYTES] for n in range(0, SONG_S * FPS, 7)],
    }


def all_cases() -> dict[str, Any]:
    return {
        "song": {"seconds": SONG_S, "bar": BAR_S, "fps": 10, "lights": CASE_LIGHTS, "refrains": [list(r) for r in REFRAINS]},
        "songs": [make_case(mode, dark) for mode, dark in (("normal", 60), ("normal", 25), ("party", 70), ("party", 40), ("party", 100), ("party", 0))],
    }


def test_the_rules_are_those_of_the_file() -> None:
    assert json.loads(CASES.read_text()) == all_cases()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_room_preview_shows_the_same() -> None:
    """The owner tries the light there before he releases it, so it has to be the light that his lamps get."""
    run = subprocess.run(["node", str(Path(__file__).parent / "frontend" / "room_dark.mjs")], capture_output=True, text=True, timeout=60, check=False)
    assert run.returncode == 0, run.stderr
    page, cases = json.loads(run.stdout), json.loads(CASES.read_text())["songs"]
    for case, made in zip(cases, page["songs"], strict=True):
        assert made["parts"] == case["parts"]
        assert max(abs(a - b) for one, two in zip(made["lamps"], case["lamps"], strict=True) for a, b in zip(one, two, strict=True)) <= 1
        assert max(abs(a - b) for a, b in zip(made["curtain"], case["curtain"], strict=True)) <= 1
    assert page["levels"] == LEVELS
    steps = (0, 10, 50, 75, 100)
    assert page["dimmed"] == pytest.approx([brightest(LAMP, "normal", b) for b in steps])
    assert page["lift"] == pytest.approx([lift(b) for b in steps])
    cells = sum(each["cells"] for each in CASE_LIGHTS)
    alike, _pictures = song("calm", lambda _t, name, cell: tuple((3 * (first_cell(name) + cell) + c) * 37 % 200 for c in range(3)), 10, CASE_LIGHTS)
    assert page["fuller"] == list(fuller(alike, 0.7, 0.35, 0.2).moments[: 3 * cells])
    assert page["curtain"] == pytest.approx([curtain_share(b) for b in steps])


# ------------------------------------------------------------------ how bright
LAMP = {"strength": 0.1, "party": None}


def test_brightness_goes_from_nothing_to_all_the_light_a_lamp_has() -> None:
    assert [brightest(LAMP, mode, 50) for mode in ("calm", "normal", "party")] == pytest.approx([0.07, 0.1, 0.5])
    assert [brightest(LAMP, mode, 100) for mode in ("calm", "normal", "party")] == [1, 1, 1]
    assert [brightest(LAMP, mode, 0) for mode in ("calm", "normal", "party")] == [0, 0, 0]
    steps = [brightest(LAMP, "calm", b) for b in range(101)]
    assert steps == sorted(steps)
    assert brightest({"strength": 0.0, "party": None}, "normal", 100) == 0  # the owner switched this one off


def test_a_bright_calm_room_keeps_its_colours() -> None:
    """2026-12-30: with more brightness, calm got white and yellow. "I just want it bright in the room, but colourful"."""
    assert lift(50) == 0 and lift(100) == LIFT
    mode, _ = song("calm", lambda *_: (30, 0, 120))
    bright = light(fuller(mode, lift(100), lift(100), 0.0), 10)
    assert SHARES[bright[2]] > 0.6 and bright[1] == 0
    assert colorsys.rgb_to_hsv(*bright)[0] == pytest.approx(colorsys.rgb_to_hsv(30, 0, 120)[0], abs=0.01)
    only_strips = fuller(mode, lift(100), 0.0, 0.0)
    assert light(only_strips, 10, 4) == (30, 0, 120) and light(only_strips, 10, 3) == bright


def test_white_is_mixed_in_only_when_the_owner_wants_it() -> None:
    mode, _ = song("calm", lambda *_: (0, 0, 120))
    pale = light(fuller(mode, 0.0, 0.0, 1.0), 10)
    _hue, saturation, _value = colorsys.rgb_to_hsv(*(SHARES[v] for v in pale))
    assert saturation < 0.25 and pale[0] == 255


if __name__ == "__main__":
    CASES.write_text(json.dumps(all_cases(), separators=(",", ":")) + "\n")
