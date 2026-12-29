"""The room preview on this computer: a room in 3D whose lights play ideas in time with real songs (docs/adr/029).

    python3 tools/room-preview/serve.py            then open http://127.0.0.1:8782/

It serves the panel's own files, so what is seen here is what the panel shows. The owner's own files are in `local/`, which git ignores:

- `room.json` (or the only other room file there): his room. Without one, the panel's invented room is shown.
- `songs.json`: `[{"id", "pictures", "audio"}]`, with paths of choreography files (docs/choreography-format.md) and recordings, seen from
  `local/`. The page lists them in this order. Without `audio`, the song plays without sound. `lights` adds light made for the room
  (docs/lights-format.md), `choreographies` takes the place of `pictures` in a song that has several, and `offset` and `rate` are for a recording
  that runs differently from the choreography. README.md has an example.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCAL = HERE / "local"
FRONTEND = HERE.parent.parent / "custom_components" / "curtain_studio" / "frontend"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json", ".csch": "application/octet-stream",
         ".flac": "audio/flac", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".ogg": "audio/ogg"}


def room_file() -> Path | None:
    """The owner's room. Without one, the page shows the panel's invented room."""
    own = [p for p in sorted(LOCAL.glob("*.json")) if p.name != "songs.json"]
    chosen = LOCAL / "room.json"
    if chosen in own:
        return chosen
    if len(own) > 1:
        raise SystemExit(f"Several room files in {LOCAL}: name the one to use room.json.")
    return own[0] if own else None


def songs() -> dict[str, dict]:
    """The songs of songs.json by their ids, with every choreography and its light as {"name", "pictures", "lights"}."""
    listed = LOCAL / "songs.json"
    if not listed.exists():
        return {}
    found = {}
    for s in json.loads(listed.read_text(encoding="utf-8")):
        rate, offset = s.get("rate", 1), s.get("offset", 0)
        if not (is_number(rate) and rate > 0 and is_number(offset)):
            raise ValueError(f"songs.json, {s['id']}: “rate” must be a number above 0 and “offset” a number of seconds.")
        versions = s.get("choreographies") or [{"name": "", "pictures": s["pictures"], "lights": s.get("lights")}]
        found[s["id"]] = {
            "audio": LOCAL / s["audio"] if s.get("audio") else None, "rate": rate, "offset": offset,
            "choreographies": [{"name": v["name"], "pictures": LOCAL / v["pictures"], "lights": [{"name": light["name"], "file": LOCAL / light["file"]} for light in v.get("lights") or []]} for v in versions],
        }
    return found


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def header(path: Path, magic: bytes) -> dict:
    """The header of a choreography or lights file, without what follows it."""
    with path.open("rb") as f:
        start = f.read(9)
        if start[:4] != magic:
            raise ValueError(f"{path} is not a {'choreography' if magic == b'CSCH' else 'lights'} file")
        return json.loads(f.read(struct.unpack(">I", start[5:9])[0]))


def listing() -> list[dict]:
    """What the page shows of the songs, and where it finds their files. What is not there is left out and named in the terminal."""
    shown, missing = [], []
    for key, song in songs().items():
        if song["audio"] and not song["audio"].exists():
            missing.append(str(song["audio"]))
        versions = []
        for n, version in enumerate(song["choreographies"]):
            if not version["pictures"].exists():
                missing.append(str(version["pictures"]))
                continue
            lights = []
            for k, light in enumerate(version["lights"]):
                if light["file"].exists():
                    lights.append({"name": light["name"], "designed": header(light["file"], b"CSLT").get("designer") != "automatic", "file": f"/songs/{key}/{n}/lights/{k}"})
                else:
                    missing.append(str(light["file"]))
            versions.append({"name": version["name"], "pictures": f"/songs/{key}/{n}/pictures", "lights": lights, "song": header(version["pictures"], b"CSCH")["song"]})
        if versions:
            about = versions[0]["song"]
            shown.append({"id": key, "title": about["title"], "artist": about["artist"], "duration": about["duration"], "sound": bool(song["audio"] and song["audio"].exists()),
                          "rate": song["rate"], "offset": song["offset"], "choreographies": [{k: v for k, v in version.items() if k != "song"} for version in versions]})
    if missing:
        print("Left out, because they are not there:", *missing, sep="\n  ", flush=True)
    return shown


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            self._file(HERE / "index.html")
        elif path == "/room.json":
            self._file(room_file())
        elif path == "/songs":
            self._send(json.dumps(listing()).encode(), "application/json")
        elif match := re.fullmatch(r"/songs/([\w-]+)/(audio|(\d+)/(?:pictures|lights/(\d+)))", path):
            self._file(self._named(*match.groups()))
        elif match := re.fullmatch(r"/frontend/([\w-]+\.js)", path):
            self._file(FRONTEND / match[1])
        else:
            self.send_error(404)

    def _named(self, key: str, what: str, version: str | None, light: str | None) -> Path | None:
        """The file that songs.json names there."""
        song = songs().get(key)
        if song is None or what == "audio":
            return song and song["audio"]
        if int(version) >= len(song["choreographies"]):
            return None
        chosen = song["choreographies"][int(version)]
        if light is None:
            return chosen["pictures"]
        return chosen["lights"][int(light)]["file"] if int(light) < len(chosen["lights"]) else None

    def _send(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path | None) -> None:
        """A file, or the part of it that the browser's player asks for."""
        if path is None or not path.is_file():
            self.send_error(404)
            return
        size = path.stat().st_size
        first, last = 0, size - 1
        if asked := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")):
            first, last = int(asked[1]), min(last, int(asked[2] or last))
            if first > last:
                self.send_error(416)
                return
        self.send_response(206 if asked else 200)
        self.send_header("Content-Type", TYPES.get(path.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(last - first + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if asked:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.end_headers()
        with path.open("rb") as f:
            f.seek(first)
            left = last - first + 1
            while left > 0 and (piece := f.read(min(left, 1 << 18))):
                try:
                    self.wfile.write(piece)
                except (BrokenPipeError, ConnectionResetError):
                    return  # the player has enough, or jumped in the song
                left -= len(piece)

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8782)
    port = parser.parse_args().port
    own = room_file()
    print(f"{own.name if own else 'The example room'}, {len(songs())} songs: http://127.0.0.1:{port}/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
