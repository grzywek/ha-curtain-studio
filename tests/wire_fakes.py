"""A fake board: ESPHome's light in Home Assistant and the network port that receives the pictures. Nothing leaves the test."""

from __future__ import annotations

import asyncio
import struct
import zlib
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio.clock import TimeSource
from custom_components.curtain_studio.wire import EFFECT, WiredLink

BOARD = "CC:CC:CC:CC:CC:03"
HOST = "192.0.2.7"  # an address for documentation: it belongs to nobody
EFFECTS = ["None", EFFECT, "Rainbow", "Twinkle"]


class FakePlayer:
    """The part of the board that shows pictures by its own clock, as playback.h does it: tests/test_ahead.py gives the real one the same bytes.

    `firmware`: whether the board has it. `online`: whether messages get through; without them, the connection seems to be open.
    `shown` has every picture with our time when it was shown."""

    STARTED = 880.0  # our clock shows so much more than the board's

    def __init__(self, board: FakeBoard, size: int = 64_000) -> None:
        self.board, self.time, self.size = board, board.time, size
        self.firmware, self.online = False, True
        self.slow_s = 0.0  # what the first answer after a connection takes
        self.pause: Callable[[], float] = lambda: 0.5  # between two messages about what it shows
        self.opened = 0
        self.log: list[tuple[float, bytes]] = []  # what arrived, and when by the board's clock; b"": a new connection
        self.shown: list[tuple[float, int, bytes]] = []
        self.missed = self.taken = self.freed = 0
        self.wire: _Wire | None = None
        self.forget(0)

    def forget(self, stream: int) -> None:
        """Like a restart, or another stream."""
        self.stream, self.playing, self.last = stream, False, -1
        self.freed = self.taken
        self.parts: list[tuple[int, int, int, bytes]] = []
        self.unpacked: dict[int, bytes] = {}
        self.zero, self.step, self.at = 0.0, 1.0, self.time.now()

    def restart(self) -> None:
        self.forget(0)
        self.taken = self.freed = self.missed = 0
        self.wire = None

    async def open(self, protocol: Any, host: str, port: int) -> _Wire:
        self.opened += 1
        if not self.online:
            raise OSError("no route to host")
        if not self.firmware:
            raise ConnectionRefusedError("[Errno 111] Connection refused")
        assert (host, port) == (HOST, 21325)
        self.wire = wire = _Wire(self, protocol())
        self.log.append((self.clock(), b""))
        self.tell(128, struct.pack("<BHI", 1, 400, self.size))
        self.tell_state()
        wire.task = asyncio.get_running_loop().create_task(self._tell_often(wire))
        return wire

    def clock(self) -> float:
        return self.time.now() - self.STARTED

    async def _tell_often(self, wire: _Wire) -> None:
        while self.wire is wire:
            await self.time.sleep(self.pause())
            self.go_on()
            if self.wire is wire:
                self.tell_state()

    def tell(self, kind: int, body: bytes) -> None:
        if self.online and self.wire is not None:
            self.wire.protocol.data_received(struct.pack("<BBH", kind, 0, len(body)) + body)

    def tell_state(self) -> None:
        end = self.parts[-1][0] + self.parts[-1][1] if self.parts else max(self.unpacked, default=-1) + 1
        flags = self.playing | 2 * self.board.takes_pictures
        self.tell(130, struct.pack("<IIiIIIIB", self.stream, end, self.last, self.taken, self.freed, len(self.shown), self.missed, flags))

    async def _answer_late(self, token: bytes, seconds: float) -> None:
        await self.time.sleep(seconds)
        self.tell(129, token + struct.pack("<Q", round(self.clock() * 1e6)))

    def go_on(self) -> None:
        """Show what was due since the last look."""
        now = self.time.now()
        if not self.board.takes_pictures and self.playing:
            self.forget(self.stream)
        while self.playing:
            number = max(self.last + 1, int(-(-(self.at - self.STARTED - self.zero) // self.step)))
            due = max(self.at, self.zero + self.STARTED + number * self.step)
            if due > now:
                break
            self.at = due
            while self.parts and number not in self.unpacked and self.parts[0][0] <= number:
                first, count, size, packed = self.parts.pop(0)
                raw = zlib.decompress(packed)
                self.unpacked = {first + n: raw[n * 1200 : (n + 1) * 1200] for n in range(count)}
                self.freed += size
            if number not in self.unpacked:
                self.at = due + self.step / 2  # nothing for this one: the picture before stays
                continue
            self.missed += number - self.last - 1 if self.last >= 0 else 0
            self.last = number
            self.shown.append((due, number, self.unpacked[number]))
        self.at = now

    def arrived(self, data: bytes) -> None:
        self.go_on()
        self.log.append((self.clock(), data))
        kind, _zero, length = struct.unpack_from("<BBH", data)
        body = data[4:]
        assert length == len(body)
        if kind == 1:
            slow, self.slow_s = self.slow_s, 0.0
            if slow:
                asyncio.get_running_loop().create_task(self._answer_late(body, slow))
            else:
                self.tell(129, body + struct.pack("<Q", round(self.clock() * 1e6)))
            return
        if kind == 2:
            stream, zero, step = struct.unpack("<IqI", body)
            if stream != self.stream:
                self.forget(stream)
            self.zero, self.step, self.playing = zero / 1e6, step / 1e9, True
        elif kind == 3:
            first, count = struct.unpack_from("<IB", body)
            self.parts.append((first, count, len(body) - 5, body[5:]))
            self.taken += len(body) - 5
            assert self.taken - self.freed <= self.size, "there is no room for so much"
        elif kind == 4:
            (first,) = struct.unpack("<I", body)
            while self.parts and self.parts[-1][0] >= first:
                self.freed += self.parts.pop()[2]
            if self.parts:
                start, count, size, packed = self.parts[-1]
                self.parts[-1] = start, min(count, first - start), size, packed
            self.unpacked = {n: picture for n, picture in self.unpacked.items() if n < first}
        else:
            assert kind == 5
            self.forget(self.stream)
        self.tell_state()

    def rows(self, number: int = -1, first: str = "right") -> bytes:
        return in_rows(self.shown[number][2], first)


class _Wire:
    def __init__(self, player: FakePlayer, protocol: Any) -> None:
        self.player, self.protocol = player, protocol
        self.task: asyncio.Task | None = None

    def write(self, data: bytes) -> None:
        if self.player.online and self.player.wire is self:
            self.player.arrived(data)

    def close(self) -> None:
        if self.task is not None:
            self.task.cancel()
        if self.player.wire is self:
            self.player.wire = None

    abort = close


def in_rows(sent: bytes, first: str = "right") -> bytes:
    """A picture as it was before the wiring: red, green and blue in rows from the top left."""
    out = bytearray(1200)
    for i in range(400):
        strand, y = divmod(i, 20)
        x = strand if first == "left" else 19 - strand
        out[(y * 20 + x) * 3 : (y * 20 + x) * 3 + 3] = sent[i * 3 : i * 3 + 3]
    return bytes(out)


class FakeBoard:
    """Takes pictures only while its light runs the effect "Curtain Studio", as the real one does.

    `deaf`: it refuses them although the light says so. `calls` are the light's service calls, `packets` what arrived."""

    def __init__(self, hass: HomeAssistant, time: TimeSource, *, name: str = "Living room curtain", mac: str = BOARD) -> None:
        self.hass = hass
        self.time = time
        self.deaf = self.unreachable = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.packets: list[tuple[float, bytes]] = []
        self.refused: Any = None
        self.opened: list[tuple[str, int]] = []
        self.closed = 0
        self.entry = MockConfigEntry(domain="esphome", unique_id=mac.lower(), data={"host": HOST, "port": 6053}, title=name)
        self.entry.add_to_hass(hass)
        self.device = dr.async_get(hass).async_get_or_create(
            config_entry_id=self.entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, mac)}, name=name
        )
        self.light = er.async_get(hass).async_get_or_create(
            "light", "esphome", f"{mac}-light-curtain", config_entry=self.entry, device_id=self.device.id,
            original_name="Curtain", capabilities={"effect_list": EFFECTS}, suggested_object_id=name,
        )
        self.entity_id = self.light.entity_id
        self.player = FakePlayer(self)
        self.report("off")
        self.listen()

    def listen(self) -> None:
        """Take light.turn_on and turn_off, also from a light platform that is set up later (call it again then)."""
        for service in ("turn_on", "turn_off"):
            self.hass.services.async_register("light", service, self._serve)

    def report(self, state: str, effect: str | None = None, brightness: int | None = None) -> None:
        """The light's state, as ESPHome reports it. A test calls it for what a person does."""
        attributes = {} if state == "unavailable" else {"effect_list": EFFECTS, "effect": effect, "brightness": brightness}
        self.hass.states.async_set(self.entity_id, state, attributes)

    async def _serve(self, call: ServiceCall) -> None:
        entities = call.data["entity_id"]
        assert self.entity_id in ([entities] if isinstance(entities, str) else entities)
        data = {k: v for k, v in call.data.items() if k != "entity_id"}
        self.calls.append((call.service, data))
        if call.service == "turn_off":
            self.report("off")
        else:
            self.report("on", data.get("effect"), data.get("brightness"))

    @property
    def takes_pictures(self) -> bool:
        state = self.hass.states.get(self.entity_id)
        return state.state == "on" and state.attributes["effect"] == EFFECT and not self.deaf

    # ------------------------------------------------------------------ the network port
    async def open(self, host: str, port: int, refused: Any) -> FakeBoard:
        self.opened.append((host, port))
        if self.unreachable:
            raise OSError("no route to host")
        self.refused = refused
        return self

    def sendto(self, data: bytes) -> None:
        if self.takes_pictures:
            self.packets.append((self.time.now(), bytes(data)))
        else:
            self.refused(ConnectionRefusedError("[Errno 111] Connection refused"))

    def close(self) -> None:
        self.closed += 1

    # ------------------------------------------------------------------ reading
    def link(self, address: str = BOARD, **options: Any) -> WiredLink:
        return WiredLink(self.hass, address, "Living room", self.light.id, connect=self.open, connect_player=self.player.open, time=self.time, **options)

    @property
    def times(self) -> list[float]:
        return [at for at, _data in self.packets]

    def lit(self, number: int = -1, first: str = "right") -> dict[tuple[int, int], tuple[int, int, int]]:
        """The LEDs of a picture that are not dark, by column and row as seen from the front."""
        data = self.packets[number][1]
        assert data[:2] == bytes((2, 255)) and len(data) == 1202
        out = {}
        for i in range(400):
            strand, y = divmod(i, 20)
            color = tuple(data[2 + i * 3 : 5 + i * 3])
            if any(color):
                out[strand if first == "left" else 19 - strand, y] = color
        return out

    def rows(self, number: int = -1, first: str = "right") -> bytes:
        """A picture as it was before the wiring: red, green and blue in rows from the top left."""
        return in_rows(self.packets[number][1][2:], first)

    def showing(self, at: float, first: str = "right") -> bytes:
        """The last picture that was sent at `at` or before."""
        return self.rows(max(k for k, sent in enumerate(self.times) if sent <= at + 1e-9), first)

    def light_sum(self, number: int = -1) -> int:
        return sum(self.packets[number][1][2:])
