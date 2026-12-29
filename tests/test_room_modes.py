"""Lights files and the three lighting modes in the room preview (docs/lights-format.md, docs/adr/033): tests/frontend/room_modes.mjs runs the page's code."""

from __future__ import annotations

import base64
import json
import math
import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).parent
SONG = {"title": "Paper Boats", "artist": "The Invented", "duration": 2, "uris": []}
SHELF, LAMP = {"id": "shelf", "kind": "strip", "cells": 3}, {"id": "lamp", "kind": "spot", "cells": 1}


def cslt(header: Any, light: bytes = b"", *, magic: bytes = b"CSLT", version: int = 1, packed: bytes | None = None) -> bytes:
    """A lights file, as docs/lights-format.md describes it."""
    head = header if isinstance(header, bytes) else json.dumps(header).encode()
    return magic + bytes([version]) + struct.pack(">I", len(head)) + head + (zlib.compress(light) if packed is None else packed)


def header(**more: Any) -> dict[str, Any]:
    return {"song": SONG, "choreography": "2026-12-29T20:00:00+01:00", "made": "2026-12-29T21:00:00+01:00", "by": "a test", "designer": "automatic", "idea": "Boats go by.",
            "lights": [SHELF, LAMP], "modes": [{"id": "normal", "fps": 2}, {"id": "calm", "fps": 1, "curtain": 1}], **more}


def moment(*cells: tuple[int, int, int]) -> bytes:
    return bytes(value for cell in cells for value in cell)


BLACK, RED, FULL = (0, 0, 0), (255, 0, 0), (255, 255, 255)
NORMAL = moment(RED, BLACK, (0, 0, 51), FULL) + moment(RED, (0, 102, 0), BLACK, BLACK) + moment(BLACK, BLACK, BLACK, BLACK) + moment(FULL, FULL, FULL, FULL)
CALM = moment((51, 0, 0), (51, 0, 0), (51, 0, 0), (51, 51, 0)) + moment((102, 0, 0), (102, 0, 0), (102, 0, 0), (102, 102, 0)) + bytes([200, 100, 0]) * 400 + bytes([100, 0, 0]) * 400
TWO = NORMAL + CALM

REFUSED = {  # what the page has to refuse, and the words that say why
    "a choreography": (cslt(header(), TWO, magic=b"CSCH"), "not a lights file"),
    "nothing": (b"", "not a lights file"),
    "a later version": (cslt(header(), TWO, version=2), "version 2"),
    "no JSON": (cslt(b"{song", TWO), "header cannot be read"),
    "a list as header": (cslt([1], TWO), "header cannot be read"),
    "a header that ends too late": (b"CSLT\x01" + struct.pack(">I", 1 << 30) + b"{}", "header cannot be read"),
    "no song": (cslt(header(song=None), TWO), "which song"),
    "no length": (cslt(header(song={"title": "x"}), TWO), "which song"),
    "a song of 16 minutes": (cslt(header(song={**SONG, "duration": 960}), TWO), "15 minutes"),
    "no lights": (cslt(header(lights=[]), b""), "a light in its header"),
    "a spot with two cells": (cslt(header(lights=[{**LAMP, "cells": 2}]), TWO), "a light in its header"),
    "a strip with half a cell": (cslt(header(lights=[{**SHELF, "cells": 2.5}]), TWO), "a light in its header"),
    "an unknown kind": (cslt(header(lights=[{**LAMP, "kind": "torch"}]), TWO), "a light in its header"),
    "two lights with one id": (cslt(header(lights=[LAMP, LAMP]), TWO), "same id"),
    "too many lights": (cslt(header(lights=[{**LAMP, "id": f"l{n}"} for n in range(21)]), TWO), "more than 20 lights"),
    "too many cells": (cslt(header(lights=[{**SHELF, "cells": 601}]), TWO), "600 cells"),
    "no modes": (cslt(header(modes=[]), b""), "a mode in its header"),
    "an unknown mode": (cslt(header(modes=[{"id": "disco", "fps": 2}]), NORMAL), "a mode in its header"),
    "a mode without its moments": (cslt(header(modes=[{"id": "normal"}]), NORMAL), "a mode in its header"),
    "a curtain of zero pictures": (cslt(header(modes=[{"id": "normal", "fps": 2, "curtain": 0}]), NORMAL), "a mode in its header"),
    "a mode twice": (cslt(header(modes=[{"id": "normal", "fps": 2}] * 2), NORMAL * 2), "there twice"),
    "a byte too little": (cslt(header(), TWO[:-1]), "does not match"),
    "a byte too much": (cslt(header(), TWO + b"\0"), "does not match"),
    "light that is not packed": (cslt(header(), packed=TWO), "damaged"),
    "light that is cut off": (cslt(header(), packed=zlib.compress(TWO)[:-6]), "damaged"),
    "13 MB": (cslt(header(note="x" * 13_000_000), TWO), "larger than 12 MB"),
}
READ = {
    "two modes": cslt(header(), TWO),
    "unknown fields": cslt(header(future={"a": 1}, lights=[{**SHELF, "leds": 120}, LAMP]), TWO),
    "a length that is no whole number": cslt(header(song={**SONG, "duration": 1.51}, modes=[{"id": "party", "fps": 30}]), bytes(math.ceil(1.51 * 30) * 12)),
}


