"""Beats found while a song plays, for its first play and for songs that nobody has analysed (docs/adr/023).

A program on another computer, the listener, gets the same sound as the speaker: it is a silent AirPlay speaker in the speaker's
group. It finds the beats and says when the next ones are heard. `LiveBeats` asks it twice a second while the player plays, and hands
the beats to the shows on that player that do not know the song's own beats (`ShowRunner.hear`).

The listener answers ``GET <address>/state`` with JSON: ``now`` (its clock, in seconds), ``state`` ("in time", "not sure of the beat",
"silence" or "no music"), ``beats`` (a list of ``{"at": seconds on that clock, "bar": starts a bar}``) and ``lead_s`` (how long before it is
heard the sound arrives). Beats are timed by the sound itself, so the delays of docs/adr/022 play no part in them.

A listener may also draw while it listens: live_drawing.py describes that.

A listener may also keep what it heard. Then its answer has ``keeps_s`` (for how long), and ``GET <address>/sound?from=<seconds>&to=<seconds>``
gives what was heard between two times on its clock: a mono WAV with 16 bits per sample and the header ``X-Heard-At``, the time at which
its first sample was heard. It is one piece without a break and may be shorter than asked for. Otherwise the answer is an HTTP error with the reason
as text, for example when some of the sound got lost: every beat after that would be at the wrong time. `recording.py` takes whole songs from it.

A listener whose answer has ``places`` can also say where in an analysed song its sound is: place.py describes that.
"""

from __future__ import annotations

import asyncio
import io
import logging
import wave
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import aiohttp
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util.json import json_loads

from .clock import PLAYING, REAL_TIME, TimeSource, Track
from .live_drawing import LiveDrawings
from .place import Place
from .runner import ShowManager
from .showmodel import SIGNAL_SHOWS, ShowStore

_LOGGER = logging.getLogger(__name__)

EVERY_S = 0.5  # how often the listener is asked while the player plays
AGAIN_S = 5.0  # and how soon again when it did not answer
ANSWER_S = 2.0  # it has this long to answer
MAX_ANSWER = 100_000  # bytes
SOUND_S = 60.0  # how long a whole song may take to come over the home network
MAX_SOUND = 110_000_000  # bytes: 20 minutes at 44.1 kHz
NO_SONG_S = 7200.0  # an answer that names a later second of a song makes no sense
MAX_AHEAD_S = 30.0  # a beat further away than this is a mistake
KEPT_S = 8.0  # beats stay this long after they were heard: the scenes let them fade out
FIXED_S = 0.35  # a beat this close is not moved any more: the curtain may be on its way to it
IN_TIME = "in time"
SAYS = {
    "no music": "No music reaches the listener. Is its silent speaker in the group?",
    "silence": "The listener hears silence. If the volume in the Spotify app is at 0, turn it up.",
    "not sure of the beat": "The listener hears the music and is finding the beat.",
}

Ask = Callable[[str], Awaitable[dict[str, Any]]]
Fetch = Callable[[str], Awaitable[tuple[bytes, float]]]
Post = Callable[[str, bytes], Awaitable[dict[str, Any]]]


def _samples(body: bytes) -> tuple[bytes, int]:
    with wave.open(io.BytesIO(body)) as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("its sound is not 16-bit mono")
        return wav.readframes(wav.getnframes()), wav.getframerate()


def reason(err: Exception) -> str:
    return "no reply in time" if isinstance(err, TimeoutError) else str(err) or type(err).__name__


