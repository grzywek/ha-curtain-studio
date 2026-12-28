"""The room preview on this computer: a room in 3D whose lights play ideas in time with real songs (docs/adr/029).

    python3 tools/room-preview/serve.py            then open http://127.0.0.1:8782/

It serves the panel's own files, so what is seen here is what the panel shows. The owner's own files are in `local/`, which git ignores:

- `room.json` (or the only other room file there): his room. Without one, the panel's invented room is shown.
- `songs.json`: `[{"id", "pictures", "audio"}]`, with paths of choreography files (docs/choreography-format.md) and recordings, seen from
  `local/`. The page lists them in this order. Without `audio`, the song plays without sound.
"""

from __future__ import annotations

import argparse
import json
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


def songs() -> dict[str, dict[str, Path | None]]:
    listed = LOCAL / "songs.json"
    if not listed.exists():
        return {}
    return {s["id"]: {"pictures": LOCAL / s["pictures"], "audio": LOCAL / s["audio"] if s.get("audio") else None} for s in json.loads(listed.read_text(encoding="utf-8"))}


def heading(path: Path) -> dict:
    """The song that a choreography file names, without its pictures."""
    with path.open("rb") as f:
        start = f.read(9)
        if start[:4] != b"CSCH":
            raise ValueError(f"{path} is not a choreography file")
        return json.loads(f.read(struct.unpack(">I", start[5:9])[0]))["song"]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            self._file(HERE / "index.html")
        elif path == "/room.json":
            own = room_file()
            self._file(own) if own else self.send_error(404)
        elif path == "/songs":
            found, missing = [], []
            for key, s in songs().items():
                (found if s["pictures"].exists() and (s["audio"] is None or s["audio"].exists()) else missing).append(key)
            if missing:
                print("Left out, because their files are not there:", ", ".join(missing))
            listed = []
            for key in found:
                song, h = songs()[key], heading(songs()[key]["pictures"])
                listed.append({"id": key, "title": h["title"], "artist": h["artist"], "duration": h["duration"], "sound": song["audio"] is not None})
            self._send(json.dumps(listed).encode(), "application/json")
        elif match := re.fullmatch(r"/songs/([\w-]+)/(pictures|audio)", path):
            song = songs().get(match[1])
            self._file(song[match[2]]) if song and song[match[2]] else self.send_error(404)
        elif match := re.fullmatch(r"/frontend/([\w-]+\.js)", path):
            self._file(FRONTEND / match[1])
        else:
            self.send_error(404)

    def _send(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path) -> None:
        """A file, or the part of it that the browser's player asks for."""
        if not path.is_file():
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
