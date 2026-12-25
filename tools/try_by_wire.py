#!/usr/bin/env python3
"""Try a curtain driven by an ESP32 on its own two wires (docs/adr/013): test pictures first, then a song with movement.

    python3 tools/try_by_wire.py --wled 10.0.0.60 --setup     # once, after WLED has joined the Wi-Fi
    python3 tools/try_by_wire.py --wled 10.0.0.60 --check     # red, green, blue, white and the letter F
    PYTHONPATH=. .venv/bin/python tools/try_by_wire.py --wled 10.0.0.60 --songs tools/beat_preview/local/songs.json --song 2 --style waves

The pictures go straight from this computer to WLED (DDP, one network packet each); Home Assistant and Curtain Studio have no
part in it. The song plays on this computer with afplay. `songs.json` is the list tools/beat_preview/build.py reads.
Stop with Ctrl-C: WLED shows its own colours again 2.5 seconds later.
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SIDE = 20
PORT = 4048
HELLO_FAIRY = 37  # the LED type the WLED branch adds
TOP = 30  # the highest level the curtain's own controller sends
STYLES = ("flow", "steps", "waves", "sparks")

# WLED's settings for this curtain: 20 strands from the right, each from the top; pictures from the network at full scale.
# The power limit is just above what the pictures of tools/beat_preview need (0.56 A; the curtain's own controller takes 0.49 A
# for its white). A lower one would dim the whole curtain whenever a wave passes. WLED's own effects start dim.
SETUP = {
    "def": {"on": True, "bri": 40},
    "hw": {"led": {"maxpwr": 950, "matrix": {"mpc": 1, "panels": [{"b": False, "r": True, "v": True, "s": False, "x": 0, "y": 0, "w": SIDE, "h": SIDE}]}}},
    "if": {"live": {"en": True, "maxbri": True, "no-gc": True, "rlm": True, "mso": False}},
}

F = ("####", "#...", "###.", "#...", "#...")


class Trouble(Exception):
    """Something the owner can act on; the message says what."""


def ask(host: str, path: str, body: Any = None) -> Any:
    request = urllib.request.Request(
        f"http://{host}{path}", data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as answer:  # noqa: S310 - the owner's own device
            return json.load(answer)
    except urllib.error.HTTPError as err:
        raise Trouble(f"WLED refused {path} ({err.code}). If its settings are locked with a PIN, unlock them in WLED first.") from err
    except (urllib.error.URLError, TimeoutError, ValueError) as err:
        raise Trouble(f"No answer from WLED at {host}: {getattr(err, 'reason', err)}. Check the address and that the ESP32 has power.") from err


def look_at(host: str) -> bool:
    """Check that this is the curtain's WLED. True when it knows the LEDs as a 20 × 20 matrix."""
    outputs = ask(host, "/json/cfg")["hw"]["led"]["ins"]
    leds = ask(host, "/json/info")["leds"]
    if [(o["type"] & 0x7F, o["len"]) for o in outputs] != [(HELLO_FAIRY, SIDE * SIDE)]:
        raise Trouble(
            "This WLED is not set up for the curtain. In LED Preferences, it needs exactly one output, of the type "
            "“Hello Fairy 2-wire RGB” with 400 LEDs. If that type is missing, flash the build from firmware/wled."
        )
    matrix = leds.get("matrix") or {}
    return (matrix.get("w"), matrix.get("h")) == (SIDE, SIDE)


def setup(host: str) -> None:
    look_at(host)
    ask(host, "/json/cfg", SETUP)
    ask(host, "/json/state", {"rb": True})
    print("Settings sent. WLED is restarting and will be back in about 10 seconds.")


def strands(rows: bytes) -> bytes:
    """A picture in rows from the top left as the curtain counts its LEDs: strands from the right, each from the top."""
    out = bytearray()
    for x in range(SIDE - 1, -1, -1):
        for y in range(SIDE):
            at = (y * SIDE + x) * 3
            out += rows[at : at + 3]
    return bytes(out)


def mirrored(rows: bytes) -> bytes:
    return b"".join(rows[(y * SIDE + x) * 3 :][:3] for y in range(SIDE) for x in range(SIDE - 1, -1, -1))


def packet(picture: bytes, number: int) -> bytes:
    """One DDP packet with the whole picture, shown at once. The number runs from 1 to 15."""
    return struct.pack(">BBBBIH", 0x41, number % 15 + 1, 0x0B, 1, 0, len(picture)) + picture


def stream(
    send: Callable[[bytes], None], pictures: Iterable[tuple[float, bytes]], now: Callable[[], float], sleep: Callable[[float], None] = time.sleep
) -> tuple[int, int]:
    """Send every picture at its second. One that is late by more than a picture's length is left out. (sent, left out)"""
    sent = left_out = 0
    for due, picture in pictures:
        wait = due - now()
        if wait < -0.06:
            left_out += 1
            continue
        if wait > 0:
            sleep(wait)
        send(packet(picture, sent))
        sent += 1
    return sent, left_out


