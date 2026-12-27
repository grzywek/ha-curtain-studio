"""Beats found while a song plays, for its first play and for songs that nobody has analysed (docs/adr/023).

A program on another computer, the listener, gets the same sound as the speaker: it is a silent AirPlay speaker in the speaker's
group. It finds the beats and says when the next ones are heard. `LiveBeats` asks it twice a second while the player plays, and hands
the beats to the shows on that player that do not know the song's own beats (`ShowRunner.hear`).

The listener answers ``GET <address>/state`` with JSON: ``now`` (its clock, in seconds), ``state`` ("in time", "not sure of the beat",
"silence" or "no music"), ``beats`` (a list of ``{"at": seconds on that clock, "bar": starts a bar}``) and ``lead_s`` (how long before it is
heard the sound arrives). Beats are timed by the sound itself, so the delays of docs/adr/022 play no part in them.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util.json import json_loads

from .clock import PLAYING, REAL_TIME, TimeSource
from .runner import ShowManager
from .showmodel import SIGNAL_SHOWS, ShowStore

_LOGGER = logging.getLogger(__name__)

EVERY_S = 0.5  # how often the listener is asked while the player plays
AGAIN_S = 5.0  # and how soon again when it did not answer
ANSWER_S = 2.0  # it has this long to answer
MAX_ANSWER = 100_000  # bytes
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
        self.task: asyncio.Task | None = None

    def take(self, answer: dict[str, Any], asked: float, answered: float) -> None:
        """An answer with the beats to come. Of the last answers, the quickest one knows best how the two clocks differ."""
        now = float(answer["now"])
        self.clocks.append((answered - asked, now - (asked + answered) / 2))
        ahead = min(self.clocks)[1]
        self.state = str(answer["state"])
        lead = answer.get("lead_s")
        self.lead = float(lead) if isinstance(lead, (int, float)) else None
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
    def line(self) -> str:
        """What the page says about it."""
        if self.error:
            return f"The listener doesn't answer: {self.error}"
        if self.state == IN_TIME:
            return "In time with the music."
        return SAYS.get(self.state, "Waiting for music.")


class LiveBeats:
    """Asks the listeners of all players that have one."""

    def __init__(self, hass: HomeAssistant, store: ShowStore, manager: ShowManager, ask: Ask | None = None, time_source: TimeSource = REAL_TIME) -> None:
        self.hass, self.store, self.manager, self.time = hass, store, manager, time_source
        self.ask = ask or self._ask
        self.players: dict[str, Player] = {}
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
        async with async_get_clientsession(self.hass).get(f"{address}/state", timeout=aiohttp.ClientTimeout(total=ANSWER_S), allow_redirects=False) as reply:
            if reply.status != 200:
                raise ValueError(f"HTTP {reply.status}")
            body = bytearray()
            async for part in reply.content.iter_chunked(16384):
                body += part
                if len(body) > MAX_ANSWER:
                    raise ValueError("the answer is too long")
        answer = json_loads(bytes(body))
        if not isinstance(answer, dict):
            raise ValueError("the answer is not a JSON object")
        return answer
