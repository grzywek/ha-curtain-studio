"""The room preview's small server (tools/room-preview/serve.py): which songs it lists, and that it gives out only the files that songs.json names."""

from __future__ import annotations

import importlib.util
import json
import struct
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_spec = importlib.util.spec_from_file_location("room_serve", Path(__file__).parent.parent / "tools" / "room-preview" / "serve.py")


@pytest.fixture
def serve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    assert _spec and _spec.loader
    module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(module)
    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setattr(module, "LOCAL", local)
    return module


def headed(magic: bytes, head: dict[str, Any]) -> bytes:
    text = json.dumps(head).encode()
    return magic + b"\x01" + struct.pack(">I", len(text)) + text + b"the rest"


@pytest.fixture
def songs(serve: ModuleType, tmp_path: Path) -> Path:
    """Two songs, whose files are outside the server's folder, as the owner's are."""
    away = tmp_path / "elsewhere"
    away.mkdir()
    for name in ("own", "tide"):
        (away / f"{name}.csch").write_bytes(headed(b"CSCH", {"song": {"title": f"Paper Boats ({name})", "artist": "The Invented", "duration": 61.5}}))
    (away / "own.cslt").write_bytes(headed(b"CSLT", {"designer": "a-model, medium, brief 1"}))
    (away / "made.cslt").write_bytes(headed(b"CSLT", {"designer": "automatic"}))
    (away / "own.flac").write_bytes(b"sound")
    (away / "private.txt").write_text("private")
    (serve.LOCAL / "songs.json").write_text(json.dumps([
        {"id": "boats", "audio": str(away / "own.flac"), "rate": 1.01, "offset": -2.5, "choreographies": [
            {"name": "Own", "pictures": str(away / "own.csch"), "lights": [{"name": "Designed", "file": str(away / "own.cslt")}, {"name": "Lost", "file": "gone.cslt"}, {"name": "Automatic", "file": str(away / "made.cslt")}]},
            {"name": "Tide", "pictures": str(away / "tide.csch")}, {"name": "Gone", "pictures": "gone.csch"}]},
        {"id": "short", "pictures": str(away / "tide.csch"), "audio": None},
        {"id": "gone", "pictures": "gone.csch"},
    ]))
    return away


@pytest.fixture
def ask(serve: ModuleType, songs: Path, socket_enabled: None) -> Iterator[Any]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path: str) -> bytes | int:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{path}", timeout=5) as answer:
                return answer.read()
        except urllib.error.HTTPError as err:
            return err.code

    yield get
    server.shutdown()
    server.server_close()


def test_the_list_says_what_each_song_has(serve: ModuleType, songs: Path, capsys: pytest.CaptureFixture[str]) -> None:
    boats, short = serve.listing()
    assert boats["title"] == "Paper Boats (own)" and boats["sound"] and (boats["rate"], boats["offset"]) == (1.01, -2.5)
    assert [(c["name"], [(light["name"], light["designed"]) for light in c["lights"]]) for c in boats["choreographies"]] == [("Own", [("Designed", True), ("Automatic", False)]), ("Tide", [])]
    assert not short["sound"] and (short["rate"], short["offset"]) == (1, 0) and len(short["choreographies"]) == 1
    said = capsys.readouterr().out
    assert "gone.cslt" in said and "gone.csch" in said


def test_the_addresses_in_the_list_lead_to_the_files(ask: Any) -> None:
    boats, short = json.loads(ask("/songs"))
    own, tide = boats["choreographies"]
    assert ask(own["pictures"]).startswith(b"CSCH") and b"(own)" in ask(own["pictures"]) and b"(tide)" in ask(tide["pictures"])
    assert b"a-model" in ask(own["lights"][0]["file"]) and b"automatic" in ask(own["lights"][1]["file"]), "a missing file must not move the others"
    assert ask("/songs/boats/audio") == b"sound" and b"(tide)" in ask(short["choreographies"][0]["pictures"])


def test_nothing_else_is_given_out(ask: Any, songs: Path) -> None:
    for path in ("/songs.json", "/songs/boats/9/pictures", "/songs/boats/0/lights/9", "/songs/boats/0/lights/1", "/songs/other/0/pictures", "/songs/short/audio", "/songs/../songs.json", f"/{songs}/private.txt",
                 "/songs/boats/0/../../../private.txt", "/frontend/../room.py", "/songs/boats/0/lights/private.txt"):
        assert ask(path) == 404, path


@pytest.mark.parametrize("wrong", [{"rate": 0}, {"rate": "1"}, {"offset": True}, {"offset": None}])
def test_a_wrong_number_is_named(serve: ModuleType, songs: Path, wrong: dict[str, Any]) -> None:
    (serve.LOCAL / "songs.json").write_text(json.dumps([{"id": "boats", "pictures": str(songs / "own.csch"), **wrong}]))
    with pytest.raises(ValueError, match="songs.json, boats"):
        serve.songs()