def full(r: int, g: int, b: int) -> bytes:
    return bytes((r, g, b)) * (SIDE * SIDE)


def letter() -> bytes:
    """A big F in the top left corner of the picture, red at the top and blue at the bottom."""
    out = bytearray(SIDE * SIDE * 3)
    for y, row in enumerate(F):
        for x, dot in enumerate(row):
            if dot == "#":
                for at in ((2 + y * 3 + dy) * SIDE + 2 + x * 3 + dx for dy in range(3) for dx in range(3)):
                    out[at * 3 : at * 3 + 3] = bytes((TOP * (4 - y) // 4, 0, TOP * y // 4))
    return bytes(out)


CHECKS = (
    ("red", full(TOP, 0, 0)),
    ("green", full(0, TOP, 0)),
    ("blue", full(0, 0, TOP)),
    ("white, at half brightness", full(TOP // 2, TOP // 2, TOP // 2)),
    ("a big F at the top left. If it is mirrored, add --mirror", letter()),
)


def check(place: Callable[[bytes], bytes], send: Callable[[bytes], None], seconds: float = 4.0) -> None:
    for name, picture in CHECKS:
        print(f"The curtain should now show: {name}")
        begun = time.monotonic()
        stream(send, ((k * 0.1, place(picture)) for k in range(int(seconds * 10))), lambda b=begun: time.monotonic() - b)
        time.sleep(0.1)


def perform(args: argparse.Namespace, place: Callable[[bytes], bytes], send: Callable[[bytes], None]) -> None:
    sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "tools" / "beat_preview")]
    import moves  # noqa: PLC0415
    import try_on_curtain  # noqa: PLC0415
    import wired  # noqa: PLC0415

    from custom_components.curtain_studio.ground import Ground  # noqa: PLC0415

    songs = json.loads(args.songs.read_text())
    if not 1 <= args.song <= len(songs):
        raise Trouble("Choose one with --song: " + ", ".join(f"{i} {s['title']}" for i, s in enumerate(songs, 1)))
    entry = songs[args.song - 1]
    start, end = float(entry["from"]), float(entry["to"])
    with tempfile.TemporaryDirectory(prefix="try-by-wire-") as tmp:
        cover, sound = Path(tmp) / "cover.png", Path(tmp) / "sound.wav"
        try_on_curtain._run("ffmpeg", "-v", "error", "-i", entry["file"], "-map", "0:v:0", "-frames:v", "1", str(cover))
        try_on_curtain._run("ffmpeg", "-v", "error", "-ss", str(start), "-t", str(end - start), "-i", entry["file"], "-map", "0:a:0", str(sound))
        rhythm = moves.Rhythm(json.loads((args.songs.parent / entry["beats"]).read_text())["runs"])
        lights = wired.Wired(Ground.from_dict(try_on_curtain.ground(cover)), rhythm)
        # A picture is on the curtain when its last bit is out, so it leaves that much earlier.
        pictures = [
            (t - start - wired.seconds(levels) + args.later, place(levels))
            for t, levels in wired.play(getattr(lights, args.style), rhythm, start, end)
        ]
        print(f"Playing {entry['title']} with the movement {args.style}: {len(pictures)} pictures in {end - start:.0f} s. Press Ctrl-C to stop.")
        player = subprocess.Popen(["afplay", str(sound)])
        begun = time.monotonic()
        try:
            sent, left_out = stream(send, pictures, lambda: time.monotonic() - begun)
            player.wait()
        finally:
            player.terminate()
    print(f"Sent {sent} pictures" + (f", skipped {left_out} that were late" if left_out else "") + ".")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--wled", required=True, metavar="ADDRESS", help="the address of the curtain's WLED")
    parser.add_argument("--setup", action="store_true", help="send the curtain's settings to WLED, then restart it")
    parser.add_argument("--check", action="store_true", help="show the test pictures")
    parser.add_argument("--songs", type=Path, help="play a song from this list")
    parser.add_argument("--song", type=int, default=0, metavar="NUMBER", help="its place in the list, from 1")
    parser.add_argument("--style", choices=STYLES, default="waves")
    parser.add_argument("--mirror", action="store_true", help="swap left and right")
    parser.add_argument("--later", type=float, default=0.0, metavar="SECONDS", help="delay the pictures; AirPlay speakers need about 2")
    args = parser.parse_args()
    if sum((args.setup, args.check, args.songs is not None)) != 1:
        parser.error("choose one of --setup, --check and --songs")
    try:
        if args.setup:
            setup(args.wled)
            return 0
        matrix = look_at(args.wled)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        def send(data: bytes) -> None:
            udp.sendto(data, (args.wled, PORT))

        def place(rows: bytes) -> bytes:
            rows = mirrored(rows) if args.mirror else rows
            return rows if matrix else strands(rows)

        if args.check:
            check(place, send)
        else:
            perform(args, place, send)
    except Trouble as trouble:
        print(trouble, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
