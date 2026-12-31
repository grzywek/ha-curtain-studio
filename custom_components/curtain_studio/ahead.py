"""A curtain's board that plays a song's pictures by itself (docs/adr/032).

Live pictures leave Home Assistant one by one, 15 a second, each at its moment. A busy second in Home Assistant or in the Wi-Fi is seen at once. A song's own
choreography is known in advance, so the board can have its next seconds before they are due and show each picture by its own clock.

- `BoardPlayer` is the connection to the board: the messages (firmware/esphome/components/hello_fairy_curtain/playback.h describes them), the board's
  clock, and how much room it has.
- `Ahead` keeps one look's pictures coming, some seconds before their time, and tells the board when the song is somewhere else than thought.

`runner.CurtainWorker` decides when the board takes over from the live pictures and when they come back.
"""

from __future__ import annotations

import asyncio
import logging
import math
import secrets
import struct
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any, NamedTuple, Protocol

from .ble import CurtainLinkError
from .clock import GLIDE_LIMIT, TimeSource

_LOGGER = logging.getLogger(__name__)

PORT = 21325
VERSION = 1
HEAD = struct.Struct("<BBH")
ASK_TIME, CLOCK, PICTURES, FROM, END = 1, 2, 3, 4, 5
HELLO, TIME, STATE = 128, 129, 130
PART = 15  # pictures in a message

AHEAD_S = 20.0  # so long before their time the pictures leave, if the board has room for them
SURE_S = 1.0  # the board takes over when it has pictures for this long
SOON_S = 0.4  # a change reaches the pictures after this time: until then, the board shows those that it has
TICK_S = 0.5
FIRST_S = 3.0  # so many seconds of pictures leave at once. The others follow one message at a time: all together, they took the Wi-Fi from the strips
PACE_S = 0.2
ASK_S = 1.0  # how often the board is asked for its time
OPEN_S = 3.0
SILENT_S = 3.0  # the board tells its state twice a second; a connection without it for this long is broken
AGAIN_S = 1.0  # until the next try to connect
STEER_S = 0.015  # the most that the board's pictures move at once, when the song is a little earlier or later than thought
SAME_S = 0.002
CLOCKS = 5  # answers before the clock counts as known. The first one can take long, and half of that time is how wrong it can be
CLOCK_S = 60.0  # an older answer about the time does not count: two clocks drift apart by some milliseconds in a few minutes


class State(NamedTuple):
    """What the board tells: `next` comes after its last stored picture, `last` was shown last (-1: none), `taken` and `freed` count bytes."""

    stream: int
    next: int
    last: int
    taken: int
    freed: int
    shown: int
    missed: int
    flags: int

    @property
    def plays(self) -> bool:
        return bool(self.flags & 1)

    @property
    def lit(self) -> bool:
        """Whether the board's light runs the effect for pictures. Without it, the board plays nothing."""
        return bool(self.flags & 2)


_STATE = struct.Struct("<IIiIIIIB")


class Wire(Protocol):
    """What the player needs of an asyncio.Transport."""

    def write(self, data: bytes) -> None: ...

    def close(self) -> None: ...

    def abort(self) -> None: ...


Open = Callable[[Callable[[], asyncio.Protocol], str, int], Awaitable[Wire]]


async def open_wire(protocol: Callable[[], asyncio.Protocol], host: str, port: int) -> Wire:
    transport, _protocol = await asyncio.get_running_loop().create_connection(protocol, host, port)
    return transport


class _Ear(asyncio.Protocol):
    """One connection. What it hears after another one has taken its place does not count."""

    def __init__(self, player: BoardPlayer) -> None:
        self.player = player

    def data_received(self, data: bytes) -> None:
        if self.player.ear is self:
            self.player.took(data)

    def connection_lost(self, exc: Exception | None) -> None:
        if self.player.ear is self:
            self.player.close()


