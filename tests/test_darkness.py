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

from custom_components.curtain_studio import darkness, party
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
    return file.modes[mode], b"".join(bytes([120 if loud(n / FPS) else 60]) * PICTURE_BYTES for n in range(SONG_S * FPS))


def of(pictures: bytes, bars=BARS, parts=(), runs=None) -> darkness.Song:
    return darkness.Song(pictures, BEATS if bars else [], bars, SONG_S, parts, runs or {})


def light(mode, t: float, cell: int = 0) -> tuple[int, ...]:
    return tuple(mode.moment(round(t * mode.fps), mode.everything)[3 * cell : 3 * cell + 3])


def dark_share(parts: list[Stretch]) -> float:
    return sum(part.end - part.start for part in parts if not part.open) / SONG_S


# ------------------------------------------------------------------ when
def test_the_strongest_parts_open_the_room_on_the_first_beat_of_a_bar() -> None:
    mode, pictures = song()
    parts = darkness.stretches(mode, of(pictures), 70)
    opened = [(part.start, part.end) for part in parts if part.open]
    assert all(start in BARS for start, _end in opened)
    for start, end in REFRAINS:
        assert any(a <= start and b >= end - BAR_S for a, b in opened)
    assert parts[0].start == 0 and parts[-1].end == SONG_S and all(a.end == b.start and a.open != b.open for a, b in zip(parts, parts[1:], strict=False))


