"""Light for the curtain and the lamps of the room while no song has them: the television's picture (tv.py) and the ambience (ambience.py).

It is no show (runner.py): it has no song and no position, and the lamps go on without the curtain. What both kinds share is here, above all who has the
lights:

- **Music comes first.** A show takes the curtain and the lamps at once, as from anything else. They come back QUIET_S after the last show, or at once
  while light with music is off. A show whose music is paused for PAUSED_S gives way, and starts again when the music plays on.
- **There is one sender.** Two senders on one strip make it flicker. So each kind gives the lights up before another takes them.
- **The end.** The lamps get back what they showed before. The curtain goes dark softly and switches off. If it was on before and follows the schedule, the
  schedule gets it back.

`BackgroundShow` has the few things that `RoomLamps` asks a show for.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .ble import CurtainLinkError
from .clock import TimeSource
from .const import DOMAIN
from .lighting import Lighting, curtain_share
from .lights_file import SIGNAL_LIGHTING
from .live_light import LiveLight
from .wire import PICTURE_S
from .wired_player import START_FADE_S, WiredEngine

if TYPE_CHECKING:
    from .autoshow import AutoShows
    from .runner import ShowManager, ShowRunner
    from .scheduler import Scheduler

_LOGGER = logging.getLogger(__name__)

QUIET_S = 10.0  # after a show: the next song may follow, and its lamps are still on their way back
PAUSED_S = 15.0
LOOK_S = 0.5
TRY_AGAIN_S = 30.0  # after the curtain could not be reached
LEAVE_S = 1.2  # the curtain goes dark at the end

Paint = Callable[[float, float], list[int]]  # the curtain's picture at a time of the room, with this share of its light


class BackgroundShow:
    """What the lamps follow in place of a show. Its time is the one of the room."""

    def __init__(self, trigger: str, time: TimeSource, levels: dict[str, int]) -> None:
        """`levels`: the brightness of each kind of light. The owner's own dictionary, so that a change counts at once."""
        self.trigger, self.time, self.levels = trigger, time, levels
        self.state = "playing"
        self.clock = SimpleNamespace(playing=True, track=None)

    @property
    def done(self) -> bool:
        return self.state == "ended"

    def lane_time(self, offset: float) -> float:
        return self.time.now() + offset

    def deadline(self, t: float, offset: float) -> float:
        return t - offset


