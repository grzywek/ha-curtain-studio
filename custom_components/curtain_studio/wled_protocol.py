"""What WLED takes over the network, and how its settings have to be (docs/wled-strips.md). Read in WLED 16.1.0: wled00/udp.cpp, e131.cpp, json.cpp.

**The light goes as DDP** (http://www.3waylabs.com/ddp/), because it is WLED's only protocol that says which packet completes a picture. A strip with
more than 480 pixels takes several packets, and with WLED's own kinds (DNRGB) the controller shows each of them at once: the strip would show half
of the old picture and send its pixels twice as often. DDP needs no setting, and its port is fixed.

**The end goes as WLED's own kind DRGB with 0 seconds**, which ends any stream at once, also one of DDP. If that packet gets lost, WLED goes back by
itself after its setting *Timeout* (2.5 s).

**White.** On a strip with white LEDs, Curtain Studio takes the white out of each colour and sends it as a fourth value (`with_white`), if WLED leaves it
as it comes (`takes_white`). WLED could work out the white itself (its setting *Accurate*), but it then removes the slider for white from its page and
from Home Assistant, and the strip could no longer be a white light. WLED shares the white between warm and cold LEDs.

This file uses nothing of Home Assistant or of Curtain Studio, so `tools/try_wled.py` runs with any Python.
"""

from __future__ import annotations

import struct
from typing import Any

DDP_PORT = 4048
UDP_PORT = 21324  # WLED's own protocols, if the controller does not name another one
STATE, INFO, CONFIG = "/json/state", "/json/info", "/json/cfg"

DATA_BYTES = 1440  # in one packet: 480 pixels, or 360 with a white
VERSION_1, PUSH, RGB, RGBW, DISPLAY = 0x40, 0x01, 0x0B, 0x1B, 1
END = bytes((2, 0))

WHITES = (28, 29, 30, 31, 32, 34)  # WLED's numbers of the chips with a white besides the colours: FW1906, UCS8904, SK6812, TM1814, WS2805, SM16825
MANUAL, DUAL, NO_GLOBAL = 0, 3, 255  # its setting "Auto-calculate W channel from RGB": None and Dual, and no global value for all outputs


def next_number(number: int) -> int:
    """The packets are numbered 1 to 15, so that WLED can leave out one that comes too late."""
    return number % 15 + 1


def _outputs(config: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    led = (config.get("hw") or {}).get("led") or {}
    return led, [out for out in led.get("ins") or [] if isinstance(out, dict)]


def _white_modes(config: dict[str, Any]) -> list[int]:
    """How WLED works out the white of each output that has one."""
    led, outputs = _outputs(config)
    whole = led.get("rgbwm", NO_GLOBAL)
    return [out.get("rgbwm", MANUAL) if whole == NO_GLOBAL else whole for out in outputs if out.get("type") in WHITES]


def takes_white(config: dict[str, Any]) -> bool:
    """Whether the controller shows a white that comes with the colours. Any other setting than None and Dual works the white out again from what is left
    of the colours, which is none. An output without white LEDs would lose the white."""
    modes = _white_modes(config)
    return bool(modes) and len(modes) == len(_outputs(config)[1]) and all(mode in (MANUAL, DUAL) for mode in modes)


WHITE_WORTH = 2  # steps of the three colours together that one step of the white LEDs stands for
SMALL_SHARE = 3  # steps of 255 that a clear colour can lose. The white LEDs give about as much light with one step


def with_white(rgb: bytes) -> bytes:
    """Red, green, blue and white of every pixel. The white LEDs give the light that the three colours share, but only in a colour that is close to
    white: in a clear one, their warm white would show as a yellow veil (2026-12-30).

    A clear colour still cannot have a white of 0 as long as its three colours share anything: WLED's setting *Dual* would then add that share by itself. So a
    small share is left out of the colours instead, and the white LEDs stay dark. A white of 1 would be as bright as several steps of a colour, and in a
    dim light, that has only a few steps, it covered the colour (the owner with television, 2026-12-30). A larger share is worth more than that 1."""
    out = bytearray()
    for at in range(0, len(rgb), 3):
        red, green, blue = rgb[at : at + 3]
        white, top = min(red, green, blue), max(red, green, blue)
        off = lit = white * max(0, 2 * white - top) // top if white else 0
        if white and not lit:  # a clear colour
            off, lit = (white, 0) if white <= SMALL_SHARE else (1, 1)
        out += bytes((red - off, green - off, blue - off, lit))
    return bytes(out)


def with_dim_white(rgb: bytes) -> bytes:
    """The same for light that is dim on purpose, with television: so much white as was asked for, and none that a colour did not have.

    One step of the white LEDs, the warm and the cold ones together, gives about as much light as two steps of red, green and blue together. A white of 1
    is left out: it would have to come from the white LEDs, because WLED's *Dual* does not let the three colours make it."""
    out = bytearray()
    for at in range(0, len(rgb), 3):
        red, green, blue = rgb[at : at + 3]
        shared = min(red, green, blue)
        white = shared // WHITE_WORTH
        off = white * WHITE_WORTH if white else shared
        out += bytes((red - off, green - off, blue - off, white))
    return bytes(out)


def packets(rgb: bytes, number: int, first: int = 0, *, white: bool = False, dim: bool = False) -> list[bytes]:
    """One picture for the pixels from `first` on, red, green and blue of each as linear light. The last packet makes WLED show it.

    `white`: whether the controller `takes_white`. `dim`: whether it is light for `with_dim_white`."""
    data, kind, channels = ((with_dim_white if dim else with_white)(rgb), RGBW, 4) if white else (rgb, RGB, 3)
    out = []
    for at in range(0, max(1, len(data)), DATA_BYTES):
        part = data[at : at + DATA_BYTES]
        flags = VERSION_1 | (PUSH if at + DATA_BYTES >= len(data) else 0)
        out.append(struct.pack(">BBBBIH", flags, number, kind, DISPLAY, first * channels + at, len(part)) + part)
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
    led, outputs = _outputs(config)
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
    if MANUAL in _white_modes(config) and not takes_white(config):
        out.append(f"{strip}: set “Auto-calculate W channel from RGB” to Dual. The white LEDs currently stay dark during a show.")
    return out
