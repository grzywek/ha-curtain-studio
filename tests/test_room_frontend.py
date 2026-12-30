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


def said_by(script: str) -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed, so the page's code cannot run.")
    done = subprocess.run([node, str(HERE / "frontend" / script)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture(scope="module")
def page() -> dict[str, Any]:
    return said_by("room.mjs")


@pytest.fixture(scope="module")
def walk() -> dict[str, Any]:
    return said_by("room_walk.mjs")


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


def test_every_part_of_a_short_strip_has_a_pixel(page: dict[str, Any]) -> None:
    """2026-12-30: a strip with four modules had eight parts. Two had no pixel, their colour was no number, and the whole room was black."""
    assert [pixels for pixels, _ in page["short"]] == [2, *range(2, 41)]  # a strip has at least two
    assert not [pixels for pixels, empty in page["short"] if empty]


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


def test_the_light_is_drawn_into_as_many_maps_as_the_device_takes(page: dict[str, Any]) -> None:
    """An iPhone's chip said 8 and took 4: the light was never calculated and the room stayed black (2026-12-28)."""
    assert page["together"] == [8, 4, 4, 1]


def test_the_curtains_wires_take_the_light_of_the_first_surface_behind_them(page: dict[str, Any]) -> None:
    """They had a least brightness of their own and glowed in a dark room (the owner, 2026-12-28).

    The first repair took the light of the wall behind the blind, where it is dark, so the wires were black under every lamp.
    """
    assert page["wires"]["off"] < 0.05
    assert page["wires"]["blind"] < 0.03  # the wall is 4 cm behind the blind
    assert page["wires"]["free"] is None


def test_a_drawing_without_a_surface_is_reported(page: dict[str, Any]) -> None:
    """The gaps between the kitchen's doors vanished without a word when the doors moved up by 10 cm (2026-12-28)."""
    assert page["lost"] == ["The room preview left out a drawing: there is no surface at 1, 0.5, 1."]


def test_a_mirror_shows_the_room_from_behind_it(page: dict[str, Any]) -> None:
    """The owner's mirror hangs on a wall that runs askew, and a narrow second one above it (2026-12-28)."""
    mirror = page["mirror"]
    assert mirror["mirrors"] == 1 and mirror["pieces"] == 2  # in one plane, so one picture is enough for both
    assert mirror["rays"] == 2  # reflected light goes on from there
    assert mirror["off"] < 1e-9 and mirror["eye"] < 1e-9  # a thing is where the camera would see its mirror image
    # What stands behind the mirror is cut off. A wall that meets it is not cut before it: through that crack, the LEDs of the next room shone.
    assert mirror["cut"] == [True, False, False]
    assert mirror["behind"] is None


def test_a_picture_that_flows_out_keeps_to_the_beat(page: dict[str, Any]) -> None:
    """A strip at the far end of the room was 1.4 s behind the curtain, between two beats, and looked late (the owner, 2026-12-28)."""
    even = page["flow"]["even"]
    assert even["along"] == pytest.approx([0, 2 / 6.4 * 0.5], abs=0.02)  # it begins at the curtain and flows along the strip
    assert even["across"][0] == pytest.approx(0.25, abs=0.02)  # half a beat later, not somewhere between
    assert even["across"][0] + 0.1 < even["across"][1] < 0.5  # and on along the hallway, before the next beat
    assert page["flow"]["slow"]["across"][0] == pytest.approx(0.3, abs=0.02), "a beat of 1.2 s is halved, so the light does not crawl"


def test_ideas_stay_within_what_a_light_can_give(page: dict[str, Any]) -> None:
    assert list(page["ideas"]) == ["spill", "round", "calm", "pulse", "wave"]  # the order in the panel; a room begins with the first one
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


def test_the_room_plays_the_light_that_was_made_for_a_song(page: dict[str, Any]) -> None:
    """2026-12-30: the tab showed the curtain's choreography with an idea of its own for the lamps, although a light was designed for the song."""
    songs = page["songs"]
    assert songs["songs"] == [
        ["a", [["The song's own", [["Designed for this song", True]]], ["Tide", []], ["Reef", [["Made for this choreography", False]]]]],
        ["b", [["Reef", []], ["Tide", []]]],  # what plays with the song comes first
    ]
    assert songs["file"] == songs["again"] == [7, 1, 8, 2, 9] and songs["pieces"] == 6
    asked = {"type": "curtain_studio/choreographies/lights", "song_key": "a"}
    assert songs["asked"] == [asked, {**asked, "universal_id": "reef"}]


def test_nobody_walks_through_a_wall_or_a_cupboard(walk: dict[str, Any]) -> None:
    assert walk["lost"] == 0 and walk["inside"] == 0
    # A wall takes away only the part of the step that goes into it. Before, the step was refused and one stuck to the wall.
    assert walk["slides"] == pytest.approx([3.87, 1.5, 2.1], abs=0.02)
    assert walk["stops"] == pytest.approx([3.87, 1.5, 1.5], abs=0.03)
    assert walk["stuck"] == pytest.approx([0.35, 1.5, 1.5]), "a view may begin close to a wall, and one can walk away from there"


def test_one_slides_along_a_wall_that_runs_askew(walk: dict[str, Any]) -> None:
    """The hallway has three of them. Along such a wall, neither the x nor the z of a step is free on its own."""
    assert walk["askewFits"]
    assert walk["askew"][0] < 1.6 and walk["askew"][2] > 1.7


def test_a_step_stays_level_wherever_the_head_looks(walk: dict[str, Any]) -> None:
    """On a touchpad, one drifted to the floor or the ceiling and got lost (the owner, 2026-12-28)."""
    assert walk["level"] == pytest.approx([0.894, 0, 0.447], abs=0.001)
    assert walk["right"] == pytest.approx([0, 0, 1])


def test_the_height_changes_between_the_floor_and_the_ceiling(walk: dict[str, Any]) -> None:
    assert walk["lift"] == [0, 0.5, 0]
    assert 2.3 < walk["top"][1] < 2.5 and 0 < walk["bottom"][1] < 0.2


def test_a_click_leads_to_the_floor_there_or_beside_the_furniture(walk: dict[str, Any]) -> None:
    assert walk["floor"] == pytest.approx([3.2, 2.7], abs=0.02)
    assert walk["stands"] == {"table": False, "carpet": True, "cupboard": False, "wall": False, "lamp": False}
    # On the side of the table from which somebody comes.
    assert walk["table"] == pytest.approx([1.35, 1.5], abs=0.05) and walk["nearTable"] == pytest.approx([1.35, 1.5], abs=0.05)
    # From above, the ceiling is not drawn, so a click goes through it.
    assert walk["above"] == pytest.approx([0.6, 1.5], abs=0.03) and walk["aboveSees"][1] == pytest.approx(0.45)


def test_two_fingers_do_one_thing_at_a_time(walk: dict[str, Any]) -> None:
    # Fingers that go away from you walk ahead, on a Mac and elsewhere.
    assert walk["mac"] == [{"walk": 0.05}] * 2 and walk["other"] == [{"walk": 0.05}]
    assert walk["turn"] == [{"turn": 12}] * 2, "whoever turns does not start to walk"
    assert walk["next"] == [{"turn": 12}, {"walk": 0.06}]
    assert walk["pinch"] == [{"zoom": -4}] and walk["tiny"] == [{}]


def test_the_camera_turns_the_shorter_way(walk: dict[str, Any]) -> None:
    assert walk["half"]["eye"] == [0.5, 1.5, 0.5] and walk["half"]["fov"] == 53
    assert walk["half"]["yaw"] == pytest.approx(3.1416, abs=0.001)  # from 3 to -3 through 3.14, not through 0
    assert walk["arrives"] == [1, 1.5, 0.8]


def test_the_plan_leads_to_the_place_that_was_clicked(walk: dict[str, Any]) -> None:
    assert walk["plan"]["back"] == pytest.approx([1.25, 2.5])
    assert walk["plan"]["things"] == 2, "the table and the cupboard; the carpet and the lamp would only hide the floor"
