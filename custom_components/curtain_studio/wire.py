"""A curtain by wire: an ESP32 with ESPHome drives it, and Curtain Studio sends it pictures over the network.

`WiredLink` stands where `ble.CurtainLink` stands for a curtain on Bluetooth (docs/adr/014). It needs two things of the board
(firmware/esphome/curtain.yaml):

- **Its light in Home Assistant.** The board takes pictures only while that light runs the effect "Curtain Studio", so the link
  switches it on before the first picture. If somebody switches the light off or picks another effect, the link lets go of it.
  After a restart of the board its light is off, although nobody switched it off: then the link switches it on again.
- **Its UDP port.** One packet of WLED's DRGB kind holds a whole picture. The board keeps the last one until the next arrives, also
  while Home Assistant restarts. Packets can get lost, so the last picture goes out again once a second.

The curtain's own movements (loop, slide, blink, breathe) belong to its Bluetooth controller. Here, `moved` draws them.

Two things the link adds to the pictures it gets (docs/adr/015):

- **Fades.** `show(fade=...)` fades from what the curtain shows into the new picture. The fade goes on through the pictures that
  follow, so a still picture, an effect and a song's scene all fade alike. The caller decides which change fades.
- **The beat light.** One LED, on or off, over whatever picture is sent.

And one thing that comes over everything: **a cover** (docs/adr/046). While there is one, every picture that leaves shows it, whatever the callers of the link show. They go
on as if nothing had happened, so what is below is there at once when the cover goes.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections import deque
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any, NamedTuple, Protocol

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event, async_track_state_change_event

from . import protocol as proto
from .ahead import BoardPlayer, Open
from .ble import CurtainLinkError
from .clock import REAL_TIME, TimeSource
from .color import COOL_LIGHT, hue_light
from .const import CONF_CONNECTION, CONF_LIGHT, CONNECTION_ESPHOME, DOMAIN, HEIGHT, PIXELS, WIDTH
from .effects import ROLL

_LOGGER = logging.getLogger(__name__)

EFFECT = "Curtain Studio"  # the effect's name in firmware/esphome/curtain.yaml
PORT = 21324
DRGB, KEEP = 2, 255  # the packet's kind; 255 instead of a number of seconds keeps the picture

PICTURE_S = 1 / 15  # a picture's slot: the curtain needs up to 70 ms for each
CATCH_UP_S = 0.02  # a picture that left so much late does not move the slots after it; the board keeps one picture while it sends another
REPEAT_S = 1.0
PACE_KEPT = 150  # pictures: ten seconds of them
ANSWER_S = 10.0  # how long the light may take to do what Home Assistant asked
SETTLE_S = 0.2  # the board opens its port a moment after its light reports the effect
RESTART_S = 60.0  # a second restart sooner than this after the first: the light itself may be what restarts the board

BEAT_LIGHT = bytes(COOL_LIGHT)
EPS = 1e-6

RIGHT, LEFT = "right", "left"
ROW = WIDTH * 3

OFFLINE = "The curtain's board is not connected to Home Assistant. Check its power and Wi-Fi."
RESTARTED = "The curtain's board has just restarted."
RESTARTS = "The curtain's board restarted twice within a minute, so its light stays off. Check its power supply and the curtain's current limit."
GONE = "The curtain's light no longer exists in Home Assistant. Pick it again in Settings → Devices & services → Curtain Studio → Reconfigure."
REFUSED = f'The curtain\'s board does not accept pictures. Check that its light uses the effect "{EFFECT}".'


class NotByWire(ValueError):
    """Something only the curtain's Bluetooth controller can do."""


class TakenOver(CurtainLinkError):
    """Somebody switched the curtain's light off or gave it another effect: the picture is no longer wanted."""


# ------------------------------------------------------------------------------ pictures
def strands(rows: bytes, first: str = RIGHT) -> bytes:
    """A picture in rows from the top left in the order the board sends it: strand by strand from the cable, each from the top."""
    columns = range(WIDTH) if first == LEFT else range(WIDTH - 1, -1, -1)
    out = bytearray(len(rows))
    for c in range(3):
        light = rows[c::3]
        out[c::3] = b"".join(light[x::WIDTH] for x in columns)
    return bytes(out)


def packet(rows: bytes, first: str = RIGHT) -> bytes:
    return bytes((DRGB, KEEP)) + strands(rows, first)


