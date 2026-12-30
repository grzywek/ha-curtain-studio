"""Lights files (docs/lights-format.md): what is read, what is refused, and the colours between two moments."""

from __future__ import annotations

import pytest

from custom_components.curtain_studio.choreography import PICTURE_BYTES
from custom_components.curtain_studio.lights_file import LightsError, read

from .lamp_fakes import header, lights_file, mode_bytes, pack

LIGHTS = [{"id": "shelf", "kind": "strip", "cells": 3}, {"id": "sofa", "kind": "spot", "cells": 1}]


def colours(light: str, cell: int, t: float) -> tuple[int, int, int]:
    return (100 + 10 * cell if light == "shelf" else 200, round(t * 10), 0)


def test_a_light_has_the_colours_of_its_own_cells() -> None:
    file = read(lights_file(LIGHTS, colours))
    out: list[float] = []
    normal = file.modes["normal"]
    normal.shares(0.0, out, file.by_id["shelf"])
    assert out == pytest.approx([(100 / 255) ** 2, 0, 0, (110 / 255) ** 2, 0, 0, (120 / 255) ** 2, 0, 0])
    normal.shares(0.0, out, file.by_id["sofa"])
    assert out == pytest.approx([(200 / 255) ** 2, 0, 0])
    normal.shares(0.0, out)
    assert len(out) == 12 and out[9] == pytest.approx((200 / 255) ** 2)


def test_between_two_moments_the_bytes_are_mixed_before_they_become_light() -> None:
    file = read(lights_file([LIGHTS[1]], lambda _light, _cell, t: (0 if t < 0.05 else 200, 0, 0), fps=10, duration=1.0))
    out: list[float] = []
    file.modes["normal"].shares(0.05, out)
    assert out[0] == pytest.approx((100 / 255) ** 2)
    file.modes["normal"].shares(0.025, out)
    assert out[0] == pytest.approx((50 / 255) ** 2)


def test_the_first_and_the_last_moment_hold_outside_the_song() -> None:
    file = read(lights_file([LIGHTS[1]], lambda _light, _cell, t: (10 if t == 0 else 90 if t > 0.85 else 50, 0, 0), fps=10, duration=1.0))
    out: list[float] = []
    for t, byte in ((-3.0, 10), (0.0, 10), (0.9, 90), (0.95, 90), (400.0, 90)):
        file.modes["normal"].shares(t, out)
        assert out[0] == pytest.approx((byte / 255) ** 2)


def test_each_mode_has_its_own_light() -> None:
    file = read(lights_file(LIGHTS, {"calm": lambda *_: (10, 0, 0), "party": lambda *_: (250, 0, 0)}))
    out: list[float] = []
    file.modes["calm"].shares(3.0, out)
    assert out[0] == pytest.approx((10 / 255) ** 2)
    file.modes["party"].shares(3.0, out)
    assert out[0] == pytest.approx((250 / 255) ** 2)
    assert "normal" not in file.modes


def test_a_mode_can_have_pictures_of_its_own_for_the_curtain() -> None:
    """They follow the lamps of their mode, and the next mode begins behind them."""
    head = header(LIGHTS, [{"id": "calm", "fps": 10, "curtain": 5}, {"id": "normal", "fps": 10}])
    head["song"]["duration"] = 1.0
    calm, normal = mode_bytes(LIGHTS, 1.0, 10, lambda *_: (1, 1, 1)), mode_bytes(LIGHTS, 1.0, 10, lambda *_: (2, 2, 2))
    pictures = b"".join(bytes([40 * n]) * PICTURE_BYTES for n in range(5))
    file = read(pack(head, calm + pictures + normal))
    assert file.modes["calm"].picture(0.2) == bytes([40]) * PICTURE_BYTES
    assert file.modes["calm"].picture(0.3) == bytes([60]) * PICTURE_BYTES
    assert file.modes["calm"].picture(9.0) == bytes([160]) * PICTURE_BYTES
    assert file.modes["normal"].picture(0.2) is None
    assert bytes(file.modes["normal"].moment(9, file.by_id["sofa"])) == bytes([2, 2, 2])


def test_a_song_that_ends_between_two_moments_has_one_more() -> None:
    file = read(lights_file(LIGHTS, colours, fps=30, duration=1.01))
    assert file.modes["normal"].count == 31


def test_unknown_fields_are_ignored() -> None:
    head = header(LIGHTS, [{"id": "normal", "fps": 1, "mood": "?"}], colour_space="?")
    head["lights"] = [{**light, "x": 1} for light in LIGHTS]
    file = read(pack(head, mode_bytes(LIGHTS, 20.0, 1, colours)))
    assert set(file.header["lights"][0]) == {"id", "kind", "cells"}


def broken(**changes) -> bytes:
    head = header(LIGHTS, [{"id": "normal", "fps": 1}])
    head.update(changes)
    return pack(head, mode_bytes(LIGHTS, 20.0, 1, colours))


@pytest.mark.parametrize(
    ("data", "says"),
    [
        (b"CSCH\x01....", "not a lights file"),
        (pack(header(LIGHTS, [{"id": "normal", "fps": 1}]), b"", version=2), "version 2"),
        (b"CSLT\x01\xff\xff\xff\xff", "cut off"),
        (broken(lights=[]), "header"),
        (broken(lights=[LIGHTS[0], LIGHTS[0]]), "same id"),
        (broken(lights=[{"id": "sofa", "kind": "spot", "cells": 2}]), "one cell"),
        (broken(lights=[{"id": f"s{n}", "kind": "strip", "cells": 301} for n in range(2)]), "600 cells"),
        (broken(lights=[{"id": f"s{n}", "kind": "spot", "cells": 1} for n in range(21)]), "header"),
        (broken(lights=[{"id": "sofa", "kind": "laser", "cells": 1}]), "header"),
        (broken(modes=[{"id": "club", "fps": 30}]), "header"),
        (broken(modes=[{"id": "calm", "fps": 1}, {"id": "calm", "fps": 1}]), "twice"),
        (broken(modes=[{"id": "normal", "fps": 0}]), "header"),
        (broken(modes=[{"id": "normal", "fps": 2}]), "length"),
        (broken(modes=[{"id": "normal", "fps": 1, "curtain": 1}]), "length"),
        (broken(parts=[[0, "A"], [8, "B"], [8, "A"]]), "not in order"),
        (broken(parts=[["0", "A"]]), "a part begins at a second"),
        (broken(made="yesterday"), "made is not a time"),
        (broken(choreography="?"), "choreography is not a time"),
        (broken(song={"title": "x"}), "header"),
        (broken()[:-3], "length"),
        (pack(header(LIGHTS, [{"id": "normal", "fps": 1}]), bytes(20 * 12 + 1)), "length"),
    ],
)
def test_a_wrong_file_is_refused_with_the_reason(data: bytes, says: str) -> None:
    with pytest.raises(LightsError, match=says):
        read(data)


def test_a_file_may_name_the_parts_of_its_song() -> None:
    assert read(broken(parts=[[0, "A"], [8.5, "B"]])).parts == ((0.0, "A"), (8.5, "B"))
    assert read(broken()).parts == ()  # one from before 2.32


def test_a_file_that_would_fill_the_memory_is_refused_before_it_is_unpacked() -> None:
    head = header([{"id": f"s{n}", "kind": "strip", "cells": 300} for n in range(2)], [{"id": m, "fps": 60, "curtain": 60} for m in ("calm", "normal", "party")])
    head["song"]["duration"] = 900
    with pytest.raises(LightsError, match="MB unpacked"):
        read(pack(head, b""))
