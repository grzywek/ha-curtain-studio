"""The engine of a curtain by wire (docs/adr/014): the same jobs as on Bluetooth, over a wire.WiredLink.

Three things differ from Bluetooth, where each picture takes a quarter of a second or more:

- **Pace.** Effects and scrolling text ask for the next picture without a pause. `send` waits until the last picture is PICTURE_S
  old (the link does the waiting), otherwise such a job would never let go of the event loop. And `source` gives every step
  without a pause STEP_S, so effects keep the speed they have on Bluetooth.
- **Whole pictures.** There are no deltas, no clearing and no speed profiles.
- **The person wins.** Somebody who switches the board's light off, or picks another effect, ends the running job.

And two things are added (docs/adr/015): a song's scene comes in full colour, and changes fade. An effect, animation or scene
that starts fades in over START_FADE_S. A picture, text or clock appears at once. Shows decide for themselves (runner.py).
"""

from __future__ import annotations

import asyncio
import logging
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback

from .ble import CurtainLinkError
from .budget import UploadModel
from .color import COOL_LIGHT, frame_light, is_rgb
from .const import OFF, PIXELS, WHITE
from .player import UPLOAD_ATTEMPTS, CurtainEngine, UploadPlan, color_look_hs
from .prelude_rgb import Board
from .render import Frame
from .sources import Show, library
from .transport import UploadResult
from .view import FULL, corner, to_curtain
from .wire import LEFT, SLOWEST_S, NotByWire, TakenOver, WiredLink, dimmed, strands, tinted

_LOGGER = logging.getLogger(__name__)

STEP_S = 0.25  # what a step of an effect takes on Bluetooth, about 4 a second
RGB_BYTES = PIXELS * 3
BOARD_PLAYS = "board_plays"  # in the entry's options: whether the board may show choreographies by its own clock
START_FADE_S = 1.2  # when a show, a song or something that moves starts


class WireModel(UploadModel):
    """What a picture costs before it is known: the longest it can take. Nothing is measured, because the board does not answer."""

    def estimate(self, messages: int, clear: bool, profile: str) -> float:
        return SLOWEST_S

    def observe(self, messages: int, clear: bool, profile: str, seconds: float) -> None:
        pass


