"""The room's lamps and strips: they play light next to the curtain, from song to song (docs/adr/033).

There is one `RoomLamps` for the room. A show calls `play` before or when it begins, `poke` when its clock changes, and at its end `leave` or, if
somebody stopped it, `give_back`. The room has one `WledStream` for each controller, which gets a picture of all its strips 30 times a second, and one
`Bulb` for each lamp that Home Assistant switches, which gets a few commands.

- **Time.** Second `t` of the song is second `t` × `rate` of the file: the file's recording may run at another speed (docs/adr/031). Each lamp gets its
  light `offset_ms` earlier, because it reacts so much later.
- **Other light.** When a song follows, better light arrives or the owner chooses another mode, the strips pass over to it, and the lamps glide there.
- **Pauses.** During a short gap, as when somebody skips, the lamps keep their light. After HOLD_S the room gets its own light back. Between two songs
  it takes BETWEEN_S, and the strips get darker meanwhile: the room's own light does not come up for each gap.
- **The end.** Strips are given back by the end of their stream, the others from their snapshot, which is from before the first of the songs. A lamp
  that somebody took stays as he left it.
- **Whose lamp.** A lamp that somebody switches on during a show is normal light: it stays his, also in the next songs, until he switches it off. Then it
  plays again at once, if others still play. One that he switches off during a song stays dark until the next one. The same song often gets a second show, a draft after a scene for example,
  and that does not free his lamp. `hand_over` and `hand_back` are for buttons: they take lamps out of the show before they are switched on, and
  back into it without a dark moment.

**The light** comes from a lights file, or from `LiveLight` as long as a song has none. Both can take the place of the other during a song.

Whoever uses it reads the file in an executor (`lights_file.read`) and checks the lamps (`lamps.check`). Nothing here decides which mode plays. Before
the first `party`, its warning must have been accepted.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback

from .bulbs import JOIN_S, MESSAGES_PER_S, Airtime, Bulb
from .clock import REAL_TIME, TimeSource, Track
from .lamp_plan import MOST_FLASHES, level, light
from .lamps import FAILED, MIDDLE, PLAYING, TAKEN, Spread, brightest
from .lights_file import Light, LightsFile, ModeLight
from .live_light import LiveLight, LiveMode
from .wire import Connect
from .wled import Fetch, WledStream

if TYPE_CHECKING:
    from .hue import HueStream
    from .runner import ShowRunner

_LOGGER = logging.getLogger(__name__)

EPS = 1e-3
HOLD_S = 1.0  # a pause that is shorter leaves the lamps as they are
BETWEEN_S = 6.0  # and so long they wait for the next song
CHANGE_S = 0.5  # strips pass over to the light of another song or file
MODE_S = 1.0  # and to that of another mode
DIM_S = 1.2  # and so long all lamps take to get dimmer or brighter around the countdown
JUMP_S = 0.1  # the song's place moved by more than the clock would glide away
SAME_SONG_S = 5.0  # a show that begins so much before the place of the last one plays the song from its start again


class Seen(NamedTuple):
    """Where the song was when the clock was looked at the last time."""

    when: float
    at: float
    plays: bool

    def by(self, now: float) -> float:
        return self.at + (now - self.when if self.plays else 0.0)


class Controller:
    """The strips on one WLED controller, and their picture at a moment."""

    def __init__(self, room: RoomLamps, stream: WledStream) -> None:
        self.room, self.stream = room, stream
        self._strips: list[tuple[dict[str, Any], Light, Spread]] = []
        self._pixels = bytearray()
        self._shares: list[float] = []
        self._shown = b""  # the last picture
        self._before = b""  # the picture that the strips come from
        self._since, self._way = 0.0, 0.0  # when they began to leave it, and how long that takes
        self._white = 0  # how bright the normal light is that the next stream begins with

    def arrange(self, lamps: list[dict[str, Any]]) -> None:
        """Take over the settings and the lights of the file. What an earlier strip had beyond these gets dark: WLED keeps what nobody sends."""
        self._pixels = bytearray(max(len(self._pixels), 3 * max(lamp["wled"]["first"] + lamp["wled"]["pixels"] for lamp in lamps)))
        self._strips = []
        for lamp in lamps:
            light = self.room.light(lamp)
            if light is not None:  # else it stays dark: docs/lights-format.md
                self._strips.append((lamp, light, Spread(light.cells, lamp["wled"]["pixels"], backwards=lamp["wled"]["reversed"])))

    def begin(self) -> None:
        if not self.stream.running:
            self._shown = self._before = b""
            if self._white:
                self._before, self._since, self._way = bytes([self._white]) * len(self._pixels), self.room.time.now(), CHANGE_S
                self._white = 0
            self.stream.start(self.draw)

    def rejoin(self) -> None:
        """It was normal light until now, and passes over from it to the show."""
        self._white = self.stream.rejoin()

    def pass_over(self, seconds: float) -> None:
        """From now on, the strips leave the picture that they show for what `draw` makes next."""
        self._before, self._since, self._way = self._shown, self.room.time.now(), seconds

    def draw(self) -> bytes:
        gone = min(1.0, (self.room.time.now() - self._since) / self._way) if self._before else 1.0
        if self.room.waits:
            left = (1 - gone) ** 2  # so it gets darker evenly for the eye
            self._shown = bytes([int(value * left + 0.5) for value in self._before.ljust(len(self._pixels), b"\0")])
            return self._shown
        if self.room.runner is None:  # the show is gone, and its stream ends in a moment
            return self._shown or bytes(len(self._pixels))
        self.stream.dim_white = isinstance(self.room.file, LiveLight) and self.room.file.dim_white
        picture = self._picture()
        if gone < 1:
            before = self._before.ljust(len(picture), b"\0")
            picture = bytes([int(a + (b - a) * gone + 0.5) for a, b in zip(before, picture, strict=True)])
        self._shown = picture
        return picture

    def _picture(self) -> bytes:
        room, mode = self.room, self.room.mode
        for lamp, light, spread in self._strips:
            mode.shares(room.place(lamp["offset_ms"] / 1000), self._shares, light)
            first = 3 * lamp["wled"]["first"]
            self._pixels[first : first + 3 * spread.pixels] = spread.light(self._shares, room.brightest(lamp, on_the_way=True))
        return bytes(self._pixels)


class RoomLamps:
    """The lamps of the room, for all songs until `stop`."""

    def __init__(
        self,
        hass: HomeAssistant,
        lamps: list[dict[str, Any]],
        *,
        time: TimeSource = REAL_TIME,
        flashes: float = MOST_FLASHES,
        messages_per_s: float = MESSAGES_PER_S,
        changed: Callable[[], None] | None = None,
        connect: Connect | None = None,
        fetch: Callable[[str, int], Fetch] | None = None,
        brightness: Callable[[dict[str, Any], str], float] = lambda _lamp, _mode: MIDDLE,
        fast: Callable[[str], tuple[HueStream, str] | None] = lambda _entity: None,
    ) -> None:
        """`lamps`: from `lamps.check`. `changed` is called when a lamp's state changes. `brightness`: the owner's setting for a
        lamp in a mode. `fast`: the stream of the Hue bridge that a lamp can play through (hue.py)."""
        self.hass, self.time, self.flashes, self.fast = hass, time, flashes, fast
        self.lamps: list[dict[str, Any]] = []
        self.runner: ShowRunner | None = None
        self.file: LightsFile | LiveLight | None = None
        self.mode: ModeLight | LiveMode | None = None
        self.rate, self.beats, self.bars = 1.0, [], []
        self.version = 0  # of everything that a lamp's plan is made from
        self.wake = asyncio.Event()
        self.finished = False
        self.air = Airtime(time, messages_per_s)
        self._changed, self._connect, self._fetch, self._brightness = changed, connect, fetch, brightness
        self._bulbs: dict[str, Bulb] = {}  # by entity
        self._controllers: dict[tuple[str, int], Controller] = {}
        self._aside: dict[Any, Bulb | Controller] = {}  # normal light that left the list for a while: whose it is stays known
        self._task: asyncio.Task | None = None
        self._returning: asyncio.Task | None = None
        self._arranging = asyncio.Lock()
        self._gone: set[asyncio.Task] = set()  # lamps that left the settings and are on their way back
        self._lit = False  # the lamps play, or keep their light for a moment
        self._quiet_since: float | None = None
        self._left_at: float | None = None  # when the last show ended, while its lamps wait for the next one
        self._song: Track | None = None  # the last one that played
        self._seen: Seen | None = None  # and where it was
        self._kept = 1.0, 1.0, -1e9, 0.0  # the share of their light that all lamps kept, the one that they keep now, since when, and how long the way takes
        self._other_show = False  # a show has not played yet, so nobody knows whether its song is a new one
        self._other_song = False  # it is, so what somebody took in the last one is free
        self._paused_at: float | None = None  # since when the music is paused. Who switches the lamps off then wants them back with the music
        self._arrange(lamps)

    # ---------------------------------------------------------------- what the lamps ask
    @property
    def plays(self) -> bool:
        runner = self.runner
        return runner is not None and runner.state == "playing" and runner.clock.playing and not runner.done

    @property
    def waits(self) -> bool:
        """Between two songs."""
        return self._left_at is not None

    @property
    def bulb_count(self) -> int:
        """How many lamps share the Zigbee network now."""
        return sum(bulb.state not in (TAKEN, FAILED) for bulb in self._bulbs.values())

    def bulb(self, entity: str) -> Bulb | None:
        """The lamp with this entity, if it is in the settings and enabled."""
        return self._bulbs.get(entity)

    def brightest(self, lamp: dict[str, Any], *, on_the_way: bool = False) -> float:
        """The share of its full light that a lamp gives at most now. `on_the_way`: while the lamps get dimmer, what it is at this moment. Without it, what it
        will be: lamps that get commands glide there by themselves."""
        mode = self.file.bright_as if isinstance(self.file, LiveLight) else None
        return brightest(lamp, mode or self.mode.id, self._brightness(lamp, self.mode.id)) * (self._kept_now() if on_the_way else self._kept[1])

    def _kept_now(self) -> float:
        before, share, since, seconds = self._kept
        gone = (self.time.now() - since) / seconds if seconds else 1.0
        return share if gone >= 1 else light(level(before) + (level(share) - level(before)) * max(0.0, gone))  # even steps for the eye

    @callback
    def dim(self, share: float, seconds: float = DIM_S) -> None:
        """From now on, all lamps keep only this share of their light, whatever they play. They get there in so many seconds."""
        self._kept = self._kept_now(), share, self.time.now(), seconds
        if self.mode is not None:
            self.version += 1
            self._look(jumped=True, seconds=seconds)
            self.wake.set()

    async def everyday(self, lamps: list[dict[str, Any]]) -> set[str]:
        """The ids of those of these lamps that somebody has switched on, and that do not play. A strip that does not answer is not one of them."""
        out = {
            lamp["id"] for lamp in lamps
            if "light" in lamp and (state := self.hass.states.get(lamp["light"])) is not None and state.state == STATE_ON
            and not ((bulb := self._bulbs.get(lamp["light"])) is not None and bulb.state == PLAYING)
        }
        places = {(lamp["wled"]["host"], lamp["wled"]["port"]) for lamp in lamps if "wled" in lamp}
        places -= {place for place, each in self._controllers.items() if each.stream.running}
        lit = {place for place, on in zip(places, await asyncio.gather(*(self._stream(*place).lit() for place in places)), strict=True) if on}
        return out | {lamp["id"] for lamp in lamps if "wled" in lamp and (lamp["wled"]["host"], lamp["wled"]["port"]) in lit}

    def normal_light(self) -> list[str]:
        """The ids of the lamps that somebody uses as normal light during the shows."""
        return [lamp["id"] for lamp in self.lamps if (each := self._player(lamp)) is not None and each.ordinary]

    def others_play(self, but: Bulb | WledStream) -> bool:
        """Whether any lamp plays now besides this one. If not, somebody has switched off the whole room, and it stays dark."""
        return any(each is not but and each.state == PLAYING for each in (*self._bulbs.values(), *(c.stream for c in self._controllers.values())))

    def _player(self, lamp: dict[str, Any]) -> Bulb | WledStream | None:
        key = lamp["light"] if "light" in lamp else (lamp["wled"]["host"], lamp["wled"]["port"])
        each = self._bulbs.get(key) or self._controllers.get(key) or self._aside.get(key)
        return each.stream if isinstance(each, Controller) else each

    async def hand_over(self, ids: set[str]) -> None:
        """Take these lamps out of the show: somebody is about to switch them on as normal light. Those that do not play are left alone."""
        for lamp in self.lamps:
            if lamp["id"] not in ids or not lamp["enabled"]:
                continue
            each = self._player(lamp)
            if isinstance(each, Bulb) and each.state == PLAYING:
                each.take(ordinary=True)
            elif isinstance(each, WledStream) and each.running:
                await each.take()

    async def hand_back(self, ids: set[str]) -> None:
        """These lamps are no longer needed as normal light: they play along again at once, without a dark moment in between. Those that are no normal
        light are left alone, and so are all while nothing plays."""
        if not self.plays:
            return
        bulbs = []
        for lamp in self.lamps:
            if lamp["id"] not in ids or not lamp["enabled"] or (each := self._player(lamp)) is None or not each.ordinary:
                continue
            if isinstance(each, Bulb):
                bulbs.append(each.rejoin())
            else:
                self._controllers[lamp["wled"]["host"], lamp["wled"]["port"]].rejoin()
        self.wake.set()
        await asyncio.gather(*bulbs)

    def light(self, lamp: dict[str, Any]) -> Light | None:
        """Where a lamp's light is in the file.

        A strip that came after a song's light was designed plays that of the strip before it on the same controller: it is mostly its
        continuation. Otherwise it would stay dark until every song is designed again."""
        if self.file is None or (found := self.file.by_id.get(lamp["id"])) is not None or "wled" not in lamp:
            return None if self.file is None else found
        mine = lamp["wled"]
        before = [
            (other["wled"]["first"], other["id"]) for other in self.lamps
            if other["id"] in self.file.by_id and (w := other.get("wled")) and (w["host"], w["port"]) == (mine["host"], mine["port"]) and w["first"] < mine["first"]
        ]
        return self.file.by_id[max(before)[1]] if before else None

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

    @callback
    def stream_changed(self) -> None:
        """A Hue bridge's stream works, or it has failed: its lamps look."""
        for bulb in self._bulbs.values():
            bulb.wake.set()
        self.changed()

    # ---------------------------------------------------------------- what a show tells
    async def play(
        self, runner: ShowRunner, file: LightsFile | LiveLight, mode: str, *, rate: float = 1.0, beats: Sequence[float] = (), bars: Sequence[float] = ()
    ) -> None:
        """Play a show's light from now on, or as soon as its song plays. `beats` and `bars`: the song's, in seconds of the file. A `LiveLight` asks for
        them itself.

        Raises ValueError if the file does not have the mode, and changes nothing then."""
        found = self._find(file, mode)
        if self.finished:
            return
        if runner is not self.runner:
            self.runner, self._other_show = runner, True
            if self._lit and not self.plays and not self.waits:
                self._wait()
        self._use(file, found, rate, beats, bars, CHANGE_S)
        if self._task is None:
            self._task = self.hass.async_create_background_task(self._run(), name="curtain_studio room lamps")
        self.wake.set()

    @callback
    def set_file(self, file: LightsFile | LiveLight, *, rate: float = 1.0, beats: Sequence[float] = (), bars: Sequence[float] = ()) -> None:
        """Other light for the same song. Raises ValueError if it does not have the mode that plays, and changes nothing then."""
        if self.mode is None:
            raise ValueError("No song plays that the light could be for.")
        self._use(file, self._find(file, self.mode.id), rate, beats, bars, CHANGE_S)

    @callback
    def set_mode(self, mode: str) -> None:
        """Another lighting mode, at once. Raises ValueError if the file does not have it."""
        if self.file is None or self.mode is None or mode == self.mode.id:
            return
        self._use(self.file, self._find(self.file, mode), self.rate, self.beats, self.bars, MODE_S)

    @callback
    def brightness_changed(self) -> None:
        """The owner has made the mode that plays brighter or darker."""
        if self.mode is not None:
            self.version += 1
            self._pass_over(CHANGE_S)
            self._look(jumped=True, seconds=CHANGE_S)
            self.wake.set()

    @callback
    def poke(self, kind: str) -> None:
        """The clock changed: "start", "seek", "pause", "resume" or "glide" (clock.SongClock)."""
        if kind == "pause" and self.runner is not None:
            self._paused_at = self.runner.clock.paused_at
        self._look(jumped=kind in ("start", "seek"))
        self.wake.set()

    @callback
    def leave(self, runner: ShowRunner) -> None:
        """A show ended, and another song may follow. The lamps keep their light for BETWEEN_S. If the next show is there already, nothing happens."""
        if runner is not self.runner:
            return
        self.runner = None
        self._look()
        if self._lit and not self.waits:
            self._wait()
        self.wake.set()

    async def give_back(self, runner: ShowRunner, *, dark: bool = False) -> None:
        """Somebody stopped this show: the room gets its own light back now, and the next `play` begins again. If another show has the lamps, nothing
        happens. `dark`: the lamps that Home Assistant switches stay off instead."""
        if runner is not self.runner:
            return
        self.runner = None
        self._look()
        for bulb in self._bulbs.values():
            bulb.stays_dark = dark
        await self._return()

    async def stop(self) -> None:
        """Give every lamp back, for good. Safe to call more than once."""
        self.finished = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._return()
        await asyncio.gather(*self._gone, return_exceptions=True)
        for each in [*self._bulbs.values(), *self._controllers.values(), *self._aside.values()]:
            (each if isinstance(each, Bulb) else each.stream).forget()

    # ---------------------------------------------------------------- the settings
    async def change_lamps(self, lamps: list[dict[str, Any]]) -> None:
        """Other settings, from `lamps.check`. A lamp that is still there plays on with the new ones; what is gone is given back."""
        async with self._arranging:  # a lamp that comes back must not begin before it was given back
            if self.finished:
                return
            bulbs, controllers = self._bulbs, self._controllers
            self._arrange(lamps)
            for key, each in [*bulbs.items(), *controllers.items()]:
                if key not in self._bulbs and key not in self._controllers and (each if isinstance(each, Bulb) else each.stream).ordinary:
                    self._aside[key] = each
            self._pass_over(CHANGE_S)
            self._look(jumped=True)
            self.wake.set()
            for entity, bulb in bulbs.items():
                if entity not in self._bulbs and entity not in self._aside:
                    bulb.forget()
            gone = [bulb.give_back() for entity, bulb in bulbs.items() if entity not in self._bulbs]
            gone += [each.stream.stop() for place, each in controllers.items() if place not in self._controllers]
            if gone:
                task = self.hass.async_create_background_task(self._all(gone), name="curtain_studio room lamps gone")
                self._gone.add(task)
                task.add_done_callback(self._gone.discard)
                await asyncio.shield(task)

    @callback
    def forget_gone(self) -> None:
        """A lamp that left the list as somebody's normal light plays like any other when it comes back."""
        for each in self._aside.values():
            (each if isinstance(each, Bulb) else each.stream).forget()
        self._aside.clear()

    def _arrange(self, lamps: list[dict[str, Any]]) -> None:
        """Have a `Bulb` for each lamp and a `Controller` for each address, those that are there already if possible.

        A strip that is switched off in the settings is dark while another one on its controller plays: a stream takes the whole controller."""
        self.lamps = lamps
        self.version += 1
        if isinstance(self.file, LiveLight):
            self.file.arrange(lamps)
        bulbs, together = {}, {}
        for lamp in (lamp for lamp in lamps if lamp["enabled"]):
            if "light" in lamp:
                bulbs[lamp["light"]] = bulb = self._bulbs.get(lamp["light"]) or self._aside.pop(lamp["light"], None) or Bulb(self, lamp)
                bulb.lamp = lamp
            else:
                together.setdefault((lamp["wled"]["host"], lamp["wled"]["port"]), []).append(lamp)
        self._bulbs = bulbs
        self._controllers = {
            place: self._controllers.get(place) or self._aside.pop(place, None) or Controller(self, self._stream(*place)) for place in together
        }
        for place, strips in together.items():
            self._controllers[place].arrange(strips)

    def _stream(self, host: str, port: int) -> WledStream:
        fetch = None if self._fetch is None else self._fetch(host, port)

        def returned() -> None:
            if self.others_play(stream):
                stream.free()
                self.wake.set()

        stream = WledStream(self.hass, host, port=port, time=self.time, connect=self._connect, fetch=fetch, changed=self.changed, returned=returned)
        return stream

    def status(self) -> list[dict[str, Any]]:
        """What each lamp does, in the order of the settings."""
        out = []
        for lamp in self.lamps:
            wled = lamp.get("wled")
            source: Bulb | WledStream | None = None
            if lamp["enabled"]:
                source = self._bulbs[lamp["light"]] if wled is None else self._controllers[wled["host"], wled["port"]].stream
            missing = source is not None and self.file is not None and self.light(lamp) is None
            problem = "" if source is None else source.problem or ("The lights file has nothing for this lamp, so it is dark during the song." if missing else "")
            sent = source.commands if isinstance(source, Bulb) else source.pictures if source is not None else 0
            out.append({"id": lamp["id"], "name": lamp["name"], "state": "off" if source is None else source.state, "problem": problem, "sent": sent})
        return out

    # ---------------------------------------------------------------- which light
    @staticmethod
    def _find(file: LightsFile | LiveLight, mode: str) -> ModeLight | LiveMode:
        if mode not in file.modes:
            raise ValueError(f"The lights file has no light for the mode {mode}. It has: {', '.join(file.modes)}.")
        return file.modes[mode]

    def _use(
        self, file: LightsFile | LiveLight, mode: ModeLight | LiveMode, rate: float, beats: Sequence[float], bars: Sequence[float], seconds: float
    ) -> None:
        other = file is not self.file
        self.file, self.mode, self.rate = file, mode, rate
        self.beats, self.bars = sorted(beats), sorted(bars)
        if other:
            self._arrange(self.lamps)
        else:
            self.version += 1
        self._pass_over(seconds)
        self._look(jumped=True, seconds=max(JOIN_S, seconds))

    def _pass_over(self, seconds: float) -> None:
        if not self.waits:  # else the strips go on to get darker, until the song plays
            for each in self._controllers.values():
                each.pass_over(seconds)

    def _goes_on(self, track: Track | None, at: float) -> bool:
        """Whether a song that is at second `at` is the one that played last, and was not started again."""
        if track is None or self._song is None or self._seen is None or not track.same_song(self._song):
            return False
        return at > self._seen.by(self.time.now()) - SAME_SONG_S

    # ---------------------------------------------------------------- the song
    async def _run(self) -> None:
        while True:
            if self._returning is not None:  # a lamp that begins now would save the show's light as the room's
                await asyncio.shield(self._returning)
            elif self.plays:
                self._quiet_since = None
                self._look()
                self._begin()
                if self._other_song:
                    self._other_song = False
                    for each in self._controllers.values():
                        each.stream.free()
                    await asyncio.gather(*(bulb.free() for bulb in self._bulbs.values()))
                    self._paused_at = None
                    self._begin()
                elif self._paused_at is not None:
                    since, self._paused_at = self._paused_at, None
                    for each in self._controllers.values():
                        if each.stream.taken_at >= since:
                            each.stream.free()
                    await asyncio.gather(*(bulb.free() for bulb in self._bulbs.values() if bulb.taken_at >= since))
                    self._begin()
                await self._sleep(None)
            elif not self._lit:
                await self._sleep(None)
            else:
                now = self.time.now()
                if self._quiet_since is None:
                    self._quiet_since = now
                left = self._left_at + BETWEEN_S - now if self._left_at is not None else self._quiet_since + HOLD_S - now
                if left > EPS:
                    await self._sleep(left)
                else:
                    await self._return()

    async def _sleep(self, seconds: float | None) -> None:
        await self.time.wait([self.wake], seconds)
        self.wake.clear()

    def _begin(self) -> None:
        self._lit = True
        for each in self._controllers.values():
            each.begin()
        for bulb in self._bulbs.values():
            bulb.begin()

    def _wait(self) -> None:
        """The lamps wait for the next song."""
        self._pass_over(BETWEEN_S)
        self._left_at = self.time.now()

    @callback
    def _look(self, *, jumped: bool = False, seconds: float = JOIN_S) -> None:
        """Have the lamps think again about when their next command is due, and after a jump also about which one it is.

        A new delay of the speaker moves the song's place as well, and nobody pokes for it (`ShowRunner.song_began`)."""
        now, plays, before = self.time.now(), self.plays, self._seen
        if plays:
            track, at = self.runner.clock.track, self.runner.lane_time(0.0)
            if self._other_show:
                self._other_show, self._other_song = False, not self._goes_on(track, at)
            jumped = jumped or before is None or not before.plays or abs(at - before.by(now)) > JUMP_S
            self._song, self._seen = track, Seen(now, at, True)
        elif before is not None and before.plays:
            self._seen = Seen(now, before.by(now), False)
        if plays and self.waits:
            self._left_at = None
            self._pass_over(CHANGE_S)
            seconds = max(seconds, CHANGE_S)
        for bulb in self._bulbs.values():
            if jumped and plays:
                bulb.again = max(bulb.again or 0.0, seconds)
            bulb.wake.set()

    async def _return(self) -> None:
        """Give all lamps back at once. Nothing interrupts it: a lamp whose snapshot was half restored could not be put back a second time."""
        if self._returning is None:
            # Not eager: without a lamp, the task would be over before it is known here, and `_run` would wait for it for good without a pause.
            self._returning = self.hass.async_create_background_task(self._return_all(), name="curtain_studio room lamps back", eager_start=False)
        await asyncio.shield(self._returning)

    async def _return_all(self) -> None:
        try:
            await self._all([*(each.stream.stop() for each in self._controllers.values()), *(bulb.give_back() for bulb in self._bulbs.values())])
        finally:
            self._lit, self._quiet_since, self._left_at, self._returning = False, None, None, None
            for bulb in self._bulbs.values():
                bulb.stays_dark = False

    async def _all(self, returns: list[Awaitable[None]]) -> None:
        for err in await asyncio.gather(*returns, return_exceptions=True):
            if isinstance(err, Exception):
                _LOGGER.error("A lamp was not given back", exc_info=err)
