"""The room follows the television: the curtain, the strips and the lamps glow in the colours of the picture (docs/adr/044).

An app on the projector sends small pictures (tv_pictures.py), and `tv_light.py` makes the light from them. `Television` decides when the lights follow, and is the only one that sends
it: two senders on one strip make it flicker.

- **Music comes first.** A show takes the curtain and the lamps at once, as from anything else. The television gets them back QUIET_S after the last show,
  or at once while light with music is off. A show whose
  music is paused for PAUSED_S gives way, and starts again when the music plays on.
- **Whose lamp.** The owner chooses for each lamp whether it follows the television: one that lights the screen takes its black away. A lamp that is on as an ordinary light when the television starts stays as it is, and joins in when somebody switches it off. A lamp that somebody uses
  during a film is his until the television is switched off and on, like during a song (docs/adr/033).
- **The end.** Without pictures, or after BLACK_S of black, the lamps get back what they showed before. The curtain goes dark softly and switches off. If it was on before and
  follows the schedule, the schedule gets it back.

It is no show (runner.py): it has no song, no position and no end, and the lamps go on without the curtain. `TvShow` has the few things that `RoomLamps` asks a show for.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from homeassistant.components import network
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .ble import CurtainLinkError
from .clock import REAL_TIME, TimeSource
from .const import DOMAIN
from .lamps import MIDDLE
from .lighting import TELEVISION, Lighting, curtain_share
from .lights_file import SIGNAL_LIGHTING
from .tv_light import BLACK, Bars, Colours, TvCurtain, TvLight, shrink
from .tv_pictures import PORT, Picture, Pictures
from .wire import PICTURE_S
from .wired_player import START_FADE_S, WiredEngine

if TYPE_CHECKING:
    from .autoshow import AutoShows
    from .room import Room
    from .runner import ShowManager, ShowRunner
    from .scheduler import Scheduler

_LOGGER = logging.getLogger(__name__)

STORE_KEY = f"{DOMAIN}.television"
STORE_VERSION = 1
ITEM = "Television"  # what the curtain says that it shows
LEVELS = {"curtain": 40, "strips": MIDDLE, "lamps": 30}  # the curtain and the ceiling light the screen, so they begin low
SERVICE = "_hyperiond-flatbuf._tcp.local."  # the name by which apps look for a server like this one. It is longer than the standard allows, so it is registered with strict=False

SILENT_S = 4.0  # an app sends at least one picture a second
QUIET_S = 10.0  # after a show: the next song may follow, and its lamps are still on their way back
PAUSED_S = 15.0
BLACK_S = 60.0  # of a black picture, and the lamps get back what they showed before
SAYS_BLACK_S = 10.0
LOOK_S = 0.5
ASK_S = 3.0  # how often the lamps that were left out are asked whether they are still on
TRY_AGAIN_S = 30.0  # after the curtain could not be reached
LEAVE_S = 1.2  # the curtain goes dark at the end

OFF, WAITING, PLAYING, MUSIC, BROKEN = "off", "waiting", "playing", "music", "broken"


class TvShow:
    """What the lamps follow in place of a show. Its time is the one of the room."""

    trigger = TELEVISION

    def __init__(self, time: TimeSource, levels: dict[str, int]) -> None:
        """`levels`: the brightness of each kind of light. The television's own dictionary, so that a change counts at once."""
        self.time, self.levels = time, levels
        self.state = "playing"
        self.clock = SimpleNamespace(playing=True, track=None)

    @property
    def done(self) -> bool:
        return self.state == "ended"

    def lane_time(self, offset: float) -> float:
        return self.time.now() + offset

    def deadline(self, t: float, offset: float) -> float:
        return t - offset


