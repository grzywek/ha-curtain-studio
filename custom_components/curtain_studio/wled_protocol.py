"""What WLED takes over the network, and how its settings have to be (docs/wled-strips.md). Read in WLED 16.1.0: wled00/udp.cpp, e131.cpp, json.cpp.

**The light goes as DDP** (http://www.3waylabs.com/ddp/), because it is WLED's only protocol that says which packet completes a picture. A strip with
more than 480 pixels takes several packets, and with WLED's own kinds (DNRGB) the controller shows each of them at once: the strip would show half
of the old picture and send its pixels twice as often. DDP needs no setting, and its port is fixed.

**The end goes as WLED's own kind DRGB with 0 seconds**, which ends any stream at once, also one of DDP. If that packet gets lost, WLED goes back by
itself after its setting *Timeout* (2.5 s).

**White.** The packets have red, green and blue. WLED turns them into the strip's whites, because it knows how the strip is made. DDP could carry one
white, but a strip like the WS2805 has two.

This file uses nothing of Home Assistant or of Curtain Studio, so `tools/try_wled.py` runs with any Python.
"""

from __future__ import annotations

import struct
from typing import Any

DDP_PORT = 4048
UDP_PORT = 21324  # WLED's own protocols, if the controller does not name another one
STATE, INFO, CONFIG = "/json/state", "/json/info", "/json/cfg"

DATA_BYTES = 1440  # in one packet: 480 pixels
VERSION_1, PUSH, RGB, DISPLAY = 0x40, 0x01, 0x0B, 1
END = bytes((2, 0))

TWO_WHITES = (28, 32, 34)  # WLED's numbers of the chips with a warm and a cold white: FW1906, WS2805, SM16825
WHITES = (29, 30, 31, *TWO_WHITES)  # and with any white besides the colours


def next_number(number: int) -> int:
    """The packets are numbered 1 to 15, so that WLED can leave out one that comes too late."""
    return number % 15 + 1


def packets(rgb: bytes, number: int, first: int = 0) -> list[bytes]:
    """One picture for the pixels from `first` on, red, green and blue of each as linear light. The last packet makes WLED show it."""
    out = []
    for at in range(0, max(1, len(rgb)), DATA_BYTES):
        part = rgb[at : at + DATA_BYTES]
        flags = VERSION_1 | (PUSH if at + DATA_BYTES >= len(rgb) else 0)
        out.append(struct.pack(">BBBBIH", flags, number, RGB, DISPLAY, first * 3 + at, len(part)) + part)
    return out


def look(state: dict[str, Any]) -> tuple[Any, ...]:
    """What somebody would change on the controller: on or off, brightness, colours and effects. A stream changes none of it.

    While a playlist runs, the controller changes them by itself, so only on, off and the playlist count."""
    playlist = state.get("pl", -1)
    if isinstance(playlist, int) and playlist >= 0:
        return state.get("on"), playlist
    parts = tuple(
        (seg.get("id"), seg.get("on"), seg.get("bri"), seg.get("fx"), seg.get("pal"), seg.get("cct"), str(seg.get("col")))
        for seg in state.get("seg") or [] if isinstance(seg, dict)
    )
    return state.get("on"), -1, state.get("bri"), parts


def refuses(state: dict[str, Any]) -> bool:
    """Whether somebody told the controller to show its own effects although a stream comes in ("Override" on its page)."""
    return bool(state.get("lor"))


def advice(info: dict[str, Any], config: dict[str, Any], pixels: int = 0) -> list[str]:
    """What has to be set differently on the controller, one sentence each. `pixels`: how many the lamps on it need."""
    live = (config.get("if") or {}).get("live") or {}
    led = (config.get("hw") or {}).get("led") or {}
    outputs = [out for out in led.get("ins") or [] if isinstance(out, dict)]
    colour_gamma = ((config.get("light") or {}).get("gc") or {}).get("col", 1.0)
    has = (info.get("leds") or {}).get("count", 0)
    sync, strip = "Config → Sync Interfaces → Realtime", "Config → LED Preferences"
    out = []
    if has < pixels:
        out.append(f"{strip}: the outputs have {has} LEDs in total, but the lamps need {pixels}. Correct the length of the outputs, or the lamps in Curtain Studio.")
    if live.get("en") is False:
        out.append(f"{sync}: turn on “Receive UDP realtime”. Otherwise the strip keeps the last colours for a few seconds after the music ends.")
    if live.get("mso"):
        out.append(f"{sync}: turn off “Use main segment only”. Otherwise the other strips on this controller do not change.")
    if live.get("maxbri") is False:
        out.append(f"{sync}: turn on “Force max brightness”. Otherwise WLED's brightness slider also dims the show.")
    if live.get("no-gc") is False and colour_gamma != 1.0:
        out.append(f"{sync}: turn on “Disable realtime gamma correction”. Curtain Studio sends light values, and WLED would darken them again.")
    if live.get("offset"):
        out.append(f"{sync}: set “Realtime LED offset” to 0. The colours are currently {live['offset']} LEDs out of place.")
    if (live.get("dmx") or {}).get("addr", 1) > 2:
        out.append(f"{sync}: set “DMX start address” to 1. The current value shifts the colours along the strip.")
    if 0 <= live.get("timeout", 25) < 10:
        out.append(f"{sync}: set “Timeout” to 2500 ms. With less than a second, the strip returns to the light set in WLED during quiet passages.")
    if not led.get("maxpwr") and not any(each.get("maxpwr") for each in outputs):
        out.append(f"{strip}: turn on “Enable automatic brightness limiter” and enter the current that your power supply can deliver, in mA.")
    whites = [each for each in outputs if each.get("type") in WHITES]
    if whites and led.get("rgbwm", 255) not in (1, 2, 4) and any(each.get("rgbwm", 0) not in (1, 2, 4) for each in whites):
        out.append(f"{strip}: set “Auto-calculate W channel from RGB” to Accurate. The white LEDs currently stay dark during a show.")
    if any(each.get("type") in TWO_WHITES for each in outputs) and not led.get("cr"):
        out.append(f"{strip}: turn on “Calculate CCT from RGB”. Pale colours then use warm or cold white, whichever fits.")
    return out
