"""The parts of the page Custom (docs/adr/016): tests/frontend/songs.mjs says what the page makes of the list of songs."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture(scope="module")
def page() -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed, so the page's code cannot run.")
    done = subprocess.run([node, str(Path(__file__).parent / "frontend" / "songs.mjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_every_song_is_in_the_part_that_its_owner_looks_for(page: dict[str, Any]) -> None:
    """Order (owner, 2027-01-01): 208 songs were in one list, and the two that were being made could hardly be found in it."""
    parts = page["parts"]
    assert parts["doing"] == [["Being designed", ["Once more"]], ["Waiting for the worker", ["Queued"]], ["Play once in full, to be recorded", ["Silent"]]]
    assert parts["done"] == ["Ready", "Once more", "Older"]  # a song that gets another choreography has one until then
    assert parts["failed"] == ["Without words"]


def test_the_playlist_keeps_its_order_and_names_each_song_once(page: dict[str, Any]) -> None:
    assert page["parts"]["list"] == ["New", "Silent", "Ready", "Gone"]
    assert page["parts"]["unknown"] == {"title": "New", "artist": "Somebody", "key": None}
    assert page["without"] == [None, None, {"doing": [], "done": [], "failed": [], "list": []}]  # no playlist is not an empty one


def test_a_model_has_one_name_whatever_its_effort_and_brief(page: dict[str, Any]) -> None:
    assert page["names"] == ["Maker Opal 5.6", "GPT 6.3 Star", "Maker Pearl 5 20270101", "Automatic", "", ""]
    assert page["models"] == [["Maker Opal 5.6", 2], ["Other 6.3 Star", 1]]


def test_a_song_with_two_choreographies_of_its_own_offers_both(page: dict[str, Any]) -> None:
    """docs/adr/048. With one, the page looks as it always did."""
    assert page["several"]["choices"] == [
        ["", "Automatic"], ["own", "Own: Maker Opal 5.6, …"], ["own-20261230120000", "Own: Other 6.3 Star, …"], ["tide", "Tide"], ["scene", "Scene"]]
    assert page["several"]["previews"] == ["own", "own-20261230120000", "tide"] and page["several"]["one"] == "The song's own"
    assert page["several"]["models"] == [["Maker Opal 5.6", 2], ["Other 6.3 Star", 1]]  # found under each of its models
    first, second = page["sameDay"]
    assert first != second and first.startswith("Own: Maker Opal 5.6, ")
