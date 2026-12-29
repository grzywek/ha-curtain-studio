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
from custom_components.curtain_studio.lamps import PALE, brightest, paleness, paler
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


def song(mode: str = "party", colour=lambda t, light, cell: (200, 200, 200) if loud(t) else (100, 100, 100), fps: int = 30):
    song = {"title": "Neon Harbour", "artist": "Nobody", "duration": SONG_S, "uris": []}
    body = mode_bytes(STRIP, SONG_S, fps, lambda light, cell, t: colour(t, light, cell))
    file = LightsFile(header(STRIP, [{"id": mode, "fps": fps}], song=song), body)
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
    return darkness.shaped(mode, pictures, BEATS, BARS, SONG_S, dark)


def test_in_party_the_room_is_black_and_then_there_at_once() -> None:
    mode, pictures = song()
    lit, curtain = shaped(mode, pictures, 70)
    assert light(lit, 20) == (0, 0, 0) and light(lit, 39.9) == (0, 0, 0)
    assert min(light(lit, 40)) > 150  # the first beat of the refrain

    def at(t: float) -> int:
        return curtain[round(t * FPS) * PICTURE_BYTES]

    assert at(38.5) == 60 and at(39.5) <= 7 and at(40) == 120  # the curtain, too, is almost dark for two beats before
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
    assert 0 < light(lit, 20)[0] < 40  # a glow stays
    rise = [light(lit, 40 + n / 30)[0] for n in range(20)]
    assert rise == sorted(rise) and rise[2] < 100 and rise[-1] == 200
    out = [light(lit, 64 + n / 30)[0] for n in range(70)]
    assert out == sorted(out, reverse=True) and out[15] > 50


def test_without_darkness_and_in_calm_everything_stays_as_designed() -> None:
    mode, pictures = song()
    assert shaped(mode, pictures, 0) == (mode, pictures)
    calm, pictures = song("calm")
    assert shaped(calm, pictures, 100) == (calm, pictures)


def test_each_phrase_of_a_party_has_one_colour() -> None:
    """On the owner's strip, several colours changed on every bar: "it blasts colours like crazy, and there is no club mood at all"."""
    def colours(t: float, _light: str, _cell: int) -> tuple[int, int, int]:
        level = 230 if loud(t) else 60
        return (0, 0, level) if int(t / 0.5) % 3 else (level, level // 4, 0)

    mode, pictures = song(colour=colours)
    lit, _ = shaped(mode, pictures, 80)
    blue, amber = light(lit, 40.6), light(lit, 40.1 if int(40.1 / 0.5) % 3 == 0 else 40.6)
    seen = [light(lit, 40 + n / 10) for n in range(100)]
    assert max(max(c) for c in seen) > 180
    assert all(SHARES[r] < 0.02 for r, _g, _b in seen), (blue, amber)  # amber is behind a blue filter: dark


def test_dim_light_gets_dimmer_in_party() -> None:
    mode, pictures = song(colour=lambda t, light, cell: (255, 0, 0) if cell == 0 else (120, 0, 0) if loud(t) else (50, 0, 0))
    lit, _ = shaped(mode, pictures, 70)
    assert light(lit, 45, 0)[0] == 255 and light(lit, 45, 1)[0] < 90


CASES = Path(__file__).parent / "fixtures" / "darkness.json"


def make_case(name: str, dark: int) -> dict[str, Any]:
    """What becomes of a song that tests/frontend/room_dark.mjs can make too. After a change of the rules, `python -m tests.test_darkness` writes the
    file again."""
    def colour(t: float, _light: str, _cell: int) -> tuple[int, int, int]:
        level = 30 + (int(t / BAR_S) * 53 % 97) + (90 if loud(t) else 0)
        return (level, 0, int(level * 0.7)) if int(t * 2) % 2 else (0, level // 2, level)

    mode, pictures = song(name, colour, 10)
    parts = darkness.stretches(mode, pictures, BARS, SONG_S, dark)
    if name == "party":
        parts = darkness.phrases(parts, BARS)
    lit, curtain = shaped(mode, pictures, dark)
    return {
        "mode": name, "dark": dark, "parts": [[p.start, p.end, p.open] for p in parts],
        "lamps": [list(lit.moment(n, lit.everything)[:3]) for n in range(0, lit.count, 23)],
        "curtain": [curtain[n * PICTURE_BYTES] for n in range(0, SONG_S * FPS, 7)],
    }


def all_cases() -> dict[str, Any]:
    return {
        "song": {"seconds": SONG_S, "bar": BAR_S, "fps": 10, "cells": 5, "refrains": [list(r) for r in REFRAINS]},
        "songs": [make_case(mode, dark) for mode, dark in (("normal", 60), ("normal", 25), ("party", 70), ("party", 40), ("party", 100))],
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
    assert page["paleness"] == pytest.approx([paleness("calm", b) for b in steps])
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


def test_a_bright_calm_room_is_almost_white() -> None:
    assert paleness("calm", 50) == paleness("party", 100) == 0 and paleness("calm", 100) == PALE
    mode, _ = song("calm", lambda *_: (0, 0, 120))
    pale = light(paler(mode, PALE), 10)
    _hue, saturation, _value = colorsys.rgb_to_hsv(*(SHARES[v] for v in pale))
    assert saturation < 0.5 and SHARES[pale[0]] > 0.6


if __name__ == "__main__":
    CASES.write_text(json.dumps(all_cases(), separators=(",", ":")) + "\n")
