"""The room's lamps and strips during a song: they play a lights file next to the curtain (docs/adr/033).

`RoomLamps` belongs to one show and follows its clock, as the show's lanes do. It has one `WledStream` for each controller, which gets a picture of all
its strips 30 times a second, and one `Bulb` for each lamp that Home Assistant switches, which gets a few commands.

- **Time.** Second `t` of the song is second `t` × `rate` of the file: the file's recording may run at another speed (docs/adr/031). Each lamp gets its
  light `offset_ms` earlier, because it reacts so much later.
- **Pauses.** During a short gap, as when somebody skips, the lamps keep their light. After HOLD_S the room gets its own light back.
- **The end.** However the song ends, `stop` gives every lamp back: strips by the end of their stream, the others from their snapshot. A lamp that
  somebody took during the song stays as he left it.

Whoever starts it reads the file in an executor (`lights_file.read`), checks the lamps (`lamps.check`) and calls `poke` with the clock's changes. Nothing
here decides which mode plays. Before the first `party`, its warning must have been accepted.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback

from .bulbs import MESSAGES_PER_S, Airtime, Bulb
from .lamp_plan import MOST_FLASHES
from .lamps import FAILED, TAKEN, Spread, brightest
from .lights_file import Light, LightsFile, ModeLight
from .wire import Connect
from .wled import Fetch, WledStream

if TYPE_CHECKING:
    from .runner import ShowRunner

_LOGGER = logging.getLogger(__name__)

EPS = 1e-3
HOLD_S = 1.0  # a pause that is shorter leaves the lamps as they are
JUMP_S = 0.1  # the song's place moved by more than the clock would glide away


class Controller:
    """The strips on one WLED controller, and its picture at a moment."""

    def __init__(self, room: RoomLamps, stream: WledStream, lamps: list[dict[str, Any]]) -> None:
        self.room, self.stream, self.lamps = room, stream, lamps
        self._strips: list[tuple[dict[str, Any], Light, Spread]] = []
        self._pixels = bytearray(3 * max(lamp["wled"]["first"] + lamp["wled"]["pixels"] for lamp in lamps))
        self._shares: list[float] = []
        for lamp in lamps:
            light = room.file.by_id.get(lamp["id"])
            if light is not None:  # else it stays dark: docs/lights-format.md
                self._strips.append((lamp, light, Spread(light.cells, lamp["wled"]["pixels"], backwards=lamp["wled"]["reversed"])))

    def draw(self) -> bytes:
        room, mode = self.room, self.room.mode
        for lamp, light, spread in self._strips:
            mode.shares(room.place(lamp["offset_ms"] / 1000), self._shares, light)
            first = 3 * lamp["wled"]["first"]
            self._pixels[first : first + 3 * spread.pixels] = spread.light(self._shares, brightest(lamp, mode.id))
        return bytes(self._pixels)


class RoomLamps:
    """The lamps of a room from the start of a song to its end."""

    def __init__(
        self,
        hass: HomeAssistant,
        runner: ShowRunner,
        lamps: list[dict[str, Any]],
        file: LightsFile,
        mode: str,
        *,
        rate: float = 1.0,
        beats: Sequence[float] = (),
        bars: Sequence[float] = (),
        flashes: float = MOST_FLASHES,
        messages_per_s: float = MESSAGES_PER_S,
        changed: Callable[[], None] | None = None,
        connect: Connect | None = None,
        fetch: Callable[[str, int], Fetch] | None = None,
    ) -> None:
        """`lamps`: from `lamps.check`. `beats` and `bars`: the song's, in seconds of the file. `changed` is called when a lamp's state changes."""
        self.hass, self.runner, self.time = hass, runner, runner.time
        self.lamps, self.file, self.rate = lamps, file, rate
        self.beats, self.bars, self.flashes = sorted(beats), sorted(bars), flashes
        self.mode = self._find(mode)
        self.wake = asyncio.Event()
        self.finished = False
        self.air = Airtime(self.time, messages_per_s)
        self._changed = changed
        on = [lamp for lamp in lamps if lamp["enabled"]]
        self._bulbs = {lamp["id"]: Bulb(self, lamp, file.by_id.get(lamp["id"])) for lamp in on if "light" in lamp}
        # A strip that is switched off in the settings is dark while another one on its controller plays: a stream takes the whole controller.
        together: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for lamp in on:
            if "wled" in lamp:
                together.setdefault((lamp["wled"]["host"], lamp["wled"]["port"]), []).append(lamp)
        self._controllers = [
            Controller(self, WledStream(hass, host, port=port, time=self.time, connect=connect, fetch=fetch and fetch(host, port), changed=self.changed), strips)
            for (host, port), strips in together.items()
        ]
        self._streams = {lamp["id"]: each.stream for each in self._controllers for lamp in each.lamps}
        self._task: asyncio.Task | None = None
        self._returning: asyncio.Task | None = None
        self._lit = False  # the lamps play, or keep their light in a short pause
        self._quiet_since: float | None = None
        self._seen: tuple[float, float] | None = None  # when the clock was looked at the last time, and what it said

    # ---------------------------------------------------------------- what the lamps ask
    @property
    def plays(self) -> bool:
        return self.runner.state == "playing" and self.runner.clock.playing and not self.runner.done

    @property
    def bulb_count(self) -> int:
        """How many lamps share the Zigbee network now."""
        return sum(bulb.state not in (TAKEN, FAILED) for bulb in self._bulbs.values())

    def place(self, offset: float) -> float:
        """The second of the file that a lamp with this offset gets now."""
        return self.runner.lane_time(offset) * self.rate

    def due(self, t: float, offset: float) -> float:
        """When (monotonic seconds) a lamp with this offset gets second `t` of the file."""
        return self.runner.deadline(t / self.rate, offset)

    @callback
    def changed(self) -> None:
        if self._changed is not None:
            self._changed()

    # ---------------------------------------------------------------- what the show tells
    async def start(self) -> None:
        """Wait for the song. The lamps stay as they are until it plays."""
        if self._task is None and not self.finished:
            self._task = self.hass.async_create_background_task(self._run(), name="curtain_studio room lamps")

    @callback
    def poke(self, kind: str) -> None:
        """The clock changed: "start", "seek", "pause", "resume" or "glide" (clock.SongClock)."""
        self._look(jumped=kind in ("start", "seek"))
        self.wake.set()

    @callback
    def set_mode(self, mode: str) -> None:
        """Another lighting mode, at once. Raises ValueError if the file does not have it."""
        self.mode = self._find(mode)
        self._look()

    def _find(self, mode: str) -> ModeLight:
        if mode not in self.file.modes:
            raise ValueError(f"The lights file has no light for the mode {mode}. It has: {', '.join(self.file.modes)}.")
        return self.file.modes[mode]

    async def stop(self) -> None:
        """Give every lamp back. Safe to call more than once."""
        self.finished = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._give_back()

    def status(self) -> list[dict[str, Any]]:
        """What each lamp does, in the order of the settings."""
        out = []
        for lamp in self.lamps:
            source = self._bulbs.get(lamp["id"]) or self._streams.get(lamp["id"])
            missing = source is not None and lamp["id"] not in self.file.by_id
            problem = "" if source is None else source.problem or ("The lights file has nothing for this lamp, so it is dark during the song." if missing else "")
            sent = source.commands if isinstance(source, Bulb) else source.pictures if source is not None else 0
            out.append({"id": lamp["id"], "name": lamp["name"], "state": "off" if source is None else source.state, "problem": problem, "sent": sent})
        return out

    # ---------------------------------------------------------------- the song
    async def _run(self) -> None:
        while not self.runner.done:
            if self.plays:
                self._quiet_since = None
                self._look()
                self._begin()
                await self._sleep(None)
            elif not self._lit:
                await self._sleep(None)
            else:
                now = self.time.now()
                if self._quiet_since is None:
                    self._quiet_since = now
                left = self._quiet_since + HOLD_S - now
                if left > EPS:
                    await self._sleep(left)
                else:
                    await self._give_back()

    async def _sleep(self, seconds: float | None) -> None:
        await self.time.wait([self.wake], seconds)
        self.wake.clear()

    def _begin(self) -> None:
        self._lit = True
        for each in self._controllers:
            each.stream.start(each.draw)
        for bulb in self._bulbs.values():
            bulb.begin()

    @callback
    def _look(self, *, jumped: bool = False) -> None:
        """Have the lamps think again about when their next command is due, and after a jump also about which one it is.

        A new delay of the speaker moves the song's place as well, and nobody pokes for it (`ShowRunner.song_began`)."""
        now, at = self.time.now(), self.runner.lane_time(0.0)
        if not self.plays:
            self._seen = None
        else:
            jumped = jumped or self._seen is None or abs(at - self._seen[1] - (now - self._seen[0])) > JUMP_S
            self._seen = (now, at)
        for bulb in self._bulbs.values():
            bulb.again = bulb.again or (jumped and self.plays)
            bulb.wake.set()

    async def _give_back(self) -> None:
        """All lamps at once. Nothing interrupts it: a lamp whose snapshot was half restored could not be put back a second time."""
        if self._returning is None:
            self._returning = self.hass.async_create_background_task(self._return_all(), name="curtain_studio room lamps back")
        await asyncio.shield(self._returning)

    async def _return_all(self) -> None:
        try:
            done = await asyncio.gather(
                *(each.stream.stop() for each in self._controllers), *(bulb.give_back() for bulb in self._bulbs.values()), return_exceptions=True
            )
            for err in done:
                if isinstance(err, Exception):
                    _LOGGER.error("A lamp was not given back", exc_info=err)
        finally:
            self._lit, self._quiet_since, self._returning = False, None, None
