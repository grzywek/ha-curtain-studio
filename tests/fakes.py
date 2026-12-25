"""Fakes for show tests: a virtual clock, a curtain link, lights, scenes, a media player."""

from __future__ import annotations

import asyncio
import heapq
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall

from custom_components.curtain_studio import protocol as proto
from custom_components.curtain_studio.clock import TimeSource

PLAYER = "media_player.kitchen"
SONG = {
    "title": "Last Christmas",
    "artist": "Wham!",
    "duration": 60.0,
    "uris": ["spotify://track/2FRnf9qhLbvw8fu4IBXx78"],
}


class FakeTime(TimeSource):
    """Virtual time: nothing sleeps for real; the test moves the clock forward.

    `advance` wakes every sleeper whose moment has come, in order, and lets the
    event loop run after each one, so a show plays out exactly as it would in
    real time, only instantly."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start
        self._mono0 = start
        self._utc0 = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)
        self._sleepers: list[tuple[float, int, asyncio.Future]] = []
        self._seq = 0
        self.work_s = 0.0  # what a calculation takes: more than nothing for a slow computer

    async def work(self, func: Any, *args: Any) -> Any:
        """Calculate at once, and let `work_s` of virtual time pass."""
        result = func(*args)
        if self.work_s:
            await self.sleep(self.work_s)
        return result

    def now(self) -> float:
        return self._now

    def utcnow(self) -> datetime:
        return self._utc0 + timedelta(seconds=self._now - self._mono0)

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future = asyncio.get_running_loop().create_future()
        self._seq += 1
        heapq.heappush(self._sleepers, (self._now + seconds, self._seq, future))
        await future

    async def settle(self, rounds: int = 60) -> None:
        for _ in range(rounds):
            await asyncio.sleep(0)

    async def advance(self, seconds: float) -> None:
        await self.run_until(self._now + seconds)

    async def run_until(self, target: float) -> None:
        await self.settle()
        while self._sleepers and self._sleepers[0][0] <= target + 1e-12:
            when, _seq, future = heapq.heappop(self._sleepers)
            if future.done():
                continue
            self._now = max(self._now, when)
            future.set_result(None)
            await self.settle()
        self._now = max(self._now, target)
        await self.settle()


class FakeLink:
    """A CurtainLink without Bluetooth: every message is kept with its virtual time.

    Each write costs `write_s` of virtual time, like a real Bluetooth write."""

    def __init__(self, time: FakeTime, address: str, *, write_s: float = 0.008, command_s: float = 0.05) -> None:
        self.time = time
        self.address = address
        self.name = "Fake curtain"
        self.write_s = write_s
        self.command_s = command_s
        self.state: dict[str, Any] = {"power": True}
        self.info = None
        self.available = True
        self.connected = True
        self.last_error = None
        self.lock = asyncio.Lock()
        self.sent: list[tuple[float, bytes]] = []
        self.commands: list[tuple[float, str, tuple]] = []
        self._listeners: set = set()

    def add_listener(self, cb):
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    @asynccontextmanager
    async def session(self, *, pictures: bool = False) -> AsyncIterator[FakeLink]:
        async with self.lock:
            yield self

    async def send(self, message: bytes) -> None:
        self.sent.append((self.time.now(), bytes(message)))
        await self.time.sleep(self.write_s)

    async def ensure_on(self) -> None:
        pass

    async def _command(self, kind: str, *args: Any) -> None:
        async with self.lock:
            self.commands.append((self.time.now(), kind, args))
            await self.time.sleep(self.command_s)

    async def set_power(self, on: bool) -> None:
        await self._command("power", on)
        self.state["power"] = on

    async def set_color(self, hue: float, saturation: float, brightness: float) -> None:
        await self._command("color", hue, saturation, brightness)
        self.state.update(power=True, mode=proto.MODE_COLOR, hue=hue, saturation=saturation, brightness=brightness)

    async def set_scene(self, number: int, brightness: int, speed: int | None = None) -> None:
        await self._command("scene", number, brightness, speed)
        self.state.update(power=True, mode=proto.MODE_SCENE, scene=number, brightness=brightness)

    async def set_music(self, **options: Any) -> None:
        await self._command("music", options)

    # -------------------------------------------------------------- reading
    def uploads(self) -> list[dict[str, Any]]:
        """Picture uploads (draw … show packet) and lone show packets, in order."""
        out: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for at, msg in self.sent:
            if msg[1] == proto.CMD_PICTURE:
                payload = msg[3:-1]
                if payload[3] == 0x01:  # the show packet: movement, brightness, speed, 1
                    if current is None:
                        out.append({"kind": "packet", "start": at, "end": at, "brightness": payload[1], "messages": 0})
                    else:
                        current.update(end=at, brightness=payload[1])
                        out.append(current)
                        current = None
                elif payload[3] in (proto.DRAW, proto.CLEAR) and current is None:
                    current = {"kind": "upload", "start": at, "messages": 0}
            elif msg[1] == proto.CMD_PIXELS and current is not None:
                current["messages"] += 1
        return out


class FakeLights:
    """light.turn_on / light.turn_off for test lights: calls are kept with their virtual time."""

    def __init__(self, hass: HomeAssistant, time: FakeTime) -> None:
        self.hass = hass
        self.time = time
        self.calls: list[tuple[float, str, str, dict[str, Any]]] = []
        hass.services.async_register("light", "turn_on", self._handle)
        hass.services.async_register("light", "turn_off", self._handle)

    def add(self, entity_id: str, modes: list[str], *, on: bool = True, brightness: int = 128) -> None:
        self.hass.states.async_set(
            entity_id, "on" if on else "off", {"supported_color_modes": modes, "brightness": brightness, "friendly_name": entity_id}
        )

    async def _handle(self, call: ServiceCall) -> None:
        data = dict(call.data)
        entity_ids = data.pop("entity_id")
        for entity_id in entity_ids if isinstance(entity_ids, list) else [entity_ids]:
            self.calls.append((self.time.now(), entity_id, call.service, data))
            old = self.hass.states.get(entity_id)
            attrs = dict(old.attributes) if old else {}
            if "brightness_pct" in data:
                attrs["brightness"] = round(data["brightness_pct"] * 2.55)
            self.hass.states.async_set(entity_id, "on" if call.service == "turn_on" else "off", attrs)

    def of(self, entity_id: str) -> list[tuple[float, str, dict[str, Any]]]:
        return [(at, service, data) for at, e, service, data in self.calls if e == entity_id]


class FakeScenes:
    """scene.create / scene.turn_on / scene.delete: snapshots the lights' states and restores them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.saved: dict[str, dict[str, Any]] = {}
        for service in ("create", "turn_on", "delete"):
            hass.services.async_register("scene", service, self._handle)

    async def _handle(self, call: ServiceCall) -> None:
        data = dict(call.data)
        self.calls.append((call.service, data))
        if call.service == "create":
            self.saved[f"scene.{data['scene_id']}"] = {
                e: self.hass.states.get(e) for e in data["snapshot_entities"]
            }
        elif call.service == "turn_on":
            entity = data["entity_id"] if isinstance(data["entity_id"], str) else data["entity_id"][0]
            for entity_id, state in self.saved[entity].items():
                self.hass.states.async_set(entity_id, state.state, state.attributes)
        elif call.service == "delete":
            entity = data["entity_id"] if isinstance(data["entity_id"], str) else data["entity_id"][0]
            self.saved.pop(entity, None)


def set_player(
    hass: HomeAssistant,
    time: FakeTime,
    state: str = "playing",
    position: float | None = 0.0,
    *,
    content_id: str = SONG["uris"][0],
    title: str = SONG["title"],
    artist: str = SONG["artist"],
    duration: float = SONG["duration"],
    entity_id: str = PLAYER,
    volume: float | None = 0.3,
    muted: bool = False,
) -> None:
    """The media player, a Music Assistant player, reports `position` as of now."""
    attrs: dict[str, Any] = {
        "media_content_id": content_id,
        "media_title": title,
        "media_artist": artist,
        "media_duration": duration,
        "mass_player_type": "player",
        "is_volume_muted": muted,
    }
    if volume is not None:
        attrs["volume_level"] = volume
    if position is not None:
        attrs["media_position"] = position
        attrs["media_position_updated_at"] = time.utcnow()
    hass.states.async_set(entity_id, state, attrs)


def frame_of(color: int, *, lit: int = 400) -> list[int]:
    """A picture with `lit` pixels of one colour, the rest off."""
    return [color] * lit + [254] * (400 - lit)


def picture(color: int, *, lit: int = 400) -> dict[str, Any]:
    return {"type": "picture", "frame": frame_of(color, lit=lit)}
