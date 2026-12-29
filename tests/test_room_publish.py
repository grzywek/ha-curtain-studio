"""The room preview for friends (tools/room-preview/publish.mjs): a folder that anybody can download and only the password opens."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def made() -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed, so the script cannot run.")
    done = subprocess.run([node, str(HERE / "frontend" / "room_publish.mjs")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_folder_has_everything_that_the_page_loads(made: dict[str, Any]) -> None:
    code = [f"js/{name}.js" for name in ("locked", "room_dark", "room_gl", "room_light", "room_scene", "room_songs", "room_view", "room_walk", "visit")]
    assert made["files"] == [*(f"data/{n}.bin" for n in range(1, 7)), "data/lock.json", "data/room.bin", "index.html", *code]
    assert made["missing"] == [] and made["used"] >= 4


def test_nothing_about_the_room_or_the_songs_can_be_read(made: dict[str, Any]) -> None:
    assert made["leaks"] == [] and made["titleLeaks"] == []


def test_the_password_opens_the_files(made: dict[str, Any]) -> None:
    assert made["room"] == "Secret room" and made["sound"] == "sound"
    assert [(s["id"], s["title"], "audio" in s) for s in made["songs"]] == [("song1", "Secret song", False), ("song2", "Secret song", True)]


def test_the_light_of_a_song_goes_along(made: dict[str, Any]) -> None:
    assert made["light"] == "CSLT"
    first, second = made["songs"]
    assert [(c["name"], c["lights"]) for c in first["choreographies"]] == [("", [])]
    assert [(c["name"], [(light["name"], light["designed"]) for light in c["lights"]]) for c in second["choreographies"]] == [("Secret own", [("Designed", True), ("Automatic", False)]), ("Tide", [])]
    assert second["rate"] == 1.01 and second["offset"] == -2 and "a.csch is not a choreography file" in made["mistaken"]


def test_nothing_else_opens_them(made: dict[str, Any]) -> None:
    assert made["wrong"] == "refused"
    assert "is damaged or belongs to another upload" in made["swapped"] and "is damaged or belongs to another upload" in made["changed"]


def test_a_new_password_replaces_the_old_one(made: dict[str, Any]) -> None:
    assert made["old"] == "refused"
    assert made["again"] == ["data/lock.json", "data/room.bin"], "files of the last time would open only with the last password"


def test_a_short_password_is_refused_before_anything_is_written(made: dict[str, Any]) -> None:
    assert "needs at least 5 characters" in made["short"] and made["nothing"]
    assert made["made"] == [True, True]


def test_a_folder_with_other_files_is_left_alone(made: dict[str, Any]) -> None:
    assert "contains other files" in made["foreign"] and made["kept"] == "mine"


def test_a_missing_file_is_named(made: dict[str, Any]) -> None:
    assert "songs.json names files that are not there" in made["lost"] and "songs/gone.csch" in made["lost"]


def test_the_code_can_be_renewed_without_the_password(made: dict[str, Any]) -> None:
    renewed = made["renewed"]
    assert "There is no page" in renewed.pop("empty")
    assert renewed == {"code": True, "number": True, "same": True, "files": True, "opens": True}
