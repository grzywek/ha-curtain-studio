#!/usr/bin/env python3
"""Build the page on which the owner compares ways to move in time with a song: the song's sound beside a drawn curtain.

    PYTHONPATH=. .venv/bin/python tools/beat_preview/build.py songs.json preview.html

`songs.json` is a list of {"file", "beats", "title", "artist", "from", "to"}: a recording with its cover inside, a JSON file
with {"runs": [{"beats": [seconds], "bars": [indexes of beats]}]} as Wokal's song-metronome finds them, and the seconds of the
passage. The page holds the sound and the covers of the owner's own files, so it stays out of git, like `songs.json`:
`tools/beat_preview/local/` is ignored.

The pictures come from the integration's own `Ground` through moves.py. Needs ffmpeg.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import moves  # noqa: E402
import try_on_curtain  # noqa: E402

from custom_components.curtain_studio.color import byte_to_rgb  # noqa: E402
from custom_components.curtain_studio.const import OFF  # noqa: E402
from custom_components.curtain_studio.ground import Ground  # noqa: E402

STYLES = ("today", "steps", "waves", "sparks")


def _ffmpeg(*args: str) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", *args], check=True, capture_output=True).stdout


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def song(entry: dict[str, Any], tmp: Path) -> dict[str, Any]:
    start, end = float(entry["from"]), float(entry["to"])
    cover, sound = tmp / "cover.png", tmp / "sound.m4a"
    _ffmpeg("-y", "-i", entry["file"], "-map", "0:v:0", "-frames:v", "1", str(cover))
    _ffmpeg("-y", "-ss", str(start), "-t", str(end - start), "-i", entry["file"], "-map", "0:a:0", "-ac", "2", "-c:a", "aac",
            "-b:a", "96k", "-movflags", "+faststart", str(sound))
    small = _ffmpeg("-i", str(cover), "-vf", "scale=240:240", "-q:v", "4", "-f", "mjpeg", "-")
    ground = Ground.from_dict(try_on_curtain.ground(cover))
    rhythm = moves.Rhythm(json.loads(Path(entry["beats"]).read_text())["runs"])
    styles = moves.Moves(ground, rhythm)
    ones = {run["beats"][i] for run in json.loads(Path(entry["beats"]).read_text())["runs"] for i in run["bars"]}
    pictures = {}
    for name in STYLES:
        shown = list(moves.today(ground, rhythm, start, end) if name == "today" else moves.play(getattr(styles, name), rhythm, start, end))
        pictures[name] = {
            "times": [round(t - start, 3) for t, _frame, _late in shown],
            "frames": _b64(gzip.compress(b"".join(bytes(frame) for _t, frame, _late in shown), 9, mtime=0)),
        }
    return {
        "title": entry["title"],
        "artist": entry["artist"],
        "seconds": end - start,
        "cover": "data:image/jpeg;base64," + _b64(small),
        "sound": "data:audio/mp4;base64," + _b64(sound.read_bytes()),
        "beats": [[round(t - start, 3), int(t in ones)] for t in rhythm.beats if start <= t < end],
        "styles": pictures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("songs", type=Path)
    parser.add_argument("page", type=Path)
    args = parser.parse_args()
    songs = []
    for entry in json.loads(args.songs.read_text()):
        with tempfile.TemporaryDirectory(prefix="beat-preview-") as tmp:
            songs.append(song(entry, Path(tmp)))
    data = {"off": OFF, "palette": [byte_to_rgb(b) if b != OFF else [0, 0, 0] for b in range(256)], "songs": songs}
    page = (HERE / "page.html").read_text().replace("/*DATA*/null", json.dumps(data, ensure_ascii=False))
    args.page.write_text(page)
    print(f"{args.page}: {len(songs)} songs, {args.page.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