@lru_cache(maxsize=101)
def _shades(percent: int) -> bytes:
    return bytes(round(value * percent / 100) for value in range(256))


def dimmed(rows: bytes, percent: int) -> bytes:
    """A picture at another brightness: the same share of its light everywhere, like the slider of the curtain's light."""
    return rows if percent >= 100 else rows.translate(_shades(max(0, percent)))


def blended(before: bytes, after: bytes, share: float) -> bytes:
    """A picture on its way into another one, in linear light. `share` is the time gone, from 0 to 1; the ends are eased.

    Rounded down, so the light stays within the limit that both pictures keep to."""
    share = min(1.0, max(0.0, share))
    share = share * share * (3 - 2 * share)
    return bytes([int(a + (b - a) * share + EPS) for a, b in zip(before, after, strict=True)])


def tinted(hue: float, saturation: float) -> bytes:
    """The whole curtain in one colour; a lower saturation mixes in white."""
    share = min(100.0, max(0.0, saturation)) / 100
    return bytes(round(h * share + w * (1 - share)) for h, w in zip(hue_light(hue), COOL_LIGHT, strict=True)) * PIXELS


# ------------------------------------------------------------------------------ time
# The board's defaults (firmware/esphome/curtain.yaml, levels.h, signal.h). Curtain Studio knows the feeds and the boost of a
# curtain. It takes the rest from here, because a board does not report its settings.
MAX_CURRENT_MA, DARK_MA, LED_MA = 600, 130, 5.7
ZERO_S, ONE_S = 3.5e-6, 11.7e-6
PICTURE_BITS = 16 + PIXELS * 24 + 8
PAUSE_S = 50e-6
SLOWEST_S = 0.07  # an all-white picture; for plans made before the picture is known


def load(sent: bytes, feeds: int) -> float:
    """What a picture asks of the curtain, given strand by strand: strands far from the cable count more (levels.h)."""
    light = [sum(sent[n * 60 : n * 60 + 60]) for n in range(WIDTH)]
    cubes = [(n if feeds == 1 else n * (2 * WIDTH - n) / (2 * WIDTH)) ** 3 for n in range(1, WIDTH + 1)]
    return max(sum(light), sum(v * cube for v, cube in zip(light, cubes, strict=True)) / sum(cubes) * WIDTH)


def on_the_wire(sent: bytes, feeds: int = 1, boost: float = 1.5) -> float:
    """Seconds the board needs to send a picture to the curtain. A 1 takes longer than a 0, so a brighter picture takes longer."""
    most = (MAX_CURRENT_MA - DARK_MA) / LED_MA * 255  # the levels of all LEDs together that the current is enough for
    scale = min(1.0, most / (PIXELS * 255) * boost, most / max(1.0, load(sent, feeds)))
    levels = sent.translate(bytes(int(value * scale + 0.5) for value in range(256)))
    ones = int.from_bytes(levels, "big").bit_count()
    return (PICTURE_BITS - ones) * ZERO_S + ones * ONE_S + PAUSE_S


def within_limit(rows: bytes, first: str, feeds: int, boost: float) -> bytes:
    """The picture, or a darker one if the board would dim it (102,000 divided by the boost, docs/curtain-by-wire-pictures.md)."""
    share = 102_000 / boost / max(1.0, load(strands(rows, first), feeds))
    return rows if share >= 1 else rows.translate(bytes(int(value * share) for value in range(256)))


# ------------------------------------------------------------------------------ movements
SLIDE = {"left": (1, 0), "right": (-1, 0), "up": (0, 1), "down": (0, -1)}  # as in effects.simulate_movement, the page's preview


def _shifted(rows: bytes, dx: int, dy: int, *, around: bool) -> bytes:
    """Every LED shows the one `dx` to the right and `dy` below. `around`: what leaves on one side returns on the other."""
    lines = [rows[y * ROW : y * ROW + ROW] for y in range(HEIGHT)]
    dark = bytes(ROW)
    if around:
        lines = [lines[(y + dy) % HEIGHT] for y in range(HEIGHT)]
        at = dx % WIDTH * 3
        return b"".join(line[at:] + line[:at] for line in lines)
    lines = [lines[y + dy] if 0 <= y + dy < HEIGHT else dark for y in range(HEIGHT)]
    if dx >= 0:
        return b"".join(line[dx * 3 :] + dark[: dx * 3] for line in lines)
    return b"".join(dark[: -dx * 3] + line[: dx * 3] for line in lines)