def lamp(seconds: float, level: Any, fps: int = 30) -> bytes:
    """A file with one lamp in party. `level` gives the red of a moment by its second, 0 to 255."""
    light = b"".join(bytes([int(level(n / fps)), 0, 0]) for n in range(math.ceil(seconds * fps)))
    return cslt(header(song={**SONG, "duration": seconds}, lights=[LAMP], modes=[{"id": "party", "fps": fps}]), light)


def within(t: float, start: float, long: float) -> bool:
    return start - 1e-6 <= t < start + long - 1e-6


BPM = 128
BEATS = [n * 60 / BPM for n in range(1, 40)]
SLOW: dict[str, tuple[bytes, dict[str, Any]]] = {
    "a flash": (lamp(8, lambda t: 255 if within(t, 2.1, 0.1) else 0), {"seconds": 8}),
    "a weaker change before a flash": (lamp(8, lambda t: 255 if within(t, 3, 0.1) else 0 if t < 2.9 else 100), {"seconds": 8}),
    "two alike": (lamp(4, lambda t: 200 if within(t, 2, 0.1) or within(t, 2.15, 0.1) else 0, fps=20), {"seconds": 4, "beats": [2.15]}),
    "beats": (lamp(18, lambda t: max((255 * math.exp(-(t - b) / 0.12) for b in BEATS if t >= b - 1e-6), default=0)), {"seconds": 18, "beats": BEATS}),
    "a strobe": (lamp(8, lambda t: 255 if 3 <= t < 5 and int(t * 16) % 2 == 0 else 0), {"seconds": 8}),
    "a dark moment": (lamp(6, lambda t: 0 if within(t, 3, 0.1) else 255), {"seconds": 6}),
    "slow": (lamp(12, lambda t: 127 + 120 * math.sin(t)), {"seconds": 12}),
    "still": (lamp(6, lambda t: 90), {"seconds": 6}),
}
SONGS = [{"title": "Źdźbło", "artist": "Żółta Łódź"}, {"title": "Paper Boats", "artist": "The Invented"}, {"title": "Boat of Straw", "artist": "Nobody"}, {"title": "Loop"}]
GIVEN = {
    "files": {name: base64.b64encode(data).decode() for name, data in {**{k: v[0] for k, v in REFUSED.items()}, **READ, **{k: v[0] for k, v in SLOW.items()}}.items()},
    "slow": {name: asks for name, (_, asks) in SLOW.items()},
    "songs": SONGS, "searches": ["", "lodz", "ŹDŹ", "boat inv", "boat", "none of these"],
    "timing": [{}, {"rate": 1.02, "offset": -3}, {"rate": 0}, {"offset": "2"}],
}


