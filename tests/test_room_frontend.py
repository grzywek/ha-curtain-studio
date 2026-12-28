"""The page's side of the 3D room (docs/adr/029), run in Node without a browser: tests/frontend/room.mjs says what the code makes of the cases."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from custom_components.curtain_studio.room import PATTERNS, check

HERE = Path(__file__).parent
CASES = json.loads((HERE / "fixtures" / "room_files.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(scope="module")
def page() -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed, so the page's code cannot run.")
    done = subprocess.run([node, str(HERE / "frontend" / "room.mjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_page_reads_a_room_file_as_the_server_does(page: dict[str, Any]) -> None:
    """The server's side of the same cases is in test_room.py. A file that one side stores and the other cannot draw would lock the owner out."""
    for case in CASES:
        said = page["verdicts"][case["name"]]
        if case["fine"]:
            assert said is None, case["name"]
        else:
            assert said is not None and said.startswith("RoomError: "), case["name"]  # a sentence for the owner, not a crash
    assert tuple(page["patterns"]) == PATTERNS


def test_the_example_room_can_be_drawn_and_stored(page: dict[str, Any]) -> None:
    assert page["example"] is None
    assert check(page["exampleRoom"]) == page["exampleRoom"]


def test_every_pixel_belongs_to_the_parts_of_its_light_once(page: dict[str, Any]) -> None:
    for light, (least, most) in page["shares"].items():
        assert least == pytest.approx(1) and most == pytest.approx(1), light


def test_rounded_things_have_no_gaps(page: dict[str, Any]) -> None:
    """2026-12-28: a bright line ran round the backs of the stools, where the bulge had pulled two sheets apart, and cushions were open at the seam."""
    assert page["open"] == {"round": 0, "even": 0, "pillow": 0, "border": 0}


def test_a_model_stands_where_the_file_says(page: dict[str, Any]) -> None:
    """The stool is 40 cm wide and 30 cm deep, and turned by 90 degrees."""
    stool = page["stool"]
    assert [value for span in stool["span"] for value in span] == pytest.approx([2.35, 2.65, 0, 0.49, 1.3, 1.7], abs=1e-4)
    assert stool["triangles"] == stool["outwards"] > 24  # the page draws only the side that looks outwards


def test_a_model_takes_its_light_from_where_it_is(page: dict[str, Any]) -> None:
    """2026-12-28: black teeth ran along the crease of the stools, where one triangle took the light of the seat's box and the next one that of the back's;
    and the piping in a sofa's seam shone with the light from the sofa's far end. Now the light is worked out at points all over a model and cushion."""
    for light in (page["stool"]["light"], page["light"]["fold"], page["light"]["cushion"]):
        assert light["corners"] and light["samples"]
        assert light["far"] < 0.13  # metres: 0.12 to the sample, and it lies a little before the surface
        assert light["inside"] == 0  # no light is worked out inside a box, where none comes
    assert page["stool"]["edge"] <= 0.06 + 1e-6  # with corners further apart, a shadow between them would be missed


def test_a_crease_and_what_another_box_covers_are_dark(page: dict[str, Any]) -> None:
    """2026-12-28: bright wedges showed under the back of the sofa, where no light can get. The 0.8 is the crease from the OBJ file."""
    assert page["stool"]["middle"] == [0.8]
    assert page["covered"]["middle"] == [0.04]


def test_a_thing_right_above_a_surface_covers_it(page: dict[str, Any]) -> None:
    """2026-12-28: cushions stood 2 mm above the seat. The seat under them counted as open and black, and it showed as stairs in front of them."""
    assert page["light"]["under"] == 0


def test_a_cushion_throws_the_shadow_of_a_smaller_box_that_leans_with_it(page: dict[str, Any]) -> None:
    shadow = page["light"]["shadow"]
    assert shadow["centre"] == pytest.approx([1.25, 0.202, 1.08 - 0.5 * 0.2])
    assert shadow["half"] == pytest.approx([0.235, 0.2, 0.048])


def test_a_drawing_takes_the_light_of_the_nearest_surface(page: dict[str, Any]) -> None:
    """2026-12-28: a poster in a frame had the light of the wall behind it, with a shadow that nothing threw."""
    assert page["light"]["poster"] == ["1", "+x"]


def test_every_corner_has_a_place_in_the_light_map(page: dict[str, Any]) -> None:
    assert page["bad"] == 0 and page["stride"]
    assert page["uv"][0] >= 0 and page["uv"][1] <= 1


def test_ideas_stay_within_what_a_light_can_give(page: dict[str, Any]) -> None:
    assert len(page["ideas"]) == 5
    for idea, (least, most) in page["ideas"].items():
        assert 0 <= least and most <= 1, idea


def test_live_shows_the_curtain_as_the_people_in_the_room_see_it(page: dict[str, Any]) -> None:
    live = page["live"]
    assert live["picture"] == {"lit": [0], "first": [1, 0, 0], "note": ""}
    assert live["dimmed"]["first"] == [0.5, 0, 0]
    assert live["wired"]["first"] == [1, 1, 1] and live["wired"]["lit"] == [0]
    assert live["upsideDown"]["lit"] == [380]
    assert live["mirrored"]["lit"] == [0]  # turned for people outside: in the room, left stays left
    # What nobody knows is dark, and the page says so.
    assert live["away"]["lit"] == [] and "cannot be reached" in live["away"]["note"]
    assert live["scene"]["lit"] == [] and "not known here" in live["scene"]["note"]
    assert live["moving"]["lit"] == [0] and "stays still" in live["moving"]["note"]
