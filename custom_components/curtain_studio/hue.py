"""The fast mode of a Hue bridge (Hue Entertainment, API version 2), for lamps that play with the music (docs/adr/043).

A command through Home Assistant takes a different time for every lamp, and the bridge takes only a few a second. On 2026-12-30 the owner saw his three
ceiling lamps miss a flash now and then, or come late. In its fast mode the bridge takes the light of all lamps in one small packet, 50 times a second, and
passes it on to all of them at the same moment.

- **The key.** The bridge gives one to whoever asks right after somebody has pressed its button (`pair`). It comes in two parts: one for the bridge's web
  API and one for the encrypted connection (dtls.py). Home Assistant's own integration has only the first one, so we need a key of our own.
- **The area.** The bridge streams to an "entertainment area" with up to ten lamps. We make one of our own, called NAME, with the lamps that play here.
- **The stream.** `HueStream` has the lamps that take part at the moment (`join`, `leave`). It starts the area with the first one and ends it after the last.
- **Lamps that take no part.** While the bridge streams, it ignores every other command for all lamps of the area, but reports them to Home Assistant as done. On
  2026-12-31, the owner's lamp was white in Home Assistant and stayed coloured on his ceiling. So the stream shows for these lamps what Home Assistant says.

If anything fails, the lamps play through Home Assistant as before (bulbs.py), and the stream tries again with the next song.
"""

from __future__ import annotations

import asyncio
import logging
import re
import struct
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple

import aiohttp
import voluptuous as vol
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import dtls
from .clock import REAL_TIME, TimeSource
from .lamp_plan import Level, light

_LOGGER = logging.getLogger(__name__)

NAME = "Curtain Studio"
APP = "curtain_studio#home_assistant"  # the bridge lists its keys under such names
PORT = 2100
MOST_LAMPS = 10  # in one area
SLOT_S = 1 / 50
ANSWER_S = 5.0
QUIET_S = 1.0
OVER_S = 0.5  # a lamp passes over from the show to normal light and back
NOT_PRESSED = 101  # the bridge's number for "link button not pressed"
UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

Call = Callable[[str, str, Any], Awaitable[tuple[Any, dict[str, str]]]]  # method, path, body → the answer and its headers
Draw = Callable[[], Level | None]


class HueError(ValueError):
    """The bridge refuses or cannot be reached. The text is for the owner."""


class Lamp(NamedTuple):
    """A Hue lamp of Home Assistant."""

    bridge: str  # the bridge's id
    host: str
    light: str  # the lamp's id on the bridge


def lamp_of(hass: HomeAssistant, entity_id: str) -> Lamp | None:
    """Which lamp on which Hue bridge an entity is. None: it is none, or its bridge is too old for the fast mode."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.platform != "hue" or not UUID.fullmatch(entry.unique_id):
        return None
    bridge = hass.config_entries.async_get_entry(entry.config_entry_id) if entry.config_entry_id else None
    if bridge is None or not bridge.unique_id or not bridge.data.get("host"):
        return None
    return Lamp(bridge.unique_id, bridge.data["host"], entry.unique_id)


def web(hass: HomeAssistant, host: str, key: str | None = None) -> Call:
    """The bridge's web API. Its certificate is signed by Philips for the bridge's id and not for its address, so it is not checked, as in Home
    Assistant's own integration. Raises HueError."""

    async def call(method: str, path: str, body: Any = None) -> tuple[Any, dict[str, str]]:
        session = async_get_clientsession(hass, verify_ssl=False)
        try:
            async with session.request(
                method, f"https://{host}{path}", json=body, headers={"hue-application-key": key} if key else {}, timeout=aiohttp.ClientTimeout(total=ANSWER_S),
            ) as reply:
                answer = await reply.json(content_type=None) if reply.content_length != 0 else None
                headers = {name.lower(): value for name, value in reply.headers.items()}
                if reply.status in (401, 403):
                    raise HueError("The Hue bridge no longer recognizes Curtain Studio. Disconnect it here, press its button, then connect it again.")
                if reply.status >= 400:
                    raise HueError(f"The Hue bridge refused: {_errors(answer) or f'HTTP {reply.status}'}")
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
            raise HueError(f"The Hue bridge at {host} does not answer. {err}".strip()) from err
        return answer, headers

    return call


