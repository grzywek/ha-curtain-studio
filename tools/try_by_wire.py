#!/usr/bin/env python3
"""Try a curtain driven by an ESP32 on its own two wires (docs/adr/013): test pictures first, then a song with movement.

    python3 tools/try_by_wire.py --curtain 10.0.0.60 --check     # red, green, blue, white and the letter F
    PYTHONPATH=. .venv/bin/python tools/try_by_wire.py --curtain 10.0.0.60 --songs tools/beat_preview/local/songs.json --song 2 --style waves

First switch the curtain's light on in Home Assistant: the effect "Curtain Studio", brightness 100 %.

The pictures go straight from this computer to the ESP32 (WLED's DRGB packets, one for each picture); Curtain Studio has no
part in it. The song plays on this computer with afplay. `songs.json` is the list tools/beat_preview/build.py reads.
Stop with Ctrl-C: the curtain goes dark 2 seconds later.
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIDE = 20
PORT = 21324  # where ESPHome's effect `wled` listens
API_PORT = 6053  # ESPHome's connection for Home Assistant
DRGB, DARK_AFTER_S = 2, 2  # the packet's kind, and how long the last picture stays
TOP = 150  # full light. The device lets 170 in one colour take the whole current, and a song shows more than one colour
STYLES = ("flow", "steps", "waves", "sparks")

F = ("####", "#...", "###.", "#...", "#...")


class Trouble(Exception):
    """Something the owner can act on; the message says what."""


def look_for(host: str) -> None:
    """The packets get no answer, so check first that an ESPHome device is there."""
    try:
        socket.create_connection((host, API_PORT), timeout=5).close()
    except OSError as err:
        raise Trouble(f"No ESPHome device answers at {host}: {err}. Check the address and that the ESP32 has power.") from err


SETTINGS = ROOT / "tools/beat_preview/local/curtains.json"


def settings_of(host: str) -> dict[str, float]:
    """The settings on the curtain's ESP32 that differ from the defaults (wired.Device), by address: {"192.0.2.7": {"feeds": 2}}."""
    return json.loads(SETTINGS.read_text()).get(host, {}) if SETTINGS.exists() else {}


def strands(rows: bytes) -> bytes:
    """A picture in rows from the top left as the curtain counts its LEDs: strands from the right, each from the top."""
    out = bytearray()
    for x in range(SIDE - 1, -1, -1):
        for y in range(SIDE):
            at = (y * SIDE + x) * 3
            out += rows[at : at + 3]
    return bytes(out)


MIRRORED_CURTAINS = ROOT / "tools/beat_preview/local/mirrored-curtains.txt"


def needs_mirror(host: str, override: bool | None) -> bool:
    """A command-line choice takes precedence over the local list of addresses."""
    if override is not None:
        return override
    try:
        return host in MIRRORED_CURTAINS.read_text().split()
    except FileNotFoundError:
        return False


def mirrored(rows: bytes) -> bytes:
    return b"".join(rows[(y * SIDE + x) * 3 :][:3] for y in range(SIDE) for x in range(SIDE - 1, -1, -1))


def packet(picture: bytes) -> bytes:
    """One network packet with the whole picture, in the curtain's own order."""
    return bytes((DRGB, DARK_AFTER_S)) + strands(picture)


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
        send(packet(picture))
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
    ("a big F at the top left", letter()),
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
        device = wired.Device(**settings_of(args.curtain))
        song = wired.song(getattr(lights, args.style), rhythm, start, end, TOP, place, strands, device)
        pictures = [(t - start - wired.on_the_way(picture, device) + args.later, picture) for t, picture in song]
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
    parser.add_argument("--curtain", required=True, metavar="ADDRESS", help="the address of the curtain's ESP32")
    parser.add_argument("--check", action="store_true", help="show the test pictures")
    parser.add_argument("--songs", type=Path, help="play a song from this list")
    parser.add_argument("--song", type=int, default=0, metavar="NUMBER", help="its place in the list, from 1")
    parser.add_argument("--style", choices=STYLES, default="waves")
    parser.add_argument("--mirror", action=argparse.BooleanOptionalAction, help="override the local left/right setting")
    parser.add_argument("--later", type=float, default=0.0, metavar="SECONDS", help="delay the pictures; AirPlay speakers need about 2")
    args = parser.parse_args()
    if args.check == (args.songs is not None):
        parser.error("choose either --check or --songs")
    try:
        mirror = needs_mirror(args.curtain, args.mirror)
        look_for(args.curtain)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        def send(data: bytes) -> None:
            udp.sendto(data, (args.curtain, PORT))

        def place(rows: bytes) -> bytes:
            return mirrored(rows) if mirror else rows

        if args.check:
            print("If the F reads backwards, try", "--no-mirror" if mirror else "--mirror")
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
