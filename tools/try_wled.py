#!/usr/bin/env python3
"""Test an LED strip on a WLED controller before you use it with Curtain Studio: its length, direction, colour order and speed.

    python3 tools/try_wled.py --host 192.0.2.20 --pixels 150
    python3 tools/try_wled.py --host 192.0.2.20 --pixels 150 --first 150 --test dot     # the second strip on the same controller

The tool first reads the controller's settings and lists those that do not fit Curtain Studio (docs/wled-strips.md). Then it runs three tests:

  dot      a white dot runs from the first pixel (red) to the last one (blue)
  colours  red, green, blue and white for 3 seconds each, then a ramp from dark to bright in each colour
  beat     a flash on every beat, 120 a minute, to show whether the strip keeps a steady time

This computer sends the light straight to the controller, without Curtain Studio. You only need Python 3.
Press Ctrl-C to stop. The strip then returns at once to the light that is set in WLED.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import socket
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

# By its path, because the package it is in needs Home Assistant.
_spec = importlib.util.spec_from_file_location("wled_protocol", Path(__file__).resolve().parent.parent / "custom_components/curtain_studio/wled_protocol.py")
protocol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(protocol)

FPS = 30
TESTS = ("dot", "colours", "beat")
RED, GREEN, BLUE, WHITE, DARK = (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1), (0, 0, 0)
NAMED = (("red", RED), ("green", GREEN), ("blue", BLUE), ("white", WHITE))
DOT_S = 10.0
COLOUR_S = 3.0
FLASH_S = 0.1

Picture = bytes
Send = Callable[[int, bytes], None]  # port, packet


class Trouble(Exception):
    """Something the owner can act on; the message says what."""


def full(pixels: int, colour: tuple[float, float, float], light: float) -> Picture:
    return bytes(round(255 * light * part) for part in colour) * pixels


def dot(pixels: int, light: float, seconds: float = DOT_S) -> Iterator[tuple[str, Picture]]:
    yield "Dot: it should run from the red pixel to the blue one. If it starts at the wrong end, set the strip to reversed in Curtain Studio.", full(pixels, DARK, 0)
    count = round(seconds * FPS)
    for n in range(count):
        at = min(pixels - 1, n * pixels // count)
        picture = bytearray(full(pixels, DARK, 0))
        picture[-3:] = full(1, BLUE, light)
        picture[:3] = full(1, RED, light)
        picture[3 * at : 3 * at + 3] = full(1, WHITE, light)
        yield "", bytes(picture)


def colours(pixels: int, light: float) -> Iterator[tuple[str, Picture]]:
    for name, colour in NAMED:
        yield f"Colours: the whole strip should be {name}. If it is not, change Color Order in WLED.", full(pixels, colour, light)
        for _ in range(round(COLOUR_S * FPS)):
            yield "", full(pixels, colour, light)
    yield "Ramp: each colour should brighten smoothly from the first pixel to the last one, with no steps or other colours.", full(pixels, DARK, 0)
    for _, colour in NAMED:
        ramp = b"".join(full(1, colour, light * p / max(1, pixels - 1)) for p in range(pixels))
        for _ in range(round(COLOUR_S * FPS)):
            yield "", ramp


def beat(pixels: int, light: float, seconds: float = 10.0) -> Iterator[tuple[str, Picture]]:
    yield "Beat: you should see two even flashes a second. If they are uneven, the controller's Wi-Fi may be too weak.", full(pixels, DARK, 0)
    for n in range(round(seconds * FPS)):
        yield "", full(pixels, WHITE, light if n / FPS % 0.5 < FLASH_S - 1e-6 else light / 20)


def show(
    pictures: Iterator[tuple[str, Picture]], first: int, send: Send, *,
    now: Callable[[], float], sleep: Callable[[float], None], say: Callable[[str], None], white: bool = False,
) -> None:
    """Send the pictures in even slots."""
    number, slot = 0, now()
    for text, picture in pictures:
        if text:
            say(text)
        number = protocol.next_number(number)
        for packet in protocol.packets(picture, number, first, white=white):
            send(protocol.DDP_PORT, packet)
        slot = max(slot + 1 / FPS, now())
        sleep(max(0.0, slot - now()))


def fetch(host: str, port: int = 80) -> Callable[[str], dict[str, Any]]:
    def get(path: str) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=5) as answer:  # noqa: S310 - http, to the address that the owner gave
                found = json.load(answer)
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise Trouble(f"No WLED controller answers at {host}: {err}. Check the address in the WLED app, and check that this computer is on the same network.") from err
        if not isinstance(found, dict):
            raise Trouble(f"{host} does not answer like a WLED controller.")
        return found

    return get


def run(
    args: argparse.Namespace, get: Callable[[str], dict[str, Any]], send: Send, *,
    now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print,
) -> None:
    info = get(protocol.INFO)
    if not isinstance(info.get("leds"), dict):
        raise Trouble(f"{args.host} does not answer like a WLED controller.")
    say(f"WLED {info.get('ver', '?')} with {info['leds'].get('count', '?')} LEDs.")
    config = get(protocol.CONFIG)
    for line in protocol.advice(info, config, args.first + args.pixels):
        say(f"- {line}")
    makers = {"dot": dot, "colours": colours, "beat": beat}
    try:
        for name in [args.test] if args.test else TESTS:
            show(makers[name](args.pixels, args.brightness / 100), args.first, send, now=now, sleep=sleep, say=say, white=protocol.takes_white(config))
    finally:
        port = info.get("udpport", protocol.UDP_PORT)
        for _ in range(2):  # one can get lost
            send(port, protocol.END)
        say("The strip shows the light that is set in WLED again.")


def _between(low: int, high: int) -> Callable[[str], int]:
    def number(text: str) -> int:
        if not text.isdigit() or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f"a whole number from {low} to {high} is needed")
        return int(text)

    return number


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", required=True, help="the controller's address")
    parser.add_argument("--pixels", required=True, type=_between(1, 1500), help="number of pixels on the strip. On a 24 V strip, one pixel is often a group of LEDs")
    parser.add_argument("--first", type=_between(0, 8191), default=0, help="the strip's first pixel on the controller, counted from 0, if there are several strips")
    parser.add_argument("--test", choices=TESTS, help="only this one")
    parser.add_argument("--brightness", type=_between(1, 100), default=20, metavar="PERCENT", help="percent of full brightness (default: 20)")
    return parser.parse_args(argv)


def main() -> int:
    args = arguments()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        try:
            run(args, fetch(args.host), lambda port, packet: udp.sendto(packet, (args.host, port)))
        except Trouble as err:
            print(err, file=sys.stderr)
            return 1
        except OSError as err:
            print(f"Could not send the light to {args.host}: {err}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