class Background:
    """Keeps the lights while nothing that comes first has them. A subclass says in `_look` when it wants them."""

    trigger = ""  # also the name of the curtain's job
    title = ""  # for the log

    def __init__(self, hass: HomeAssistant, manager: ShowManager, lighting: Lighting, scheduler: Scheduler | None, auto_shows: AutoShows | None) -> None:
        self.hass, self.manager, self.lighting, self.scheduler, self.auto_shows = hass, manager, lighting, scheduler, auto_shows
        self.time = manager.time
        self.levels: dict[str, int] = {}
        self.show: BackgroundShow | None = None
        self._light: LiveLight | None = None
        self._changed = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._music_at = -1e9
        self._paused: dict[str, float] = {}  # shows by id, since when
        self._told: Any = None
        # The curtain
        self._engine: WiredEngine | None = None
        self._serial: int | None = None
        self._was_off: bool | None = None
        self._taken = self._leaving = False
        self._tried_at = -1e9

    # ---------------------------------------------------------------- for the subclass
    def status(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _look(self) -> None:
        """Take, keep or give up the lights."""
        raise NotImplementedError

    def _pause_s(self) -> float | None:
        """How long until the next look. None: until something changes."""
        raise NotImplementedError

    def _painter(self) -> Paint:
        """Makes the curtain's pictures, for one job."""
        raise NotImplementedError

    def _item(self) -> str:
        """What the curtain says that it shows."""
        raise NotImplementedError

    async def _resting(self) -> bool:
        """Whether nothing is left to look at, so that the task ends. The subclass closes what it has open then."""
        return False

    # ---------------------------------------------------------------- the task
    def _wake(self) -> None:
        self._changed.set()

    def _tell(self) -> None:
        """Tell open pages and the entities, if something is new for them."""
        if (now := self.status()) != self._told:
            self._told = now
            async_dispatcher_send(self.hass, SIGNAL_LIGHTING)

    def _follow(self) -> None:
        if self._task is None:
            self._task = self.hass.async_create_background_task(self._run(), name=f"curtain_studio {self.trigger}", eager_start=False)

    async def _stop_following(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._end()

    async def _run(self) -> None:
        while True:
            self._changed.clear()
            if await self._resting():
                return
            try:
                await self._look()
            except Exception:  # noqa: BLE001 - the next look tries again, and the lamps must not stay as they are for good
                _LOGGER.exception("%s: the lights could not be kept", self.title)
                await self._end()
                await self.time.sleep(TRY_AGAIN_S)
            self._tell()
            await self.time.wait([self._changed], self._pause_s())
            if self._changed.is_set():
                await self.time.sleep(0.05)  # many things that change together

    # ---------------------------------------------------------------- whose lights they are
    def _in_our_way(self, runner: ShowRunner) -> bool:
        engine = self._curtain()
        return runner is self.lighting.runner or (engine is not None and any(w.fixture.id == engine.address for w in runner.workers))

    def _music(self, now: float) -> bool:
        """Whether a show has these lights, or had them until a moment ago."""
        runners = [r for r in self.manager.runners.values() if not r.done and self._in_our_way(r)]
        self._paused = {r.id: self._paused.get(r.id, now) for r in runners if r.state == "paused"}
        if self.manager.testing is not None or any(now - self._paused.get(r.id, now) < PAUSED_S for r in runners):
            self._music_at = now
            return True
        follows = self.auto_shows is None or self.auto_shows.on  # else no song gets the lights after this one
        return follows and now - self._music_at < QUIET_S and not self._paused

    async def _take_over(self) -> None:
        """Shows whose music is paused let go of the lights. Their songs get them back when they play on."""
        for runner in [r for r in self.manager.runners.values() if not r.done and self._in_our_way(r)]:
            await runner.stop(f"{self.title} has the lights now")
            if self.auto_shows is not None:
                self.auto_shows.lost_lights(runner.player)
        self._taken, self._tried_at = False, -1e9

    async def _give_way(self) -> None:
        """Something else has the lights. What it left alone goes back."""
        show, self.show, self._light = self.show, None, None
        if show is not None:
            show.state = "ended"
            await self.lighting.end(show, between_songs=True)
            await self._leave_curtain(switch_off=False)

    async def _end(self, *, dark: bool = False, soon: bool = False) -> None:
        """Give the lights back. `dark`: they stay off. `soon`: something else takes them in a moment, so they keep their light until then."""
        show, self.show, self._light = self.show, None, None
        if show is not None:
            show.state = "ended"
            await asyncio.gather(self.lighting.end(show, between_songs=soon, dark=dark), self._leave_curtain(switch_off=not soon, resume=not dark))
        self._was_off = None

    # ---------------------------------------------------------------- the curtain
    def _curtain(self) -> WiredEngine | None:
        """The curtain by wire in the lamps' room. One on Bluetooth cannot show soft colours that change all the time."""
        wired = [e for e in self.hass.data[DOMAIN]["engines"].values() if isinstance(e, WiredEngine)]
        if self.lighting.curtain is not None:
            return next((e for e in wired if e.address == self.lighting.curtain), None)
        return next(iter(wired), None)

    async def _keep_curtain(self, now: float) -> None:
        if self.levels["curtain"] == 0:
            await self._leave_curtain(switch_off=True)
            return
        if self._serial is not None:
            if self._engine.job_serial != self._serial:
                self._serial, self._taken = None, True  # somebody has started something else on it
            elif not self._engine.running:
                self._serial, self._tried_at = None, now  # it could not be reached
            return
        engine = self._curtain()
        if engine is None or self._taken or not engine.link.available or now - self._tried_at < TRY_AGAIN_S:
            return
        if self._was_off is None:
            self._was_off = engine.showing == "off" or engine.link.state.get("power") is False
        self._engine, self._leaving = engine, False
        self._serial = await engine.start(self.trigger, lambda: self._draw(engine), origin="show", item=self._item())

    async def _draw(self, engine: WiredEngine) -> None:
        paint, shown, fade = self._painter(), None, START_FADE_S
        leaves: float | None = None
        while not engine.stopping.is_set():
            now, share = self.time.now(), curtain_share(self.levels["curtain"])
            if self._leaving:
                leaves = now if leaves is None else leaves
                share *= max(0.0, 1 - (now - leaves) / LEAVE_S)
            picture = paint(now, share)
            wait = PICTURE_S
            if picture != shown:
                await engine.send(picture, brightness=100, fade=fade, hold=PICTURE_S)
                shown, fade, wait = picture, None, max(0.01, engine.sends_in())
            if leaves is not None and now - leaves >= LEAVE_S:
                return
            await self.time.wait([engine.stopping], wait)

    async def _leave_curtain(self, *, switch_off: bool, resume: bool = True) -> None:
        engine, serial, was_off, self._serial = self._engine, self._serial, self._was_off, None
        if engine is None or serial is None or engine.job_serial != serial or not switch_off:
            return  # a show or somebody else has it
        self._leaving = True
        until = self.time.now() + LEAVE_S + 2
        while engine.running and engine.job_serial == serial and self.time.now() < until:
            await self.time.sleep(0.1)
        if engine.job_serial != serial:
            return
        try:
            await engine.turn_off(origin="show")
        except CurtainLinkError as err:
            _LOGGER.warning("%s: the curtain %s could not be switched off at the end: %s", self.title, engine.name, err)
            return
        if resume and was_off is False and self.scheduler is not None and self.scheduler.enabled_for(engine.address):
            await self.scheduler.resume([engine.address])


__all__ = ["Background", "BackgroundShow"]