class WiredEngine(CurtainEngine):
    link: WiredLink
    capabilities = {
        "scenes": False, "music": False, "moves": False, "profiles": False, "speed_test": False, "brightness_test": False, "rgb": True,
    }

    def __init__(self, hass: HomeAssistant, link: WiredLink, name: str, entry_id: str | None = None) -> None:
        super().__init__(hass, link, name, entry_id)
        self.upload_model = WireModel()
        self._was_taken = False
        self._cover: Callable[[], bytes] | None = None
        self.ahead = SLOWEST_S
        entry = self._entry()
        self.board_plays: bool = entry is None or entry.options.get(BOARD_PLAYS) is not False
        link.on_taken = self._taken

    # ------------------------------------------------------------ somebody else takes the light
    @callback
    def _taken(self, why: str | None = None) -> None:
        self._was_taken = True
        if self.running:
            self._stop.set()
        self.job_serial += 1  # like a job of somebody else: whoever started the last one leaves the curtain alone
        off = self.link.state.get("power") is False
        self.showing = "off" if off else None
        self._changed(origin="manual", item="off" if off else "another effect", error=why)

    def _still_wanted(self) -> None:
        """A job that ended because of that must not switch the light on again with the picture it was working on."""
        if self._was_taken and asyncio.current_task() is self._task:
            raise TakenOver("somebody else took the curtain's light")

    async def start(self, job: str, work: Callable[[], Awaitable[None]], *, origin: str = "manual", item: str | None = None) -> int:
        await self.stop()
        self._was_taken = False
        return await super().start(job, work, origin=origin, item=item)

    async def _run(self, work: Callable[[], Awaitable[None]]) -> None:
        async def until_taken() -> None:
            try:
                await work()
            except TakenOver as err:
                _LOGGER.debug("%s: the job ends, %s", self.name, err)

        await super()._run(until_taken)

    # ------------------------------------------------------------ a cover over everything (docs/adr/046)
    async def cover(self, draw: Callable[[], bytes]) -> None:
        """Show what `draw` gives over whatever this curtain plays, which goes on below. `draw`: a picture as the audience sees it, red, green and blue of every LED."""
        self._cover = draw
        await self.link.cover_with(lambda: frame_light(to_curtain(draw(), "still", self.view)[0]))
        self._notify()

    async def uncover(self, fade: float = 0.0) -> None:
        self._cover = None
        await self.link.uncover(fade)
        self._notify()

    # ------------------------------------------------------------ pictures
    def board(self) -> Board:
        """As the audience sees the curtain: seen from behind, the first strand is on the other side."""
        return Board(self.link.feeds, self.link.led_boost, (self.link.first_strand == LEFT) != self.view.mirror)

    def source(self, action: dict[str, Any], **options: Any) -> AsyncIterator[Show]:
        return _paced(super().source(action, **options), self._moves(action))

    def _moves(self, action: dict[str, Any]) -> bool:
        """Whether an action is made to move, unlike a picture, a text or a clock."""
        kind = action.get("type")
        if kind == "item":
            try:
                kind = library(self.hass).item(action["id"])["action"].get("type")
            except ValueError:
                return False  # the source says what is wrong
        return kind in ("effect", "animation", "gallery", "prelude", "ground", "choreography")

    def _shown(self, place: dict[str, Any] | None) -> Frame | None:
        # Looks grow out of a picture of colour bytes only.
        frame = super()._shown(place)
        return None if frame is None or is_rgb(frame) else frame

    def _plan(self, frame: Frame, movement: str, brightness: int | None, delta: bool) -> UploadPlan:
        return UploadPlan(delta=False, clear=False, messages=1)

    def estimate_upload(
        self,
        frame: Frame,
        *,
        movement: str = "still",
        brightness: int | None = None,
        size: tuple[int, int] = FULL,
        place: dict[str, Any] | None = None,
    ) -> float:
        """Seconds from sending `frame` until the curtain has all of it."""
        placed, _movement = to_curtain(frame, movement, self.view, place, size=size)
        return self.link.seconds(frame_light(placed), self.brightness if brightness is None else brightness)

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
        """Show a frame, no sooner than PICTURE_S after the last one. `delta` and `profile` mean nothing here.

        `fade`: seconds from what the curtain shows into this look; 0 cuts, None lets a fade go on. `hold`: seconds until the
        look's next frame. `under`: the old look's picture for this moment and its brightness, while the old look still moves."""
        content = None
        if not raw:
            content = (list(frame), size, place, movement, speed)
            frame, movement = to_curtain(frame, movement, self.view, place, size=size)
        brightness = self.brightness if brightness is None else max(1, min(100, int(brightness)))
        rows = frame_light(frame)
        old = None
        if under is not None:
            step, level = under
            placed, _movement = to_curtain(step.frame, step.movement, self.view, step.place, size=step.size)
            old = dimmed(frame_light(placed), level)
        for attempt in range(1, UPLOAD_ATTEMPTS + 1):
            self._still_wanted()
            try:
                await self.link.show(
                    rows, brightness=brightness, movement=movement, speed=speed, fade=0.0 if raw and fade is None else fade,
                    next_in=hold, under=old,
                )
                break
            except TakenOver:
                raise
            except CurtainLinkError as err:
                if attempt == UPLOAD_ATTEMPTS or self._stop.is_set():
                    raise
                # Wi-Fi drops now and then, and a board that restarts its effect refuses pictures for a moment.
                _LOGGER.debug("Picture for %s failed (%s), retrying", self.address, err)
                await self.time.sleep(1.0 * attempt)
        result = UploadResult(self.link.seconds(rows, brightness), 1)
        self.ahead = result.seconds
        self._sent(result, frame, content, movement, speed, brightness)
        return result

    def _stands_still(self) -> bool:
        """Also with the picture that the board has kept since before Home Assistant restarted."""
        return super()._stands_still() or (self.showing is None and self.link.left_over)

    # ------------------------------------------------------------ while the board plays by itself (docs/adr/032)
    def set_board_plays(self, on: bool) -> None:
        entry = self._entry()
        if entry is not None:
            self.hass.config_entries.async_update_entry(entry, options={**entry.options, BOARD_PLAYS: on})
        self.board_plays = on
        self.link.player.can = None
        self._changed()

    def packed(
        self, pictures: bytes, first: int, count: int, level: int, lit: Callable[[int], bool | None], took: Callable[[float], None],
    ) -> bytes:
        """`count` of a song's pictures from number `first` for the board, exactly as `send` would send them. It runs in a thread.

        `lit`: whether the beat light is on in a picture; None: no beat light. `took` gets how long the board needs to send one to the curtain."""
        view, link, out, light = self.view, self.link, [], b""
        led = corner(view)
        for n in range(first, first + count):
            placed, _movement = to_curtain(pictures[n * RGB_BYTES : (n + 1) * RGB_BYTES], "still", view)
            light, on = frame_light(placed), lit(n)
            out.append(strands(link.with_beat_light(dimmed(light, level), None if on is None else (led, on)), link.first_strand))
        took(link.seconds(light, level))
        return zlib.compress(b"".join(out), 6)

    def shows(self, picture: bytes, level: int, lit: bool | None, *, often: float | None = None) -> None:
        """The board shows this picture of a song now. `often`: how many a second it shows, if that is news for the curtain's sensors."""
        placed, _movement = to_curtain(list(picture), "still", self.view)
        if placed != self.last_frame or self.showing != "picture":
            self._touch()
        self.last_frame, self._content = placed, (list(picture), FULL, None, "still", 50)
        self.showing, self.level, self._last_brightness = "picture", level, level
        self.beat_light = lit
        if often is not None:
            self._changed(fps=round(often, 1), error=None)
        else:
            self._notify()

    def take_back(self) -> None:
        """Pictures come from Home Assistant again, one by one."""
        self.link.take_back(frame_light(self.last_frame), self.level)

    # ------------------------------------------------------------ brightness and colour
    async def turn_on(self) -> None:
        """Switch on; the curtain shows what it showed before, or white when nobody knows what that was."""
        self._touch()
        was_on = self.link.state.get("power")
        await self.link.set_power(True)
        if self.link.showing:
            self.showing = "picture" if self.link.state.get("picture") else "color"
        elif not was_on:
            await self.set_color(0, 0)
            return
        self._changed(error=None)

    async def set_brightness(self, brightness: int) -> None:
        if self.running or self.showing != "picture":
            await super().set_brightness(brightness)
            return
        self.brightness = max(1, min(100, int(brightness)))
        self._touch()
        self._changed()
        await self.brightness_packet(self.brightness, confirmed=True)

    async def brightness_packet(self, level: int, *, confirmed: bool) -> None:
        """The picture on show at another brightness: it is sent again, and its movement goes on."""
        if self.showing != "picture":
            raise ValueError("the curtain is not showing a picture")
        self._still_wanted()
        level = max(1, min(100, int(level)))
        await self.link.dim(level)
        self._last_brightness = self.level = level
        self._notify()

    async def native_brightness(self, level: int) -> None:
        self._still_wanted()
        await super().native_brightness(level)

    async def show_native(self, look: dict[str, Any], brightness: int | None = None, *, fade: float | None = 0.0) -> None:
        self._still_wanted()
        await super().show_native(look, brightness, fade=fade)

    async def _fill(self, hue: float, saturation: float, level: int, fade: float | None) -> None:
        await self.link.set_color(hue, saturation, level, fade=fade)

    def estimate_fill(self, look: dict[str, Any], level: int) -> float:
        """Seconds from sending a solid colour until the curtain has all of it."""
        return self.link.seconds(tinted(*color_look_hs(look)), level)

    def sends_in(self) -> float:
        return self.link.next_slot() - self.time.now()

    # ------------------------------------------------------------ the beat light
    def set_beat_light(self, on: bool | None) -> None:
        super().set_beat_light(on)
        self.link.set_beat_light(None if on is None else corner(self.view), bool(on))

    def beat_light_seconds(self) -> float | None:
        return self.ahead if self.link.showing else None

    async def show_beat_light(self) -> None:
        """The picture on show again, now with the beat light as it should be."""
        self._still_wanted()
        try:
            await self.link.refresh()
        except TakenOver:
            raise
        except CurtainLinkError as err:
            _LOGGER.debug("The beat light of %s stays as it is: %s", self.address, err)  # the next picture carries it
        self._notify()

    def snapshot(self) -> dict[str, Any]:
        snap = super().snapshot()
        if self.link.cover is not None and self._cover is not None:
            snap["frame"] = list(to_curtain(self._cover(), "still", self.view)[0])
        snap["board_plays"] = {"on": self.board_plays, "can": self.link.player.can, "now": self.link.plays_itself}
        if self.beat_light is not None and self.showing == "picture":
            led, frame = corner(self.view), snap["frame"]
            if is_rgb(frame):
                frame[led * 3 : led * 3 + 3] = COOL_LIGHT if self.beat_light else (0, 0, 0)
            else:
                frame[led] = WHITE if self.beat_light else OFF
        return snap

    # ------------------------------------------------------------ what only Bluetooth has
    async def native(self, action: dict[str, Any], *, origin: str = "manual", name: str | None = None) -> int:
        raise _controller_only(action)  # before the running job is stopped

    async def _send_native(self, action: dict[str, Any], brightness: int | None = None) -> str:
        raise _controller_only(action)

    async def speed_test(self, *, profile: str, frames: int = 8, delta: bool = False) -> dict[str, Any]:
        raise NotByWire("This curtain is connected by wire. The speed test is for Bluetooth.")

    async def probe_brightness(self, level: int) -> dict[str, Any]:
        raise NotByWire("This curtain is connected by wire. It can always dim its picture, so it needs no Brightness test.")


def _controller_only(action: dict[str, Any]) -> NotByWire:
    what = "Built-in scenes" if action.get("type") == "scene" else "Microphone music"
    return NotByWire(f"This curtain is connected by wire. {what} would need its Bluetooth controller.")


async def _paced(inner: AsyncIterator[Show], moves: bool) -> AsyncIterator[Show]:
    """`inner`'s steps. One without a pause means "as fast as the connection allows", which was slow when effects were made.

    The first one fades in if it `moves`. A gallery picture or an animation of one frame does not."""
    fade: float | None = START_FADE_S if moves else 0.0
    try:
        async for step in inner:
            if step.hold is not None and step.hold <= 0:
                step = step._replace(hold=STEP_S)
            if fade and step.hold is None and step.movement == "still":
                fade = 0.0
            yield step._replace(fade=fade)
            fade = None
    finally:
        await inner.aclose()
