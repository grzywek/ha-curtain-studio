"""Exact beats from Music Assistant's MilkDrop Visualizer plugin (experimental in Music Assistant 2.10).

The plugin's relay (``music_assistant/providers/milkdrop_visualizer/{relay.py,tap.py}`` at tag
2.10.16) serves a WebSocket at ``/milkdrop_visualizer?player=<Music Assistant player id>`` on the
Music Assistant webserver. Read there:

- Authentication depends on the site the request arrives on (``relay._authenticate`` and
  ``webserver/helpers/auth_middleware.py``):
  - On the regular webserver the first message is ``{"type": "auth", "token": ...}``; the relay answers
    ``{"type": "auth_ok"}`` or closes with code 4001 and the reason.
  - On the internal ingress site (172.30.32.x:8094, where Home Assistant's integration connects when
    Music Assistant runs as an add-on) the relay reads no auth message. It asks the auth middleware,
    which accepts an ``Authorization: Bearer <token>`` header there, also from Home Assistant's system
    user; without the header it closes with 4001 "Ingress authentication failed" (the owner's capture
    of 2026-12-12).
  Curtain Studio sends both: the header on the handshake and the auth message. It connects to the URL
  of Home Assistant's Music Assistant entry with that entry's token (``entry.data["url"]``,
  ``entry.data["token"]``). It does not switch to the regular webserver: Music Assistant denies Home
  Assistant's system user there (``auth_middleware.py`` and ``websocket_client.py``).
- Without the plugin the route does not exist, and the webserver answers 404.
- Binary frames: ``[17][ts: int64 BE µs][flags: bit0 = downbeat]`` is one beat;
  ``[22][ts: int64 BE µs][1024 × uint8, 0x80 = zero]`` is a waveform tail. ``ts`` is when the
  frame becomes audible, in the relay's clock (``time.monotonic()`` of the Music Assistant server).
- A beat's ``ts`` is ``anchor + beat / speed``: the beats are the Smart Fades analysis' beats, and
  the anchor comes from the queue's elapsed time (a float) when the track started, resumed or was
  seeked. When the analysis exists, every remaining beat of the track is sent at once (and replayed
  to a viewer that attaches later), so the rest of the song can be planned. A seek re-anchors the
  schedule and sends ``stream/clear`` first.
- Text frames: ``stream/start``, ``stream/clear``, ``stream/end``, ``color`` (the album-art palette),
  ``error`` (``no such player``), and ``server/time`` answering ``client/time``.

collect_beats() connects, syncs the clocks, collects the beats for a few seconds and closes. RelaySession
(below) stays connected while a player plays, for the song captures of capture.py. Beats come
back in Curtain Studio's own monotonic time (the TimeSource's ``now()``), as when they are audible
according to Music Assistant. The relay's wire format is an experimental contract: an unknown
binary tag or a frame of the wrong size fails loudly instead of being skipped.
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .clock import REAL_TIME, TimeSource

_LOGGER = logging.getLogger(__name__)

RELAY_ROUTE = "/milkdrop_visualizer"
BEAT_TAG = 17
WAVE_TAG = 22
WAVE_SAMPLES = 1024
BEAT_FRAME = struct.Struct(">BqB")
FRAME_HEADER = struct.Struct(">Bq")
WAVE_FRAME_SIZE = FRAME_HEADER.size + WAVE_SAMPLES
AUTH_REJECTED = 4001
SYNC_PINGS = 5
WAIT_S = 4.0  # how long to wait for the first beat
QUIET_S = 0.5  # the beats of an analysed track come in one burst; this much silence ends it
CONNECT_TIMEOUT_S = 10.0


class MilkdropProtocolError(HomeAssistantError):
    """The relay sent something its documented wire format does not have."""


@dataclass(frozen=True)
class RelayBeat:
    server_us: int  # when the beat is audible, in the relay's clock
    downbeat: bool


def parse_frame(data: bytes) -> tuple[str, Any]:
    """("beat", RelayBeat) or ("wave", timestamp µs) for one binary frame; anything else raises."""
    if not data:
        raise MilkdropProtocolError("empty binary frame")
    tag = data[0]
    if tag == BEAT_TAG:
        if len(data) != BEAT_FRAME.size:
            raise MilkdropProtocolError(f"beat frame of {len(data)} bytes, expected {BEAT_FRAME.size}")
        _tag, ts, flags = BEAT_FRAME.unpack(data)
        return "beat", RelayBeat(ts, bool(flags & 1))
    if tag == WAVE_TAG:
        if len(data) != WAVE_FRAME_SIZE:
            raise MilkdropProtocolError(f"waveform frame of {len(data)} bytes, expected {WAVE_FRAME_SIZE}")
        return "wave", FRAME_HEADER.unpack_from(data)[1]
    raise MilkdropProtocolError(f"unknown frame tag {tag} ({len(data)} bytes)")


@dataclass
class RelayBeats:
    """What one visit to the relay brought back.

    status: beats, no_beats, not_enabled, no_token, auth, no_player, not_ma_player, unreachable,
    protocol, no_sync.
    """

    status: str
    message: str
    beats: list[tuple[float, bool]] = field(default_factory=list)  # (local monotonic s, downbeat)
    offset_s: float | None = None  # relay clock minus local clock
    rtt_s: float | None = None
    colors: dict[str, Any] | None = None
    waves: int = 0
    events: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "beats": len(self.beats),
            "downbeats": sum(1 for _t, d in self.beats if d),
            "offset_s": self.offset_s,
            "rtt_s": self.rtt_s,
            "waves": self.waves,
            "events": list(self.events),
        }


def relay_target(hass: HomeAssistant, player: str) -> tuple[str, str | None, str] | RelayBeats:
    """(WebSocket URL, token, Music Assistant player id) for a Music Assistant media player."""
    entity = er.async_get(hass).async_get(player)
    if entity is None or entity.platform != "music_assistant" or not entity.config_entry_id:
        return RelayBeats("not_ma_player", f"{player} is not a Music Assistant player.")
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    if entry is None or not entry.data.get("url"):
        return RelayBeats("not_ma_player", f"The Music Assistant entry of {player} has no server URL.")
    base = str(entry.data["url"]).rstrip("/")
    if base.startswith("https://"):
        base = "wss://" + base[len("https://"):]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://"):]
    return f"{base}{RELAY_ROUTE}?player={quote(entity.unique_id)}", entry.data.get("token"), entity.unique_id


async def collect_beats(
    hass: HomeAssistant,
    player: str,
    *,
    time_source: TimeSource = REAL_TIME,
    wait_s: float = WAIT_S,
    quiet_s: float = QUIET_S,
    session: aiohttp.ClientSession | None = None,
    record: list[dict[str, Any]] | None = None,
) -> RelayBeats:
    """Connect to the relay for `player`, sync clocks, collect the beats, close.

    Never raises for a missing plugin, a refused token or an unreachable server: the status
    says which, so the caller can fall back to the fitted grid and show the reason."""
    target = relay_target(hass, player)
    if isinstance(target, RelayBeats):
        return target
    url, token, _player_id = target
    if not token:
        return RelayBeats("no_token", "Home Assistant has no Music Assistant token, so it cannot connect to the MilkDrop Visualizer relay.")
    session = session or async_get_clientsession(hass, verify_ssl=False)
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            # A visit lasts a few seconds, so no heartbeat is needed. The header authenticates on the
            # ingress site; the auth message (below) on the regular webserver.
            ws = await session.ws_connect(url, headers={"Authorization": f"Bearer {token}"})
    except aiohttp.WSServerHandshakeError as err:
        if err.status == 404:
            return RelayBeats("not_enabled", "The MilkDrop Visualizer plugin is off in Music Assistant.")
        return RelayBeats("unreachable", f"Music Assistant rejected the connection to the MilkDrop Visualizer relay ({err.status} {err.message}).")
    except (aiohttp.ClientError, TimeoutError, OSError) as err:
        return RelayBeats("unreachable", f"Could not connect to Music Assistant's MilkDrop Visualizer relay: {err or type(err).__name__}.")
    try:
        result = await _session(ws, token, time_source, wait_s, quiet_s, record)
        if result.status == "no_player":
            result.message = f"The MilkDrop Visualizer relay does not know {player}."
        return result
    finally:
        await ws.close()


MAX_RECORDED = 400


async def _session(
    ws: aiohttp.ClientWebSocketResponse,
    token: str,
    time_source: TimeSource,
    wait_s: float,
    quiet_s: float,
    record: list[dict[str, Any]] | None,
) -> RelayBeats:
    loop = asyncio.get_running_loop()
    result = RelayBeats("no_beats", "")
    beats: list[RelayBeat] = []
    samples: list[tuple[float, float]] = []  # (rtt s, offset s)
    pings = 0

    async def ping() -> None:
        nonlocal pings
        pings += 1
        await ws.send_str(json.dumps({"type": "client/time", "payload": {"client_transmitted": int(time_source.now() * 1_000_000)}}))

    await ws.send_str(json.dumps({"type": "auth", "token": token}))
    started = loop.time()
    last_beat: float | None = None
    while True:
        until = started + wait_s if last_beat is None else last_beat + quiet_s
        left = until - loop.time()
        if left <= 0:
            break
        try:
            msg = await ws.receive(timeout=left)
        except TimeoutError:
            break
        if record is not None and len(record) < MAX_RECORDED and msg.type in (aiohttp.WSMsgType.BINARY, aiohttp.WSMsgType.TEXT):
            # Raw frames for contract tests; waveform frames only now and then (each is 1 kB).
            if msg.type == aiohttp.WSMsgType.TEXT:
                record.append({"t": round(time_source.now(), 6), "text": msg.data})
            elif msg.data[:1] != bytes([WAVE_TAG]) or result.waves % 200 == 0:
                record.append({"t": round(time_source.now(), 6), "binary": msg.data.hex()})
        if msg.type == aiohttp.WSMsgType.BINARY:
            try:
                kind, value = parse_frame(msg.data)
            except MilkdropProtocolError as err:
                _LOGGER.warning("Curtain Studio: the MilkDrop Visualizer relay sent an unknown frame: %s", err)
                return RelayBeats("protocol", f"The MilkDrop Visualizer relay sent data Curtain Studio does not recognise: {err}.")
            if kind == "beat":
                beats.append(value)
                last_beat = loop.time()
            else:
                result.waves += 1
            continue
        if msg.type == aiohttp.WSMsgType.TEXT:
            try:
                data = json.loads(msg.data)
                kind = data.get("type")
                if kind == "server/time":
                    payload = data["payload"]
                    sent = int(payload["client_transmitted"]) / 1_000_000
                    server = int(payload["server_received"]) / 1_000_000
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                _LOGGER.warning("Curtain Studio: the MilkDrop Visualizer relay sent a malformed message: %s", msg.data[:200])
                return RelayBeats("protocol", f"The MilkDrop Visualizer relay sent a message Curtain Studio does not recognise ({type(err).__name__}).")
            if kind == "auth_ok":
                continue
            if kind == "stream/start":
                result.events.append(kind)
                await ping()
            elif kind == "server/time":
                received = time_source.now()
                samples.append((received - sent, server - (sent + received) / 2))
                if pings < SYNC_PINGS:
                    await ping()
            elif kind in ("stream/clear", "stream/end"):
                result.events.append(kind)
                beats.clear()  # the timeline they belonged to is gone
            elif kind == "color":
                result.colors = data.get("payload")
            elif kind == "error":
                message = str(data.get("message") or "error")
                status = "no_player" if "no such player" in message else "unreachable"
                return RelayBeats(status, f"The MilkDrop Visualizer relay answered: {message}.")
            else:
                _LOGGER.debug("Curtain Studio: MilkDrop relay message %s ignored", kind)
            continue
        if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
            if msg.data == AUTH_REJECTED:
                return RelayBeats("auth", f"Music Assistant rejected Home Assistant's token for the MilkDrop Visualizer relay: {msg.extra or 'no reason given'}.")
            break
        if msg.type == aiohttp.WSMsgType.ERROR:
            return RelayBeats("unreachable", f"The connection to the MilkDrop Visualizer relay failed: {ws.exception()}.")
    if not beats:
        result.message = (
            f"No beats arrived from the MilkDrop Visualizer relay within {wait_s:g} s. "
            "Music Assistant sends them after it has analysed the song."
        )
        return result
    if not samples:
        return RelayBeats("no_sync", "The MilkDrop Visualizer relay sent beats but did not answer the clock sync.")
    rtt, offset = min(samples)
    result.status = "beats"
    result.offset_s, result.rtt_s = offset, rtt
    result.beats = sorted((b.server_us / 1_000_000 - offset, b.downbeat) for b in beats)
    result.message = f"{len(beats)} beats received from the MilkDrop Visualizer relay."
    return result


# ------------------------------------------------------------------ long session
HEARTBEAT_S = 15.0  # WebSocket ping; a connection without a pong for this long counts as dropped
RESYNC_FRAMES = 1000  # sync the clocks again every this many waveform frames (about 23 s at 44.1 kHz)
SYNC_KEEP = 8  # clock samples kept; the one with the shortest round trip gives the offset
RECONNECT_S = (1.0, 2.0, 5.0, 10.0, 30.0)
FATAL = ("not_ma_player", "no_token", "not_enabled", "auth", "no_player", "protocol")


class RelaySink(Protocol):
    """What a RelaySession reports, in the relay's clock (µs); RelaySession.local() converts."""

    def relay_wave(self, server_us: int, samples: bytes) -> None: ...

    def relay_beat(self, beat: RelayBeat) -> None: ...

    def relay_message(self, kind: str, payload: Any) -> None: ...  # stream/start, stream/clear, stream/end, color

    def relay_state(self, state: str, message: str) -> None: ...  # connected, dropped, or one of FATAL