class Player:
    """The listener of one media player."""

    def __init__(self, address: str, speaker: str | None) -> None:
        self.address, self.speaker = address, speaker
        self.beats: list[tuple[float, bool]] = []  # monotonic seconds, starts a bar
        self.clocks: deque[tuple[float, float]] = deque(maxlen=30)  # how long an answer took, and the listener's clock minus ours
        self.state = ""
        self.error = ""
        self.join_error = ""
        self.lead: float | None = None
        self.keeps = 0.0  # seconds of sound that it keeps
        self.places = False  # it can say where in an analysed song its sound is
        self.draws: list[str] = []  # the universal choreographies that it can draw
        self.drawings: dict[str, Any] = {}  # what its drawings say about themselves (live_drawing.py, `report`)
        self.task: asyncio.Task | None = None

    def take(self, answer: dict[str, Any], asked: float, answered: float) -> None:
        """An answer with the beats to come. Of the last answers, the quickest one knows best how the two clocks differ."""
        now = float(answer["now"])
        self.clocks.append((answered - asked, now - (asked + answered) / 2))
        ahead = self.ahead
        self.state = str(answer["state"])
        lead = answer.get("lead_s")
        self.lead = float(lead) if isinstance(lead, (int, float)) else None
        keeps = answer.get("keeps_s")
        self.keeps = float(keeps) if isinstance(keeps, (int, float)) else 0.0
        self.places = answer.get("places") is True
        draws = answer.get("draws")
        self.draws = [str(d["id"]) for d in draws[:20] if isinstance(d, dict) and "id" in d] if isinstance(draws, list) else []
        self.drawings = found if isinstance(found := answer.get("drawings"), dict) else {}
        kept = [b for b in self.beats if answered - KEPT_S < b[0] < answered + FIXED_S]
        new = sorted((float(b["at"]) - ahead, bool(b["bar"])) for b in answer["beats"][:200]) if self.state == IN_TIME else []
        new = [b for b in new if answered < b[0] < answered + MAX_AHEAD_S]
        if kept and len(new) > 1:
            pace = min(b[0] - a[0] for a, b in zip(new, new[1:], strict=False))
            new = [b for b in new if b[0] > kept[-1][0] + pace / 2]
        elif kept:
            new = [b for b in new if b[0] > kept[-1][0] + FIXED_S / 2]
        self.beats = kept + new

    @property
    def ahead(self) -> float:
        """The listener's clock minus ours, in seconds."""
        return min(self.clocks)[1]

    @property
    def line(self) -> str:
        """What the page says about it."""
        if self.error:
            return f"The listener doesn't answer: {self.error}"
        if self.state == IN_TIME:
            return "In time with the music."
        return SAYS.get(self.state, "Waiting for music.")