class BoardPlayer:
    """The connection to a board that can play by itself."""

    def __init__(self, time: TimeSource, connect: Open | None = None) -> None:
        self.time = time
        self.can: bool | None = None  # whether the board's firmware can do it, as far as is known
        self.heard = asyncio.Event()  # something came from the board, or the connection is gone
        self.state: State | None = None
        self.ear: _Ear | None = None
        self._connect = connect or open_wire
        self._wire: Wire | None = None
        self._size = 0
        self._sent = 0  # packed bytes, counted like the board's `taken`
        self._data = bytearray()
        self._heard_at = -1e9
        self._asked: tuple[int, float] | None = None
        self._asked_at = -1e9
        # How long an answer took, how far the board's clock is ahead of ours, and when that was
        self._clocks: deque[tuple[float, float, float]] = deque(maxlen=30)

    # ------------------------------------------------------------ the connection
    async def open(self, host: str) -> None:
        """Connect. Raises OSError, or TimeoutError, which is one."""
        self.close()
        ear = self.ear = _Ear(self)
        self._heard_at, self._asked_at = self.time.now(), -1e9
        try:
            wire = await asyncio.wait_for(self._connect(lambda: ear, host, PORT), OPEN_S)
        except OSError as err:
            if self.ear is ear:
                self.ear = None
            if isinstance(err, ConnectionRefusedError):
                self.can = False  # no such firmware, or no memory for it
            raise
        if self.ear is not ear:
            wire.abort()
            raise ConnectionError("the connection was closed at once")
        self._wire = wire
        self.ask_time()

    def close(self) -> None:
        wire, self._wire, self.ear = self._wire, None, None
        silent = self.silent
        self.state, self._asked = None, None
        self._size = 0
        self._data.clear()
        self._clocks.clear()  # a board that restarted counts from zero
        self.heard.set()
        if wire is not None:
            wire.abort() if silent else wire.close()

    @property
    def ready(self) -> bool:
        """Whether the board has said how much room it has, what it plays and what time it is."""
        return self._wire is not None and self._size > 0 and self.state is not None and len(self._fresh()) >= CLOCKS

    def _fresh(self) -> list[tuple[float, float, float]]:
        since = self.time.now() - CLOCK_S
        return [one for one in self._clocks if one[2] >= since]

    @property
    def silent(self) -> bool:
        return self.time.now() - self._heard_at > SILENT_S

    def took(self, data: bytes) -> None:
        self._data += data
        while len(self._data) >= HEAD.size:
            kind, _zero, length = HEAD.unpack_from(self._data)
            if len(self._data) < HEAD.size + length:
                return
            body = bytes(self._data[HEAD.size : HEAD.size + length])
            del self._data[: HEAD.size + length]
            try:
                self._read(kind, body)
            except (struct.error, ValueError) as err:
                _LOGGER.warning("The curtain's board sent something unexpected (%s), so it gets its pictures one by one", err)
                self.can = False
                self.close()
                return

    def _read(self, kind: int, body: bytes) -> None:
        now = self._heard_at = self.time.now()
        if kind == HELLO:
            version, leds, size = struct.unpack("<BHI", body)
            if version != VERSION or leds != 400:
                raise ValueError(f"version {version} with {leds} LEDs")
            self._size = size
            self.can = self.can is not False  # one that was not understood before stays out of it until it restarts
        elif kind == TIME:
            token, clock = struct.unpack("<IQ", body)
            if self._asked is not None and self._asked[0] == token:
                asked, self._asked = self._asked[1], None
                self._clocks.append((now - asked, clock / 1e6 - (asked + now) / 2, now))
                if len(self._fresh()) < CLOCKS:
                    self._asked_at = -1e9
                    self.ask_time()
        elif kind == STATE:
            first = self.state is None
            self.state = State(*_STATE.unpack(body))
            if first:
                self._sent = self.state.taken  # nothing else is on its way yet
        else:
            raise ValueError(f"a message of kind {kind}")
        self.heard.set()

    def _send(self, kind: int, body: bytes = b"") -> None:
        if self._wire is not None:
            self._wire.write(HEAD.pack(kind, 0, len(body)) + body)

    # ------------------------------------------------------------ messages
    def ask_time(self) -> None:
        """At most once a second."""
        now = self.time.now()
        if now - self._asked_at >= ASK_S:
            self._asked_at, self._asked = now, (secrets.randbits(32), now)
            self._send(ASK_TIME, struct.pack("<I", self._asked[0]))

    @property
    def clock_ahead(self) -> float:
        """How many seconds the board's clock shows more than ours, by its quickest answer lately."""
        return min(self._fresh())[1]

    @property
    def room(self) -> int:
        """How many packed bytes fit now."""
        return self._size - (self._sent - self.state.freed) % 2**32 if self.state is not None else 0

    def clock(self, stream: int, zero: float, step: float) -> None:
        self._send(CLOCK, struct.pack("<IqI", stream, round(zero * 1e6), round(step * 1e9)))

    def pictures(self, first: int, count: int, packed: bytes) -> None:
        self._sent += len(packed)
        self._send(PICTURES, struct.pack("<IB", first, count) + packed)

    def forget_from(self, first: int) -> None:
        self._send(FROM, struct.pack("<I", first))

    def end(self) -> None:
        self._send(END)