def moved(rows: bytes, movement: str, speed: int, seconds: float) -> bytes:
    """A picture `seconds` into its movement. How fast the Bluetooth controller moves at a speed is not known, so these are ours:

    - loops and slides go 1 LED a second at speed 0 and 15 at 100, which is one LED for each picture
    - blinking stays below 3 flashes a second (WCAG 2.3.1)
    - a breath takes 6 seconds at speed 0 and 2 at 100"""
    share = min(100, max(0, speed)) / 100
    steps = int(seconds * (1 + 14 * share) + 1e-6)
    if movement in ROLL:
        dx, dy = ROLL[movement]
        return _shifted(rows, dx * (steps % WIDTH), dy * (steps % HEIGHT), around=True)
    if movement in SLIDE:
        dx, dy = SLIDE[movement]
        left = max(0, WIDTH - steps)
        return _shifted(rows, dx * left, dy * left, around=False)
    if movement == "blink":
        return rows if seconds * (0.5 + 1.5 * share) % 1.0 < 0.5 else bytes(len(rows))
    if movement == "breathe":
        breath = 0.65 + 0.35 * math.cos(2 * math.pi * seconds / (6 - 4 * share))
        return dimmed(rows, round(100 * breath**2.2))  # even steps for the eye
    return rows


# ------------------------------------------------------------------------------ the board's network port
class Sender(Protocol):
    """What the link needs of an asyncio.DatagramTransport."""

    def sendto(self, data: bytes) -> None: ...

    def close(self) -> None: ...


Refused = Callable[[Exception], None]
Connect = Callable[[str, int, Refused], Awaitable[Sender]]


class _Port(asyncio.DatagramProtocol):
    def __init__(self, refused: Refused) -> None:
        self._refused = refused

    def error_received(self, exc: Exception) -> None:
        self._refused(exc)


async def open_port(host: str, port: int, refused: Refused) -> Sender:
    """A connected UDP socket. Only a connected one hears that nobody listens at the other end; `refused` gets that a moment
    after the packet has left."""
    transport, _protocol = await asyncio.get_running_loop().create_datagram_endpoint(lambda: _Port(refused), remote_addr=(host, port))
    return transport


# ------------------------------------------------------------------------------ the link
class Look(NamedTuple):
    """What the curtain shows: a picture in rows at full brightness, how bright, and how it moves since `begun`.

    `about` is what the link's `state` says while it shows, with the keys a curtain on Bluetooth reports."""

    rows: bytes
    brightness: int
    about: dict[str, Any]
    movement: str = "still"
    speed: int = 50
    begun: float = 0.0

    def at(self, now: float) -> bytes:
        return dimmed(moved(self.rows, self.movement, self.speed, now - self.begun), self.brightness)

    def ended(self, now: float) -> bool:
        """Whether a slide has arrived: from then on the picture is still."""
        return self.movement in SLIDE and self.at(now) == dimmed(self.rows, self.brightness)


def _dark(now: float) -> Look:
    return Look(bytes(PIXELS * 3), 100, {"mode": proto.MODE_SCENE, "picture": True}, begun=now)


class Fade(NamedTuple):
    """From `rows` (as bright as they were) into the look, since `begun`."""

    rows: bytes
    begun: float
    seconds: float
    moves: bool = True  # `rows` may be replaced by a newer picture of the old look


