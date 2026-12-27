"""A universal choreography that is drawn while its song plays for the first time (docs/adr/025).

The worker draws the universal choreographies of a song after analysing it. Until then a listener (listening.py) that also draws can stand in: it
hears the song, finds its beats, parts and chords as they come, and makes the pictures a moment before they are due.

Such a listener's ``GET <address>/state`` has ``draws``: ``[{"id", "name"}, ...]``, the universal choreographies it can draw. ``POST
<address>/pictures`` with ``{"id", "zero", "duration", "title", "artist", "colours"}`` starts one: ``zero`` is when the song's first second is
heard, on the listener's clock, and ``colours`` are those of the album cover ("#rrggbb"). The answer goes on as long as the song and its sound:
for each picture, a big-endian double that says when it is to be seen, on the same clock, and 1200 bytes of light as in a choreography's file
(docs/choreography-format.md). If nothing can be drawn, it is an HTTP error with the reason as text.

`LiveDrawings` asks for the pictures while an auto show plays a scene on a curtain by wire, and gives them to its show. `sources.py` fades from
the scene to them, and back when none come any more. The owner's choice for a song and the switches of the universal choreographies count here too.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .choreography import FPS, PICTURE_BYTES, Choreographies
from .clock import REAL_TIME, TimeSource, Track
from .cover import CoverMissing, cover_hexes, player_cover
from .runner import ShowManager, ShowRunner

if TYPE_CHECKING:
    from .listening import Player

_LOGGER = logging.getLogger(__name__)

HOLDS_S = 0.2  # a picture stays this long when the next one is late
FAR_S = 30.0  # a picture for a moment further away than this is a mistake
JUMPED_S = 1.5  # the song is somewhere else than the drawing believes: it starts again from there
AGAIN_S = 5.0  # before the next try, when a drawing has ended
TRIES = 3  # for a song, as long as no picture came
CONNECT_S, SILENT_S = 3.0, 20.0  # the first picture takes about 8 seconds: the listener has to find the beat
RECORD = struct.calcsize(">d") + PICTURE_BYTES

Stream = Callable[[str, dict[str, Any]], AsyncIterator[bytes]]


class Drawing:
    """The pictures of one song, as they come."""

    def __init__(self, song: str, universal: str, name: str, zero: float) -> None:
        self.song, self.universal, self.name = song, universal, name
        self.zero = zero  # when the song's first second is (or would have been) heard, in monotonic seconds
        self.pictures: deque[tuple[float, bytes]] = deque(maxlen=4 * FPS)
        self.came = False
        self.tries = 1
        self.ended: float | None = None
        self.note = ""  # why it ended
        self.task: asyncio.Task | None = None

    def at(self, moment: float) -> bytes | None:
        """The picture that is due at a moment (monotonic seconds), or None if there is none."""
        for due, picture in reversed(self.pictures):
            if due <= moment + 0.5 / FPS:
                return picture if moment - due <= HOLDS_S else None
        return None

    def take(self, record: bytes, ahead: float, now: float) -> None:
        due = struct.unpack(">d", record[:8])[0] - ahead
        if not abs(due - now) < FAR_S:  # also for "not a number"
            raise ValueError("its pictures are for another time")
        if self.pictures and due <= self.pictures[-1][0]:
            return
        self.pictures.append((due, record[8:]))
        self.came = True


class LiveDrawings:
    """Has a player's song drawn while it plays, as long as nothing better is there."""

    def __init__(self, hass: HomeAssistant, manager: ShowManager, choreographies: Choreographies | None = None,
                 time_source: TimeSource = REAL_TIME, stream: Stream | None = None) -> None:
        self.hass, self.manager, self.choreographies, self.time = hass, manager, choreographies, time_source
        self.stream = stream or self._stream
        self.now: dict[str, Drawing] = {}

    @callback
    def follow(self, player: str, listener: Player) -> None:
        """Called whenever the player's listener has answered."""
        runners = [r for r in self.manager.running_on(player) if r.takes_live]
        track = runners[0].clock.track if runners else None
        wanted = None
        if track is not None and track.duration and listener.draws and self.choreographies is not None:
            wanted = self.choreographies.live_choice(track, listener.draws)
        if wanted is None:
            self.rest(player)
            return
        clock, song = runners[0].clock, track.describe()
        if not clock.playing:
            return
        old, zero = self.now.get(player), clock.mono_at(runners[0].player_offset)
        same = old is not None and (old.song, old.universal) == (song, wanted) and abs(zero - old.zero) < JUMPED_S
        if not same or (old.ended is not None and self.time.now() >= old.ended + AGAIN_S and (old.came or old.tries < TRIES)):
            self.rest(player)
            drawing = self.now[player] = Drawing(song, wanted, self.choreographies.universal[wanted]["name"], zero)
            if same and not old.came:
                drawing.tries = old.tries + 1
            drawing.task = self.hass.async_create_background_task(self._draw(player, listener, drawing, track), name=f"curtain_studio live drawing {player}")
        for runner in runners:
            runner.live = self.now[player]

    @callback
    def rest(self, player: str) -> None:
        drawing = self.now.pop(player, None)
        if drawing is None:
            return
        if drawing.task is not None:
            drawing.task.cancel()
        for runner in self.manager.running_on(player):
            if runner.live is drawing:
                runner.live = None

    async def _draw(self, player: str, listener: Player, drawing: Drawing, track: Track) -> None:
        try:
            body = {"id": drawing.universal, "zero": drawing.zero + listener.ahead, "duration": track.duration, "title": track.title[:200],
                    "artist": track.artist[:200], "colours": await self._colours(player)}
            rest = b""
            async for part in self.stream(listener.address, body):
                rest += part
                while len(rest) >= RECORD:
                    drawing.take(rest[:RECORD], listener.ahead, self.time.now())
                    rest = rest[RECORD:]
        except (HomeAssistantError, aiohttp.ClientError, TimeoutError, ValueError) as err:
            drawing.note = str(err) or type(err).__name__
            _LOGGER.info("Curtain Studio: %s is not drawn while it plays: %s", drawing.song, drawing.note)
        drawing.ended = self.time.now()

    async def _colours(self, player: str) -> list[str]:
        """The album cover's colours. The choreography has its own if there is no cover."""
        try:
            return await self.hass.async_add_executor_job(cover_hexes, await player_cover(self.hass, player))
        except CoverMissing:
            return []
        except Exception as err:  # noqa: BLE001 - whatever the player's integration raises
            _LOGGER.warning("Curtain Studio could not read the album cover on %s: %s", player, err)
            return []

    async def _stream(self, address: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        limits = aiohttp.ClientTimeout(total=None, sock_connect=CONNECT_S, sock_read=SILENT_S)
        async with async_get_clientsession(self.hass).post(f"{address}/pictures", json=body, timeout=limits, allow_redirects=False) as reply:
            if reply.status != 200:
                said = (await reply.content.read(300)).decode("utf-8", "replace").strip()
                raise ValueError(said if reply.status == 404 and said else f"HTTP {reply.status}")
            async for part in reply.content.iter_any():
                yield part


def live_on(runners: list[ShowRunner]) -> Drawing | None:
    """The drawing that is on a player's curtains now."""
    return next((r.live for r in runners if r.live is not None and r.live.came and r.live.ended is None), None)
