"""A universal choreography that is drawn while its song plays for the first time (docs/adr/025 and 026).

The worker draws the universal choreographies of a song after analysing it. Until then a listener (listening.py) that also draws can stand in: it
hears the song, finds its beats, parts and chords as they come, and makes the pictures a moment before they are due.

Such a listener's ``GET <address>/state`` has ``draws``: ``[{"id", "name"}, ...]``, the universal choreographies it can draw. ``POST
<address>/pictures`` with ``{"id", "zero", "duration", "title", "artist", "colours", "cover", "tag"}`` starts one: ``zero`` is when the song's first
second is heard, on the listener's clock, ``colours`` are those of the album cover ("#rrggbb") and ``cover`` says how much they count, from 0 to 1.
The answer goes on as long as the song and its sound:
for each picture, a big-endian double that says when it is to be seen, on the same clock, and 1200 bytes of light as in a choreography's file
(docs/choreography-format.md). If nothing can be drawn, it is an HTTP error with the reason as text.

While it draws, ``GET <address>/state`` may have ``drawings``: under the request's ``tag``, what the choreography hears now and what it does because of
it. `report` takes the parts that the page Playing shows.

`LiveDrawings` asks for the pictures as soon as an auto show plays a scene on a curtain by wire, and gives them to its show. `sources.py` keeps the
curtain dark until the first one comes, for WAITS_S at most. When a drawing ends too early, the curtain waits in the dark for the next try. Only after
TRIES of them does it show a scene: the owner wants to see the default choreographies from the first second, and no others (2026-12-30). The owner's choice for a song and the switches of the universal choreographies count here too.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import struct
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .choreography import FPS, PICTURE_BYTES, Choreographies, diary
from .clock import REAL_TIME, TimeSource, Track
from .cover import CoverMissing, cover_hexes, player_cover
from .runner import ShowManager, ShowRunner

if TYPE_CHECKING:
    from .listening import Player

_LOGGER = logging.getLogger(__name__)

HOLDS_S = 0.2  # a picture stays this long when the next one is late
FAR_S = 30.0  # a picture for a moment further away than this is a mistake
JUMPED_S = 1.5  # the song is somewhere else than the drawing believes: it starts again from there
AGAIN_S = 2.0  # before the next try, when a drawing has ended
TRIES = 3  # in a row for a song
LASTED_S = 30.0  # a drawing that went on for so long was no failure
WAITS_S = 4.0  # the scene stays away this long for the first picture
CONNECT_S, SILENT_S = 3.0, 20.0  # an older choreography needs about 8 seconds for its first picture: it waits for the beat
RECORD = struct.calcsize(">d") + PICTURE_BYTES

Stream = Callable[[str, dict[str, Any]], AsyncIterator[bytes]]


HEARD = ("loud", "energy", "bass", "middle", "high", "drums", "voice", "busy", "mood", "sure", "lift")


def report(value: Any) -> dict[str, Any] | None:
    """What a drawing says about itself, for the page Playing. The listener is another program, so only what has the right form gets through."""
    if not isinstance(value, dict):
        return None

    def number(of: Any, key: str, most: float) -> float | None:
        found = of.get(key) if isinstance(of, dict) else None
        return round(min(most, max(0.0, float(found))), 2) if type(found) in (int, float) and found == found else None

    heard = {key: number(value.get("heard"), key, 1.0) for key in HEARD}
    return {
        **diary(value), "does": str(value.get("does") or "")[:200], "at": number(value, "t", 36000), "since": number(value, "since", 36000) or 0.0,
        "tempo": number(value, "tempo", 400), "every": 2 if value.get("every") == 2 else 1, "heard": {k: v for k, v in heard.items() if v is not None},
        "pace": number(value.get("sets"), "pace", 10), "light": number(value.get("sets"), "light", 2),
    }


class Drawing:
    """The pictures of one song, as they come."""

    def __init__(self, song: str, universal: str, name: str, zero: float, asked: float = 0.0) -> None:
        self.song, self.universal, self.name = song, universal, name
        self.zero = zero  # when the song's first second is (or would have been) heard, in monotonic seconds
        self.pictures: deque[tuple[float, bytes]] = deque(maxlen=4 * FPS)
        self.came = False
        self.begins: float | None = None  # when its first picture is due
        self.tries = 1
        self.ended: float | None = None
        self.note = ""  # why it ended
        self.asked = asked  # when, in monotonic seconds
        self.tag = secrets.token_hex(8)  # its name in the listener's answers
        self.colours: list[str] | None = None  # the album cover's; None: not read yet
        self.report: dict[str, Any] | None = None
        self.task: asyncio.Task | None = None

    @property
    def lasted(self) -> bool:
        return self.ended is not None and self.came and self.ended - self.asked >= LASTED_S

    def at(self, moment: float) -> bytes | None:
        """The picture that is due at a moment (monotonic seconds), or None if there is none."""
        for due, picture in reversed(self.pictures):
            if due <= moment + 0.5 / FPS:
                return picture if moment - due <= HOLDS_S else None
        return None

    def awaited(self, now: float, moment: float) -> bool:
        """Whether a picture is still to come at a moment, and soon, so that no scene has to start before it."""
        if self.ended is not None:
            return self.tries < TRIES and self.at(moment) is None
        if self.begins is not None:
            return now < self.asked + WAITS_S and moment < self.begins - 0.5 / FPS
        return now < self.asked + WAITS_S

    def take(self, record: bytes, ahead: float, now: float) -> None:
        due = struct.unpack(">d", record[:8])[0] - ahead
        if not abs(due - now) < FAR_S:  # also for "not a number"
            raise ValueError("its pictures are for another time")
        if self.pictures and due <= self.pictures[-1][0]:
            return
        self.pictures.append((due, record[8:]))
        self.begins = due if self.begins is None else self.begins
        self.came = True


class LiveDrawings:
    """Has a player's song drawn while it plays, as long as nothing better is there."""

    def __init__(self, hass: HomeAssistant, manager: ShowManager, choreographies: Choreographies | None = None,
                 time_source: TimeSource = REAL_TIME, stream: Stream | None = None) -> None:
        self.hass, self.manager, self.choreographies, self.time = hass, manager, choreographies, time_source
        self.stream = stream or self._stream
        self.now: dict[str, Drawing] = {}

    def expects(self, listener: Player, track: Track) -> bool:
        """Whether a song that starts now is going to be drawn."""
        return bool(track.duration and listener.draws and self.choreographies is not None and self.choreographies.live_choice(track, listener.draws))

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
        if not same or (old.ended is not None and self.time.now() >= old.ended + AGAIN_S and (old.lasted or old.tries < TRIES)):
            self.rest(player)
            drawing = self.now[player] = Drawing(song, wanted, self.choreographies.universal[wanted]["name"], zero, self.time.now())
            if same and not old.lasted:
                drawing.tries = old.tries + 1
            drawing.task = self.hass.async_create_background_task(self._draw(player, listener, drawing, track), name=f"curtain_studio live drawing {player}")
        now = self.now[player]
        now.report = report(listener.drawings.get(now.tag)) or now.report
        for runner in runners:
            runner.live = now

    @callback
    def rest(self, player: str) -> None:
        for runner in self.manager.running_on(player):
            runner.live_due = 0.0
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
            drawing.colours = await self._colours(player)
            body = {"id": drawing.universal, "tag": drawing.tag, "cover": self.manager.store.cover_share, "zero": drawing.zero + listener.ahead, "duration": track.duration, "title": track.title[:200],
                    "artist": track.artist[:200], "colours": drawing.colours}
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