class Television:
    """The setting, the connection to the projector, and the light while there are pictures."""

    def __init__(
        self, hass: HomeAssistant, manager: ShowManager, lighting: Lighting, room: Room | None = None, scheduler: Scheduler | None = None,
        auto_shows: AutoShows | None = None, *, port: int = PORT,
    ) -> None:
        self.hass, self.manager, self.lighting, self.room, self.scheduler, self.auto_shows = hass, manager, lighting, room, scheduler, auto_shows
        self.time, self.port = manager.time, port
        self.on, self.address = False, None  # the address that may send
        self.levels = dict(LEVELS)
        self.state, self.problem, self.own_address = OFF, "", ""
        self.switch_of: str | None = None  # the config entry that has it as an entity (switch.py)
        self.pictures = Pictures(self._may, self._wake, self.time)
        self.show: TvShow | None = None
        self.left_out: set[str] = set()  # lamps that are on as ordinary light
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self._changed = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._light: TvLight | None = None
        self._read: Picture | None = None
        self._seen: Colours | None = None
        self._bars = Bars()
        self._bright_at = -1e9  # when the picture was not black the last time
        self._music_at = -1e9
        self._paused: dict[str, float] = {}  # shows by id, since when
        self._asked_at = -1e9
        self._told: Any = None
        self._service: Any = None
        # The curtain
        self._engine: WiredEngine | None = None
        self._serial: int | None = None
        self._was_off: bool | None = None
        self._taken = self._leaving = False
        self._tried_at = -1e9

    # ---------------------------------------------------------------- the settings
    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self.on, self.address = stored.get("on") is True, stored.get("address")
            kept = stored.get("levels") or {}
            self.levels.update({kind: kept[kind] for kind in LEVELS if isinstance(kept.get(kind), int) and 0 <= kept[kind] <= 100})

    async def _save(self) -> None:
        await self._store.async_save({"on": self.on, "address": self.address, "levels": self.levels})
        self._wake()
        self._tell()

    async def start(self) -> None:
        """Once Home Assistant has started: the lamps and curtains are there."""
        try:
            self.own_address = await network.async_get_source_ip(self.hass)
        except Exception as err:  # noqa: BLE001 - only a hint for the page
            _LOGGER.debug("Television: the address of Home Assistant is not known: %s", err)
        if self.on:
            await self._listen()

    async def set(self, *, on: bool | None = None, **levels: float | None) -> None:
        """Switch it on or off, or change how bright a kind of light gets, from 0 to 100. Raises ValueError."""
        for kind, value in levels.items():
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
                    raise ValueError("Brightness is a number from 0 to 100.")
                self.levels[kind] = round(value)
        if any(levels.get(kind) is not None for kind in ("strips", "lamps")) and self.show is not None and self.lighting.runner is self.show:
            self.lighting.room.brightness_changed()
        if on is not None and on != self.on:
            self.on = on
            await (self._listen() if on else self._rest())
        await self._save()

    async def allow(self, address: str) -> None:
        """The projector has another address, or it is another projector."""
        self.address = address
        self.pictures.forget()
        await self._save()

    def _may(self, address: str) -> bool:
        """The first one that sends a picture is the projector (`_look`). Until then anybody may come: a phone that looks for servers sends none."""
        return self.address is None or address == self.address

    # ---------------------------------------------------------------- the server
    async def _listen(self) -> None:
        self.problem = ""
        try:
            await self.pictures.start(self.port)
        except OSError as err:
            self.state = BROKEN
            self.problem = f"Another program is using port {self.port}, maybe Hyperion or HyperHDR. Stop it, then switch Light with television off and on again."
            _LOGGER.warning("Television: %s (%s)", self.problem, err)
            return
        self.state = WAITING
        self._follow()
        self._wake()
        self._tell()
        await self._announce()  # this takes a second, and the lights need not wait for it

    def _follow(self) -> None:
        if self._task is None:
            self._task = self.hass.async_create_background_task(self._run(), name="curtain_studio television", eager_start=False)

    async def _rest(self) -> None:
        """Switched off: all lights go back at once. The projector stays connected as long as it is: its app takes seconds to come back, and the owner
        switches between music, television and normal light (2026-12-31)."""
        if self.pictures.sender is None:
            await self.shutdown()
            return
        await self._stop_following()
        self.state, self.problem = OFF, ""
        self._follow()
        self._tell()

    async def _stop_following(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._end()

    async def _announce(self) -> None:
        """Let the app find Curtain Studio by itself. Without it, the owner types the address."""
        if self._service is not None or "zeroconf" not in self.hass.config.components or not self.own_address:
            return
        from homeassistant.components import zeroconf  # noqa: PLC0415
        from zeroconf.asyncio import AsyncServiceInfo  # noqa: PLC0415

        service = AsyncServiceInfo(SERVICE, f"Curtain Studio.{SERVICE}", port=self.port, parsed_addresses=[self.own_address], server="curtain-studio.local.")
        try:
            await (await zeroconf.async_get_async_instance(self.hass)).async_register_service(service, allow_name_change=True, strict=False)
            self._service = service
        except Exception as err:  # noqa: BLE001 - it works without
            _LOGGER.warning("Television: apps cannot find Curtain Studio by themselves, so its address has to be entered there: %s", err)

    async def _keep_quiet(self) -> None:
        service, self._service = self._service, None
        if service is None:
            return
        from homeassistant.components import zeroconf  # noqa: PLC0415

        try:
            await (await zeroconf.async_get_async_instance(self.hass)).async_unregister_service(service)
        except Exception as err:  # noqa: BLE001 - it is gone for others after two minutes
            _LOGGER.debug("Television: the name could not be taken back: %s", err)

    async def shutdown(self) -> None:
        """Give all lights back and close the port. Safe to call more than once."""
        await self._stop_following()
        await self.pictures.stop()
        await self._keep_quiet()
        self.state, self.problem = OFF, ""
        self._tell()

    # ---------------------------------------------------------------- what the page shows
    def _wake(self) -> None:
        self._changed.set()

    def _tell(self) -> None:
        """Tell open pages and the switch, if something is new for them."""
        if (now := self.status()) != self._told:
            self._told = now
            async_dispatcher_send(self.hass, SIGNAL_LIGHTING)

    def status(self) -> dict[str, Any]:
        return {
            "on": self.on, "state": self.state, "text": self._says(), "levels": dict(self.levels), "address": self.address, "asks": self.pictures.refused,
            "server": self.own_address, "port": self.port,
        }

    def _says(self) -> str:
        if problem := self.problem or self.pictures.problem:
            return problem
        if self.state == MUSIC:
            return "The lights follow the music. When it ends, they follow the picture again."
        if self.state == WAITING:
            if self.pictures.sender is None:
                return "Waiting for the projector."
            return "The projector is connected. The lights start when the picture is no longer black."
        if self.state != PLAYING:
            return ""
        if self.time.now() - self._bright_at > SAYS_BLACK_S:
            return "The picture is black, so the room is dark. Some apps, such as Netflix, don't share their picture."
        said = ["The lights follow the picture."]
        names = [lamp["name"] for lamp in self.lighting.lamps if lamp["id"] in self.left_out]
        if names:
            said.append(f"Already on as normal light, so not changed: {', '.join(names)}. Switch {'it' if len(names) == 1 else 'them'} off to follow the picture.")
        if self._taken:
            said.append("The curtain is showing something else that was started during the film.")
        return " ".join(said)

    # ---------------------------------------------------------------- the picture
    def seen(self) -> Colours | None:
        """The colours of the newest picture, worked out once for everybody who asks."""
        if (picture := self.pictures.latest) is not self._read:
            self._read = picture
            whole = None if picture is None else self._bars.cut(shrink(picture), self.time.now())
            if whole is not None and max(map(max, whole)) > BLACK:
                self._bright_at = self.time.now()
            self._seen = None if whole is None else Colours(whole)
        return self._seen

    # ---------------------------------------------------------------- when the lights follow
    async def _run(self) -> None:
        while True:
            self._changed.clear()
            if not self.on and self.pictures.sender is None:  # the projector has gone, and nobody waits for it
                self._task = None
                await self.pictures.stop()
                await self._keep_quiet()
                return
            try:
                await self._look()
            except Exception:  # noqa: BLE001 - the next look tries again, and the lamps must not stay in the light of a film
                _LOGGER.exception("Television: the lights stopped following the picture")
                await self._end()
                await self.time.sleep(TRY_AGAIN_S)
            self._tell()
            await self.time.wait([self._changed], LOOK_S if self.on and (self.show is not None or self.pictures.sender is not None) else None)
            if self._changed.is_set():
                await self.time.sleep(0.05)  # many things that change together

    async def _look(self) -> None:
        if not self.on:
            return
        now = self.time.now()
        self.seen()
        if self.address is None and self.pictures.latest is not None and self.pictures.sender is not None:
            self.address = self.pictures.sender
            await self._save()
        if self.pictures.latest is None or now - self.pictures.at > SILENT_S or now - self._bright_at > BLACK_S:
            await self._end()
            self.state, self._was_off = WAITING, None
        elif self._music(now):
            await self._give_way()
            self.state = MUSIC
        else:
            if self.show is None:
                await self._begin()
            await self._keep(now)
            self.state = PLAYING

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

    async def _begin(self) -> None:
        for runner in [r for r in self.manager.runners.values() if not r.done and self._in_our_way(r)]:
            await runner.stop("the television has the lights now")
            if self.auto_shows is not None:
                self.auto_shows.lost_lights(runner.player)
        self.show = TvShow(self.time, self.levels)
        self._light = TvLight(self.seen, self.lighting.lamps, lambda: self.room.file if self.room is not None else None, time=self.time)
        self.left_out = await self.lighting.room.everyday(self._lamps())
        self._asked_at, self._taken, self._tried_at = self.time.now(), False, -1e9

    def _lamps(self) -> list[dict[str, Any]]:
        """Those that the owner lets follow the television."""
        return [lamp for lamp in self.lighting.lamps if lamp["enabled"] and lamp["television"]]

    async def _keep(self, now: float) -> None:
        """Have every light that belongs to it, also after a change of the settings."""
        joined = False
        if self.left_out and now - self._asked_at >= ASK_S:
            self._asked_at = now
            still = await self.lighting.room.everyday([lamp for lamp in self._lamps() if lamp["id"] in self.left_out])
            joined, self.left_out = still != self.left_out, still
        if self._lamps() and (joined or self.lighting.runner is not self.show):
            others = {lamp["id"] for lamp in self.lighting.lamps if not lamp["television"]}
            await self.lighting.follow_television(self.show, self._light, self.left_out | others)
        await self._keep_curtain(now)

    async def _give_way(self) -> None:
        """A show has the lights. What it left alone goes back."""
        show, self.show, self._light = self.show, None, None
        if show is not None:
            show.state = "ended"
            await self.lighting.end(show, between_songs=True)
            await self._leave_curtain(switch_off=False)

    async def _end(self) -> None:
        show, self.show, self._light = self.show, None, None
        if show is not None:
            show.state = "ended"
            await asyncio.gather(self.lighting.end(show), self._leave_curtain(switch_off=True))
        self.left_out = set()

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
        self._serial = await engine.start("television", lambda: self._draw(engine), origin="show", item=ITEM)

    async def _draw(self, engine: WiredEngine) -> None:
        curtain, shown, fade = TvCurtain(self.room.file if self.room is not None else None), None, START_FADE_S
        leaves: float | None = None
        while not engine.stopping.is_set():
            now, share = self.time.now(), curtain_share(self.levels["curtain"])
            if self._leaving:
                leaves = now if leaves is None else leaves
                share *= max(0.0, 1 - (now - leaves) / LEAVE_S)
            picture = curtain.picture(self.seen(), now, self.lighting.mode, share)
            wait = PICTURE_S
            if picture != shown:
                await engine.send(picture, brightness=100, fade=fade, hold=PICTURE_S)
                shown, fade, wait = picture, None, max(0.01, engine.sends_in())
            if leaves is not None and now - leaves >= LEAVE_S:
                return
            await self.time.wait([engine.stopping], wait)

    async def _leave_curtain(self, *, switch_off: bool) -> None:
        engine, serial, self._serial = self._engine, self._serial, None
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
            _LOGGER.warning("Television: %s could not be switched off after the film: %s", engine.name, err)
            return
        if self._was_off is False and self.scheduler is not None and self.scheduler.enabled_for(engine.address):
            await self.scheduler.resume([engine.address])


__all__ = ["LEVELS", "Television", "TvShow"]
