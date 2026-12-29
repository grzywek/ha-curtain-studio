"""Fakes for the room's lamps: lights files made here, a WLED controller, Zigbee lamps in Home Assistant, a show's clock. Nothing leaves the test."""

from __future__ import annotations

import asyncio
import json
import math
import struct
import zlib
from collections.abc import Callable
from typing import Any

from homeassistant.core import Context, HomeAssistant, ServiceCall

from custom_components.curtain_studio.clock import PushedClock, Track

from .fakes import FakeTime

HOST = "192.0.2.20"  # an address for documentation: it belongs to nobody
SONG = {"title": "Invented Song", "artist": "Nobody", "duration": 20.0, "uris": ["spotify://track/invented"]}
MADE = "2026-12-29T10:00:00+00:00"

Colours = Callable[[str, int, float], tuple[int, int, int]]  # the bytes of a light's cell at a second


def header(lights: list[dict[str, Any]], modes: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {
        "song": dict(SONG), "choreography": MADE, "made": MADE, "by": "a test", "designer": "automatic", "idea": "Light on every beat.",
        "lights": lights, "modes": modes, **more,
    }


def pack(head: dict[str, Any], light: bytes, *, version: int = 1, magic: bytes = b"CSLT") -> bytes:
    text = json.dumps(head).encode()
    return magic + bytes((version,)) + len(text).to_bytes(4, "big") + text + zlib.compress(light)


def mode_bytes(lights: list[dict[str, Any]], duration: float, fps: float, colours: Colours) -> bytes:
    out = bytearray()
    for n in range(math.ceil(duration * fps)):
        for light in lights:
            for cell in range(light["cells"]):
                out += bytes(colours(light["id"], cell, n / fps))
    return bytes(out)


def lights_file(lights: list[dict[str, Any]], colours: Colours | dict[str, Colours], *, fps: float = 30, duration: float = 20.0) -> bytes:
    """A whole file. `colours`: one function for the mode normal, or one for each mode."""
    by_mode = colours if isinstance(colours, dict) else {"normal": colours}
    head = header(lights, [{"id": mode, "fps": fps} for mode in by_mode])
    head["song"]["duration"] = duration
    return pack(head, b"".join(mode_bytes(lights, duration, fps, each) for each in by_mode.values()))


class FakeWled:
    """A WLED controller as version 16.1 behaves (wled00/udp.cpp, e131.cpp): it takes DDP, shows a picture when the packet says so, goes back to its
    own light when the stream ends or falls silent, and tells its state over HTTP."""

    def __init__(self, time: FakeTime, pixels: int = 100, *, host: str = HOST) -> None:
        self.time, self.host = time, host
        self.pixels = bytearray(pixels * 3)
        self.on, self.bri, self.override = True, 128, 0
        self.segments: list[dict[str, Any]] = [{"id": 0, "on": True, "bri": 255, "fx": 0, "pal": 0, "col": [[255, 160, 0]], "cct": 127, "frz": False}]
        self.playlist = -1
        self.online = True  # whether anything gets through
        self.answers = True  # whether its web server does
        self.timeout_s = 2.5
        self.config: dict[str, Any] = {
            "hw": {"led": {"total": pixels, "maxpwr": 4000, "cr": False, "rgbwm": 255, "ins": [{"start": 0, "len": pixels, "type": 32, "rgbwm": 3, "maxpwr": 0}]}},
            "light": {"gc": {"bri": 1.0, "col": 2.2, "val": 2.2}},
            "if": {"live": {"en": True, "mso": False, "timeout": 25, "maxbri": True, "no-gc": True, "offset": 0, "dmx": {"addr": 1}}},
        }
        self.booted_at = time.now()
        self.live_until = -1.0
        self.shown: list[tuple[float, bytes]] = []  # every picture with its time
        self.packets: list[tuple[float, int, bytes]] = []  # when, port, data
        self.asked: list[tuple[float, str]] = []
        self.open_ports: list[int] = []

    # -------------------------------------------------------------- its network ports
    async def connect(self, host: str, port: int, refused: Callable[[Exception], None]) -> _Socket:
        if host != self.host:
            raise OSError("Name or service not known")
        self.open_ports.append(port)
        return _Socket(self, port, refused)

    def arrived(self, port: int, data: bytes) -> None:
        if not self.online:
            return
        now = self.time.now()
        self.live  # noqa: B018 - a stream that fell silent before ends first
        self.packets.append((now, port, data))
        if port == 21324:
            assert data[0] in range(1, 6) and self.config["if"]["live"]["en"]
            if data[1] == 0:
                self.live_until = -1.0
            return
        assert port == 4048
        flags, sequence, kind, target, offset, length = struct.unpack_from(">BBBBIH", data)
        channels = {0x0B: 3, 0x1B: 4}[kind]
        assert flags & 0xC0 == 0x40 and 1 <= sequence <= 15 and target == 1
        assert len(data) == 10 + length and length <= 1440 and offset % channels == 0 and length % channels == 0
        if self.live_until < 0:
            self.pixels[:] = bytes(len(self.pixels))  # it clears the whole strip when a stream begins
        self.live_until = now + self.timeout_s
        if self.override:
            return
        start = offset // channels * 3
        light = b"".join(self._light(data[at : at + channels]) for at in range(10, len(data), channels))
        self.pixels[start : start + len(light)] = light[: max(0, len(self.pixels) - start)]
        if flags & 1:
            self.shown.append((now, bytes(self.pixels)))

    def _light(self, sent: bytes) -> bytes:
        """What a pixel shines, with the light of its white LEDs counted as red, green and blue (`Bus::autoWhiteCalc`)."""
        red, green, blue, white = *sent[:3], sent[3] if len(sent) > 3 else 0
        out = self.config["hw"]["led"]["ins"][0]
        if out["type"] != 32:
            white = 0  # no white LEDs
        elif out["rgbwm"] == 2 or (out["rgbwm"] == 3 and not white):
            white = min(red, green, blue)
            if out["rgbwm"] == 2:
                red, green, blue = red - white, green - white, blue - white
        return bytes(min(255, colour + white) for colour in (red, green, blue))

    @property
    def live(self) -> bool:
        if 0 <= self.live_until < self.time.now():
            self.live_until = -1.0
        return self.live_until >= 0

    def at(self, t: float) -> bytes:
        """What it showed at a moment."""
        return next((picture for when, picture in reversed(self.shown) if when <= t + 1e-9), b"")

    # -------------------------------------------------------------- its web server
    async def fetch(self, path: str) -> dict[str, Any]:
        self.asked.append((self.time.now(), path))
        if not self.online or not self.answers:
            raise TimeoutError
        if path == "/json/state":
            return json.loads(json.dumps({"on": self.on, "bri": self.bri, "lor": self.override, "pl": self.playlist, "seg": self.segments}))
        if path == "/json/info":
            return {"ver": "16.1.0", "udpport": 21324, "live": self.live, "uptime": int(self.time.now() - self.booted_at), "leds": {"count": len(self.pixels) // 3}}
        assert path == "/json/cfg"
        return self.config


class _Socket:
    def __init__(self, wled: FakeWled, port: int, refused: Callable[[Exception], None]) -> None:
        self.wled, self.port, self.refused, self.closed = wled, port, refused, False

    def sendto(self, data: bytes) -> None:
        assert not self.closed
        self.wled.arrived(self.port, bytes(data))

    def close(self) -> None:
        self.closed = True


class FakeBulbs:
    """Lamps on Zigbee as Home Assistant shows them: it learns their state a moment after a command, and the state then carries the command's context."""

    ECHO_S = 0.1

    def __init__(self, hass: HomeAssistant, time: FakeTime) -> None:
        self.hass, self.time = hass, time
        self.calls: list[tuple[float, str, str, dict[str, Any], Context]] = []
        self.answer_s = 0.0  # what a command takes until Home Assistant goes on
        self.fail: Exception | None = None
        self.contexts: dict[str, tuple[Context, float]] = {}
        for service in ("turn_on", "turn_off"):
            hass.services.async_register("light", service, self._handle)

    def add(self, entity_id: str, modes: list[str] | None = None, *, on: bool = True, brightness: int = 90, **attrs: Any) -> None:
        self.hass.states.async_set(
            entity_id, "on" if on else "off",
            {"supported_color_modes": modes or ["color_temp", "xy"], "supported_features": 32, "brightness": brightness if on else None,
             "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6535, **attrs},
        )

    async def _handle(self, call: ServiceCall) -> None:
        data = dict(call.data)
        ids = data.pop("entity_id")
        if ids == "all":
            ids = [state.entity_id for state in self.hass.states.async_all("light") if "supported_color_modes" in state.attributes]
        for entity_id in [ids] if isinstance(ids, str) else ids:
            self.calls.append((self.time.now(), entity_id, call.service, data, call.context))
            if self.fail is not None:
                raise self.fail
            self.contexts[entity_id] = (call.context, self.time.now())
            asyncio.get_running_loop().create_task(self._echo(entity_id, call.service, data))
        if self.answer_s:
            await self.time.sleep(self.answer_s)

    async def _echo(self, entity_id: str, service: str, data: dict[str, Any]) -> None:
        await self.time.sleep(self.ECHO_S)
        self.report(entity_id, service == "turn_on", **{k: v for k, v in data.items() if k != "transition"})

    def report(self, entity_id: str, on: bool, **attrs: Any) -> None:
        """The lamp says how it is. Home Assistant gives the state the context of the last command, if that was within five seconds."""
        old = self.hass.states.get(entity_id)
        context, at = self.contexts.get(entity_id, (Context(), -1e9))
        self.hass.states.async_set(
            entity_id, "on" if on else "off", {**(old.attributes if old else {}), **attrs, **({} if on else {"brightness": None})},
            context=context if self.time.now() - at < 5 else Context(),
        )

    def of(self, entity_id: str, since: float = -1e9) -> list[tuple[float, str, dict[str, Any]]]:
        return [(at, service, data) for at, e, service, data, _ in self.calls if e == entity_id and at >= since]


class FakeRunner:
    """The part of a ShowRunner that the lamps use, on a clock that the test moves."""

    def __init__(self, time: FakeTime, *, delay: float = 0.0, title: str = SONG["title"]) -> None:
        self.time = time
        self.clock = PushedClock(Track("", title, SONG["artist"], "", SONG["duration"]), time)
        self.delay = delay
        self.state = "waiting"
        self.done = False
        self.lamps: Any = None

    def lane_time(self, offset: float) -> float:
        return self.clock.position() - self.delay + offset

    def deadline(self, t: float, offset: float) -> float:
        return self.clock.mono_at(t + self.delay - offset)

    def play(self, position: float) -> float:
        """The song plays from `position` on. Returns the moment at which its first second is heard."""
        was = self.state
        kind = self.clock.push(position, True)
        self.state = "playing"
        self.lamps.poke("start" if was == "waiting" else kind or "glide")
        return self.time.now() - position + self.delay

    def end(self) -> None:
        """The song is over, as `ShowRunner.stop` tells it."""
        self.state, self.done = "ended", True
        self.lamps.leave(self)

    def pause(self) -> None:
        self.clock.push(self.clock.position(), False)
        self.state = "paused"
        self.lamps.poke("pause")