def _errors(answer: Any) -> str:
    found = answer.get("errors") if isinstance(answer, dict) else None
    return "; ".join(str(each.get("description")) for each in found or [] if isinstance(each, dict))[:300]


async def pair(call: Call) -> dict[str, str]:
    """A key for Curtain Studio, if somebody has just pressed the bridge's button. Raises HueError."""
    answer, _ = await call("POST", "/api", {"devicetype": APP, "generateclientkey": True})
    first = answer[0] if isinstance(answer, list) and answer and isinstance(answer[0], dict) else {}
    if (made := first.get("success")) and made.get("username") and made.get("clientkey"):
        return {"key": made["username"], "client_key": made["clientkey"]}
    error = first.get("error") or {}
    if error.get("type") == NOT_PRESSED:
        raise HueError("The button is not pressed yet. Press the large round button on the bridge, then click Connect within 30 seconds.")
    raise HueError(f"The Hue bridge gave no key: {error.get('description') or 'it did not say why'}")


class Area(NamedTuple):
    id: str
    channels: dict[str, list[int]]  # the lamps' ids and their channels in a packet


def _data(answer: Any) -> list[dict[str, Any]]:
    return [each for each in (answer or {}).get("data") or [] if isinstance(each, dict)] if isinstance(answer, dict) else []


async def area(call: Call, lights: list[str]) -> Area:
    """Our area on the bridge with exactly these lamps. It is made or changed if needed. Raises HueError."""
    owners = {each["id"]: each["owner"]["rid"] for each in _data((await call("GET", "/clip/v2/resource/light", None))[0])}
    services = {each["owner"]["rid"]: each["id"] for each in _data((await call("GET", "/clip/v2/resource/entertainment", None))[0]) if each.get("renderer")}
    wanted = {services[owners[one]]: one for one in lights if owners.get(one) in services}
    if not wanted:
        raise HueError("None of these lamps can play in the bridge's fast mode.")
    wanted = dict(list(wanted.items())[:MOST_LAMPS])
    path = "/clip/v2/resource/entertainment_configuration"
    ours = next((each for each in _data((await call("GET", path, None))[0]) if (each.get("metadata") or {}).get("name") == NAME), None)
    places = [
        {"service": {"rid": service, "rtype": "entertainment"}, "positions": [{"x": round(2 * (n + 0.5) / len(wanted) - 1, 3), "y": 0.0, "z": 1.0}]}
        for n, service in enumerate(wanted)
    ]
    if ours is None:
        made = _data((await call("POST", path, {
            "type": "entertainment_configuration", "metadata": {"name": NAME}, "configuration_type": "music", "stream_proxy": {"mode": "auto"},
            "locations": {"service_locations": places},
        }))[0])
        if not made:
            raise HueError("The Hue bridge did not make an area for Curtain Studio.")
        found = made[0]["rid"]
    else:
        found = ours["id"]
        if {member["service"]["rid"] for channel in ours.get("channels") or [] for member in channel.get("members") or []} != set(wanted):
            await call("PUT", f"{path}/{found}", {"locations": {"service_locations": places}})
        else:
            return Area(found, _channels(ours, wanted))
    now = _data((await call("GET", f"{path}/{found}", None))[0])
    if not now:
        raise HueError("The Hue bridge lost the area for Curtain Studio.")
    return Area(found, _channels(now[0], wanted))