@pytest.fixture(scope="module")
def page() -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed, so the page's code cannot run.")
    done = subprocess.run([node, str(HERE / "frontend" / "room_modes.mjs")], input=json.dumps(GIVEN), capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# ---------------------------------------------------------------- the file
@pytest.mark.parametrize("name", REFUSED)
def test_a_file_that_is_wrong_is_refused_with_the_reason(page: dict[str, Any], name: str) -> None:
    assert name in page["refused"], "it was read"
    assert page["refused"][name].startswith("Error: ") and REFUSED[name][1] in page["refused"][name]


def test_a_file_is_read(page: dict[str, Any]) -> None:
    assert set(page["refused"]) == set(REFUSED)
    read = page["read"]["two modes"]
    assert read["lights"] == [{**SHELF, "from": 0}, {**LAMP, "from": 3}]
    assert read["modes"] == ["normal", "calm"] and read["moments"] == [4, 2] and read["curtain"] == [None, 2]
    assert read["designer"] == "automatic" and read["idea"] == "Boats go by." and read["choreography"] == header()["choreography"]
    assert page["read"]["a length that is no whole number"]["moments"] == [46]


def test_a_byte_is_the_root_of_the_light(page: dict[str, Any]) -> None:
    light = page["light"]
    assert light["first"] == {"shelf": pytest.approx([1, 0, 0, 0, 0, 0, 0, 0, 0.04]), "lamp": [1, 1, 1], "curtain": None}
    assert light["second"]["shelf"] == pytest.approx([1, 0, 0, 0, 0.16, 0, 0, 0, 0])


def test_between_two_moments_the_bytes_are_mixed(page: dict[str, Any]) -> None:
    """Mixing the light in place of the bytes would make a fade out look like a jump at its end."""
    light = page["light"]
    assert light["between"]["lamp"] == pytest.approx([0.25] * 3)  # half of 255, squared
    assert light["calmBetween"]["lamp"] == pytest.approx([0.09, 0.09, 0])
    assert light["last"]["lamp"] == [1, 1, 1], "the last moment lasts until the end"
    assert light["before"] == light["first"] and light["after"]["lamp"] == [0, 0, 0]


def test_the_curtain_has_its_own_pictures_where_the_file_brings_them(page: dict[str, Any]) -> None:
    assert page["light"]["calm"]["curtain"] == pytest.approx([200 / 255, 100 / 255, 0])  # linear light, as in a choreography
    assert page["light"]["calmBetween"]["curtain"] == pytest.approx([(200 - 100 * 7 / 15) / 255, (100 - 100 * 7 / 15) / 255, 0])  # it changes 15 times a second


def test_a_strip_of_another_length_shows_the_same_light(page: dict[str, Any]) -> None:
    wider = page["light"]["wider"]
    assert len(wider) == 15 and wider[:3] == [1, 0, 0] and wider[-1] == pytest.approx(0.04)
    assert wider[3] == pytest.approx(0.36), "between two cells the colours pass into each other"


def test_a_file_does_not_speak_for_lights_and_modes_that_it_does_not_name(page: dict[str, Any]) -> None:
    assert page["light"]["named"] == [True, False, False]
    assert page["light"]["missing"] == {"curtain": None}


# ---------------------------------------------------------------- a slow lamp
def test_a_slow_lamp_gets_no_more_commands_than_it_takes(page: dict[str, Any]) -> None:
    for name, asks in page["slow"].items():
        sent = asks["sent"]
        assert all(b - a >= 0.18 for a, b in zip(sent, sent[1:])), name
        assert all(b - a >= 3.95 for a, b in zip(sent, sent[16:])), name  # 4 a second


def test_a_short_flash_is_sent_as_a_flash(page: dict[str, Any]) -> None:
    """It lasts 0.1 s and lies between two of the lamp's four commands a second."""
    flash = page["slow"]["a flash"]
    assert [2.1, 255] in [[pytest.approx(at), top] for at, top in flash["commands"]] and flash["commands"][-1][1] == 0
    shows = flash["shows"]
    assert max(shows) > 0.6 and max(shows[: int(2.08 * 60)]) == 0 and shows[3 * 60] < 0.01


def test_the_strongest_change_goes_first(page: dict[str, Any]) -> None:
    commands = page["slow"]["a weaker change before a flash"]["commands"]
    assert [pytest.approx(3), 255] in commands and not any(2.8 < at < 2.99 for at, _ in commands)
    assert commands[-1][1] == 100, "the weaker one follows when there is room"


def test_of_two_changes_alike_the_one_on_the_beat_goes_first(page: dict[str, Any]) -> None:
    assert [at for at, top in page["slow"]["two alike"]["commands"] if top == 200] == [pytest.approx(2.15)]


def test_a_slow_lamp_flashes_with_the_beat(page: dict[str, Any]) -> None:
    """At 128 beats a minute, there and back takes more than 4 commands a second, so a few beats are left out, and the others stay whole."""
    commands = page["slow"]["beats"]["commands"]
    hits = [at for at, top in commands if top > 200]
    assert all(min(abs(at - b) for b in BEATS) <= 1 / 30 + 1e-6 for at in hits)
    assert len(hits) >= 0.75 * len([b for b in BEATS if b < 18])
    assert all(low < 100 for (_, top), (_, low) in zip(commands, commands[1:]) if top > 200), "after each one, the lamp goes down again"


def test_a_strobe_becomes_flashes_that_the_lamp_can_do(page: dict[str, Any]) -> None:
    tops = [top for at, top in page["slow"]["a strobe"]["commands"] if 3 <= at < 5]
    assert 6 <= len(tops) <= 9 and all((a > 200) != (b > 200) for a, b in zip(tops, tops[1:]))


def test_a_dark_moment_is_not_lost(page: dict[str, Any]) -> None:
    commands = page["slow"]["a dark moment"]["commands"]
    assert [pytest.approx(3), 0] in commands and commands[-1][1] == 255


def test_a_slow_change_is_followed(page: dict[str, Any]) -> None:
    shows = page["slow"]["slow"]["shows"]
    assert max(abs(math.sqrt(v) * 255 - (127 + 120 * math.sin(n / 60))) for n, v in enumerate(shows) if n > 30) < 30
    assert len(page["slow"]["still"]["commands"]) == 1, "a lamp that stays as it is needs no commands"


# ---------------------------------------------------------------- the modes
def test_how_bright_a_lamp_gets_in_each_mode(page: dict[str, Any]) -> None:
    """The table in docs/lights-format.md."""
    assert page["brightest"]["normal"] == [0.1, 0.4, 0.4, 0.4]
    assert page["brightest"]["calm"] == pytest.approx([0.07, 0.28, 0.28, 0.28])
    assert page["brightest"]["party"] == [0.5, 1, 0.6, 0]


def test_a_new_mode_passes_over_in_a_second(page: dict[str, Any]) -> None:
    passes = page["passes"]
    assert passes["sums"] == pytest.approx([1] * 75)
    assert passes["early"]["calm"] == pytest.approx(0.25) and passes["early"]["normal"] == pytest.approx(0.75)
    assert passes["half"]["party"] == pytest.approx(0.5) and passes["half"]["normal"] == pytest.approx(3 * passes["half"]["calm"])
    assert passes["end"] == pytest.approx({"calm": 0, "normal": 0, "party": 1})


def test_ideas_in_calm_are_slow_and_never_dark(page: dict[str, Any]) -> None:
    for idea, modes in page["ideas"].items():
        calm = modes["calm"]
        assert calm["least"] > 0.1 and calm["dark"] > 0.1, idea  # also where the curtain is dark for ten seconds
        assert calm["jump"] < 0.02, idea  # in a thirtieth of a second
        assert 0.7 * calm["most"] <= 0.5 + 1e-6, idea  # half of what normal may give


def test_ideas_in_party_hit_on_the_beat(page: dict[str, Any]) -> None:
    for idea, modes in page["ideas"].items():
        party, normal = modes["party"], modes["normal"]
        assert party["most"] > 0.9 and party["jump"] > 0.3, idea
        assert party["jump"] > normal["jump"], idea
        assert 5 * party["mean"] > 1.2 * normal["mean"], idea  # with five times the light


# ---------------------------------------------------------------- the songs
def test_a_song_is_found_without_accents(page: dict[str, Any]) -> None:
    assert page["found"] == {"": [s["title"] for s in SONGS], "lodz": ["Źdźbło"], "ŹDŹ": ["Źdźbło"], "boat inv": ["Paper Boats"], "boat": ["Paper Boats", "Boat of Straw"], "none of these": []}


def test_a_recording_can_run_differently_from_the_choreography(page: dict[str, Any]) -> None:
    plain, other, *wrong = page["timing"]
    assert plain == [0, 10, 200] and other == pytest.approx([-3, 7.2, 203 / 1.02])
    assert "rate" in wrong[0] and "offset" in wrong[1]
