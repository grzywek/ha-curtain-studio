"""The strips on one WLED controller: a stream of pictures, and an eye on what somebody does with the controller (docs/adr/033).

`WledStream` asks `draw` for a picture 30 times a second and sends it on without waiting for an answer, because WLED gives none. The pictures leave in even
slots, like those of a curtain by wire (`wire.WiredLink`). One that looks like the one before is sent only now and then: that keeps the stream
alive and makes good what got lost.

WLED keeps its own state untouched below the stream and goes back to it when the stream ends. So nothing has to be stored or restored here.

Once a second, the stream reads that state over HTTP. It tells whether the controller is there. And if it changes, somebody has done something with the
strip, so the stream ends at once and leaves the strip alone. Sending does not wait for any of this. A strip that somebody has switched on this way is
normal light: it plays again only after he has switched it off.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .clock import REAL_TIME, TimeSource
from .lamps import FAILED, IDLE, NOT_REACHED, PLAYING, TAKEN, WEB_PORT
from .wire import Connect, Sender, open_port
from .wled_protocol import CONFIG, DDP_PORT, END, INFO, STATE, UDP_PORT, look, next_number, packets, refuses, takes_white

_LOGGER = logging.getLogger(__name__)

SLOT_S = 1 / 30
CATCH_UP_S = 0.02  # a picture that left so much late does not move the slots after it (docs/adr/014)
KEEP_S = 0.5  # a picture that does not change is sent again after this time; WLED gives up after 2.5 s
WATCH_S = 1.0
ANSWER_S = 2.0
MISSES = 3  # so many questions without an answer, and the controller counts as not reached
TRY_AGAIN_S = 5.0
SWITCHED_S = 6.0  # who took the strip to switch it on gets so much time for it
DARK_WATCH_S = 3.0  # how often a strip is asked that somebody has switched off
TOGETHER_S = 1.5  # when somebody switches off all lights, everybody knows after this time

Fetch = Callable[[str], Awaitable[dict[str, Any]]]  # path → the answer
Draw = Callable[[], bytes]


def web(hass: HomeAssistant, host: str, port: int = WEB_PORT) -> Fetch:
    """Questions to a controller's web server. Raises TimeoutError, aiohttp.ClientError or ValueError."""

    async def fetch(path: str) -> dict[str, Any]:
        session = async_get_clientsession(hass)
        async with session.get(f"http://{host}:{port}{path}", timeout=aiohttp.ClientTimeout(total=ANSWER_S)) as answer:
            answer.raise_for_status()
            found = await answer.json(content_type=None)
        if not isinstance(found, dict):
            raise ValueError("the answer is no object")
        return found

    return fetch


def shines(state: dict[str, Any]) -> bool:
    """Whether a controller is switched on, by its own state."""
    return bool(state.get("on")) and bool(state.get("bri", 1))