class WiredLink:
    """The light and the network port of one board. The engine and the entities use it like a CurtainLink."""

    info = None  # the board does not tell what curtain it drives

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        light: str,
        *,
        first_strand: str = RIGHT,
        feeds: int = 1,
        led_boost: float = 1.5,
        connect: Connect | None = None,
        connect_player: Open | None = None,
        time: TimeSource = REAL_TIME,
    ) -> None:
        self.hass = hass
        self.address = address.upper()
        self.name = name
        self.light = light  # its id in the entity registry, which a new entity id does not change
        self.entity_id: str | None = None
        self.first_strand = first_strand
        self.feeds = feeds
        self.led_boost = led_boost
        self.time = time
        self.lock = asyncio.Lock()
        self.state: dict[str, Any] = {}
        self.available = False
        self.last_error: str | None = OFFLINE
        self.packets = 0
        self.left_at: deque[float] = deque(maxlen=PACE_KEPT)  # when the last pictures left, for the page Sync
        # Called when the light is no longer ours: the running job ends. With the reason if it was not somebody's choice.
        self.on_taken: Callable[[str | None], None] | None = None
        self._connect = connect
        self._sender: Sender | None = None
        self._host: str | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._unsubs: list[CALLBACK_TYPE] = []
        self._task: asyncio.Task | None = None
        self._online = False
        self._ready = False  # the light is on with our effect
        self._ours = False  # and we switched it on; until somebody else changes it
        self._returning = False  # the board restarted, and its light has to be switched on again
        self._restarted_at = -1e9
        self._takeovers = 0
        self._answered = asyncio.Event()
        self._look: Look | None = None
        self._before: Look | None = None  # what to show again after the light was off
        self._new = asyncio.Event()
        self._sent: bytes | None = None
        self._clean: bytes | None = None  # the same without the beat light
        self._sent_at = -1e9
        self._next_at: float | None = None  # when the caller of `show` wants to send its next picture
        self._fade: Fade | None = None
        self._beat: tuple[int, bool] | None = None  # the beat light: which LED, and whether it is on
        self._kept_free: float | None = None  # when a picture has to leave on time
        self._slot = -1e9  # when the last picture should have left
        self._looked_at = -1e9  # when _keep_showing last drew the movement
        self._refused_at: float | None = None
        self.cover: Callable[[], bytes] | None = None  # what is over everything else
        self.on_uncovered: Callable[[str | None], None] | None = None  # called when somebody else took the light from it, with the reason if it was nobody's choice
        self._off_below = False  # without the cover, the light would be off
        self.player = BoardPlayer(time, connect_player)  # shows pictures by its own clock (docs/adr/032)
        self.plays_itself = False  # it does now, so this link sends none

    # ----------------------------------------------------------------- set-up
    @callback
    def start(self) -> None:
        self._follow_light()
        self._task = self.hass.async_create_background_task(self._keep_showing(), name=f"curtain_studio picture {self.address}")

    async def stop(self) -> None:
        """Let go of the board. The curtain keeps its picture, but a movement ends."""
        self._unfollow()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._look = None
        if self.plays_itself:
            self.player.end()
        self.player.close()
        self._close()

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    @callback
    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    @property
    def connected(self) -> bool:
        return self.available

    @property
    def showing(self) -> bool:
        """Whether Curtain Studio put something on the curtain that is still there."""
        return self._look is not None

    @property
    def left_over(self) -> bool:
        """Whether the board's light is on for our pictures, although this link has sent none since it started."""
        return self._ready and not self._ours

    # ------------------------------------------------------------ the board's light
    @callback
    def _unfollow(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    @callback
    def _follow_light(self) -> None:
        self._unfollow()
        entry = er.async_get(self.hass).entities.get_entry(self.light)
        self.entity_id = entry.entity_id if entry else None
        if self.entity_id is None:
            self._read(None)
            return
        self._unsubs = [
            async_track_state_change_event(self.hass, self.entity_id, self._light_changed),
            async_track_entity_registry_updated_event(self.hass, self.entity_id, self._registry_changed),
        ]
        self._read(self.hass.states.get(self.entity_id))

    @callback
    def _registry_changed(self, event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        if event.data["action"] == "remove" or "old_entity_id" in event.data:
            self._follow_light()

    @callback
    def _light_changed(self, event: Event[EventStateChangedData]) -> None:
        self._read(event.data["new_state"])

    @callback
    def _read(self, state: State | None) -> None:
        """What the light says now: whether the board is there, whether it takes pictures, whether somebody else took it."""
        was_online = self._online
        self._online = state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        self._ready = self._online and state.state == STATE_ON and state.attributes.get("effect") == EFFECT
        taken, why = False, None
        if self._online:
            if not was_online:
                self.player.can = None  # it may have new firmware
            self.state["power"] = state.state != STATE_OFF
            if not self._ready:
                self._refused_at = None  # the board refuses pictures for a good reason
                self.state.update(mode=None, picture=False)
                if self._ours:
                    restarted = not was_online and state.state == STATE_OFF  # nobody can switch off a board that is away
                    now = self.time.now()
                    if restarted and now - self._restarted_at >= RESTART_S:
                        self._ours, self._returning, self._sent = False, True, None
                        self._fade = None
                    else:
                        taken, why = True, RESTARTS if restarted else None
                        self._let_go()
                        self._takeovers += 1
                    if restarted:
                        self._restarted_at = now
        uncovered = taken and self.cover is not None
        if uncovered:
            self.cover, self._off_below = None, False
        self._judge()
        self._answered.set()
        self._new.set()
        if why is not None:
            _LOGGER.warning("%s: %s", self.name, why)
        if taken and self.on_taken is not None:
            self.on_taken(why)
        if uncovered and self.on_uncovered is not None:
            self.on_uncovered(why)
        self._notify()

    @callback
    def _judge(self) -> None:
        """Whether pictures can reach the curtain, and if not, why."""
        if self.entity_id is None:
            self.available, self.last_error = False, GONE
        elif not self._online:
            self.available, self.last_error = False, OFFLINE
        elif self._refused_at is not None:
            self.available = False  # last_error has the reason
        else:
            self.available, self.last_error = True, None

    @callback
    def _let_go(self) -> None:
        self._ours = self._returning = False
        self._before = self._look or self._before
        self._look = self._fade = None

    async def _ask(self, service: str, data: dict[str, Any], done: Callable[[], bool], what: str) -> None:
        """Call the light and wait until it says it has done it."""
        try:
            await self.hass.services.async_call("light", service, {"entity_id": self.entity_id, **data}, blocking=True)
        except (HomeAssistantError, vol.Invalid) as err:
            raise CurtainLinkError(f"{self.entity_id} did not {what}: {err}") from err
        until = self.time.now() + ANSWER_S
        while not done():
            self._answered.clear()
            if not await self.time.wait([self._answered], until - self.time.now()) and self.time.now() >= until:
                raise CurtainLinkError(f"{self.entity_id} did not {what} within {ANSWER_S:.0f} s")

    async def _take(self) -> None:
        """Make the board take pictures. Caller holds the lock."""
        if self._ours and self._ready:
            return
        if not self._online:
            raise CurtainLinkError(self.last_error or OFFLINE)
        state = self.hass.states.get(self.entity_id)
        if not self._ready or state is None or state.attributes.get("brightness") != 255:
            await self._ask("turn_on", {"effect": EFFECT, "brightness": 255}, lambda: self._ready, f'start its effect "{EFFECT}"')
            await self.time.sleep(SETTLE_S)
            if not self._ready:
                raise TakenOver(f"{self.entity_id} was switched off or given another effect")
        self._ours, self._returning = True, False

    # ------------------------------------------------------------ the board's port
    def address_of_board(self) -> str:
        """The board's address. Home Assistant keeps it in its ESPHome entry, and updates it there."""
        light = er.async_get(self.hass).entities.get_entry(self.light)
        entry = board_entry(self.hass, light) if light else None
        if entry is None:
            raise CurtainLinkError("Home Assistant does not know the address of the curtain's board. Is it set up in ESPHome?")
        return entry.data["host"]

    async def _open(self) -> None:
        host = self.address_of_board()
        if self._sender is not None and host == self._host:
            return
        self._close()
        try:
            self._sender = await (self._connect or open_port)(host, PORT, self._not_sent)
        except OSError as err:
            raise CurtainLinkError(f"The curtain's board cannot be reached: {err}") from err
        self._host = host

    def _close(self) -> None:
        sender, self._sender = self._sender, None
        if sender is not None:
            sender.close()

    @callback
    def _not_sent(self, err: Exception) -> None:
        """A packet did not arrive. The repeats go on, so the link notices when the board takes pictures again."""
        if not self._ours or not self._online:
            return  # a board that is away has its own reason
        news = self._refused_at is None
        self._refused_at = self.time.now()
        if isinstance(err, ConnectionRefusedError):
            self.last_error = REFUSED
        else:
            self.last_error = str(err) if isinstance(err, CurtainLinkError) else f"Sending to the curtain's board failed: {err}"
        if news:
            _LOGGER.warning("%s: %s", self.name, self.last_error)
            self._judge()
            self._notify()

    async def _transmit(self, look: Look) -> Look:
        """Send what `look` shows now, in the next slot. Caller holds the lock.

        Every wait ends a few milliseconds late. Counted from the last picture, those add up: 14.2 pictures a second reached the owner's curtain, and
        40 of a choreography's 900 a minute were left out (2026-12-28)."""
        await self._open()
        slot = self._slot + PICTURE_S
        wait = slot - self.time.now()
        if wait > 0:
            await self.time.sleep(wait)
        if self._returning:
            raise CurtainLinkError(RESTARTED)
        if not self._ours or self._sender is None:
            raise TakenOver(f"{self.entity_id} was switched off or given another effect")
        now = self.time.now()
        self._clean = self._faded(look, now)
        rows = self.with_beat_light(self._clean, self._beat) if self.cover is None else self.cover()
        self._sent, self._sent_at = rows, now
        self._slot = slot if now - slot <= CATCH_UP_S else now
        self.packets += 1
        self.left_at.append(now)
        self._sender.sendto(packet(rows, self.first_strand))
        return look

    def _faded(self, look: Look, now: float) -> bytes:
        rows, fade = look.at(now), self._fade
        if fade is None:
            return rows
        if now >= fade.begun + fade.seconds - EPS:
            self._fade = None
            return rows
        return blended(fade.rows, rows, (now - fade.begun) / fade.seconds)

    def with_beat_light(self, rows: bytes, beat: tuple[int, bool] | None) -> bytes:
        if beat is None:
            return rows
        led, on = beat
        out = rows[: led * 3] + (BEAT_LIGHT if on else bytes(3)) + rows[led * 3 + 3 :]
        return within_limit(out, self.first_strand, self.feeds, self.led_boost) if on else out

    def next_slot(self) -> float:
        """When the next picture can leave."""
        return max(self.time.now(), self._slot + PICTURE_S)

    def _fade_on(self) -> None:
        """Another brightness during a fade: from what the curtain shows now, in the time that is left. Without this, the
        new picture's share of the light would change at once."""
        fade, begun = self._fade, self.next_slot()
        if fade is None:
            return
        left = fade.begun + fade.seconds - begun
        self._fade = Fade(self._clean, begun, left, moves=False) if left > 0 and self._clean is not None else None

    async def _put(self, look: Look, fade: float | None = 0.0, under: bytes | None = None) -> None:
        """Replace what the curtain shows. Caller holds the lock."""
        if self._refused_at is not None:
            raise CurtainLinkError(self.last_error or REFUSED)
        await self._take()
        # The movement and the fade start when the first picture leaves.
        begun = self.next_slot()
        if fade is not None:
            known = self._look is not None and self._clean is not None
            self._fade = Fade(self._clean, begun, fade) if fade > 0 and known else None
        elif self._look is not None and self._look.brightness != look.brightness:
            self._fade_on()
        if under is not None and self._fade is not None and self._fade.moves:
            self._fade = self._fade._replace(rows=under)
        self._look = await self._transmit(look._replace(begun=begun))
        self._off_below = False
        self.state.update(power=True, **look.about)
        self._new.set()

    def _due(self) -> float | None:
        """When the link itself has to send the picture again."""
        look = self._look
        if look is None or not self._online or (self.plays_itself and self._ready and self._ours):
            return None
        due = self._sent_at + REPEAT_S
        if self._refused_at is None and not self._returning:
            if look.movement != "still":
                due = max(self._slot, self._looked_at) + PICTURE_S
            elif self._fade is not None or self.cover is not None:
                due = self._slot + PICTURE_S
                if self._next_at is not None and due > self._next_at - PICTURE_S + EPS:
                    due = max(due, self._next_at + 2 * PICTURE_S)  # the caller's next picture carries the fade on
        free = self._kept_free
        if free is not None and free - PICTURE_S + EPS < due and self.time.now() < free + PICTURE_S:
            due = max(due, free + PICTURE_S)  # one sent just before would hold up the picture for the beat
        return due

    async def _keep_showing(self) -> None:
        """Send the picture again once a second, and draw its movement and its fade."""
        while True:
            self._new.clear()
            look, due = self._look, self._due()
            if await self.time.wait([self._new], None if due is None else due - self.time.now()):
                continue
            due = self._due()
            if due is None or due > self.time.now() + EPS:
                continue
            async with self.lock:
                if self._look is look:
                    await self._again(look)

    async def _again(self, look: Look) -> None:
        if self._returning and not await self._return(look):
            return
        now = self._looked_at = self.time.now()
        if self._refused_at is not None and self._refused_at < self._sent_at:
            # Nobody refused the last packet: the board takes pictures again.
            self._refused_at = None
            self._judge()
            self._notify()
        if look.ended(now):
            look = self._look = look._replace(movement="still")
        if look.movement != "still" and self._fade is None and now - self._sent_at < REPEAT_S and look.at(now) == self._clean:
            return  # a slow movement: nothing has moved yet
        try:
            await self._transmit(look)
        except TakenOver:
            pass  # _read has let go of the picture
        except CurtainLinkError as err:
            # The board has a new address that does not work, for example. Try again in a second, like after a refusal.
            self._sent_at = self.time.now()
            self._not_sent(err)

    async def _return(self, look: Look) -> bool:
        """Switch the light on again after a restart of the board. Caller holds the lock."""
        try:
            await self._take()
        except TakenOver:
            self._let_go()
            return False
        except CurtainLinkError as err:
            if self.last_error != str(err):
                _LOGGER.warning("%s: the picture is not back after a restart of the board: %s", self.name, err)
                self.available, self.last_error = False, str(err)
                self._notify()
            self._sent_at = self.time.now()  # try again in a second
            return False
        self.state.update(power=True, **look.about)
        self._judge()
        self._notify()
        return True

    # ---------------------------------------------------------- public API
    async def _exclusive(self, work: Callable[[], Awaitable[None]]) -> None:
        """Run `work` alone, unless somebody took the light while it waited for its turn."""
        takeovers = self._takeovers
        async with self.lock:
            if self._takeovers != takeovers:
                raise TakenOver(f"{self.entity_id} was switched off or given another effect")
            await work()

    async def show(
        self,
        rows: bytes,
        *,
        brightness: int = 100,
        movement: str = "still",
        speed: int = 50,
        fade: float | None = None,
        next_in: float | None = None,
        under: bytes | None = None,
    ) -> None:
        """Put a picture on the curtain: red, green and blue of every LED in rows from the top left, as linear light.

        `fade`: seconds from what the curtain shows into this picture and those that follow; 0 ends a fade that is under way,
        None lets it go on. `next_in`: seconds until the caller's next picture, None if this one stays; the link draws
        the fade in between. `under`: a newer picture of the old look, which so keeps moving while it fades out."""
        look = Look(rows, brightness, {"mode": proto.MODE_SCENE, "picture": True}, movement, speed)

        async def work() -> None:
            await self._put(look, fade, under)
            self._next_at = None if next_in is None else self._sent_at + next_in

        await self._exclusive(work)

    def set_beat_light(self, led: int | None, on: bool = False) -> None:
        """Every picture from now on shows this LED (its place in a picture's rows) white or dark. None: the picture as it is."""
        self._beat = None if led is None else (led, on)

    def keep_free(self, at: float | None) -> None:
        """The caller wants to send a picture at exactly this moment: the link sends none just before."""
        self._kept_free = at

    # ------------------------------------------------------------ while the board plays by itself
    @property
    def steady(self) -> bool:
        """Whether nothing is under way that only this link draws: a fade, a movement, or a light that has to come back."""
        return (
            self._ours and self._ready and self._refused_at is None and self._fade is None and self._look is not None and self._look.movement == "still"
            and self.cover is None
        )

    # ------------------------------------------------------------ a cover over everything
    async def cover_with(self, draw: Callable[[], bytes]) -> None:
        """From now on, the curtain shows what `draw` gives, 15 times a second, as linear light in rows from the top left. The light is switched on if it is off."""

        async def work() -> None:
            await self._take()
            if self._look is None:
                self._look, self._off_below = _dark(self.time.now()), True
            self.cover = draw
            self._new.set()

        await self._exclusive(work)

    async def uncover(self, fade: float = 0.0) -> None:
        """What is below comes back, in `fade` seconds. The light goes off if it would be off without the cover. Safe to call without one."""
        if self.cover is None:
            return
        last, self.cover = self._sent or bytes(PIXELS * 3), None
        if self._off_below:
            self._off_below = False
            await self.set_power(False)
            return
        self._fade = Fade(last, self.next_slot(), fade, moves=False) if fade > 0 else None
        self._sent_at = -1e9  # at once, also a picture that stands still
        self._new.set()

    def hand_over(self) -> None:
        """The board shows its own pictures from now on. The link sends none, not even its repeats."""
        self.plays_itself = True
        self._new.set()

    def take_back(self, rows: bytes, brightness: int) -> None:
        """The next picture comes from this link again. `rows`: what the board showed last, for a fade that starts there."""
        self.plays_itself = False
        if self._look is not None:
            self._look = self._look._replace(rows=rows, brightness=brightness)
            self._clean = dimmed(rows, brightness)
            self._sent_at = self.time.now()
        self._new.set()

    async def refresh(self) -> None:
        """Send the picture on show again now."""

        async def work() -> None:
            if self._look is None:
                return
            if self._refused_at is not None:
                raise CurtainLinkError(self.last_error or REFUSED)
            self._look = await self._transmit(self._look)

        await self._exclusive(work)

    async def dim(self, brightness: int) -> None:
        """Another brightness for the picture on show. Its movement goes on."""

        async def work() -> None:
            if self._look is None:
                raise CurtainLinkError("the curtain shows nothing that could get brighter or darker")
            if self._refused_at is not None:
                raise CurtainLinkError(self.last_error or REFUSED)
            if brightness != self._look.brightness:
                self._fade_on()
            self._look = await self._transmit(self._look._replace(brightness=brightness))

        await self._exclusive(work)

    async def set_color(self, hue: float, saturation: float, brightness: float, *, fade: float | None = 0.0) -> None:
        about = {"mode": proto.MODE_COLOR, "picture": False, "hue": round(hue), "saturation": saturation}
        look = Look(tinted(hue, saturation), round(brightness), about)

        async def work() -> None:
            await self._put(look, fade)
            self._next_at = None

        await self._exclusive(work)
        self._notify()

    async def set_power(self, on: bool) -> None:
        """Off switches the board's light off. On puts back what the curtain showed before, if that is known."""
        if self.cover is not None:  # it counts for what is below
            if not on and not self._off_below:
                self._before, self._look, self._fade = self._look or self._before, _dark(self.time.now()), None
            elif on and self._off_below and self._before is not None:
                self._look = self._before
            self._off_below = not on
            self.state["power"] = on
            self._notify()
            return

        async def switch_on() -> None:
            await self._take()
            if self._look is None and self._before is not None:
                await self._put(self._before)

        async def switch_off() -> None:
            self._let_go()  # first: a board that is away must not light up again when it comes back
            if not self._online:
                raise CurtainLinkError(self.last_error or OFFLINE)
            self._refused_at = None
            await self._ask("turn_off", {}, lambda: self.state.get("power") is False, "switch off")

        await self._exclusive(switch_on if on else switch_off)
        self.state["power"] = on
        self._judge()
        self._notify()

    def pace(self, seconds: float = 5.0) -> tuple[float, float] | None:
        """How many pictures left each second lately, and the longest time between two of them. None: hardly any."""
        now = self.time.now()
        times = [t for t in self.left_at if t >= now - seconds]
        if len(times) < 3:
            return None
        gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
        return len(gaps) / (times[-1] - times[0]), max(*gaps, now - times[-1])

    def host(self) -> str | None:
        """The board's address in the network, if Home Assistant knows it."""
        try:
            return self.address_of_board()
        except CurtainLinkError:
            return None

    def seconds(self, rows: bytes, brightness: int = 100) -> float:
        """How long the board will take to send a picture to the curtain."""
        return on_the_wire(strands(dimmed(rows, brightness), self.first_strand), self.feeds, self.led_boost)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "connection": CONNECTION_ESPHOME,
            "address": self.address,
            "light": self.entity_id,
            "available": self.available,
            "board_online": self._online,
            "takes_pictures": self._ready,
            "refused": self._refused_at is not None,
            "first_strand": self.first_strand,
            "feeds": self.feeds,
            "led_boost": self.led_boost,
            "pictures_sent": self.packets,
            "last_error": self.last_error,
            "state": self.state,
        }


# ------------------------------------------------------------------------------ which lights belong to curtains
def board_entry(hass: HomeAssistant, light: er.RegistryEntry) -> ConfigEntry | None:
    """The ESPHome entry a light comes from, if it has the board's address."""
    entry = hass.config_entries.async_get_entry(light.config_entry_id) if light.config_entry_id else None
    return entry if entry is not None and entry.data.get("host") else None


def is_by_wire(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_CONNECTION) == CONNECTION_ESPHOME


def curtain_lights(hass: HomeAssistant) -> dict[str, ConfigEntry]:
    """The lights of the boards behind curtains by wire, by entity id. A show must not drive them next to the curtain."""
    registry = er.async_get(hass)
    out = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        light = registry.entities.get_entry(entry.data.get(CONF_LIGHT, "")) if is_by_wire(entry) and entry.disabled_by is None else None
        if light is not None:
            out[light.entity_id] = entry
    return out