def _channels(configuration: dict[str, Any], wanted: dict[str, str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for channel in configuration.get("channels") or []:
        for member in channel.get("members") or []:
            if (lamp := wanted.get(member["service"]["rid"])) is not None:
                out.setdefault(lamp, []).append(int(channel["channel_id"]))
    return out


# ------------------------------------------------------------------ a packet
def _place(share: Level) -> tuple[float, float]:
    """Linear light with the colours of a screen (sRGB) as a point in the CIE diagram."""
    r, g, b = share
    x, y, z = 0.4124 * r + 0.3576 * g + 0.1805 * b, 0.2126 * r + 0.7152 * g + 0.0722 * b, 0.0193 * r + 0.1192 * g + 0.9505 * b
    total = x + y + z
    return (0.3127, 0.3290) if total < 1e-9 else (x / total, y / total)


class Spot(NamedTuple):
    """A lamp's light as Home Assistant knows it: a place in the CIE diagram, and brightness from 0 to 1."""

    x: float
    y: float
    brightness: float


def ordinary(state: State | None) -> Spot | None:
    """What a lamp shows by its state in Home Assistant. None: nobody knows."""
    if state is None or state.state not in (STATE_ON, STATE_OFF):
        return None
    x, y = state.attributes.get("xy_color") or (0.3127, 0.3290)
    brightness = state.attributes.get("brightness")
    return Spot(x, y, 0.0 if state.state == STATE_OFF else 1.0 if brightness is None else brightness / 255)


async def show(hass: HomeAssistant, state: State, context: Context | None = None) -> None:
    """Have a lamp show this state, whatever Home Assistant believes that it shows. After a stream, it stays in the last colour, but Home Assistant has
    heard nothing of the stream: a scene does nothing then, because the lamp seems to be as it should be."""
    data: dict[str, Any] = {"entity_id": state.entity_id}
    if state.state == STATE_ON:
        if state.attributes.get("brightness") is not None:
            data["brightness"] = state.attributes["brightness"]
        if state.attributes.get("color_mode") == "color_temp" and state.attributes.get("color_temp_kelvin"):
            data["color_temp_kelvin"] = state.attributes["color_temp_kelvin"]
        elif state.attributes.get("xy_color"):
            data["xy_color"] = state.attributes["xy_color"]
    try:
        await hass.services.async_call("light", "turn_on" if state.state == STATE_ON else "turn_off", data, blocking=True, context=context)
    except (HomeAssistantError, vol.Invalid) as err:
        _LOGGER.warning("%s may not show what it should after the song: %s", state.entity_id, err)


def spot(level: Level) -> Spot:
    """A level of a show in the same form."""
    return Spot(*_place((light(level[0]), light(level[1]), light(level[2]))), max(level))


def between(start: Spot, to: Spot, share: float) -> Spot:
    """On the way from one light to another. Darkness has no colour of its own."""
    a, b = (start if start.brightness else to), (to if to.brightness else start)
    return Spot(a.x + (b.x - a.x) * share, a.y + (b.y - a.y) * share, start.brightness + (to.brightness - start.brightness) * share)


def packet(area_id: str, number: int, levels: dict[int, Level | Spot]) -> bytes:
    """The light of all channels, as places in the CIE diagram and brightness (Hue Entertainment, version 2 of its messages). A level is what a lamp is
    set to, as for Home Assistant (lamp_plan.level)."""
    out = [b"HueStream\x02\x00", bytes((number & 0xFF, 0, 0, 1, 0)), area_id.encode("ascii")]
    for channel, level in sorted(levels.items(), key=lambda each: each[0]):
        x, y, most = level if isinstance(level, Spot) else spot(level)
        out.append(struct.pack(">BHHH", channel, *(min(0xFFFF, max(0, round(0xFFFF * value))) for value in (x, y, most))))
    return b"".join(out)


# ------------------------------------------------------------------ the stream
class HueStream:
    """One bridge. `works` says whether its lamps get their light through the stream now."""

    def __init__(
        self, hass: HomeAssistant, bridge: str, host: str, keys: dict[str, str], *, time: TimeSource = REAL_TIME, call: Call | None = None,
        connect: Callable[[str, int, bytes, bytes], Awaitable[Any]] = dtls.connect, changed: Callable[[], None] | None = None,
    ) -> None:
        self.hass, self.bridge, self.host, self.keys, self.time = hass, bridge, host, keys, time
        self.wanted: list[str] = []  # the lamps of the settings: the area has all of them from the beginning
        self.entities: dict[str, str] = {}  # and what they are called in Home Assistant
        self.works, self.problem, self.packets = False, "", 0
        self.settled = asyncio.Event()  # it works, or it has given up for this song
        self._call, self._connect, self._changed = call or web(hass, host, keys["key"]), connect, changed
        self._lamps: dict[str, Draw] = {}
        self._played: set[str] = set()  # lamps that took part, and that their players put back afterwards
        self._task: asyncio.Task | None = None
        self._ending: asyncio.Task | None = None  # the last one, on its way to its end
        self._over = asyncio.Event()  # no stream runs
        self._over.set()

    def join(self, lamp: str, draw: Draw) -> None:
        """A lamp takes part. `draw` gives its level whenever a packet is due, or None while it should be left alone."""
        self._lamps[lamp] = draw
        self._played.add(lamp)
        if self._task is None:
            self.settled.clear()
            self._over.clear()
            self._task = self.hass.async_create_background_task(self._run(), name=f"curtain_studio hue {self.host}", eager_start=False)

    async def leave(self, lamp: str, *, taken: bool = False) -> None:
        """A lamp takes part no more. After the last one, the bridge gets its lamps back. Safe to call more than once. `taken`: somebody uses it."""
        self._lamps.pop(lamp, None)
        if taken:
            self._played.discard(lamp)
        if self._lamps:
            return
        if (task := self._task) is not None:
            self._task = None
            self._ending = task
            task.cancel()
        if self._ending is not None:
            await asyncio.gather(self._ending, return_exceptions=True)

    async def quiet(self) -> None:
        """Wait until the stream has ended, because the bridge does not listen to anybody else before. Not for long: other lamps may go on."""
        await self.time.wait([self._over], QUIET_S)

    def _tell(self, works: bool, problem: str = "") -> None:
        if problem and problem != self.problem:
            _LOGGER.warning("Curtain Studio: %s", problem)
        self.works, self.problem = works, problem
        self.settled.set()
        if self._changed is not None:
            self._changed()

    async def _run(self) -> None:
        found = connection = None
        try:
            found = await area(self._call, self.wanted or list(self._lamps))
            path = f"/clip/v2/resource/entertainment_configuration/{found.id}"
            _, headers = await self._call("GET", "/auth/v1", None)
            await self._call("PUT", path, {"action": "start"})
            connection = await self._connect(self.host, PORT, headers.get("hue-application-id", self.keys["key"]).encode(), bytes.fromhex(self.keys["client_key"]))
            self._tell(True)
            await self._stream(found, connection)
        except asyncio.CancelledError:
            raise
        except (HueError, dtls.DtlsError, OSError, KeyError, ValueError) as err:
            self._tell(False, str(err) if isinstance(err, HueError) else f"The fast connection to the Hue bridge failed, so its lamps play through Home Assistant: {err}")
        except Exception as err:  # noqa: BLE001 - the lamps go on through Home Assistant
            _LOGGER.exception("The stream to the Hue bridge ended")
            self._tell(False, f"The fast connection to the Hue bridge failed, so its lamps play through Home Assistant: {err}")
        finally:
            self.works = False
            if connection is not None:
                connection.close()
            try:
                if found is not None:
                    await self._end(f"/clip/v2/resource/entertainment_configuration/{found.id}")
            finally:  # the last lamp may leave while the end is on its way
                self._over.set()
                if found is not None:
                    self._settle([lamp for lamp in found.channels if lamp not in self._played])
                self._played = set(self._lamps)

    def _settle(self, lamps: list[str]) -> None:
        """The bridge did not carry out what somebody wanted from these lamps while it streamed, although Home Assistant shows it. So they are told again."""

        for lamp in lamps:
            if (entity := self.entities.get(lamp)) and (state := self.hass.states.get(entity)) is not None and state.state in (STATE_ON, STATE_OFF):
                self.hass.async_create_background_task(show(self.hass, state), name=f"curtain_studio hue {entity}", eager_start=False)

    async def _end(self, path: str) -> None:
        """Without it, the bridge keeps the lamps for ten more seconds."""

        async def stop() -> None:
            try:
                await self._call("PUT", path, {"action": "stop"})
            except HueError as err:
                _LOGGER.debug("The Hue bridge ends the stream by itself: %s", err)

        await asyncio.shield(self.hass.async_create_background_task(stop(), name="curtain_studio hue end", eager_start=False))

    async def _stream(self, found: Area, connection: Any) -> None:
        slot = self.time.now()
        shown: dict[str, tuple[Any, Spot]] = {}  # for each lamp whose light it showed last, and the light
        ways: dict[str, tuple[Spot, float]] = {}  # lamps on their way from a light, and since when
        while not connection.lost:
            now, levels = self.time.now(), {}
            for lamp, channels in found.channels.items():
                draw = self._lamps.get(lamp)
                level = draw() if draw is not None else None
                if level is not None:
                    whose, to = "show", spot(level)
                else:  # it does not take part. The bridge ignores all commands while it streams, so the stream has to carry them out
                    whose = to = ordinary(self.hass.states.get(self.entities.get(lamp, "")))
                    if to is None:
                        continue
                if lamp in shown and shown[lamp][0] != whose:
                    ways[lamp] = shown[lamp][1], now
                if lamp in ways:
                    start, since = ways[lamp]
                    if now - since < OVER_S:
                        to = between(start, to, (now - since) / OVER_S)
                    else:
                        del ways[lamp]
                shown[lamp] = whose, to
                levels.update(dict.fromkeys(channels, to))
            connection.send(packet(found.id, self.packets, levels))
            self.packets += 1
            now = self.time.now()
            slot = max(slot + SLOT_S, now)
            await self.time.sleep(slot - now)
        raise dtls.DtlsError(connection.lost)


class Bridges:
    """The bridges of the lamps that play here, and our keys for them."""

    def __init__(self, hass: HomeAssistant, time: TimeSource = REAL_TIME, changed: Callable[[], None] | None = None, **drivers: Any) -> None:
        """`drivers`: how the bridge is reached, for tests: `call` gives a `Call` for a host and a key, `connect` is as in dtls.py."""
        self.hass, self.time, self._changed = hass, time, changed
        self.keys: dict[str, dict[str, str]] = {}  # by the bridge's id. They stay in Home Assistant's storage and are told to nobody
        self._streams: dict[str, HueStream] = {}
        self._entities: list[str] = []
        self._web = drivers.get("call") or (lambda host, key: web(hass, host, key))
        self._connect = drivers.get("connect") or dtls.connect

    def arrange(self, entities: list[str]) -> None:
        """The lamps of the settings that are switched on."""
        self._entities = entities

    def _lamps(self) -> dict[str, tuple[str, list[str]]]:
        """For each bridge its address and our lamps on it."""
        out: dict[str, tuple[str, list[str]]] = {}
        for lamp in filter(None, (lamp_of(self.hass, entity) for entity in self._entities)):
            out.setdefault(lamp.bridge, (lamp.host, []))[1].append(lamp.light)
        return out

    def stream(self, entity_id: str) -> tuple[HueStream, str] | None:
        """The stream that a lamp can play through, and its id there. None: it plays through Home Assistant."""
        lamp = lamp_of(self.hass, entity_id)
        if lamp is None or lamp.bridge not in self.keys:
            return None
        wanted = self._lamps().get(lamp.bridge, (lamp.host, []))[1][:MOST_LAMPS]
        if lamp.light not in wanted:
            return None
        found = self._streams.get(lamp.bridge)
        if found is None or found.host != lamp.host or found.keys is not self.keys[lamp.bridge]:
            keys = self.keys[lamp.bridge]
            found = self._streams[lamp.bridge] = HueStream(
                self.hass, lamp.bridge, lamp.host, keys, time=self.time, call=self._web(lamp.host, keys["key"]), connect=self._connect, changed=self._changed,
            )
        found.wanted = wanted
        found.entities = {one.light: entity for entity in self._entities if (one := lamp_of(self.hass, entity)) is not None}
        return found, lamp.light

    def status(self) -> list[dict[str, Any]]:
        """For the page: the bridges of our lamps."""
        out = []
        for bridge, (_host, lamps) in self._lamps().items():
            stream = self._streams.get(bridge)
            out.append({
                "bridge": bridge, "lamps": len(lamps), "connected": bridge in self.keys, "works": stream is not None and stream.works,
                "problem": stream.problem if stream is not None and bridge in self.keys else "",
            })
        return out

    async def pair(self, bridge: str) -> None:
        """Get a key from a bridge whose button was just pressed, and see whether our area can be made. Raises HueError."""
        if (found := self._lamps().get(bridge)) is None:
            raise HueError("No lamp of this Hue bridge plays here. Connect a lamp first.")
        host, lamps = found
        keys = await pair(self._web(host, None))
        await area(self._web(host, keys["key"]), lamps[:MOST_LAMPS])
        self.keys[bridge] = keys

    def forget(self, bridge: str) -> None:
        self.keys.pop(bridge, None)
        self._streams.pop(bridge, None)
