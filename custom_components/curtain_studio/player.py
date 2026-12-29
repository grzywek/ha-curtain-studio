"""Per-curtain playback engine: one job at a time, frames pushed over Bluetooth."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from . import protocol as proto
from .ble import CurtainLink, CurtainLinkError
from .budget import NATIVE_LOOKS, UploadModel, upload_messages
from .clock import REAL_TIME
from .color import color_chart, parse_color
from .const import DEFAULT_PROFILE, DOMAIN, MOVEMENTS, OFF, PROFILES, SIGNAL_STATUS, WHITE as WHITE_BYTE
from .prelude_rgb import Board
from .render import Frame, blank, render_static
from .sources import Show, action_source, library, own_place
from .transport import UploadResult, monotonic, native_music, native_scene, upload_frame
from .view import FULL, CurtainView, corner, merge_place, to_curtain
from .wire import NotByWire

_LOGGER = logging.getLogger(__name__)

FULL_EVERY = 20
UPLOAD_ATTEMPTS = 3
RATE_S = 2.0  # the pictures a second are an average over so long
REST_MIN = 5  # after so many minutes without a change, a curtain switches itself off, unless its owner chose another number
REST_MOST_MIN = 24 * 60
REST_CHECK_S = 15


class UploadPlan(NamedTuple):
    """How the next upload of a frame would go: what send() decides, before it sends."""

    delta: bool
    clear: bool
    messages: int


def curtain_device(hass: HomeAssistant, address: str, entry_id: str | None) -> dr.DeviceEntry | None:
    """The curtain's device in the registry.

    Home Assistant 2026.x deprecates looking a device up by identifier alone
    (it breaks in 2027.8); older versions (2025.1+) only have that lookup.
    """
    registry = dr.async_get(hass)
    if entry_id and hasattr(registry, "async_get_device_by_identifier"):
        return registry.async_get_device_by_identifier((DOMAIN, address), entry_id)
    return registry.async_get_device(identifiers={(DOMAIN, address)})


class CurtainEngine:
    """Drives one curtain. Jobs are cooperative: stop waits for the frame in flight."""

    # What this kind of connection can do (docs/adr/014); the page hides the rest. `scenes`, `music`: the controller's own modes.
    # `moves`: the curtain moves a picture itself. `profiles`, `speed_test`, `brightness_test`: Bluetooth's settings and tests.
    # `rgb`: any colour in any brightness for each LED.
    capabilities: dict[str, bool] = {
        "scenes": True, "music": True, "moves": True, "profiles": True, "speed_test": True, "brightness_test": True, "rgb": False,
    }

    def __init__(self, hass: HomeAssistant, link: CurtainLink, name: str, entry_id: str | None = None) -> None:
        self.hass = hass
        self.link = link
        self.address = link.address
        self.name = name
        self.entry_id = entry_id
        self.profile = DEFAULT_PROFILE
        self.brightness = 100
        # The brightness on the curtain right now: shows pulse and fade it without changing `brightness`.
        self.level = 100
        self.last_frame: Frame = blank()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._listeners: set[Callable[[], None]] = set()
        self.status: dict[str, Any] = {
            "state": "idle",
            "job": None,
            "origin": None,
            "item": None,
            "frames_sent": 0,
            "last_upload_s": None,
            "avg_upload_s": None,
            "fps": None,
            "error": None,
            # Playlist steps this curtain cannot show, since the playlist started.
            "skipped": [],
            "updated": None,
        }
        self._frames_at: list[float] = []  # when the job's last pictures were sent
        # Delta uploads only send changed pixels. A full picture goes out at the
        # start of every job and every FULL_EVERY frames, so the curtain can't
        # drift away from last_frame (power cut, Hello Fairy studio upload...).
        self._full_next = True
        # A full upload normally repaints over the old picture. It clears the
        # matrix first (a short blink) only when the curtain's state is unknown:
        # at startup, after an error, after its own scenes/music or switching off.
        self._clear_next = True
        self._deltas_in_row = 0
        self._last_movement = "still"
        self._last_speed = 50
        self._last_brightness = None
        # Time for uploads (virtual in tests) and what uploads have taken so far.
        self.time = REAL_TIME
        self.upload_model = UploadModel()
        self._probe_restore: int | None = None
        # Bumped on every job start, so the scheduler can tell its job from a manual one.
        self.job_serial = 0
        # What the curtain shows when no job runs: "picture", "scene", "music", "color" or "off".
        self.showing: str | None = None
        self._native_action: dict[str, Any] | None = None
        # The visible area and mirror (docs/adr/009); every upload goes through view.to_curtain.
        self.view = self._stored_view()
        # The last picture as its source drew it (frame, size, place, movement, speed), so a new view can
        # place it again; last_frame is what the LEDs got.
        self._content: tuple[list[int], tuple[int, int], dict[str, Any] | None, str, int] | None = None
        # The song's scene on show, if it is one: which song and scene, and the moment of the song (runner.py sets it).
        self.scene: tuple[Any, float] | None = None
        # The LED that marks the first beat of each bar: on, off, or None for a picture without it (docs/adr/015).
        self.beat_light: bool | None = None
        self._under_beat = OFF  # what that LED shows in the picture itself
        # Seconds from sending a picture until all of it is on the curtain, where scenes are drawn for that moment.
        self.ahead = 0.0
        # A curtain on which nothing changes switches itself off (docs/adr/028). `resting`: it did.
        self.rest_after = self._stored_rest()
        self.resting = False
        self._changed_at: float | None = None
        self.plays_on: Callable[[], bool] | None = None  # a show's: whether its song plays, even while its look stands still
        self._until: float | None = None  # when the running job's look ends, if somebody gave it a time
        link.add_listener(self._link_changed)

    @callback
    def _link_changed(self) -> None:
        if self.link.state.get("power") is False:
            self.showing = "off"
            self._full_next = self._clear_next = True
        elif self.link.state.get("mode") == 1:
            self.showing = "color"
        elif self.showing == "off" and self.link.state.get("picture"):
            self.showing = "picture"  # by wire, the link shows it again after a power cut
        for cb in list(self._listeners):
            cb()
        async_dispatcher_send(self.hass, SIGNAL_STATUS.format(self.address))

    # ------------------------------------------------------------------ status
    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    @callback
    def _changed(self, **values: Any) -> None:
        self.status.update(values)
        self.status["updated"] = dt_util.utcnow().isoformat()
        async_dispatcher_send(self.hass, SIGNAL_STATUS.format(self.address))
        self._notify()

    @property
    def watched(self) -> bool:
        """Whether a page is open that shows this curtain."""
        return bool(self._listeners)

    @callback
    def _notify(self) -> None:
        """Tell the page (only) that what the curtain shows changed: a show's native look or brightness step."""
        for cb in list(self._listeners):
            cb()

    def native_view(self) -> dict[str, Any] | None:
        """What the page shows for a curtain that is not showing an uploaded picture, or None.

        Built-in scenes and microphone music animate on the curtain itself, so the page labels them
        instead of drawing a made-up animation."""
        showing = self.showing
        action = self._native_action or {}
        if showing == "off":
            why = f"Switched off: nothing changed for {self.rest_after} min" if self.resting else "The curtain is off"
            return {"type": "off", "label": why}
        if showing == "color":
            saturation = self.link.state.get("saturation") or 0
            fill = WHITE_BYTE if saturation < 50 else round((self.link.state.get("hue") or 0) / 2) % 181
            return {"type": "color", "label": "Solid colour", "fill": fill}
        if showing == "scene" and action.get("scene") is not None:
            number = int(action["scene"])
            name = proto.SCENE_NAMES.get(number)
            return {"type": "scene", "label": f"Built-in scene {number}{f' · {name}' if name else ''} · the curtain animates it itself"}
        if showing == "music":
            return {"type": "music", "label": f"Microphone music, mode {int(action.get('mode', 1))} · the curtain animates it itself"}
        return None

    def motion(self) -> dict[str, Any] | None:
        """The curtain's own movement of the uploaded picture on show, or None for a still one.

        The page imitates it on its stage; without it a moving picture looked still there."""
        if self.showing != "picture" or self._last_movement not in MOVEMENTS or self._last_movement == "still":
            return None
        return {"movement": self._last_movement, "speed": self._last_speed}

    # ------------------------------------------------------------ switching itself off
    def _stored_rest(self) -> int:
        entry = self._entry()
        minutes = (entry.options if entry is not None else {}).get("rest_after")
        return minutes if isinstance(minutes, int) and 0 <= minutes <= REST_MOST_MIN else REST_MIN

    def set_rest(self, minutes: int) -> None:
        """Save after how many minutes without a change the curtain switches itself off; 0 means never."""
        if not 0 <= minutes <= REST_MOST_MIN:
            raise ValueError(f"the curtain can switch itself off after 1 to {REST_MOST_MIN} minutes, or never (0)")
        entry = self._entry()
        if entry is not None:
            self.hass.config_entries.async_update_entry(entry, options={**entry.options, "rest_after": minutes})
        self.rest_after = minutes
        self._touch()
        self._changed()

    def _touch(self) -> None:
        """What the curtain shows has changed, or somebody has just used it."""
        self._changed_at = self.time.now()
        self.resting = False

    def _stands_still(self) -> bool:
        """Whether the curtain is on with a picture or colour that does not move and that nobody gave a time."""
        return (
            self.showing in ("picture", "color")
            and self.motion() is None
            and self._until is None
            and not (self.plays_on is not None and self.plays_on())
        )

    async def rest(self, _now: Any = None) -> None:
        """Called every REST_CHECK_S. Switches the curtain off when nothing on it has changed for `rest_after` minutes.

        The job goes on: a show whose song is paused, for example, lights the curtain again when the song plays on. `job_serial` stays
        too, so for the schedule the curtain still shows what it was given."""
        now = self.time.now()
        if self._changed_at is None or not self._stands_still():
            self._changed_at = now
            return
        if not self.rest_after or self.resting or not self.link.available or now - self._changed_at < self.rest_after * 60:
            return
        # Before the command: a show that goes on during it must know that its look has to be sent again (CurtainWorker._loop).
        self.resting = self._full_next = self._clear_next = True
        try:
            await self.link.set_power(False)
        except CurtainLinkError as err:
            self._touch()
            _LOGGER.warning("%s could not switch itself off, and tries again in %d min: %s", self.name, self.rest_after, err)
            return
        if self.resting:
            self.showing = "off"
            self._changed()

    # -------------------------------------------------------------------- view
    def _entry(self) -> Any:
        return self.hass.config_entries.async_get_entry(self.entry_id) if self.entry_id else None

    def _stored_view(self) -> CurtainView:
        entry = self._entry()
        stored = (entry.options if entry is not None else {}).get("view")
        try:
            return CurtainView.from_dict(stored)
        except ValueError as err:
            # Left as stored for the owner to fix in the panel; the whole curtain shows meanwhile.
            _LOGGER.warning("%s shows the whole curtain: its saved visible area does not read (%s)", self.name, err)
            return CurtainView()

    async def set_view(self, data: Any) -> CurtainView:
        """Save the curtain's visible area and mirror; the picture on show moves at once."""
        view = CurtainView.from_dict(data)
        entry = self._entry()
        if entry is not None:
            self.hass.config_entries.async_update_entry(entry, options={**entry.options, "view": view.as_dict()})
        self.view = view
        self._changed()
        if not self.running and self.showing == "picture" and self._content is not None:
            frame, size, place, movement, speed = self._content
            await self.send(frame, movement=movement, speed=speed, size=size, place=place, delta=False)
        return view

    def board(self) -> Board | None:
        """The board of a curtain by wire, which gets a song's scenes in full colour."""
        return None

    def source(
        self, action: dict[str, Any], *, repeat: bool = False, place: dict[str, Any] | None = None,
        position: Callable[[], float] | None = None, palette: Callable[[], list[str] | None] | None = None,
        beats: Callable[[], tuple[list[float], list[float]] | None] | None = None, goes_on: bool = False,
        live: Callable[[float], bytes | None] | None = None, pictures: Callable[[], bytes] | None = None,
    ) -> AsyncIterator[Show]:
        """The steps of an action for this curtain: text drawn at the visible area's size, and every step
        carrying its placement (the action's own, with `place`, a playlist step's, over it). `position`, `palette`, `beats`,
        `goes_on`, `live` and `pictures` are for a song's scene (sources.action_source)."""
        merged = merge_place(own_place(self.hass, action), place)
        return _placed(
            action_source(
                self.hass, action, repeat=repeat, canvas=self.view.canvas(merged), time_source=self.time, shown=self._shown(merged),
                position=position, palette=palette, beats=beats, goes_on=goes_on, live=live, pictures=pictures, rgb=self.board(),
            ),
            merged,
        )

    def _shown(self, place: dict[str, Any] | None) -> Frame | None:
        """The still picture on the curtain as the audience sees it, if a look at `place` can grow out of it."""
        if self.showing != "picture" or self._content is None:
            return None
        frame, size, there, movement, _speed = self._content
        return list(frame) if size == FULL and there == place and movement == "still" else None

    @property
    def display_name(self) -> str:
        """The name the owner gave the curtain's device, else the config entry's title."""
        device = curtain_device(self.hass, self.address, self.entry_id)
        if device is not None and (device.name_by_user or device.name):
            return device.name_by_user or device.name
        return self.name

    def snapshot(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "name": self.display_name,
            "profile": self.profile,
            "brightness": self.brightness,
            "level": self.level,
            "showing": self.showing,
            "native": self.native_view(),
            "motion": self.motion(),
            "view": self.view.as_dict(),
            "rest_after": self.rest_after,
            "capabilities": dict(self.capabilities),
            "status": dict(self.status),
            "frame": list(self.last_frame),
            "link": {
                "available": self.link.available,
                "connected": self.link.connected,
                "power": self.link.state.get("power"),
                "error": self.link.last_error,
            },
        }

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # --------------------------------------------------------------- transport
    def upload_plan(
        self,
        frame: Frame,
        *,
        movement: str = "still",
        brightness: int | None = None,
        delta: bool = True,
        size: tuple[int, int] = FULL,
        place: dict[str, Any] | None = None,
    ) -> UploadPlan:
        """Whether the next upload of `frame` is a delta, clears first, and how many pixel messages it needs."""
        frame, movement = to_curtain(frame, movement, self.view, place, size=size)
        return self._plan(frame, movement, brightness, delta)

    def _plan(self, frame: Frame, movement: str, brightness: int | None, delta: bool) -> UploadPlan:
        """upload_plan for a frame as the LEDs get it."""
        brightness = self.brightness if brightness is None else brightness
        # A moving picture is no longer where last_frame says.
        moving = self._last_movement != "still" or movement != "still"
        if (
            self._full_next
            or self._deltas_in_row >= FULL_EVERY
            or moving
            # A new brightness only reaches the curtain with an upload.
            or self._last_brightness != brightness
        ):
            delta = False
        clear = moving or self._clear_next
        return UploadPlan(delta, clear, upload_messages(frame, self.last_frame, full=not delta))

    def estimate_upload(
        self,
        frame: Frame,
        *,
        movement: str = "still",
        brightness: int | None = None,
        size: tuple[int, int] = FULL,
        place: dict[str, Any] | None = None,
    ) -> float:
        """Seconds the next upload of `frame` should take, from the measured uploads so far."""
        plan = self.upload_plan(frame, movement=movement, brightness=brightness, size=size, place=place)
        return self.upload_model.estimate(plan.messages, plan.clear, self.profile)

    async def send(
        self,
        frame: Frame,
        *,
        movement: str = "still",
        speed: int = 50,
        delta: bool = True,
        profile: str | None = None,
        brightness: int | None = None,
        size: tuple[int, int] = FULL,
        place: dict[str, Any] | None = None,
        raw: bool = False,
        fade: float | None = None,
        hold: float | None = None,
        under: tuple[Show, int] | None = None,
    ) -> UploadResult:
        """Upload a frame. `brightness` overrides the curtain's own for this upload (shows). `fade`, `hold` and
        `under` are for a curtain by wire (WiredEngine.send): an LED on Bluetooth cannot fade.

        The frame is what the audience should see, `size` wide and high; it is placed for the curtain's
        visible area and mirror first (view.to_curtain). `raw` sends it to the LEDs as it is: the picture
        already on them again, or the speed test's check of the whole matrix."""
        content = None
        if not raw:
            content = (list(frame), size, place, movement, speed)
            frame, movement = to_curtain(frame, movement, self.view, place, size=size)
            if self.beat_light is not None:
                led = corner(self.view)
                self._under_beat = frame[led]
                frame[led] = WHITE_BYTE if self.beat_light else OFF
        brightness = self.brightness if brightness is None else max(1, min(100, int(brightness)))
        delta, clear, _messages = self._plan(frame, movement, brightness, delta)
        profile = profile or self.profile
        for attempt in range(1, UPLOAD_ATTEMPTS + 1):
            try:
                result = await upload_frame(
                    self.link,
                    frame,
                    profile=profile,
                    movement=movement,
                    speed=speed,
                    brightness=brightness,
                    previous=self.last_frame,
                    delta=delta,
                    clear=clear,
                    time_source=self.time,
                )
                break
            except CurtainLinkError as err:
                # Half an upload may have reached the curtain: start clean next time.
                self._full_next = True
                self._clear_next = True
                if attempt == UPLOAD_ATTEMPTS or self._stop.is_set():
                    raise
                # Bluetooth drops now and then: reconnect and send the whole picture again.
                _LOGGER.debug("Upload to %s failed (%s), retrying", self.address, err)
                delta, clear = False, True
                await asyncio.sleep(1.0 * attempt)
            except BaseException:
                self._full_next = True
                self._clear_next = True
                raise
        if result.packets:
            self.upload_model.observe(result.packets, clear and not result.delta, profile, result.seconds)
        self._sent(result, frame, content, movement, speed, brightness)
        return result

    def _sent(
        self,
        result: UploadResult,
        frame: Frame,
        content: tuple[list[int], tuple[int, int], dict[str, Any] | None, str, int] | None,
        movement: str,
        speed: int,
        brightness: int,
    ) -> None:
        """The curtain now shows `frame` (as the LEDs got it); `content` is the picture as its source drew it."""
        if frame != self.last_frame or brightness != self.level or self.showing != "picture":
            self._touch()
        now = monotonic()
        # Over RATE_S. The gap between two pictures alone jumps up and down even when they come evenly enough for the eye.
        self._frames_at = [*[t for t in self._frames_at[:-1] if t >= now - RATE_S], *self._frames_at[-1:], now] if self.running else []
        period = now - self._frames_at[0] if self._frames_at else 0.0
        fps = round((len(self._frames_at) - 1) / period, 1) if period > 0 else None
        avg = self.status["avg_upload_s"]
        if result.packets:
            avg = result.seconds if avg is None else avg * 0.7 + result.seconds * 0.3
        self.last_frame = list(frame)
        self._content = content
        self.scene = None
        self._full_next = False
        self._clear_next = False
        self._deltas_in_row = self._deltas_in_row + 1 if result.delta else 0
        self._last_movement = movement
        self._last_speed = speed
        self._last_brightness = brightness
        self.level = brightness
        self.showing = "picture"
        self._changed(
            frames_sent=self.status["frames_sent"] + (1 if result.packets else 0),
            last_upload_s=round(result.seconds, 3) if result.packets else self.status["last_upload_s"],
            avg_upload_s=round(avg, 3) if avg is not None else None,
            fps=fps,
            error=None,
        )

    # -------------------------------------------------------------------- jobs
    @property
    def stopping(self) -> asyncio.Event:
        """Set when the running job should end (another job starts, or stop)."""
        return self._stop

    async def stop(self) -> None:
        task = self._task
        if task is None or task.done():
            return
        self._stop.set()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=10)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
        except Exception:  # noqa: BLE001 - job errors are reported in status
            pass

    async def start(
        self, job: str, work: Callable[[], Awaitable[None]], *, origin: str = "manual", item: str | None = None
    ) -> int:
        await self.stop()
        self._stop = asyncio.Event()
        self._frames_at = []
        self._full_next = True
        self.job_serial += 1
        self._touch()
        self._changed(state="playing", job=job, origin=origin, item=item, error=None, skipped=[], fps=None)
        self._task = self.hass.async_create_background_task(
            self._run(work), name=f"curtain_studio {self.address} {job}"
        )
        return self.job_serial

    async def _run(self, work: Callable[[], Awaitable[None]]) -> None:
        try:
            await work()
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Curtain Studio job failed on %s: %s", self.address, err)
            self._changed(error=str(err))
        finally:
            self._changed(state="idle", job=None, fps=None)

    async def wait(self, seconds: float | None, wake: asyncio.Event | None = None) -> bool:
        """Sleep unless stopped (None = until stopped); `wake` ends the sleep early.
        Returns False when the job should end."""
        if self._stop.is_set():
            return False
        if seconds is not None and seconds <= 0:
            return True
        if wake is not None:
            if wake.is_set():
                return True
            waiters = [asyncio.ensure_future(self._stop.wait()), asyncio.ensure_future(wake.wait())]
            try:
                await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in waiters:
                    w.cancel()
            return not self._stop.is_set()
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except TimeoutError:
            return True
        return False

    async def run_source(self, source: AsyncIterator[Show], deadline: float | None = None) -> bool:
        """Play a source until it ends, the deadline passes or the job is stopped.

        Returns False when stopped (the caller should end the job)."""
        self._until = deadline
        try:
            async for step in source:
                if self._stop.is_set():
                    return False
                if deadline is not None and monotonic() >= deadline:
                    return True
                t0 = monotonic()
                await self.send(
                    step.frame, movement=step.movement, speed=step.speed, size=step.size, place=step.place, fade=step.fade, hold=step.hold
                )
                if step.hold is None:
                    # Finished: keep the picture. In a timed slot, keep it until the slot ends.
                    if deadline is None:
                        return True
                    return await self.wait(deadline - monotonic())
                wait = step.hold - (monotonic() - t0)
                if deadline is not None:
                    wait = min(wait, deadline - monotonic())
                if not await self.wait(wait, step.wake):
                    return False
            if deadline is not None:
                # Content ran out before its slot ended: keep the last frame.
                return await self.wait(deadline - monotonic())
            return True
        finally:
            self._until = None
            await source.aclose()

    # ------------------------------------------------------------ job builders
    async def play(
        self,
        action: dict[str, Any],
        *,
        duration: float | None = None,
        job: str | None = None,
        origin: str = "manual",
        name: str | None = None,
    ) -> int:
        """Start any action (see sources.py). duration=None plays it to its natural end."""
        t = action.get("type")
        if t == "off":
            return await self.turn_off(origin=origin)
        if t == "playlist":
            playlist = library(self.hass).playlist(action["id"])
            return await self.play_playlist(playlist, origin=origin)
        if t in ("scene", "music"):
            return await self.native(action, origin=origin, name=name)
        if t == "item":
            item = library(self.hass).item(action["id"])
            name = name or item["name"]
            if item["action"].get("type") in ("playlist", "scene", "music"):
                return await self.play(item["action"], duration=duration, origin=origin, name=name)
        repeat = duration is not None

        async def work() -> None:
            deadline = None if duration is None else monotonic() + duration
            await self.run_source(self.source(action, repeat=repeat), deadline)

        return await self.start(job or _job_name(action), work, origin=origin, item=name)

    async def play_playlist(self, playlist: dict[str, Any], *, origin: str = "manual") -> int:
        steps = list(playlist.get("steps") or [])
        if not steps:
            raise ValueError("the playlist is empty")
        loop = bool(playlist.get("loop", True))
        shuffle = bool(playlist.get("shuffle", False))
        lib = library(self.hass)

        async def work() -> None:
            while True:
                played = False
                order = steps[:]
                if shuffle:
                    random.shuffle(order)
                for step in order:
                    try:
                        item = lib.item(step["item"])
                    except ValueError:
                        continue  # deleted from the library meanwhile
                    self._changed(item=f"{playlist['name']} · {item['name']}")
                    action = item["action"]
                    if action.get("type") in ("playlist", "off"):
                        continue
                    seconds = max(3.0, float(step.get("seconds", 30)))
                    if action.get("type") in ("scene", "music"):
                        try:
                            await self._send_native(action)
                        except NotByWire as err:
                            self._skip(item["name"], err)
                            continue
                        played = True
                        if not await self.wait(seconds):
                            return
                        continue
                    played = True
                    if not await self.run_source(
                        self.source(action, repeat=True, place=step.get("place")), monotonic() + seconds
                    ):
                        return
                if not played:
                    # Going round again at once would never let go of the event loop.
                    raise ValueError(f"{playlist['name']} has nothing this curtain can show.")
                if not loop:
                    return

        return await self.start(f"playlist {playlist['name']}", work, origin=origin, item=playlist["name"])

    def _skip(self, name: str, why: Exception) -> None:
        """Report a playlist step the curtain cannot show, once for each time the playlist starts."""
        text = f"{name}: {why}"
        if text not in self.status["skipped"]:
            _LOGGER.warning("%s skips %s", self.name, text)
            self._changed(skipped=[*self.status["skipped"], text])

    async def native(self, action: dict[str, Any], *, origin: str = "manual", name: str | None = None) -> int:
        """Built-in scene or music mode: the curtain animates by itself, no uploads."""
        await self.stop()
        self.job_serial += 1
        try:
            label = await self._send_native(action)
        except Exception as err:
            self._changed(state="idle", job=None, error=str(err))
            raise
        self._changed(state="idle", job=None, origin=origin, item=name or label, error=None)
        return self.job_serial

    async def _send_native(self, action: dict[str, Any], brightness: int | None = None) -> str:
        level = self.brightness if brightness is None else max(1, min(100, int(brightness)))
        if action["type"] == "scene":
            await native_scene(self.link, int(action["scene"]), brightness=level, speed=action.get("speed"))
            label = f"scene {action['scene']}"
        else:
            color = action.get("color", "auto")
            hue = 0
            if color not in (None, "", "auto"):
                c = parse_color(color, 0)
                hue = 0 if not isinstance(c, int) or c > 180 else c * 2
            await native_music(
                self.link,
                mode=int(action.get("mode", 1)),
                sensitivity=int(action.get("sensitivity", 60)),
                brightness=level,
                hue=hue,
                saturation=0 if color == "white" else 100,
                auto=color in (None, "", "auto"),
            )
            label = f"music {action.get('mode', 1)}"
        # The curtain now shows its own animation; the next picture must be a full one.
        self._full_next = True
        self._clear_next = True
        self._last_movement = "native"
        self.showing = action["type"]
        self._native_action = dict(action)
        self.level = level
        return label

    async def turn_off(self, *, origin: str = "manual") -> int:
        """Stop and switch the curtain off."""
        await self.stop()
        self.job_serial += 1
        await self.link.set_power(False)
        self._full_next = True
        self._clear_next = True
        self.showing = "off"
        self.resting = False
        self._changed(state="idle", job=None, origin=origin, item="off", error=None)
        return self.job_serial

    async def turn_on(self) -> None:
        """Switch on; the curtain resumes what it showed before."""
        await self.link.set_power(True)
        if self.showing == "off":
            self.showing = None
        self._touch()
        self._changed()

    async def set_color(self, hue: float, saturation: float, *, origin: str = "manual") -> int:
        """Fill the whole curtain with one colour (the curtain's own colour mode)."""
        await self.stop()
        self.job_serial += 1
        await self.link.set_color(hue, saturation, self.brightness)
        self._full_next = True
        self._clear_next = True
        self._last_movement = "native"
        self.showing = "color"
        self.level = self.brightness
        self._touch()
        self._changed(state="idle", job=None, origin=origin, item="colour", error=None)
        return self.job_serial

    async def set_brightness(self, brightness: int) -> None:
        """New brightness for everything, applied to what is showing now."""
        self.brightness = max(1, min(100, int(brightness)))
        if self.showing != "off":
            self._touch()
        self._changed()
        if self.running:
            return  # the next frame carries it
        if self.showing == "color":
            state = self.link.state
            await self.link.set_color(state.get("hue", 0), state.get("saturation", 0), self.brightness)
            self.level = self.brightness
            self._notify()
        elif self.showing in ("scene", "music") and self._native_action:
            await self._send_native(self._native_action)
            self._notify()
        elif self.showing == "picture":
            # The LEDs' own picture again: it is already placed.
            content = self._content
            await self.send(self.last_frame, movement=self._last_movement, speed=self._last_speed, delta=False, raw=True)
            self._content = content

    # ------------------------------------------------------------ show helpers
    # A show runs as one job; these change the curtain inside it without ending it.
    async def show_native(self, look: dict[str, Any], brightness: int | None = None, *, fade: float | None = 0.0) -> None:
        """A native look as one command: built-in scene, microphone music, solid colour or off. By wire, a colour fades in."""
        level = self.brightness if brightness is None else max(1, min(100, int(brightness)))
        kind = look["type"]
        if kind not in NATIVE_LOOKS:
            raise ValueError(f"{kind} is not a native look")
        if kind == "off":
            await self.link.set_power(False)
            self.showing = "off"
            self._native_action = None
        elif kind == "color":
            hue, saturation = color_look_hs(look)
            await self._fill(hue, saturation, level, fade)
            self.showing = "color"
            self._native_action = None
        else:
            await self._send_native(look, level)
        # Whatever was on the curtain is gone: the next picture is a full one.
        self._full_next = True
        self._clear_next = True
        self._last_movement = "native"
        if kind != "off":
            self.level = level
        self._touch()
        self._notify()

    async def _fill(self, hue: float, saturation: float, level: int, fade: float | None) -> None:
        await self.link.set_color(hue, saturation, level)

    def sends_in(self) -> float:
        """Seconds until the connection takes the next picture."""
        return 0.0

    def set_beat_light(self, on: bool | None) -> None:
        """Every picture from now on shows the beat light on or off. None: pictures as they are."""
        if self.beat_light is None and on is not None and self.last_frame:
            self._under_beat = self.last_frame[corner(self.view)]
        self.beat_light = on

    def beat_light_seconds(self) -> float | None:
        """How long it takes to switch the beat light now; None when that takes more than the one LED.

        A picture that moves, or one the curtain may not have, would have to be sent whole."""
        if self.showing != "picture" or self._full_next or self._last_movement != "still" or self._last_brightness != self.level:
            return None
        return self.upload_model.estimate(1, False, self.profile)

    async def show_beat_light(self) -> None:
        """Switch the beat light to `beat_light` in the picture on show; nothing else is sent."""
        frame, content, scene, deltas = list(self.last_frame), self._content, self.scene, self._deltas_in_row
        frame[corner(self.view)] = self._under_beat if self.beat_light is None else WHITE_BYTE if self.beat_light else OFF
        self._deltas_in_row = 0  # this LED never makes a whole picture due
        await self.send(frame, brightness=self.level, speed=self._last_speed, raw=True)
        self._content, self.scene, self._deltas_in_row = content, scene, deltas

    async def native_brightness(self, level: int) -> None:
        """Another brightness for the scene, music or colour on show: its mode command again."""
        level = max(1, min(100, int(level)))
        if self.showing == "color":
            state = self.link.state
            await self.link.set_color(state.get("hue", 0), state.get("saturation", 0), level)
        elif self.showing in ("scene", "music") and self._native_action:
            await self._send_native(self._native_action, level)
        else:
            return
        self.level = level
        self._touch()
        self._notify()

    async def brightness_packet(self, level: int, *, confirmed: bool) -> None:
        """One D0 show packet with another brightness for the picture on show; no pixels are sent.

        Only `confirmed` packets (hardware check 3 passed) count as the curtain's new
        brightness. An unconfirmed one leaves it unknown, so the next upload is a full one."""
        if self.showing != "picture":
            raise ValueError("the curtain is not showing a picture")
        level = max(1, min(100, int(level)))
        async with self.link.session():
            await self.link.send(proto.picture_show(self._last_movement, level, self._last_speed))
        self._last_brightness = level if confirmed else None
        self.level = level
        self._notify()

    async def probe_brightness(self, level: int) -> dict[str, Any]:
        """The Brightness test (hardware check 3): one D0 packet with another brightness, no upload."""
        if self.running:
            raise ValueError("First stop what's playing on the curtain. The test needs a picture that stays on it.")
        if self.showing != "picture":
            raise ValueError("Show a picture on the curtain first, for example one from the gallery")
        before = self._last_brightness or self.brightness
        self._probe_restore = before
        await self.brightness_packet(level, confirmed=False)
        return {"level": max(1, min(100, int(level))), "previous": before}

    async def end_brightness_probe(self) -> None:
        """Send the brightness from before the test again; the next upload is a full one anyway."""
        before, self._probe_restore = self._probe_restore, None
        if before is not None and self.showing == "picture" and not self.running:
            await self.brightness_packet(before, confirmed=False)

    async def play_frames(
        self,
        frames: list[tuple[Frame, float]],
        *,
        loops: int = 1,
        movement: str = "still",
        speed: int = 50,
        delta: bool = True,
        job: str = "frames",
    ) -> None:
        """Play (frame, hold seconds) pairs; loops=0 repeats until stopped."""
        if not frames:
            raise ValueError("nothing to play")
        if len(frames) == 1:
            action = {"type": "picture", "frame": frames[0][0], "movement": movement, "speed": speed}
        else:
            action = {
                "type": "animation",
                "frames": [f for f, _ in frames],
                "durations": [h * 1000 for _, h in frames],
                "loops": loops,
            }
        await self.play(action, job=job)

    async def show_text(self, text: str, **options: Any) -> dict[str, Any]:
        action = {"type": "text", "text": text, **options}
        pages = render_static(
            text, font=options.get("font", "normal"), color=options.get("color", 255),
            bg=options.get("bg", options.get("background", 254)), scale=options.get("scale", 1),
        )
        action["background"] = options.get("bg", options.get("background", 254))
        mode = options.get("mode", "auto")
        if mode == "auto":
            mode = "static" if len(pages) == 1 else "scroll"
        await self.play(action, job="scroll text" if mode == "scroll" else "text")
        return {"mode": mode, "pages": len(pages)}

    async def show_clock(
        self, *, hours_color: int | str = 255, minutes_color: int | str = 30, bg: int = 254, style: str = "big"
    ) -> None:
        await self.play(
            {"type": "clock", "hours_color": hours_color, "minutes_color": minutes_color, "background": bg, "style": style}
        )

    async def show_live(self, template: str, **options: Any) -> None:
        action = {"type": "live", "template": template, **options}
        action["background"] = options.get("bg", options.get("background", 254))
        await self.play(action)

    async def color_test(self) -> None:
        """Show the colour values 181 to 253, whose meaning is unknown, below known colours (color.color_chart)."""
        await self.stop()
        self._full_next = True
        self._changed(state="playing", job="colour test", origin="manual", item=None)
        try:
            await self.send(color_chart(), raw=True)
        except Exception as err:
            self._changed(error=f"colour test: {err}")
            raise
        finally:
            self._changed(state="idle", job=None)

    async def speed_test(self, *, profile: str, frames: int = 8, delta: bool = False) -> dict[str, Any]:
        """Upload numbered frames back to back and report the timing."""
        if profile not in PROFILES:
            raise ValueError(f"unknown profile {profile}")
        await self.stop()
        colors = [0, 30, 60, 90, 120, 150, 255, 15]
        durations: list[float] = []
        self._full_next = True
        self._changed(state="testing", job=f"speed test {profile}", origin="manual", item=None)
        try:
            for n in range(1, frames + 1):
                page = render_static(str(n), font="normal", color=colors[(n - 1) % len(colors)], scale=2)[0]
                # A white border that never changes: in delta mode it only stays
                # lit if the curtain keeps the lights that were not re-sent.
                for i in range(20):
                    page[i] = page[380 + i] = page[i * 20] = page[i * 20 + 19] = 255
                result = await self.send(page, profile=profile, delta=delta and n > 1, raw=True)
                durations.append(result.seconds)
        except Exception as err:
            self._changed(error=f"speed test {profile}: {err}")
            raise
        finally:
            self._changed(state="idle", job=None)
        avg = sum(durations) / len(durations)
        return {
            "profile": profile,
            "delta": delta,
            "frames": len(durations),
            "avg_s": round(avg, 3),
            "min_s": round(min(durations), 3),
            "max_s": round(max(durations), 3),
            "fps": round(1 / avg, 2) if avg else None,
            "check": f"The curtain should have shown 1 to {frames}, each number clearly.",
        }


async def _placed(inner: AsyncIterator[Show], place: dict[str, Any] | None) -> AsyncIterator[Show]:
    """`inner`'s steps, each carrying `place`; closing this closes `inner`."""
    try:
        async for step in inner:
            yield step._replace(place=place)
    finally:
        await inner.aclose()


def color_look_hs(look: dict[str, Any]) -> tuple[int, int]:
    """Hue (degrees) and saturation (%) of a {"type": "color"} look for the curtain's colour mode."""
    color = parse_color(look.get("color"), 255)
    if not isinstance(color, int) or color > 180:
        return 0, 0  # white
    return color * 2, 100


def _job_name(action: dict[str, Any]) -> str:
    t = action.get("type")
    if t == "effect":
        return f"effect {action.get('effect')}"
    if t == "gallery":
        return f"picture {action.get('id')}"
    if t == "text":
        return "text"
    return str(t)
