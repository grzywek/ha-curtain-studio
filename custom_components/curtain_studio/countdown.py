"""The countdown to the New Year (docs/adr/046): when it shows, by which clock, and who has the lights meanwhile. `countdown_art.py` draws it, `countdown_sound.py` ticks.

- **Over everything.** The countdown is a cover on the curtain (`WiredEngine.cover`). The music's choreography or the television's light goes on below it, and the lamps go on with
  that, only dimmer. So it can be switched on and off during a party, and what was there before is back at once. Other lights that are on get dimmer too (`countdown_others.py`).
- **Midnight.** From two minutes before it until five minutes after it, all lights belong to the countdown. Those that cannot play go out, the others beat with the seconds. Ten seconds
  before midnight the room gets dark, then everything goes off at once, then come the fireworks. For that time `Lighting.hold` keeps shows and the television away from the lamps.
  A light that somebody switches on meanwhile is his: nothing switches it off again.
- **Its clock** is Home Assistant's plus `late`: the picture on a television comes some seconds late, and the party counts with the television. The owner taps when the television's
  clock reaches a whole minute, or moves it by a second.
- **By itself.** Five minutes before midnight, it switches itself on, because nobody thinks of it then. Who switches it off after that has switched it off. When the fireworks are over,
  it switches itself off. And if the owner likes, it shows itself for VISIT_S around every half hour.
- **Another curtain** on Bluetooth can show it all the time, without the lamps and the sound, and fireworks from midnight on (`countdown_bluetooth.py`).
- **Tests** play a part of it at any time, with all lights and the sound.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import countdown_art as art, countdown_bluetooth as bluetooth
from .ble import CurtainLinkError
from .countdown_others import Others
from .countdown_sound import LEAD_S, Ticks
from .clock import REAL_TIME, TimeSource
from .const import DOMAIN
from .lighting import COUNTDOWN, Lighting
from .lights_file import NORMAL, PARTY, LightsFile
from .player import CurtainEngine
from .wired_player import WiredEngine

_LOGGER = logging.getLogger(__name__)

SIGNAL_COUNTDOWN = f"{DOMAIN}_countdown"
STORE_KEY = f"{DOMAIN}.countdown"
STORE_VERSION = 1

SHOWS_S = 24 * 3600.0  # so long before midnight it can be switched on
BY_ITSELF_S = 300.0  # before midnight
HALF_HOUR_S, VISIT_S = 1800.0, 20.0  # it comes for 20 seconds, and the half hour is in the middle of them
DIMMED = 0.3  # of its brightness, what another light keeps while the countdown shows
KEPT = 0.25  # of their light, what the lamps of the show keep. The eye sees half of it
READY_S = 600.0  # and so long before it, the lamps' light is made
FADE_S = 0.8  # what is below comes back
TRY_AGAIN_S = 5.0
AFTER_S = 3.0  # the ticking ends so long after midnight
ALWAYS_S = 12 * 3600.0  # and the fireworks of a curtain that shows it all the time
LOOKS_S = 2.0  # how often that one is asked whether it still does
# What can be tested: from when to when, as time to midnight. "visit" shows the countdown as it is now, for VISIT_S.
TESTS: dict[str, tuple[float, float] | None] = {"visit": None, "minute": (68.0, -8.0), "ten": (12.0, -4.0), "midnight": (18.0, -70.0), "fireworks": (-58.0, -100.0)}
EARLIEST_S, LATEST_S = -10.0, 50.0  # how late a television can be, when only the seconds of its clock are known
MOST_LATE_S = 120.0

OFF, WAITING, COUNTING, FINAL, DARK, MIDNIGHT, FIREWORKS = "off", "waiting", "counting", "final", "dark", "midnight", "fireworks"


class Test(NamedTuple):
    """A part of the countdown that plays before its time. All in monotonic seconds."""

    what: str
    midnight: float
    ends: float


class Midnight:
    """What the lamps follow in place of a show. Its time begins `art.SHOW` seconds before midnight."""

    trigger = COUNTDOWN

    def __init__(self, time: TimeSource, left: Callable[[], float]) -> None:
        self.time, self.left = time, left
        self.state = "playing"
        self.clock = SimpleNamespace(playing=True, track=None)

    @property
    def done(self) -> bool:
        return self.state == "ended"

    def lane_time(self, offset: float) -> float:
        return art.SHOW - self.left() + offset

    def deadline(self, t: float, offset: float) -> float:
        return self.time.now() + t - self.lane_time(offset)


class Countdown:
    """The switch, the clock and the lights. There is one for the home."""

    def __init__(self, hass: HomeAssistant, lighting: Lighting, time_source: TimeSource = REAL_TIME, offset: Callable[[str], float] = lambda _player: 0.0) -> None:
        """`offset`: how much later than it reports a speaker is heard (ShowStore.player_offset)."""
        self.hass, self.lighting, self.time = hass, lighting, time_source
        self.on = False
        self.by_itself = True
        self.half_hours = False
        self.always: list[str] = []  # the addresses of curtains on Bluetooth that show it all the time
        self._jobs: dict[str, tuple[int, bool]] = {}  # by address: the number of our job, and whether the curtain was off before
        self.lights: list[str] = []  # other lights that get dimmer with it, besides the lamps of the room
        self.late = 0.0  # seconds: how much later than Home Assistant's clock the television's midnight is
        self.problem = ""
        self.switch_of: str | None = None  # the config entry that has it as an entity (switch.py)
        self.show: Midnight | None = None
        self._came: int | None = None  # the year for which it has switched itself on already
        self._test: Test | None = None
        self._engine: WiredEngine | None = None  # the curtain that it covers
        self._light: tuple[Any, LightsFile] | None = None  # the lamps' light, and what it was made for
        self._tried_at = -1e9
        self._shown = False  # it was on the curtain since it was switched on
        self._told: Any = None
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self._changed = asyncio.Event()
        self._task: asyncio.Task | None = None
        self.others, self._dim = Others(hass), 0  # 1: the other lights are dimmed, 2: they are out
        self.ticks = Ticks(hass, time_source, self.left_at, self.shows_at, self._tell, offset)

    # ---------------------------------------------------------------- settings
    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self.on, self.by_itself = stored.get("on") is True, stored.get("by_itself") is not False
            late, came = stored.get("late"), stored.get("came")
            self.late = float(late) if isinstance(late, int | float) and abs(late) <= MOST_LATE_S else 0.0
            self._came = came if isinstance(came, int) else None
            self.half_hours, self.lights = stored.get("half_hours") is True, [light for light in stored.get("lights") or [] if isinstance(light, str)]
            self.always = [address for address in stored.get("always") or [] if isinstance(address, str)]
            sound, ticks = stored.get("ticks") or {}, self.ticks
            ticks.on, ticks.player = sound.get("on") is True, sound.get("player")
            ticks.shift, one = float(sound.get("shift", 0.0)), sound.get("volume")  # one volume for everything, in 2.42.0
            saved = sound.get("volumes") or {}  # 2.43.0 had a third one
            ticks.volumes = {stage: one if isinstance(one, int) else saved.get(stage, volume) for stage, volume in ticks.volumes.items()}

    async def _save(self) -> None:
        ticks = self.ticks
        await self._store.async_save(
            {
                "on": self.on, "by_itself": self.by_itself, "late": self.late, "came": self._came, "half_hours": self.half_hours, "lights": self.lights, "always": self.always,
                "ticks": {"on": ticks.on, "player": ticks.player, "volumes": ticks.volumes, "shift": ticks.shift},
            }
        )

    @callback
    def start(self) -> None:
        """Once Home Assistant has started: the curtain is there."""
        if self._task is None:
            self._task = self.hass.async_create_background_task(self._run(), name="curtain_studio countdown", eager_start=False)

    async def shutdown(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._test = None
        await self.ticks.stop()
        await self._lamps_back()
        await self._uncover()
        await self._lights_back()
        await self._leave_others(list(self._jobs))

    async def set(
        self, *, on: bool | None = None, by_itself: bool | None = None, half_hours: bool | None = None, lights: list[str] | None = None, always: list[str] | None = None,
        late: float | None = None,
        move: float | None = None, minute_at: float | None = None,
    ) -> None:
        """Change the settings. `late`: how late the television is, in seconds. `move`: so many seconds more. `minute_at`: the television's clock reached a whole minute at this
        moment (seconds since 1970). Raises ValueError."""
        if minute_at is not None:
            if abs(minute_at - self._now().timestamp()) > 60:
                raise ValueError("The clock of this device differs from Home Assistant's by more than a minute.")
            late = (minute_at - EARLIEST_S) % 60 + EARLIEST_S
        if move is not None:
            late = self.late + move
        if late is not None:
            if abs(late) > MOST_LATE_S:
                raise ValueError(f"The countdown can be moved by up to {MOST_LATE_S:.0f} seconds.")
            self.late = round(late, 2)
            if self.show is not None and not self.tests:
                self.lighting.room.poke("seek")
        if by_itself is not None:
            self.by_itself = by_itself
        if half_hours is not None:
            self.half_hours = half_hours
        if lights is not None:
            self.lights = [light for light in dict.fromkeys(lights) if light.startswith("light.")]
        if always is not None:
            known = {each["address"] for each in self._others_known()}
            if unknown := [address for address in always if address not in known]:
                raise ValueError(f"There is no curtain on Bluetooth with the address {', '.join(unknown)}.")
            self.always = always
        if on is not None:
            self.on = on
            if not on:
                self._test = None
                if 0 < self.left() <= BY_ITSELF_S:
                    self._came = self.year  # it does not come back by itself any more
            else:
                self._tried_at, self.problem = -1e9, ""
        self._changed.set()
        await self._save()
        self._tell()

    async def set_ticks(self, *, on: bool | None = None, player: str | None = None, volumes: dict[str, float] | None = None, move: float | None = None) -> None:
        """The ticking: whether it plays, on which speaker, how loud each sound is from 0 to 100, and so many seconds later. Raises ValueError."""
        ticks = self.ticks
        if player is not None and player != ticks.player:
            if player not in {each["id"] for each in ticks.players()}:
                raise ValueError(f"{player} is no speaker of Music Assistant.")
            await ticks.stop()
            ticks.player = player
        if volumes is not None:
            if volumes.keys() - ticks.volumes.keys() or not all(0 <= volume <= 100 for volume in volumes.values()):
                raise ValueError(f"The volumes are numbers from 0 to 100 for {', '.join(ticks.volumes)}.")
            ticks.volumes.update({stage: round(volume) for stage, volume in volumes.items()})
        if move is not None:
            ticks.shift = round(max(-2.0, min(2.0, ticks.shift + move)), 2)
        if on is not None:
            if on and ticks.player is None:
                raise ValueError("Choose the speaker first.")
            ticks.on, ticks.problem = on, ""
            if not on:
                await ticks.stop()
        self._changed.set()
        ticks.look()
        await self._save()
        self._tell(True)

    async def test(self, what: str | None) -> None:
        """Play a part of it now (TESTS), or stop that. Raises ValueError."""
        if what is None:
            self._test = None
        else:
            if self._curtain() is None:
                raise ValueError(NO_CURTAIN)
            real = self.left(real=True)
            if art.ENDS < real < art.SHOW + 120:
                raise ValueError("It is too close to midnight for a test.")
            if (span := TESTS[what]) is None:
                now = self.time.now()
                self._test = Test(what, now + real, now + VISIT_S)
            else:
                await self._make_light()
                now = self.time.now()
                # The speaker has the ticks of the next seconds already. So the test begins at once, but some seconds earlier in the countdown, and ticks right when it matters.
                earlier = LEAD_S + 3 if self.ticks.plays and span[0] > 0 else 0.0
                left = span[0] + earlier + self.left(real=True) % 1  # its seconds begin with those of the clock, so the ticks stay where they are
                self._test = Test(what, now + left, now + left - span[1])
            self._tried_at = -1e9
        self._changed.set()
        self._tell()

    # ---------------------------------------------------------------- the clock
    def _now(self) -> datetime:
        return self.time.utcnow()

    def _midnight(self, after: float = -art.ENDS) -> datetime:
        """The New Year's midnight that counts now: the next one, or the last one for so many seconds after it."""
        here = dt_util.as_local(self._now())
        first = dt_util.start_of_local_day(here.date().replace(month=1, day=1))
        if (here - first).total_seconds() - self.late < after:
            return first
        return dt_util.start_of_local_day(here.date().replace(year=here.year + 1, month=1, day=1))

    @property
    def year(self) -> int:
        """The one that begins."""
        return dt_util.as_local(self._midnight()).year

    @property
    def tests(self) -> bool:
        """Whether a test plays now."""
        return self._test is not None and self.time.now() < self._test.ends

    def left(self, *, real: bool = False) -> float:
        """Seconds to midnight on the television's clock, or to that of a test unless `real`."""
        if self.tests and not real:
            return self._test.midnight - self.time.now()
        return (self._midnight() - self._now()).total_seconds() + self.late

    def left_at(self, when: float) -> float:
        """The same at a moment, in monotonic seconds."""
        if (test := self._test) is not None and when < test.ends:
            return test.midnight - when
        return self.left(real=True) - (when - self.time.now())

    def shows_at(self, when: float) -> bool:
        """Whether the curtain shows it at a moment, as far as it is known now."""
        if (test := self._test) is not None and when < test.ends:
            return True
        left = self.left(real=True) - (when - self.time.now())
        return (self.on and art.ENDS < left <= SHOWS_S) or (self.half_hours and 0 < left <= SHOWS_S and abs((left + HALF_HOUR_S / 2) % HALF_HOUR_S - HALF_HOUR_S / 2) <= VISIT_S / 2)

    @property
    def shows(self) -> bool:
        return self.shows_at(self.time.now())

    @property
    def phase(self) -> str:
        if not self.shows:
            return WAITING if self.on else OFF
        left = self.left()
        return COUNTING if left > art.SHOW else FINAL if left > art.DARK else DARK if left > 0 else MIDNIGHT if left > -art.MADNESS else FIREWORKS

    def status(self) -> dict[str, Any]:
        """For the card. It counts by itself from `now` on, which is Home Assistant's clock in seconds since 1970."""
        return {
            "on": self.on, "by_itself": self.by_itself, "late": self.late, "phase": self.phase, "problem": self.problem,
            "test": self._test.what if self._test is not None else None,
            "now": self._now().timestamp(), "midnight": self._midnight().timestamp(), "left": round(self.left(), 3),
            "half_hours": self.half_hours, "lights": self.lights, "curtains": [{**each, "always": each["address"] in self.always} for each in self._others_known()],
            "ticks": {
                "on": self.ticks.on, "player": self.ticks.player, "volumes": dict(self.ticks.volumes), "shift": self.ticks.shift, "state": self.ticks.line, "problem": self.ticks.problem,
                "players": self.ticks.players(),
            },
        }

    def _tell(self, always: bool = False) -> None:
        news = (self.on, self.by_itself, self.half_hours, self.late, self.phase, self._test, self.tests, self.problem, self.ticks.line, self.ticks.problem)
        if always or news != self._told:
            self._told = news
            async_dispatcher_send(self.hass, SIGNAL_COUNTDOWN)

    # ---------------------------------------------------------------- what happens when
    async def _run(self) -> None:
        while True:
            self._changed.clear()
            try:
                await self._look()
            except Exception as err:  # noqa: BLE001 - midnight comes only once: the next look tries again
                _LOGGER.exception("The countdown could not go on")
                self.problem, self._tried_at = f"The countdown stopped for a moment: {err}", self.time.now()
            self._tell()
            await self.time.wait([self._changed], self._wait())

    async def _look(self) -> None:
        if self._test is not None and self.time.now() >= self._test.ends:
            self._test = None
        left = self.left(real=True)
        if self.by_itself and not self.on and 0 < left <= BY_ITSELF_S and self._came != self.year:
            self.on, self._came = True, self.year
            await self._save()
        if self.on and self._shown and left > SHOWS_S:
            self.on = False  # the fireworks are over: the midnight that counts is that of the next year
            await self._save()
        self._shown = self.on and art.ENDS < left <= SHOWS_S
        await self._sound(left)
        await self._keep_others(self._left_for_others())
        if not self.shows:
            await self._lamps_back()
            await self._uncover()
            await self._lights_back()
            return
        if self._engine is None and self.time.now() - self._tried_at >= TRY_AGAIN_S:
            await self._cover()
        left = self.left()
        if self._dim == 2 and left > art.SHOW:  # a test of midnight is over, and the countdown goes on
            await self._lamps_back()
            self._dim = 0
        if self._dim == 0 and left > art.SHOW:
            self._dim = 1
            self.lighting.dim(KEPT)
            await self.others.dim(self._other_lights(), DIMMED)
        if left <= READY_S and not self.tests:
            await self._make_light()
        if left <= art.SHOW and self._dim < 2:
            self._dim = 2
            await self.others.out(self._other_lights())
        if left <= art.SHOW and self.show is None and self._light is not None:
            self.show = Midnight(self.time, self.left)
            await self.lighting.hold(self.show, self._light[1], PARTY if self.lighting.party_accepted else NORMAL)

    def _wait(self) -> float:
        """Seconds until something changes by itself. Never long, because clocks are set and settings change."""
        left = self.left()
        waits = [left - mark for mark in (SHOWS_S, READY_S, BY_ITSELF_S, art.SHOW, art.DARK, 0.0, -art.MADNESS, art.ENDS) if left > mark]
        if self._test is not None:
            waits.append(self._test.ends - self.time.now())
        if self.half_hours:
            waits += [each for mark in (VISIT_S / 2, -VISIT_S / 2) if (each := (self.left(real=True) - mark) % HALF_HOUR_S) > 0]
        if self.shows and self._engine is None:
            waits.append(TRY_AGAIN_S)
        if self.always:
            waits.append(LOOKS_S)
        return max(0.02, min([60.0, *waits]) + 0.005)

    async def _sound(self, left: float) -> None:
        """The ticking plays all day, so that it is there at once when the countdown shows."""
        if self.ticks.on and (self._test is not None or -AFTER_S < left <= SHOWS_S):
            self.ticks.look()
        elif self.ticks.plays or self.ticks.running:
            await self.ticks.stop()

    # ---------------------------------------------------------------- curtains on Bluetooth
    def _others_known(self) -> list[dict[str, str]]:
        return [{"address": e.address, "name": e.display_name} for e in self.hass.data[DOMAIN]["engines"].values() if not isinstance(e, WiredEngine)]

    def _left_for_others(self) -> float:
        """Seconds to midnight. After it, their fireworks go on for hours. They take part in the tests."""
        if self.tests and self._test.what != "visit":
            return self.left()
        return (self._midnight(ALWAYS_S) - self._now()).total_seconds() + self.late

    async def _keep_others(self, left: float) -> None:
        """Have the countdown on every curtain that shows it all the time, also after something else took it."""
        wanted = self.always if -ALWAYS_S < left <= SHOWS_S else []
        await self._leave_others([address for address in self._jobs if address not in wanted])
        engines = {e.address: e for e in self.hass.data[DOMAIN]["engines"].values()}
        for address in wanted:
            engine, (serial, was_off) = engines.get(address), self._jobs.get(address, (None, None))
            if engine is None or not engine.link.available or (serial == engine.job_serial and engine.running):
                continue
            if was_off is None:
                was_off = engine.showing == "off" or engine.link.state.get("power") is False
            self._jobs[address] = await engine.start("countdown", lambda engine=engine: self._draw_on(engine), origin="show", item="New Year countdown"), was_off

    async def _draw_on(self, engine: CurtainEngine) -> None:
        shown: list[int] | None = None
        while not engine.stopping.is_set():
            began = self.time.now()
            picture = bluetooth.step(shown, self._left_for_others(), dt_util.as_local(self._midnight(ALWAYS_S)).year)
            if picture != shown:
                await engine.send(picture)
                shown = picture
            await self.time.wait([engine.stopping], max(0.02, began + bluetooth.STEP_S - self.time.now()))

    async def _leave_others(self, addresses: list[str]) -> None:
        engines = {e.address: e for e in self.hass.data[DOMAIN]["engines"].values()}
        for address in addresses:
            serial, was_off = self._jobs.pop(address)
            engine = engines.get(address)
            if engine is None or engine.job_serial != serial:
                continue  # something else has it
            try:
                await (engine.turn_off(origin="show") if was_off else engine.stop())
                scheduler = self.hass.data[DOMAIN].get("scheduler")
                if scheduler is not None and scheduler.enabled_for(address):
                    await scheduler.resume([address])
            except CurtainLinkError as err:
                _LOGGER.warning("%s could not go back after the countdown: %s", engine.name, err)

    # ---------------------------------------------------------------- other lights
    def _other_lights(self) -> list[str]:
        """The lights to dim: those that the owner has named, and the lamps of the room that somebody uses as normal light."""
        named = dict.fromkeys([*self.lights, *(lamp["light"] for lamp in self.lighting.lamps if "light" in lamp)])
        return [light for light in named if not self.lighting.playing(light)]

    async def _lights_back(self) -> None:
        dimmed, self._dim = self._dim, 0
        if dimmed:
            self.lighting.dim(1.0)
            await self.others.back()

    # ---------------------------------------------------------------- the lamps
    async def _make_light(self) -> None:
        lamps, fast = [lamp for lamp in self.lighting.lamps if lamp["enabled"]], self.lighting.party_accepted
        key = ([(lamp["id"], lamp.get("cells"), "wled" in lamp) for lamp in lamps], fast)
        if lamps and (self._light is None or self._light[0] != key):
            self._light = key, await self.time.work(lambda: art.lights(lamps, fast=fast))

    async def _lamps_back(self) -> None:
        show, self.show = self.show, None
        if show is not None:
            show.state = "ended"
            await self.lighting.let_go_of(show)

    # ---------------------------------------------------------------- the curtain
    def _curtain(self) -> WiredEngine | None:
        """The curtain by wire in the lamps' room."""
        wired = [e for e in self.hass.data[DOMAIN]["engines"].values() if isinstance(e, WiredEngine)]
        if self.lighting.curtain is not None:
            return next((e for e in wired if e.address == self.lighting.curtain), None)
        return next(iter(wired), None)

    async def _cover(self) -> None:
        self._tried_at, engine = self.time.now(), self._curtain()
        if engine is None:
            self.problem = NO_CURTAIN
            return
        engine.link.on_uncovered = self._uncovered
        try:
            await engine.cover(self._draw)
        except CurtainLinkError as err:
            self.problem = f"The curtain does not show the countdown: {err}"
            return
        self._engine, self.problem = engine, ""

    def _draw(self) -> bytes:
        return art.picture(self.left(), self.year, fast=self.lighting.party_accepted)

    async def _uncover(self) -> None:
        engine, self._engine = self._engine, None
        if engine is not None:
            try:
                await engine.uncover(FADE_S)
            except CurtainLinkError as err:
                _LOGGER.warning("The curtain could not go back after the countdown: %s", err)

    @callback
    def _uncovered(self, why: str | None) -> None:
        """The board's light was switched off. If somebody did that, the countdown is off as well; if the board failed, it comes back."""
        self._engine = None
        if why is None:
            self.hass.async_create_task(self.set(on=False))
        else:
            self._changed.set()


NO_CURTAIN = "The countdown needs a curtain that is connected by wire."

__all__ = ["SIGNAL_COUNTDOWN", "Countdown", "Midnight"]