Draw = Callable[[int, int], bytes]
Spawn = Callable[[Coroutine[Any, Any, None], str], asyncio.Task]


class Ahead:
    """One look's pictures on their way to the board. `trouble` says why the live pictures have to come back."""

    def __init__(
        self, player: BoardPlayer, host: Callable[[], str], draw: Draw, zero_at: Callable[[], float], *, first: int, last: int, step: float,
        spawn: Spawn,
    ) -> None:
        """`draw`: `count` packed pictures from number `first`, calculated in a thread. `zero_at`: when picture 0 has to leave the board, in our time.
        `last`: the number after the last picture. `step`: seconds from one picture to the next."""
        self.player = player
        self.time = player.time
        self.first, self.last, self.step = first, last, step
        self.trouble: str | None = None
        self.stream = secrets.randbits(32) | 1
        self._host = host
        self._spawn = spawn
        self._draw = draw
        self._zero_at = zero_at
        self._zero: float | None = None  # on the board's clock, as it was told
        self._next = first
        self._round = 0
        self._waiting: tuple[int, int, bytes] | None = None  # drawn, but there was no room
        self._tried_at = -1e9
        self._known = False  # the board has said that it has this stream
        self.until = self.time.now()  # the board has pictures until then
        self._held_until = self.until  # the same without those that are still on their way
        self._ear: _Ear | None = None  # the connection that the numbers above are for
        self._poke = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = self._spawn(self._run(), "curtain_studio pictures ahead")

    def stop(self) -> None:
        """The board forgets what it has. Its light keeps the picture."""
        if self._task is not None:
            self._task.cancel()
        self.trouble = self.trouble or "stopped"
        if self.player.state is not None:
            self.player.end()
        elif self._known:
            self._spawn(self._end_later(), "curtain_studio end of the pictures ahead")

    async def _end_later(self) -> None:
        """The connection is gone while the board still plays. It has to stop, or it would show its pictures between the live ones."""
        until, ours = self.time.now() + AHEAD_S, None
        while self.time.now() < until:
            if self.player.ear is None:
                try:
                    await self.player.open(self._host())
                    ours = self.player.ear
                except (OSError, CurtainLinkError):
                    pass  # the board has pictures for no longer than this loop goes on
            elif self.player.ear is not ours:
                return  # the next pictures are on their way, and they take the place of these
            if (state := self.player.state) is not None:
                if state.stream == self.stream:
                    self.player.end()
                return
            await self.time.sleep(TICK_S)

    # ------------------------------------------------------------ what the board has
    def leaves_at(self, number: int) -> float:
        """When the board shows this picture, in our time."""
        if self._zero is None or not self.player.ready:
            return self._zero_at() + number * self.step
        return self._zero - self.player.clock_ahead + number * self.step

    @property
    def number(self) -> int:
        """The picture that is due now."""
        return math.floor((self.time.now() - self.leaves_at(0)) / self.step)

    def off_by(self) -> float:
        """How far the board's pictures are from where the song is, in seconds."""
        return 0.0 if self._zero is None or not self.player.ready else abs(self._zero_at() + self.player.clock_ahead - self._zero)

    @property
    def stored_s(self) -> float:
        """For how many seconds the board has pictures."""
        state = self.player.state
        return 0.0 if state is None or state.stream != self.stream else (state.next - self.number) * self.step

    @property
    def sure(self) -> bool:
        """Whether the board can take over."""
        state = self.player.state
        enough = min(self.last, self.first + round(SURE_S / self.step))
        return self.trouble is None and state is not None and state.stream == self.stream and state.next >= enough and state.lit

    def again(self) -> None:
        """The pictures look different from now on: the ones that the board has not shown yet are drawn again."""
        if not self.player.ready:
            self.trouble = "the pictures changed without a connection to the board"
            return
        self._round += 1
        self._waiting = None
        since = max(self.first, self.number + math.ceil(SOON_S / self.step))
        if since < self._next:
            self._next = since
            self.player.forget_from(since)
        self._poke.set()

    # ------------------------------------------------------------ keeping them coming
    async def _run(self) -> None:
        try:
            while self.trouble is None:
                more = False
                if await self._connected():
                    self.player.ask_time()
                    self._steer()
                    self._check()
                    more = await self._feed()
                    if self._known:
                        self.until = math.inf if self._next >= self.last else self.leaves_at(self._next)
                elif self.trouble is None:
                    self.until = self._held_until
                self._poke.clear()
                await self.time.wait([self._poke], PACE_S if more else TICK_S)
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Sending pictures ahead of time failed")
            self.trouble = "an error, which is in Home Assistant's log"

    async def _connected(self) -> bool:
        """Whether messages reach the board. A connection that breaks is opened again, and the board plays what it has meanwhile."""
        player, now = self.player, self.time.now()
        while player.ear is not None and not player.silent and not player.ready:
            player.ask_time()
            player.heard.clear()
            await self.time.wait([player.heard], TICK_S)  # its first messages are on their way
        if player.ready and not player.silent:
            return player.ear is self._ear or self._resume()
        if player.can is False and self._known:
            self.trouble = "the board does not speak as expected"
        elif self._known and now >= self._held_until - 2 * TICK_S:
            self.trouble = "the connection to the board is gone"
        elif now - self._tried_at >= AGAIN_S:
            self._tried_at = now
            try:
                await player.open(self._host())
            except (OSError, CurtainLinkError) as err:
                _LOGGER.debug("No connection to the board's player: %s", err)
                if not self._known:
                    self.trouble = str(err) or "the board does not answer"
            else:
                return await self._connected()
        return False

    def _resume(self) -> bool:
        """After a new connection: go on after the last picture that arrived."""
        if self._known:
            state = self.player.state
            if state.stream != self.stream:
                self.trouble = "the board has restarted"
                return False
            self._next, self._waiting = max(state.next, self.number + 1), None
        self._ear = self.player.ear
        return True

    def _steer(self) -> None:
        """Tell the board when the pictures are due, if that has changed."""
        wanted = self._zero_at() + self.player.clock_ahead
        if self._zero is not None:
            gap = wanted - self._zero
            if abs(gap) > GLIDE_LIMIT:
                self.trouble = "the song is somewhere else"
                return
            if abs(gap) < SAME_S:
                return
            wanted = self._zero + max(-STEER_S, min(STEER_S, gap))
        self._zero = wanted
        self.player.clock(self.stream, wanted, self.step)

    def _check(self) -> None:
        state = self.player.state
        if state is None:
            return
        if state.stream == self.stream:
            self._known = True
            self._held_until = math.inf if state.next >= self.last else self.leaves_at(state.next)
            if not state.lit:
                self.trouble = "the light has another effect"
            elif not state.plays:
                self.trouble = "the board was told to stop"
        elif self._known:
            self.trouble = "the board plays something else"

    async def _feed(self) -> bool:
        """Send what the board needs now. True: there is more, and it can wait a moment."""
        while self.trouble is None and self.player.ready and self._next < self.last:
            number = self.number
            if self._next <= number:
                self._next, self._waiting = number + math.ceil(SOON_S / self.step), None  # late: the ones before would not arrive in time
            if (self._next - number) * self.step > AHEAD_S:
                return False
            if self._waiting is None:
                turn, first, count = self._round, self._next, min(PART, self.last - self._next)
                if count <= 0:
                    return False
                packed = await self.time.work(self._draw, first, count)
                if turn != self._round or first != self._next:
                    continue
                self._waiting = first, count, packed
            if len(self._waiting[2]) > self.player.room:
                return False
            self.player.pictures(*self._waiting)
            self._next += self._waiting[1]
            self._waiting = None
            if (self._next - number) * self.step > FIRST_S:
                return True
        return False
