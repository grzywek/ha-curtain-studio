#!/usr/bin/env python3
"""Show the moods in the room preview (tools/room-preview), as Curtain Studio itself plays them: this reads the finished files with its own code.

    PYTHONPATH=. .venv/bin/python tools/ambience/preview.py

It needs `tools/room-preview/local/lamps.json`: the list `lamps` that the websocket command `curtain_studio/lighting` gives. It writes the files into
`local/moods/` and puts them at the top of `local/songs.json`. Dusk and Dawn take two minutes there instead of half an hour.
"""

import json
import zlib
from datetime import UTC, datetime
from pathlib import Path

from custom_components.curtain_studio import ambience_light

LOCAL = Path(__file__).resolve().parents[1] / "room-preview" / "local"
SECONDS, FPS, RATE = 120, 15, 10


def file(magic: bytes, head: dict, body: bytes) -> bytes:
    packed = json.dumps(head).encode()
    return magic + b"\x01" + len(packed).to_bytes(4, "big") + packed + zlib.compress(body, 6)


def main() -> None:
    lamps = json.loads((LOCAL / "lamps.json").read_text())
    made, folder, listed = datetime.now(UTC).isoformat(timespec="seconds"), LOCAL / "moods", []
    folder.mkdir(exist_ok=True)
    for head in ambience_light.heads():
        mood = ambience_light.read(head["id"])
        quick = mood.seconds / SECONDS
        places = ambience_light.places(lamps, mood.cells)
        song = {"title": "Ambience", "artist": "without music", "duration": SECONDS, "uris": []}
        about = {"song": song, "made": made, "by": "tools/ambience", "designer": "", "idea": mood.about}
        pictures = b"".join(bytes(ambience_light.on_curtain(mood, n / FPS * quick, 1.0)) for n in range(SECONDS * FPS))
        (folder / f"{mood.id}.csch").write_bytes(file(b"CSCH", {**about, "pictures": SECONDS * FPS, "strongest": 20}, pictures))
        out: list[float] = []
        moments = bytearray()
        for n in range(SECONDS * RATE):
            for lamp in lamps:
                mood.light(n / RATE * quick, places[lamp["id"]], out)
                moments += bytes(round(255 * value**0.5) for value in out)
        lights = [{"id": lamp["id"], "kind": "strip" if "wled" in lamp else "spot", "cells": lamp["cells"]} for lamp in lamps]
        head_of_light = {**about, "choreography": made, "lights": lights, "modes": [{"id": m, "fps": RATE} for m in ("calm", "normal", "party")], "as_designed": True}
        (folder / f"{mood.id}.cslt").write_bytes(file(b"CSLT", head_of_light, bytes(moments) * 3))
        listed.append({"name": mood.name, "pictures": f"moods/{mood.id}.csch", "lights": [{"name": "Ambience", "file": f"moods/{mood.id}.cslt"}]})
    songs = LOCAL / "songs.json"
    others = [s for s in json.loads(songs.read_text()) if s["id"] != "ambience"] if songs.exists() else []
    songs.write_text(json.dumps([{"id": "ambience", "audio": None, "choreographies": listed}, *others], ensure_ascii=False, indent=1))
    print(f"{len(listed)} moods are at the top of {songs}")


if __name__ == "__main__":
    main()
