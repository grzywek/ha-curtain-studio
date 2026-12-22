#!/usr/bin/env python3
"""Play a song on this Mac and show its colours on the real curtain, as a singing app will (docs/adr/010).

    python3 tools/try_on_curtain.py --home http://homeassistant.local:8123 "Song.flac"

Home Assistant needs Curtain Studio 2.11.0 or later. The script asks for the key from Curtain Studio's
Settings → Wokal and stores it nowhere. The song plays through `afplay`; Ctrl-C ends it early. The colours come
from the cover inside the file, from `--picture`, or are gold and blue without either. Pulses follow the loud
moments, by the rule Wokal will use (its change curtain-colours, decision 6).

Needs ffmpeg and ffprobe; everything else is Python's own.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

API = "/api/curtain_studio/backdrop/v1"
WIDTH, HEIGHT = 64, 36  # the picture Wokal will send
GOLD, BLUE = (196, 146, 54), (38, 62, 140)
RATE = 8000  # samples a second are plenty for loudness
STEP_S = 0.1
AROUND = 15  # steps on each side of a rise that it is compared with: 1.5 s
STRONG = 0.3  # the share of the loud moments marked as strong
REPORT_S = 5.0
STATES = {
    "showing": "The colours are on the curtain.",
    "taken": "Something else took over the curtain.",
    "failed": "Bluetooth failed. Curtain Studio keeps trying.",
    "no_curtain": "The chosen curtain isn't available.",
}


class Trouble(Exception):
    """Something the owner can act on; the message says what."""


class Studio:
    """Curtain Studio's backdrop API."""

    def __init__(self, home: str, key: str) -> None:
        self.home = home.rstrip("/")
        self.key = key

    def call(self, method: str, path: str = "", body: Any = None) -> dict[str, Any]:
        request = urllib.request.Request(
            self.home + API + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310 - the owner's own address
                return json.load(answer)
        except urllib.error.HTTPError as err:
            if err.code == 401:
                raise Trouble("Curtain Studio refused the key. Copy it again from Settings → Wokal.") from err
            if err.code == 404:
                raise Trouble("Home Assistant responds, but it isn't running Curtain Studio 2.11.0 or later. Update it in "
                              "HACS, then restart Home Assistant.") from err
            raise Trouble(f"Curtain Studio answered {err.code}: {err.read().decode(errors='replace')[:300]}") from err
        except (urllib.error.URLError, TimeoutError, ValueError) as err:
            raise Trouble(f"No answer from {self.home}: {getattr(err, 'reason', err)}. Check the address.") from err


def loud_moments(loudness: list[float]) -> dict[str, Any] | None:
    """The rises in loudness (one value per STEP_S) that stand out from the three seconds around them."""
    rises = [0.0, *(max(0.0, b - a) for a, b in zip(loudness, loudness[1:], strict=False))]
    found = []
    for i, rise in enumerate(rises):
        near = rises[max(0, i - AROUND) : i + AROUND + 1]
        if rise > 0 and rise >= max(rises[max(0, i - 1) : i + 2]) and rise > statistics.median(near) + statistics.pstdev(near):
            found.append((round(i * STEP_S, 2), rise))
    if not found:
        return None
    least = sorted(rise for _t, rise in found)[int(len(found) * (1 - STRONG))]
    return {"source": "onsets", "times": [t for t, _rise in found], "strong": [t for t, rise in found if rise >= least]}


def _run(*command: str) -> bytes:
    try:
        return subprocess.run(command, capture_output=True, check=True).stdout
    except FileNotFoundError as err:
        raise Trouble(f"{command[0]} is missing. Install it with: brew install ffmpeg") from err
    except subprocess.CalledProcessError as err:
        raise Trouble(f"{command[0]} cannot read the file: {err.stderr.decode(errors='replace').strip()[-300:]}") from err


def loudness(path: Path) -> list[float]:
    samples = array("h", _run("ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"))
    if sys.byteorder == "big":
        samples.byteswap()
    size = int(RATE * STEP_S)
    return [(sum(v * v for v in samples[i : i + size]) / size) ** 0.5 for i in range(0, len(samples) - size + 1, size)]


def read_song(path: Path) -> tuple[dict[str, Any], bool]:
    """The song's title, artist and length, and whether the file carries a cover."""
    info = json.loads(_run("ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)))
    tags = {k.lower(): v for k, v in info["format"].get("tags", {}).items()}
    song = {"title": (tags.get("title") or path.stem)[:200], "artist": tags.get("artist", "")[:200], "duration": float(info["format"]["duration"])}
    return song, any(s["codec_type"] == "video" for s in info["streams"])


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _coded(v: float) -> float:
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _light(c: list[float]) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def projector_colours(blurred: bytes) -> bytes:
    """A blurred cover in the colours of Wokal's projector page: its rule, `CoverColours.ground`, number for number."""
    linear = [_linear(v / 255) for v in range(256)]
    cells = [[linear[v] for v in blurred[i : i + 3]] for i in range(0, len(blurred), 3)]
    brightest = max(map(_light, cells))
    out = bytearray()
    for cell in cells:
        own = _light(cell)
        if own <= 0:
            out += bytes(3)
            continue
        # Stronger, but only until the weakest of the three is out: past that a gold would turn to orange.
        much = max(1.0, min(1.9, own / max(own - min(cell), 0.0001)))
        strong = [min(1.0, max(0.0, own + much * (v - own))) for v in cell]
        scale = 0.052 * (own / max(brightest, 0.02)) ** 0.45 / max(_light(strong), 0.0001)
        out += bytes(round(255 * _coded(min(1.0, max(0.0, v * scale)))) for v in strong)
    return bytes(out)


def ground(picture: Path | None) -> dict[str, Any]:
    """The background Wokal draws from the picture; gold and blue without one."""
    if picture is None:
        rgb = bytes(
            round(g + (b - g) * (x / (WIDTH - 1) + y / (HEIGHT - 1)) / 2) for y in range(HEIGHT) for x in range(WIDTH) for g, b in zip(GOLD, BLUE, strict=True)
        )
    else:
        look = f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase:flags=area,crop={WIDTH}:{HEIGHT},gblur=sigma={WIDTH * 0.05}:steps=3"
        rgb = projector_colours(
            _run("ffmpeg", "-v", "error", "-i", str(picture), "-map", "0:v:0", "-frames:v", "1", "-vf", look, "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        )
    return {"width": WIDTH, "height": HEIGHT, "rgb": base64.b64encode(rgb).decode()}


def choose(curtains: list[dict[str, Any]], name: str | None) -> list[dict[str, Any]]:
    chosen = [c for c in curtains if name is None or name.casefold() in (c["name"].casefold(), c["id"].casefold())]
    if not chosen:
        raise Trouble(f"No such curtain. Available curtains: {', '.join(c['name'] for c in curtains) or 'none'}.")
    return chosen


def perform(studio: Studio, song: dict[str, Any], play: Callable[[], Callable[[], bool]], say: Callable[[str], None] = print,
            clock: Callable[[], float] = time.monotonic, wait: Callable[[float], None] = time.sleep) -> None:
    """Show `song` while it plays. `play` starts the sound and returns whether it still goes on."""
    session = song["session"]
    last = ""

    def tell(report: dict[str, Any]) -> None:
        nonlocal last
        line = " ".join(filter(None, [STATES.get(report["state"], report["state"]), report.get("detail", "")]))
        if line != last:
            say(line)
        last = line

    tell(studio.call("PUT", "/song", song))
    try:
        playing = play()
        started = clock()
        while playing():
            tell(studio.call("POST", "/position", {"session": session, "position": round(clock() - started, 3), "playing": True}))
            until = clock() + REPORT_S
            while playing() and clock() < until:
                wait(0.1)
    finally:
        studio.call("POST", "/end", {"session": session})


def main() -> int:
    parser = argparse.ArgumentParser(description="Play a song and show its colours on the curtain.")
    parser.add_argument("song", type=Path, help="an audio file on this Mac")
    parser.add_argument("--home", required=True, help="Home Assistant's address, as in Settings → Wokal")
    parser.add_argument("--curtain", help="the curtain's name; every curtain without it")
    parser.add_argument("--picture", type=Path, help="a cover, if the file has none")
    parser.add_argument("--seconds", type=float, help="stop after this many seconds")
    args = parser.parse_args()
    sound: subprocess.Popen[bytes] | None = None
    try:
        if not args.song.is_file():
            raise Trouble(f"File not found: {args.song}")
        print("Reading the song…")
        info, has_cover = read_song(args.song)
        picture = args.picture or (args.song if has_cover else None)
        moments = loud_moments(loudness(args.song))
        body = {"song": info, "ground": ground(picture), "beats": moments}
        studio = Studio(args.home, os.environ.get("CURTAIN_STUDIO_KEY") or getpass.getpass("Paste the key from Settings → Wokal → Show: ").strip())
        home = studio.call("GET")
        chosen = choose(home["curtains"], args.curtain)
        print(f"Connected to {home['home']} (Curtain Studio {home['version']}). Curtains: {', '.join(c['name'] for c in chosen)}.")
        for curtain in chosen:
            if not curtain["pulses"]:
                print(f"{curtain['name']} won't pulse. Run its Brightness test in Curtain Studio's Settings.")
        print(f"{info['title']}: colours from {picture.name if picture else 'the default gold and blue'}, {len(moments['times']) if moments else 0} loud moments.")
        body.update(session=uuid.uuid4().hex, app="try_on_curtain", curtains=[c["id"] for c in chosen], position=0.0, playing=False)

        def play() -> Callable[[], bool]:
            nonlocal sound
            limit = ["-t", str(args.seconds)] if args.seconds else []
            sound = subprocess.Popen(["afplay", *limit, str(args.song)])
            return lambda: sound.poll() is None

        perform(studio, body, play)
        print("The song has ended. If the curtain was off before, it switches off again in 20 seconds.")
    except Trouble as err:
        print(err, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if sound is not None and sound.poll() is None:
            sound.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
