"""The light test: every lamp of the room one after another, then all of them in time with music, until somebody stops it (docs/adr/041).

The music is a piece of our own (`light_test_score.py`), which Music Assistant plays on the speaker like any other sound. The light is made from the same notes
(`light_test_light.py`) and plays like the choreography of a song: the curtain's board, the strips and the lamps get it on the ways that they have for
songs. So what is late in the test is late in a song too.

While the test is on, no other show starts (`ShowManager.testing`). When it ends, every lamp goes back to what it was before.

**Dark first:** the show begins as soon as the player says that it plays, which is before anybody hears it, and its first bars are dark. The owner on
2026-12-30, when the lights waited for the listener instead: "it does not switch off all lights and the curtain first", and the curtain missed its turn.

**In time:** the delay that the owner has set for the speaker counts at first. If the speaker has a listener, it says during the dark bars where in the piece
the sound is, as for songs (place.py), and the show moves there.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import light_test_light as light, light_test_sound as sound
from .choreography import BuiltIn, Choreographies
from .clock import MediaClock, in_music_assistant
from .fixtures import CurtainFixture
from .place import Keeper, Place
from .runner import LIGHT_TEST, ShowManager
from .showmodel import ShowStore, normalize_show
from .light_test_score import BEATS_PER_BAR, LOOP_S, beats

if TYPE_CHECKING:
    from .autoshow import AutoShows
    from .lighting import Lighting
    from .listening import LiveBeats

_LOGGER = logging.getLogger(__name__)

KEY = "00000000114e57e5"  # stands where a choreography has the key of its song
STARTS_S = 25.0  # so long the player may take until it plays
FINDS_S = 12.0  # so long the page says that the listener looks for the place
SHORT_S = 3.0
AT_THE_END_S = 8.0  # a player that stops so close to the end of the file has played it to the end

OFF, STARTING, PLAYING, PAUSED = "off", "starting", "playing", "paused"


class LightTest:
    """One test at a time."""

    def __init__(
        self, hass: HomeAssistant, store: ShowStore, manager: ShowManager, lighting: Lighting, choreographies: Choreographies, ears: LiveBeats,
        auto_shows: AutoShows | None = None,
    ) -> None:
        self.hass, self.store, self.manager, self.lighting, self.choreographies, self.ears = hass, store, manager, lighting, choreographies, ears
        self.auto_shows, self.time = auto_shows, manager.time
        self.state, self.problem, self.player = OFF, "", None
        self.lamps: list[dict[str, Any]] = []
        self.clock: MediaClock | None = None
        self.keeper: Keeper | None = None
        self.bands = b""
        self._task: asyncio.Task | None = None
        self._changed = asyncio.Event()

    # ---------------------------------------------------------------- what the page asks
    def players(self) -> list[str]:
        """The speakers that can play it, the best one first: those with auto shows, one that plays and one with a listener before the others."""
        known = [p for p in self.store.auto_settings() if (s := self.hass.states.get(p)) is not None and in_music_assistant(s) and s.state not in ("unavailable", "unknown")]
        return sorted(known, key=lambda p: (not self.ears.has(p), self.hass.states.get(p).state != "playing", p))

    def status(self) -> dict[str, Any]:
        name = lambda p: s.name if (s := self.hass.states.get(p)) is not None else p  # noqa: E731
        return {
            "state": self.state, "problem": self.problem, "player": self.player, "players": [{"id": p, "name": name(p)} for p in self.players()],
            "now": self._now(), "timing": self._timing(), "ready": self._cannot() is None, "why": self._cannot() or "",
        }

    def _now(self) -> str:
        if self.state != PLAYING or (runner := self._runner()) is None:
            return ""
        return light.says(self.lamps, max(0.0, runner.lane_time(0.0)) % LOOP_S)

    def _timing(self) -> str:
        if self.state != PLAYING or self.player is None:
            return ""
        if self.keeper is not None and self.keeper.zero is not None:
            return "The lights follow the sound itself."
        if self.keeper is not None and self.ears.has(self.player) and self.time.now() - self.keeper.changed < FINDS_S:
            return "Listening for the music, so that the lights are in time with it."
        return f"The lights use the delay set for this speaker: {self.store.player_offset(self.player):.2f} s."

    def _runner(self) -> Any:
        return next((r for r in self.manager.running_on(self.player) if r.trigger == LIGHT_TEST), None) if self.player else None

    def _curtains(self) -> list[CurtainFixture]:
        """The curtains by wire in the lamps' room."""
        fixtures, _missing = self.manager.resolve_fixtures(None)
        wired = [fx for fx in fixtures if isinstance(fx, CurtainFixture) and fx.engine.capabilities["rgb"]]
        return [fx for fx in wired if fx.id == self.lighting.curtain] or wired

    def _cannot(self) -> str | None:
        if not self._curtains():
            return "The light test needs a curtain connected by wire."
        if not self.lighting.party_accepted:
            return "The test has fast flashes. First, switch to Party once and confirm its warning."
        return None if self.players() else "First, choose a Music Assistant player under Settings → Auto shows."

    # ---------------------------------------------------------------- start and stop
    async def start(self, player: str | None = None) -> None:
        """Play the test on a speaker. Raises ValueError with what is missing."""
        if why := self._cannot():
            raise ValueError(why)
        if player is not None and player not in self.players():
            raise ValueError(f"{player} cannot play the light test. Choose one of the players with auto shows.")
        await self.stop()
        self.player, self.problem, self.state = player or self.players()[0], "", STARTING
        self.lamps = [lamp for lamp in self.lighting.lamps if lamp["enabled"]]
        address = sound.url(self.hass)

        def make() -> tuple[BuiltIn, bytes]:
            marks = [n * LOOP_S + t for n in range(sound.LOOPS) for t in beats()]
            return BuiltIn(
                light.pictures(self.lamps) * sound.LOOPS, {"times": marks, "bars": list(range(0, len(marks), BEATS_PER_BAR))},
                light.lights(self.lamps, sound.LOOPS) if self.lamps else None, light.MADE,
            ), sound.BANDS_PATH.read_bytes()

        self.choreographies.builtin[KEY], self.bands = await self.hass.async_add_executor_job(make)
        self.manager.testing = self.player
        for runner in list(self.manager.runners.values()):
            if runner.trigger in ("auto", "calibration") or runner.player == self.player:
                await runner.stop("the light test started")
        try:
            await self._play(address)
        except HomeAssistantError as err:
            await self._end()
            self.problem = f"The speaker did not play the test: {err}"
            raise ValueError(self.problem) from err
        self._task = self.hass.async_create_background_task(self._run(address), name="curtain_studio light test", eager_start=False)

    async def _play(self, address: str) -> None:
        await self.hass.services.async_call(
            "media_player", "play_media", {"entity_id": self.player, "media_content_id": address, "media_content_type": "music"}, blocking=True,
        )

    async def stop(self) -> None:
        """End the test, and the music with it. Safe to call when there is none."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.state == OFF:
            return
        player, plays = self.player, self.clock is not None and self.clock.active and sound.is_test(self.clock.track)
        await self._end()
        if plays:
            try:
                await self.hass.services.async_call("media_player", "media_stop", {"entity_id": player}, blocking=True)
            except HomeAssistantError as err:
                self.problem = f"The lights are back, but the music did not stop. Stop it on the speaker. {err}"
                _LOGGER.warning("Curtain Studio: %s", self.problem)

    async def _end(self) -> None:
        player, self.state = self.player, OFF
        if (runner := self._runner()) is not None:
            await runner.stop("the light test ended")
        if self.clock is not None:
            self.clock.stop()
        self.clock = self.keeper = None
        self.choreographies.builtin.pop(KEY, None)
        self.manager.testing = None
        if player is not None:
            self.manager.song_began(player, None)
        if self.auto_shows is not None:
            self.auto_shows.look_again()

    async def shutdown(self) -> None:
        await self.stop()

    # ---------------------------------------------------------------- while it plays
    async def _run(self, address: str) -> None:
        try:
            while await self._once():
                await self._play(address)  # the file is over: from the beginning
        except (HomeAssistantError, ServiceValidationError, ValueError) as err:
            self.problem = f"The light test stopped: {err}"
            _LOGGER.warning("Curtain Studio: %s", self.problem)
        except Exception:  # noqa: BLE001 - it must not leave the room in the light of the test
            self.problem = "The light test stopped because of an error in Curtain Studio. See Home Assistant's log for details."
            _LOGGER.exception("The light test stopped")
        self._task = None  # so that the end does not wait for itself
        await self._end()

    async def _once(self) -> bool:
        """The file from its start. True: it was played to its end."""
        if self.clock is not None:
            self.clock.stop()
        self.state, self.keeper = STARTING, None
        clock = self.clock = MediaClock(self.hass, self.player, self.time)
        clock.add_listener(lambda _kind: self._changed.set())
        clock.start()
        until = self.time.now() + STARTS_S
        while not (clock.playing and sound.is_test(clock.track)):
            if (left := until - self.time.now()) <= 0:
                raise ValueError("The speaker didn't start playing the music. Check that it is on, then start the test again.")
            await self._wait(left)
        self.manager.song_began(self.player, None)  # what was heard before belongs to another sound
        self.keeper = Keeper(self.time.now())
        await self._begin(clock)
        self.state = PLAYING
        last = clock.position()
        while sound.is_test(clock.track) and clock.active:
            last = clock.position()
            if (runner := self._runner()) is None:  # the show has ended with the file, or somebody took the curtain
                break
            self.state = PLAYING if clock.playing else PAUSED
            await self._wait(self.keeper.wait(self.time.now()) if clock.playing else math.inf)
            if clock.playing and runner is self._runner():
                await self._look(clock)
        return last > LOOP_S * sound.LOOPS - AT_THE_END_S and self._runner() is None and not (clock.active and not sound.is_test(clock.track))

    @staticmethod
    def _plays(clock: MediaClock) -> bool:
        return clock.playing and sound.is_test(clock.track)

    async def _wait(self, seconds: float) -> None:
        await self.time.wait([self._changed], None if seconds == math.inf else seconds)
        self._changed.clear()

    async def _look(self, clock: MediaClock) -> None:
        """Ask the listener where in the piece the sound is."""
        now, keeper = self.time.now(), self.keeper
        if not self.ears.finds_places(self.player) or now - keeper.changed < SHORT_S:
            return
        since, zero = max(now - keeper.piece(now), keeper.changed), clock.zero + self.store.player_offset(self.player) if keeper.zero is None else keeper.zero
        try:
            place = await self.ears.place(self.player, self.bands, since, now, (since - zero) % LOOP_S)
        except ValueError as err:
            _LOGGER.debug("Curtain Studio, light test: %s", err)
            return
        if place is None or not self._plays(clock):
            return
        # The listener knows one loop. The player's report says which one it is.
        whole = place.zero - LOOP_S * round((place.zero - zero) / LOOP_S)
        if (heard := keeper.take(Place(whole, place.score, place.rival))) is not None:
            self.manager.song_began(self.player, heard)

    async def _begin(self, clock: MediaClock) -> None:
        track, duration = clock.track, LOOP_S * sound.LOOPS
        curtains = self._curtains()
        bars = [n * LOOP_S + t for n in range(sound.LOOPS) for t in beats()[::BEATS_PER_BAR]]
        show = normalize_show(
            self.hass,
            {
                "name": "Light test", "song": {"title": track.title, "artist": track.artist, "duration": duration, "uris": [track.content_id] if track.content_id else []},
                "origin": {"kind": "fallback", "label": "Light test"}, "analysis": {"duration": duration, "bars": bars},
                "lanes": [
                    {"name": fx.name, "fixtures": [fx.id], "cues": [{"t": 0, "look": {"type": "choreography", "id": KEY}}], "accents": [], "brightness": []}
                    for fx in curtains
                ],
            },
        )
        await self.manager.start(show, self.player, start="follow", trigger=LIGHT_TEST)