class RelaySession:
    """One player's relay connection, kept open with a heartbeat and reconnected after a drop.

    A definitive refusal (not a Music Assistant player, no token, the plugin off, the token refused, an unknown
    player) or a frame the wire format does not have ends the session with that status: retrying would only
    repeat it. Anything else (network, a closed connection) reconnects after RECONNECT_S. The clock offset
    survives a reconnect, because the relay's clock is the Music Assistant server's monotonic clock."""

    def __init__(
        self,
        hass: HomeAssistant,
        player: str,
        sink: RelaySink,
        *,
        time_source: TimeSource = REAL_TIME,
        session: aiohttp.ClientSession | None = None,
        reconnect_s: tuple[float, ...] = RECONNECT_S,
    ) -> None:
        self.hass = hass
        self.player = player
        self.sink = sink
        self.time = time_source
        self._session = session
        self.reconnect_s = reconnect_s
        self.offset_s: float | None = None
        self.rtt_s: float | None = None
        self.status = "starting"
        self.message = ""
        self.connects = 0
        self._samples: list[tuple[float, float]] = []
        self._task: asyncio.Task | None = None
        self._stopping = False

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def local(self, server_us: int) -> float | None:
        """A relay timestamp in Curtain Studio's monotonic seconds, once the clocks are synced."""
        return None if self.offset_s is None else server_us / 1_000_000 - self.offset_s

    def start(self) -> None:
        if not self.running:
            self._stopping = False
            self._task = self.hass.async_create_background_task(self._run(), name=f"curtain_studio relay {self.player}")

    async def stop(self) -> None:
        self._stopping = True
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def _set(self, status: str, message: str) -> None:
        self.status, self.message = status, message
        self.sink.relay_state(status, message)

    async def _run(self) -> None:
        failures = 0
        while not self._stopping:
            target = relay_target(self.hass, self.player)
            if isinstance(target, RelayBeats):
                self._set(target.status, target.message)
                return
            url, token, _player_id = target
            if not token:
                self._set("no_token", "Home Assistant has no Music Assistant token, so it cannot connect to the MilkDrop Visualizer relay.")
                return
            session = self._session or async_get_clientsession(self.hass, verify_ssl=False)
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT_S):
                    ws = await session.ws_connect(url, headers={"Authorization": f"Bearer {token}"}, heartbeat=HEARTBEAT_S)
            except aiohttp.WSServerHandshakeError as err:
                if err.status == 404:
                    self._set("not_enabled", "The MilkDrop Visualizer plugin is off in Music Assistant.")
                    return
                status, message = "dropped", f"Music Assistant rejected the connection to the MilkDrop Visualizer relay ({err.status} {err.message})."
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                status, message = "dropped", f"Could not connect to Music Assistant's MilkDrop Visualizer relay: {err or type(err).__name__}."
            else:
                self.connects += 1
                try:
                    status, message, frames = await self._read(ws, token)
                finally:
                    await ws.close()
                if frames:
                    failures = 0
            if status in FATAL:
                self._set(status, message)
                return
            self._set("dropped", message)
            if self._stopping:
                return
            await self.time.sleep(self.reconnect_s[min(failures, len(self.reconnect_s) - 1)])
            failures += 1

    async def _read(self, ws: aiohttp.ClientWebSocketResponse, token: str) -> tuple[str, str, int]:
        """Read until the connection ends: (status, message, frames received)."""
        pings = 0
        frames = 0

        async def ping() -> None:
            nonlocal pings
            pings += 1
            await ws.send_str(json.dumps({"type": "client/time", "payload": {"client_transmitted": int(self.time.now() * 1_000_000)}}))

        await ws.send_str(json.dumps({"type": "auth", "token": token}))
        await ping()
        self._set("connected", "Connected to the MilkDrop Visualizer relay.")
        while True:
            msg = await ws.receive()
            if msg.type == aiohttp.WSMsgType.BINARY:
                try:
                    kind, value = parse_frame(msg.data)
                except MilkdropProtocolError as err:
                    _LOGGER.warning("Curtain Studio: the MilkDrop Visualizer relay sent an unknown frame: %s", err)
                    return "protocol", f"The MilkDrop Visualizer relay sent data Curtain Studio does not recognise: {err}.", frames
                frames += 1
                if kind == "beat":
                    self.sink.relay_beat(value)
                    continue
                self.sink.relay_wave(value, bytes(msg.data[FRAME_HEADER.size:]))
                if frames % RESYNC_FRAMES == 0:
                    pings = 0
                    await ping()
                continue
            if msg.type == aiohttp.WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                    kind = data.get("type")
                    if kind == "server/time":
                        payload = data["payload"]
                        sent = int(payload["client_transmitted"]) / 1_000_000
                        server = int(payload["server_received"]) / 1_000_000
                except (ValueError, KeyError, TypeError, AttributeError) as err:
                    _LOGGER.warning("Curtain Studio: the MilkDrop Visualizer relay sent a malformed message: %s", msg.data[:200])
                    return "protocol", f"The MilkDrop Visualizer relay sent a message Curtain Studio does not recognise ({type(err).__name__}).", frames
                if kind == "server/time":
                    received = self.time.now()
                    self._samples = [*self._samples, (received - sent, server - (sent + received) / 2)][-SYNC_KEEP:]
                    self.rtt_s, self.offset_s = min(self._samples)
                    if pings < SYNC_PINGS:
                        await ping()
                elif kind == "error":
                    message = str(data.get("message") or "error")
                    if "no such player" in message:
                        return "no_player", f"The MilkDrop Visualizer relay does not know {self.player}.", frames
                    return "dropped", f"The MilkDrop Visualizer relay answered: {message}.", frames
                elif kind in ("stream/start", "stream/clear", "stream/end", "color"):
                    if kind == "stream/start":
                        pings = 0
                        await ping()
                    self.sink.relay_message(kind, data.get("payload"))
                elif kind != "auth_ok":
                    _LOGGER.debug("Curtain Studio: MilkDrop relay message %s ignored", kind)
                continue
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                if msg.data == AUTH_REJECTED:
                    return "auth", f"Music Assistant rejected Home Assistant's token for the MilkDrop Visualizer relay: {msg.extra or 'no reason given'}.", frames
                return "dropped", "The MilkDrop Visualizer relay closed the connection.", frames
            if msg.type == aiohttp.WSMsgType.ERROR:
                return "dropped", f"The connection to the MilkDrop Visualizer relay failed: {ws.exception()}.", frames