@pytest.mark.parametrize("dark", [30, 60, 100])
def test_the_setting_says_how_much_of_a_song_is_dark(dark: int) -> None:
    """Every bar is a little different here, as in real songs."""
    mode, pictures = song(colour=lambda t, light, cell: (60 + int(t * 7.3) * 37 % 120 // 8 * 8,) * 3)
    parts = darkness.stretches(mode, of(pictures), dark)
    assert dark_share(parts) == pytest.approx(MOST_DARK * dark / 100, abs=0.2)
    assert all(part.end - part.start >= LEAST_S for part in parts)


def test_a_room_is_not_dark_for_too_long() -> None:
    """A quiet beginning of two minutes: somebody who dances would think that the lamps are broken."""
    mode, pictures = song(colour=lambda t, light, cell: (220,) * 3 if t > 130 else (int(40 + t / 4),) * 3)
    parts = darkness.stretches(mode, of(pictures), 70)
    assert max(part.end - part.start for part in parts if not part.open) <= LONGEST_DARK_S + LEAST_S


def test_a_song_without_known_beats_opens_the_room_too() -> None:
    mode, pictures = song()
    parts = darkness.stretches(mode, of(pictures, []), 70)
    assert any(part.open and part.start <= 42 and part.end >= 60 for part in parts)


PARTS = [(0.0, "A"), (40.0, "B"), (64.0, "A"), (96.0, "B"), (128.0, "C")]


def test_the_room_opens_with_the_parts_of_the_song_and_equal_parts_alike() -> None:
    """2026-12-30: "at times it feels as if everything changed at random, like a machine". The bars had decided, and each refrain got other ones."""
    mode, pictures = song()
    opened = lambda dark: [(p.start, p.end) for p in darkness.stretches(mode, of(pictures, parts=PARTS), dark) if p.open]  # noqa: E731
    assert opened(70) == [(40, 64), (96, 128)]
    assert opened(20) in ([(0, 128)], [(40, 64), (96, 160)], [(0, 160)])
    assert all(end in (64, 128, 160) for _start, end in opened(100)) and opened(100), "the strongest part always plays"


# ------------------------------------------------------------------ the light
def shaped(mode, pictures, dark: int, parts=()):
    runs = {name: party.Run() for name in {light.id for light in mode.lights if light.kind == "strip"}}
    return darkness.shaped_lamps(mode, of(pictures, parts=parts, runs=runs), dark), darkness.shaped_curtain(mode, of(pictures, parts=parts, runs=runs), dark)


def test_in_party_the_room_is_black_and_then_the_light_comes_from_the_curtain() -> None:
    mode, pictures = song()
    lit, curtain = shaped(mode, pictures, 70, PARTS)
    assert all(light(lit, t, cell) == (0, 0, 0) for t in (39.1, 39.5, 39.9) for cell in range(5))
    first = [[light(lit, 40 + n / 30, cell)[0] for cell in range(4)] for n in (4, 9, 16)]
    assert first[0][0] > first[0][3] and first[0][0] > 100 and first[2][3] > 100, "the end at the curtain is there first"

    def at(t: float) -> int:
        return curtain[round(t * FPS) * PICTURE_BYTES]

    assert at(38) >= 50 and at(39.5) <= 7 and at(40) == 120  # the curtain, too, is almost dark for two beats before
    assert len(curtain) == len(pictures) and lit.count == mode.count


def test_normal_opens_and_closes_the_room_slowly_and_leaves_the_curtain_alone() -> None:
    mode, pictures = song("normal")
    lit, curtain = shaped(mode, pictures, 75, PARTS)
    assert curtain is pictures
    rise = [light(lit, 40 + n / 30, 3)[0] for n in range(31)]
    assert rise == sorted(rise) and rise[2] < 100 and rise[-1] == 200
    out = [light(lit, 64 + n / 30, 3)[0] for n in range(58)]
    assert out == sorted(out, reverse=True) and out[5] > 50


def test_without_darkness_and_in_calm_everything_stays_as_designed() -> None:
    normal, pictures = song("normal")
    assert shaped(normal, pictures, 0) == (normal, pictures)
    mode, pictures = song()
    assert shaped(mode, pictures, 0)[0] is mode
    calm, pictures = song("calm")
    assert shaped(calm, pictures, 100) == (calm, pictures)


@pytest.mark.parametrize("name", ["party", "normal"])
@pytest.mark.parametrize("dark", [80, 100])
def test_the_strips_never_look_dead(name: str, dark: int) -> None:
    """2026-12-30: at a Darkness of 79 % the strips were dark for 43 seconds, and the owner thought that they had stopped until he moved the slider."""
    lights = [{"id": "left", "kind": "strip", "cells": 20}, {"id": "spot", "kind": "spot", "cells": 1}]
    mode, pictures = song(name, lights=lights)
    lit, _curtain = shaped(mode, pictures, dark, PARTS)
    inside = [max(max(light(lit, t / 2, cell)) for cell in range(20)) for t in range(12, 74)]
    least = 40 if name == "normal" or dark < 90 else 17  # with Darkness turned up in party, hardly more than a glimmer: he asked for it (docs/adr/040)
    assert min(inside) >= least and max(inside) < 200, "weak light, but always some while the curtain has some"
    assert max(light(lit, 20, 20)) < 10


def moved(lit, first: int, cells: int, start: float, end: float) -> float:
    """How far the middle of the light wanders along a strip in each half second, as a share of its length: the mean."""
    ways = []
    for beat in range(int(start * 2), int(end * 2)):
        middles = []
        for n in range(15):
            strip = [max(light(lit, beat / 2 + n / 30, first + cell)) for cell in range(cells)]
            if sum(strip) > 10 * cells:
                middles.append(sum(cell * value for cell, value in enumerate(strip)) / sum(strip) / cells)
        ways.append(sum(abs(b - a) for a, b in zip(middles, middles[1:], strict=False)))
    return sum(ways) / len(ways)


@pytest.mark.parametrize("name", ["party", "normal"])
def test_nothing_runs_along_a_strip_because_of_the_beat(name: str) -> None:
    """2026-12-30: "these swings in time with the beat make me sick". In party, a light ran along his strips on 78 to 91 % of the beats."""
    mode, _pictures = song(name, lights=[{"id": "wash", "kind": "strip", "cells": 20}])
    pictures = b"".join(bytes([90 if n % 8 < 3 else 60, 0, 0] * 20) * 20 for n in range(SONG_S * FPS))
    lit, _curtain = shaped(mode, pictures, 70, PARTS)
    assert moved(lit, 0, 20, 5, 35) < 0.05 and moved(lit, 0, 20, 45, 60) < 0.05


def test_the_end_of_the_picture_has_the_colours_of_its_side() -> None:
    lights = [{"id": "near", "kind": "strip", "cells": 10}, {"id": "turned", "kind": "strip", "cells": 10}]
    mode, _pictures = song(colour=lambda t, light, cell: (200,) * 3 if loud(t) else (0,) * 3, lights=lights)
    # red on the left, blue on the right, and the red goes at second 20
    pictures = b"".join(bytes([90 if n < 20 * FPS else 0, 0, 0] * 12 + [0, 0, 90] * 8) * 20 for n in range(SONG_S * FPS))
    runs = {"near": party.Run(False, 0.0), "turned": party.Run(True, 1.0)}
    lit = darkness.shaped_lamps(mode, of(pictures, parts=PARTS, runs=runs), 50)
    red, blue = light(lit, 15, 2), light(lit, 15, 12)
    assert red[0] > 60 and red[1:] == (0, 0) and blue[2] > 60 and blue[:2] == (0, 0)
    left = [light(lit, 20.6, cell)[0] for cell in range(10)]
    assert left[0] < left[9], "what happens at the curtain gets to the far end later"


def test_a_light_that_plays_as_designed_gets_nothing_added() -> None:
    """2026-12-30: "I hope there are not too many rigid rules that kill the creativity". The designer makes the beat and the darkness."""
    mode, pictures = song(colour=lambda t, light, cell: (200, 0, 0) if cell == int(t * 4) % 4 else (60, 0, 30))
    whole = of(pictures, parts=PARTS, runs={"shelf": party.Run()})._replace(as_designed=True)
    assert darkness.shaped_lamps(mode, whole, 50) is mode and darkness.shaped_curtain(mode, whole, 50) is pictures
    mode, pictures = song("normal", colour=lambda t, light, cell: (200, 0, 0) if cell == int(t * 4) % 4 else (60, 0, 30))
    whole = of(pictures, parts=PARTS, runs={"shelf": party.Run()})._replace(as_designed=True)
    assert darkness.shaped_lamps(mode, whole, 50) is mode and darkness.shaped_curtain(mode, whole, 90) is pictures
    darker, brighter = darkness.shaped_lamps(mode, whole, 100), darkness.shaped_lamps(mode, whole, 0)
    dim, bright = [(light(one, 20.1, 2)[0], light(one, 20.1, 0)[0]) for one in (darker, mode, brighter)], light(mode, 20.1, 0)[0]
    assert dim[0][0] < 30 < dim[1][0] == 60 < dim[2][0] and bright == 200 and dim[0][1] > 160, "more contrast, and the great moments stay"
    assert light(darker, 20.1, 2)[2] == pytest.approx(light(darker, 20.1, 2)[0] / 2, abs=1), "in the same colours"


# ------------------------------------------------------------------ the beat
def test_the_beat_moves_between_the_curtain_and_the_strips() -> None:
    """2026-12-30: "one light can mark the beat while the others complement it"."""
    parts = [(0.0, "A"), (40.0, "B"), (64.0, "C"), (96.0, "D"), (128.0, "E")]
    mode, pictures = song(colour=lambda t, light, cell: (100 + int(t),) * 3 if t < 128 else (60,) * 3)
    lit, curtain = shaped(mode, pictures, 20, parts)

    def falls(at: float) -> tuple[bool, bool]:
        picture = [curtain[round((at + n / FPS) * FPS) * PICTURE_BYTES] for n in range(7)]
        strip = [light(lit, at + n / 30)[0] for n in range(14)]
        return min(picture) < 0.7 * max(picture), min(strip) < 0.8 * max(strip)

    who = [falls(at) for at in (50, 80, 110)]
    assert set(who) >= {(True, False), (False, True)} and (True, True) in who, "in the strongest part, both"


def test_a_dark_part_has_a_rest_from_the_beat() -> None:
    parts = [(0.0, "A"), (20.0, "C"), (40.0, "B"), (64.0, "A"), (96.0, "B"), (128.0, "C")]
    mode, pictures = song()
    _lit, curtain = shaped(mode, pictures, 70, parts)
    depth = lambda at: 1 - min(curtain[round(at * FPS + n) * PICTURE_BYTES] for n in range(7)) / curtain[round(at * FPS) * PICTURE_BYTES]  # noqa: E731
    assert depth(10) < 0.25 and depth(70) < 0.25 and depth(30) > 0.3


def test_light_that_moves_keeps_its_path_and_light_that_stands_shows_the_beat() -> None:
    lights = [{"id": "stands", "kind": "spot", "cells": 1}, {"id": "moves", "kind": "strip", "cells": 20}]
    runs_on = lambda t, light, cell: (200, 0, 0) if light == "stands" or int(t % 0.5 * 40) == cell else (0, 0, 0)  # noqa: E731
    mode, pictures = song(colour=runs_on, lights=lights)
    lit, _curtain = shaped(mode, pictures, 50, PARTS)
    spot = [light(lit, 44.0 + n / 30, 0)[0] for n in range(15)]
    assert spot[0] == 200 and max(spot[11:]) < 190
    assert all(max(light(lit, 44.0 + n / 30, 1 + cell)[0] for cell in range(20)) >= 180 for n in range(15)), "a light that runs keeps its path"


def test_without_strips_in_the_room_the_curtain_shows_every_beat() -> None:
    """2026-12-30, about a choreography in party: "no rhythm is visible on the curtain at all, it looks like a still picture"."""
    pictures = bytes([100]) * (PICTURE_BYTES * SONG_S * FPS)
    out = darkness.pulsed(pictures, BEATS, BARS, darkness.alone(70))

    def at(t: float) -> int:
        return out[round(t * FPS) * PICTURE_BYTES]

    assert at(20) == 100 and at(20.4) <= 45  # the first beat of a bar
    assert at(20.5) == pytest.approx(77, abs=5) and at(20.9) <= 45
    assert darkness.pulsed(pictures, [], [], darkness.alone(70)) == pictures


def test_a_picture_that_already_pulses_is_not_made_darker() -> None:
    values = [max(20, int(100 - 160 * (n / FPS % 0.5))) for n in range(SONG_S * FPS)]
    pictures = b"".join(bytes([value]) * PICTURE_BYTES for value in values)
    out = darkness.pulsed(pictures, BEATS, BEATS, darkness.alone(70))
    assert all(abs(out[n * PICTURE_BYTES] - values[n]) <= 20 for n in range(len(values)))


def test_the_light_comes_back_where_the_beats_stop() -> None:
    pictures = bytes([100]) * (PICTURE_BYTES * SONG_S * FPS)
    out = darkness.pulsed(pictures, [1.0, 1.5, 2.0, 10.0, 10.5], [1.0, 10.0], darkness.alone(70))
    assert out[round(5 * FPS) * PICTURE_BYTES] == 100 and out[round(2.4 * FPS) * PICTURE_BYTES] < 45


def test_a_fast_song_pulses_at_most_three_times_a_second() -> None:
    pictures, beats = bytes([100]) * (PICTURE_BYTES * SONG_S * FPS), [n * 0.3 for n in range(500)]
    out = darkness.pulsed(pictures, beats, beats[::4], darkness.alone(100))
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


CASE_RUNS = {"wash": {"back": False, "side": 0.0}, "stripes": {"back": True, "side": 1.0}}


def make_case(name: str, dark: int, named: bool = False, designed: bool = False, there: tuple[str, ...] = ()) -> dict[str, Any]:
    """What becomes of a song that tests/frontend/room_dark.mjs can make too. After a change of the rules, `python -m tests.test_darkness` writes the
    file again."""
    def colour(t: float, light: str, cell: int) -> tuple[int, int, int]:
        level = 30 + (int(t / BAR_S) * 53 % 97) + (90 if loud(t) else 0)
        if light == "stripes" and (cell + int(t * 6)) % 4 >= 2:
            return 0, 0, 0
        return (level, 0, int(level * 0.7)) if (int(t * 2) + cell) % 2 else (0, level // 2, level)

    mode, _pictures = song(name, colour, 10, CASE_LIGHTS)
    red, blue = ([[120 if loud(n / FPS) else 60, 30, 0] for n in range(SONG_S * FPS)], [[0, 50, 120 if loud(n / FPS) else 60] for n in range(SONG_S * FPS)])
    pictures = b"".join(bytes(one * 12 + two * 8) * 20 for one, two in zip(red, blue, strict=True))
    whole = of(pictures, parts=PARTS if named else (), runs={key: party.Run(**run) for key, run in CASE_RUNS.items()})
    whole = whole._replace(as_designed=designed, there=there)
    lit, curtain = darkness.shaped_lamps(mode, whole, dark), darkness.shaped_curtain(mode, whole, dark)
    return {
        "mode": name, "dark": dark, "named": named, "designed": designed, "there": list(there), "parts": [[p.start, p.end, p.open] for p in darkness.stretches(mode, whole, dark)],
        "lamps": [list(lit.moment(n, lit.everything)) for n in range(0, lit.count, 23)],
        "curtain": [curtain[n * PICTURE_BYTES] for n in range(0, SONG_S * FPS, 7)],
    }


def all_cases() -> dict[str, Any]:
    return {
        "song": {"seconds": SONG_S, "bar": BAR_S, "fps": 10, "lights": CASE_LIGHTS, "refrains": [list(r) for r in REFRAINS], "parts": [list(p) for p in PARTS], "runs": CASE_RUNS},
        "songs": [make_case(mode, dark) for mode, dark in (("normal", 60), ("normal", 25), ("party", 70), ("party", 40), ("party", 100), ("party", 0))]
        + [make_case(mode, dark, True) for mode, dark in (("normal", 60), ("party", 70))]
        + [make_case(mode, dark, True, True) for mode, dark in (("normal", 80), ("party", 20), ("party", 75))] + [make_case("party", 100, True, True, ("wash", "one"))],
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
    assert page["run"] == [party.run_of((0, 2), (0, 1))._asdict(), party.run_of((3, 1), (0.2, 0.9))._asdict()]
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