class LiveBeats:
    """Asks the listeners of all players that have one."""

    def __init__(self, hass: HomeAssistant, store: ShowStore, manager: ShowManager, ask: Ask | None = None, time_source: TimeSource = REAL_TIME,
                 fetch: Fetch | None = None, drawings: LiveDrawings | None = None, post: Post | None = None) -> None:
        self.hass, self.store, self.manager, self.time = hass, store, manager, time_source
        self.ask = ask or self._ask
        self.fetch = fetch or self._fetch
        self.post = post or self._post
        self.drawings = drawings or LiveDrawings(hass, manager)
        self.players: dict[str, Player] = {}
        self.heard: Callable[[str, list[tuple[float, bool]], str], None] = lambda *_: None  # sync_watch.py: after every answer, and after none
        manager.expects_live = self._expects
        self._unsub_state: CALLBACK_TYPE | None = None
        self._unsub_signal: CALLBACK_TYPE | None = None

    @callback
    def start(self) -> None:
        self._unsub_signal = async_dispatcher_connect(self.hass, SIGNAL_SHOWS, self.refresh)
        self.refresh()

    @callback
    def refresh(self) -> None:
        """The settings may name other listeners now."""
        wanted = {p: (s["address"], s["speaker"]) for p, s in self.store.listeners().items()}
        if wanted == {p: (x.address, x.speaker) for p, x in self.players.items()}:
            return
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        for player in list(self.players):
            if wanted.get(player) != (self.players[player].address, self.players[player].speaker):
                self._rest(player)
                del self.players[player]
        for player, (address, speaker) in wanted.items():
            if player not in self.players:
                self.players[player] = Player(address, speaker)
                state = self.hass.states.get(player)
                if state is not None and state.state == PLAYING:
                    self._listen(player)
        if self.players:
            self._unsub_state = async_track_state_change_event(self.hass, list(self.players), self._state_event)

    async def shutdown(self) -> None:
        for unsub in (self._unsub_state, self._unsub_signal):
            if unsub is not None:
                unsub()
        self._unsub_state = self._unsub_signal = None
        for player in self.players:
            self._rest(player)

    @callback
    def _state_event(self, event: Event[EventStateChangedData]) -> None:
        player, new = event.data["entity_id"], event.data["new_state"]
        if new is not None and new.state == PLAYING:
            self._listen(player)
        else:
            self._rest(player)

    @callback
    def _listen(self, player: str) -> None:
        one = self.players[player]
        if one.task is None or one.task.done():
            one.task = self.hass.async_create_background_task(self._follow(player, one), name=f"curtain_studio listener {player}")

    @callback
    def _rest(self, player: str) -> None:
        one = self.players[player]
        if one.task is not None:
            one.task.cancel()
        one.task, one.beats, one.state, one.error = None, [], "", ""
        self.drawings.rest(player)

    def _expects(self, player: str, track: Track) -> bool:
        one = self.players.get(player)
        return self.manager.testing is None and one is not None and bool(one.clocks) and not one.error and self.drawings.expects(one, track)

    @callback
    def begin(self, player: str) -> None:
        """A show for a new song has started. Its drawing is asked for at once, not only with the listener's next answer."""
        one = self.players.get(player)
        if one is not None and one.clocks and not one.error:
            self.drawings.follow(player, one)

    def has(self, player: str) -> bool:
        """Whether a listener is set for this player."""
        return player in self.players

    async def sound(self, player: str, since: float, until: float) -> tuple[bytes, int, float]:
        """What the speaker played between two monotonic times: 16-bit mono samples, their rate and when the first one was heard.
        Raises ValueError with the reason."""
        one = self.players.get(player)
        if one is None or not one.clocks:
            raise ValueError("The listener hasn't answered yet.")
        if not one.keeps:
            raise ValueError("This listener doesn't save what it hears. Songs from the Spotify app need one that does.")
        ahead = one.ahead
        try:
            body, heard = await self.fetch(f"{one.address}/sound?from={since + ahead:.4f}&to={until + ahead:.4f}")
            samples, rate = await self.hass.async_add_executor_job(_samples, body)
        except (HomeAssistantError, aiohttp.ClientError, TimeoutError, ValueError, EOFError, wave.Error) as err:
            raise ValueError(f"The listener couldn't provide the song: {reason(err)}.") from err
        return samples, rate, heard - ahead

    def finds_places(self, player: str) -> bool:
        """Whether this player's listener can say where in an analysed song its sound is."""
        one = self.players.get(player)
        return one is not None and one.places and bool(one.clocks) and not one.error

    async def place(self, player: str, bands: bytes, since: float, until: float, near: float) -> Place | None:
        """Where in the song of `bands` the sound between two monotonic times is; `near` is the second of the song that is expected at `since`.
        None: the listener has too little sound of that time. Raises ValueError with the reason if it does not answer as it should."""
        one = self.players[player]
        ahead = one.ahead
        try:
            said = await self.post(f"{one.address}/place?from={since + ahead:.4f}&to={until + ahead:.4f}&near={near:.4f}", bands)
            if "error" in said:
                return None
            place = Place(float(said["heard_at"]) - ahead - float(said["position"]), float(said["score"]), float(said["rival"]))
        except (HomeAssistantError, aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError) as err:
            raise ValueError(f"The listener couldn't say where in the song it is: {reason(err)}.") from err
        if not since - NO_SONG_S < place.zero < until + 1:
            raise ValueError("The listener gave a place that no song has.")
        return place

    def status(self, player: str) -> dict[str, Any] | None:
        """For the page; None: this player has no listener."""
        one = self.players.get(player)
        if one is None:
            return None
        return {"in_time": not one.error and one.state == IN_TIME, "line": one.line, "lead_s": one.lead, "join_error": one.join_error or None}

    # ------------------------------------------------------------ while it plays
    async def _follow(self, player: str, one: Player) -> None:
        await self._join(player, one)
        while True:
            asked = self.time.now()
            try:
                answer = await self.ask(one.address)
                one.take(answer, asked, self.time.now())
                one.error = ""
            except (HomeAssistantError, aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError) as err:
                if not one.error:
                    _LOGGER.warning("Curtain Studio: the listener at %s does not answer as expected: %s", one.address, reason(err))
                one.error = reason(err)
                one.beats, one.state = [b for b in one.beats if b[0] <= self.time.now()], ""
            for runner in self.manager.running_on(player):
                if runner.trigger != "calibration":
                    runner.listening = one.line
                    runner.hear(one.beats)
            self.heard(player, one.beats, one.error)
            if not one.error and self.manager.testing is None:
                self.drawings.follow(player, one)
            await self.time.sleep(AGAIN_S if one.error else EVERY_S)

    async def try_out(self, address: str) -> None:
        """Whether a listener answers at an address, before it is saved. Raises ValueError with the reason."""
        try:
            Player(address, None).take(await self.ask(address), self.time.now(), self.time.now())
        except (HomeAssistantError, aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError) as err:
            raise ValueError(f"No answer from the listener at {address}: {reason(err)}. Check the address and that the listener is running.") from err

    async def _join(self, player: str, one: Player) -> None:
        """The silent speaker joins the group when the music starts. The owner may take it out again: it is not put back until the next start."""
        one.join_error = ""
        state = self.hass.states.get(player)
        if one.speaker is None or state is None or one.speaker in (state.attributes.get("group_members") or []):
            return
        try:
            await self.hass.services.async_call("media_player", "join", {"entity_id": player, "group_members": [one.speaker]}, blocking=True)
        except HomeAssistantError as err:
            name = silent.name if (silent := self.hass.states.get(one.speaker)) is not None else one.speaker
            one.join_error = f"{name} could not join the group: {err}"
            _LOGGER.warning("Curtain Studio: %s", one.join_error)

    async def _ask(self, address: str) -> dict[str, Any]:
        body, _ = await self._get(f"{address}/state", ANSWER_S, MAX_ANSWER)
        answer = json_loads(body)
        if not isinstance(answer, dict):
            raise ValueError("the answer is not a JSON object")
        return answer

    async def _fetch(self, url: str) -> tuple[bytes, float]:
        body, headers = await self._get(url, SOUND_S, MAX_SOUND)
        if "X-Heard-At" not in headers:
            raise ValueError("it doesn't say when the sound was heard")
        return body, float(headers["X-Heard-At"])

    async def _post(self, url: str, body: bytes) -> dict[str, Any]:
        limit = aiohttp.ClientTimeout(total=ANSWER_S)
        async with async_get_clientsession(self.hass).post(url, data=body, timeout=limit, allow_redirects=False) as reply:
            if reply.status not in (200, 404):  # 404 comes with the reason: there is no such sound
                raise ValueError(f"HTTP {reply.status}")
            answer = json_loads(await reply.content.read(MAX_ANSWER))
        if not isinstance(answer, dict):
            raise ValueError("the answer is not a JSON object")
        return answer

    async def _get(self, url: str, limit_s: float, most: int) -> tuple[bytes, Mapping[str, str]]:
        async with async_get_clientsession(self.hass).get(url, timeout=aiohttp.ClientTimeout(total=limit_s), allow_redirects=False) as reply:
            if reply.status != 200:
                said = (await reply.content.read(200)).decode("utf-8", "replace").strip() if url.partition("?")[0].endswith("/sound") else ""
                raise ValueError(said or f"HTTP {reply.status}")
            body = bytearray()
            async for part in reply.content.iter_chunked(65536):
                body += part
                if len(body) > most:
                    raise ValueError("the answer is too long")
            return bytes(body), reply.headers