class WledStream:
    """Pictures for one controller, from `start` until `stop`. It can start again. Once somebody has taken the strip, it does so only after `free`."""

    def __init__(
        self,
        hass: HomeAssistant,
        host: str,
        *,
        port: int = WEB_PORT,
        time: TimeSource = REAL_TIME,
        connect: Connect | None = None,
        fetch: Fetch | None = None,
        changed: Callable[[], None] | None = None,
        returned: Callable[[], None] | None = None,
    ) -> None:
        """`returned`: a strip that was normal light was switched off, and could play again (`free`)."""
        self.hass, self.host, self.time = hass, host, time
        self.state = IDLE
        self.problem = ""  # what is wrong, for the page
        self.pictures = 0
        self._connect = connect or open_port
        self._fetch = fetch or web(hass, host, port)
        self._changed, self._returned = changed, returned
        self.ordinary = False  # somebody has it on as normal light
        self.taken_at = 0.0  # when somebody switched it on or off
        self.bright = 0  # how bright that is, from 0 to 255
        self._settles = -1e9  # until then, the strip may be switched off below the stream
        self._used: asyncio.Task | None = None  # waits until he switches it off
        self._udp_port = UDP_PORT
        self._sender: Sender | None = None
        self._tasks: list[asyncio.Task] = []
        self._number = 0
        self._shown: bytes | None = None
        self._sent_at = -1e9
        self._twice = False  # a new picture goes out in two slots, in case one gets lost
        self._live = False  # the controller shows our stream
        self._white = False  # the white goes with the colours (wled_protocol.py)
        self.dim_white = False  # and is worked out for light that is dim on purpose
        self._refused_at = -1e9

    # ---------------------------------------------------------------- start and stop
    def start(self, draw: Draw) -> None:
        """Send what `draw` gives, red, green and blue of every pixel from the first one on, until `stop`."""
        if self.state in (TAKEN, FAILED) or self._tasks:
            return
        self._tell(PLAYING)
        self._shown = None
        self._tasks = [
            self.hass.async_create_background_task(self._send(draw), name=f"curtain_studio strip {self.host}"),
            self.hass.async_create_background_task(self._watch(), name=f"curtain_studio strip {self.host} state"),
        ]

    @property
    def running(self) -> bool:
        return bool(self._tasks)

    def free(self) -> None:
        """A new song: a strip that somebody switched off in the one before may play again. One that he uses as normal light stays his."""
        if self.state in (TAKEN, FAILED) and not self.ordinary:
            self.forget()
            self._tell(IDLE)

    async def take(self) -> None:
        """Somebody is about to switch the strip on as normal light."""
        self._leave_to_him(ordinary=True, waits=True)
        await self._end()

    def _leave_to_him(self, *, ordinary: bool, waits: bool = False) -> None:
        self.forget()
        self.ordinary, self.taken_at = ordinary, self.time.now()
        self._tell(TAKEN)
        self._used = self.hass.async_create_background_task(self._follow(waits), name=f"curtain_studio strip {self.host} normal light", eager_start=False)

    async def _follow(self, waits: bool) -> None:
        """What he does with the strip while it is his. `waits`: he has not switched it on yet."""
        until = self.time.now() + SWITCHED_S
        while True:
            state = await self._ask(STATE)
            if state is not None:
                lit = shines(state)
                waits = waits and not lit and self.time.now() < until
                before, self.ordinary = self.ordinary, lit or waits
                self.bright = int(state.get("bri") or 0) if lit else 0
                if before and not self.ordinary:
                    await self.time.sleep(TOGETHER_S)
                    if self._returned is not None:
                        self._returned()
            await self.time.sleep(WATCH_S if self.ordinary else DARK_WATCH_S)

    def rejoin(self) -> int:
        """He is done with it as normal light: it may play again at once. The stream covers the strip's own light, which he switches off right after.
        Returns how bright that is, from 0 to 255."""
        self.forget()
        self._tell(IDLE)
        self._settles = self.time.now() + SWITCHED_S
        return self.bright

    def forget(self) -> None:
        """This strip plays here no more, or it plays again."""
        self.ordinary = False
        task, self._used = self._used, None
        if task is not None:
            task.cancel()

    async def stop(self) -> None:
        """Give the strip back: WLED shows its own light again at once. Safe to call more than once."""
        await self._end()
        if self.state not in (TAKEN, FAILED):
            self._tell(IDLE)

    async def _end(self) -> None:
        tasks, self._tasks = self._tasks, []
        current = asyncio.current_task()
        others = [task for task in tasks if task is not current]
        for task in others:
            task.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        self._close()
        if not self._live:
            return
        self._live = False
        try:
            sender = await self._connect(self.host, self._udp_port, lambda err: None)
        except OSError as err:
            _LOGGER.debug("%s: the end of the stream could not be sent: %s", self.host, err)
            return  # WLED goes back by itself after its timeout
        sender.sendto(END)
        sender.sendto(END)  # packets can get lost, and a second one does no harm
        sender.close()

    def _close(self) -> None:
        sender, self._sender = self._sender, None
        if sender is not None:
            sender.close()

    def _tell(self, state: str, problem: str = "") -> None:
        if (state, problem) == (self.state, self.problem):
            return
        self.state, self.problem = state, problem
        if problem:
            _LOGGER.warning("WLED at %s: %s", self.host, problem)
        if self._changed is not None:
            self._changed()

    # ---------------------------------------------------------------- sending
    async def _send(self, draw: Draw) -> None:
        try:
            await self._stream(draw)
        except Exception as err:  # noqa: BLE001 - a mistake in a picture must not leave the strip in it
            _LOGGER.exception("WLED at %s: the pictures ended", self.host)
            self._tell(FAILED, f"Could not create the colours for the strip: {err}")
            await self._end()

    async def _stream(self, draw: Draw) -> None:
        slot = self.time.now()
        while True:
            if self._sender is None and not await self._open():
                await self.time.sleep(TRY_AGAIN_S)
                slot = self.time.now()
                continue
            self._put(draw())
            now = self.time.now()
            slot = (slot if now - slot <= CATCH_UP_S else now) + SLOT_S
            await self.time.sleep(slot - now)

    async def _open(self) -> bool:
        try:
            self._sender = await self._connect(self.host, DDP_PORT, self._refused)
        except OSError as err:
            self._tell(NOT_REACHED, f"Cannot reach the controller: {err}")
            return False
        return True

    def _put(self, picture: bytes) -> None:
        now = self.time.now()
        waiting = getattr(self._sender, "get_write_buffer_size", None)
        if waiting is not None and waiting():
            return  # the network takes nothing at the moment, and a picture that waits comes too late
        fresh = picture != self._shown
        if not fresh and not self._twice and now - self._sent_at < KEEP_S:
            return
        self._twice = fresh
        self._shown, self._sent_at = picture, now
        self._number = next_number(self._number)
        for packet in packets(picture, self._number, white=self._white, dim=self.dim_white):
            self._sender.sendto(packet)
        self._live = True
        self.pictures += 1

    def _refused(self, err: Exception) -> None:
        """The controller's computer answers that nobody listens there, or the network has no way to it. Later packets are tried all the same."""
        self._refused_at = self.time.now()
        if self.state == PLAYING:
            why = f"Sending failed: {err}"
            if isinstance(err, ConnectionRefusedError):
                why = "The controller does not accept a DDP stream. Is this the address of a WLED controller?"
            self._tell(NOT_REACHED, why)

    # ---------------------------------------------------------------- watching
    async def lit(self) -> bool:
        """Whether somebody has the strip on as an ordinary light. The stream itself does not count: WLED keeps its own state below it."""
        state = await self._ask(STATE)
        return state is not None and shines(state)

    async def _ask(self, path: str) -> dict[str, Any] | None:
        try:
            return await self._fetch(path)
        except (TimeoutError, OSError, ValueError, aiohttp.ClientError) as err:
            _LOGGER.debug("%s did not answer %s: %s", self.host, path, err)
            return None

    async def _watch(self) -> None:
        """See whether the controller is there and whether somebody uses it."""
        before: tuple[Any, ...] | None = None
        missed, answered_at = 0, self.time.now()
        info = await self._ask(INFO)
        if info and isinstance(port := info.get("udpport"), int) and 0 < port < 65536:
            self._udp_port = port
        if config := await self._ask(CONFIG):
            self._white = takes_white(config)
            self._shown = None  # the picture that stands goes out again in the right way
        while True:
            state = await self._ask(STATE)
            if state is None:
                missed += 1
                if missed >= MISSES:
                    self._tell(NOT_REACHED, "The controller does not answer. Check its power and network.")
            else:
                if missed and before is not None and await self._restarted(self.time.now() - answered_at):
                    before = None  # after a restart it has its start settings, which nobody chose now
                missed, answered_at = 0, self.time.now()
                if before is None or self.time.now() < self._settles:
                    before = look(state)
                if refuses(state) or look(state) != before:
                    self._leave_to_him(ordinary=shines(state))
                    await self._end()
                    return
                if self.time.now() - self._refused_at > 2 * WATCH_S:
                    self._tell(PLAYING)
            await self.time.sleep(WATCH_S)

    async def _restarted(self, within: float) -> bool:
        info = await self._ask(INFO)
        up = info.get("uptime") if info else None
        return isinstance(up, (int, float)) and up <= within + WATCH_S
