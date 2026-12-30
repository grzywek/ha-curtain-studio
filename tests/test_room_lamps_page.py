"""The list under the 3D room that connects its lamps (docs/adr/033): tests/frontend/room_lamps.mjs says what the page makes of a room file, and lamps.py takes it."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from custom_components.curtain_studio import lamps, room_lamps

HERE = Path(__file__).parent


def refusal(*wrong: dict[str, Any]) -> str:
    with pytest.raises(ValueError) as err:
        lamps.check(list(wrong))
    return str(err.value)


@pytest.fixture(scope="module")
def page() -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed, so the page's code cannot run.")
    good = {"id": "a", "light": "light.a"}
    messages = [
        refusal(good, {"id": "b", "wled": {"host": "http://192.0.2.1", "pixels": 10}}),
        refusal(good, {"id": "b", "wled": {"host": "192.0.2.1", "pixels": None}}),
        refusal({**good, "offset_ms": 1.5}),
        refusal(good, {"id": "b", "light": "light.a"}),
    ]
    done = subprocess.run([node, str(HERE / "frontend" / "room_lamps.mjs")], input=json.dumps({"messages": messages}), capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_strip_has_as_many_cells_as_the_worker_counts(page: dict[str, Any]) -> None:
    """One every 7 cm. The worker counts with Python's round(), which takes the even number halfway between two; JavaScript takes the higher one."""
    assert page["cells"] == [round(5.2 * 14), round(0.75 * 14), round(1.25 * 14), round(1.75 * 14), 1, 30, 1]
    assert page["cells"][1:4] == [10, 18, 24]


def test_the_place_of_a_lamp_is_the_worker_s(page: dict[str, Any]) -> None:
    """As `Room.far` in the worker's choreography/lamps.py: straight out of the curtain, then sideways past its edge, which is 1 m from its middle."""
    first, last = 5.2 * 0.5 / 73, 5.2 * 72.5 / 73  # the middles of the first and the last of 73 cells; the curtain's middle is at 2
    way = [math.hypot(3, 2 - first - 1), math.hypot(3, last - 2 - 1)]
    assert page["where"]["across"]["way"] == pytest.approx(way, abs=0.0006) and page["where"]["across"]["side"] == [0, 1]
    assert page["where"]["back"] == {"way": page["where"]["across"]["way"][::-1], "side": [1, 0]}
    assert page["where"]["spot"] == page["where"]["turned"] == {"way": [2, 2], "side": [0.2, 0.2]}
    assert page["where"]["alone"] == {"way": [0, 0], "side": [0.5, 0.5]}


def test_the_list_comes_from_the_room(page: dict[str, Any]) -> None:
    assert page["part"] == ["across", "spot", "plain"]
    assert page["fresh"] == [["across", "Across the room", "none", "", 364], ["spot", "Lamp", "light", "light.lamp", 1], ["plain", "plain", "none", "", 1]]


def test_curtain_studio_takes_what_the_page_sends(page: dict[str, Any]) -> None:
    strip, spot = lamps.check(page["lamps"])
    assert strip["wled"] == {"host": "wled-room.local", "port": 8080, "first": 10, "pixels": 364, "reversed": True}
    assert (strip["cells"], strip["strength"], strip["party"], strip["offset_ms"], strip["enabled"]) == (73, 0.2, 0.9, 40, True)
    assert (spot["light"], spot["strength"], spot["party"], spot["enabled"]) == ("light.new", lamps.STRENGTH, None, False)
    assert strip["way"] == page["where"]["across"]["way"] and spot["side"] == [0.2, 0.2]
    assert strip["television"] and not spot["television"]


def test_the_room_learns_the_lamp_that_was_chosen(page: dict[str, Any]) -> None:
    assert page["entities"] == [{"id": "spot", "entity": "light.new"}]


def test_saved_lamps_are_not_shown_as_changed(page: dict[str, Any]) -> None:
    same, budgets, how, address = page["again"]
    assert same and budgets == [4, 4] and how == ["wled", "light", "none"] and address == "wled-room.local:8080"
    assert not page["brighter"], "another brightness in the room has to be saved for the real lamps too"


def test_a_lamp_that_is_taken_off_stays_off(page: dict[str, Any]) -> None:
    sent, entities, edited, untouched = page["off"]
    assert sent == [] and entities == [{"id": "spot", "entity": None}]
    assert edited == ["none"] * 3 and untouched == ["wled", "light", "none"]


def test_a_refusal_names_the_lamp(page: dict[str, Any]) -> None:
    address, pixels, delay, twice = page["named"]
    assert address.startswith("The lamps cannot be saved: Second, address: ") and pixels.startswith("The lamps cannot be saved: Second, pixel count: a whole number")
    assert delay.startswith("The lamps cannot be saved: First, delay: ") and twice == "The lamps cannot be saved: two lamps use the same light."
    assert page["missing"] == ["Across the room: choose its Home Assistant light.", "Across the room: enter its WLED address.", ""]


def test_every_state_has_words(page: dict[str, Any]) -> None:
    assert [s["text"] for s in page["states"]] == ["Not connected", "Ready", "Switched off", "Something is wrong.", "This lamp cannot be dimmed.", "new"]
    assert [s["bad"] for s in page["states"]] == [False, False, False, False, True, False]
    code = (HERE.parent / "custom_components/curtain_studio/frontend/room_lamps.js").read_text(encoding="utf-8")
    for state in (lamps.IDLE, lamps.PLAYING, lamps.NOT_REACHED, lamps.TAKEN, lamps.FAILED, "off"):
        assert f"{state}: " in code.split("const STATES")[1].split("};")[0], state
    assert '"off" if source is None' in Path(room_lamps.__file__).read_text(encoding="utf-8")


def test_only_lights_that_can_be_dimmed_are_offered(page: dict[str, Any]) -> None:
    assert page["dimmable"] == ["light.a", "light.c"]
