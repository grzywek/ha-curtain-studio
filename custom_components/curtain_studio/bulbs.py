"""Lamps that Home Assistant switches: how a lamp behind Zigbee plays the light of a lights file (docs/adr/033).

`Bulb` plays one lamp. It gets its plan from `lamp_plan.py` and sends each command at its moment, the lamp's delay earlier. All lamps share one Zigbee
network, and `Airtime` counts what goes through it.

Light that is made while a show plays (`live_light.py`) cannot be planned. The lamp then glides to the light of the moment, again and again, and in
normal and party it jumps there on the first beat of each bar.

**What a command costs.** Zigbee2MQTT and ZHA turn one `light.turn_on` into one Zigbee message for the brightness and a second one for the colour. So the
colour is left out while it stays the same, which makes a beat cost half as much. If the network gets full, a beat goes without its colour, and slow
glides wait.

**A Hue lamp whose bridge knows us** gets its light through the bridge's fast mode instead (hue.py): `_go_fast` joins the stream, which asks `_draw` for the
lamp's level 50 times a second. Nothing has to be planned or left out then. If the stream fails, the lamp goes on with commands.

**Whose lamp it is.** If somebody changes or switches off the lamp, it is his until the next song. Home Assistant gives a lamp's state the context of the
last command for five seconds, whoever caused the change, and in a song there are several commands a second. So the context alone does not tell. A lamp
counts as taken when

- somebody else calls a light action for it, for a group it is in, or for its area, or
- it reports to be off although the last command switched it on, or on although it switched it off, and that command was a while ago.

Before the song, its state is kept as a scene (`LightSnapshot`), and it returns to that at the end.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import math
from collections import deque
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.const import EVENT_CALL_SERVICE, STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Context, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import color as color_util

from .clock import TimeSource
from .const import DOMAIN
from .fixtures import LightSnapshot
from .hue import show
from .lamp_plan import APART_S, Level, Step, joined, level, levels, light, plan
from .lamps import FAILED, IDLE, NOT_REACHED, PLAYING, TAKEN, mean
from .lights_file import CALM, PARTY, Light
from .live_light import LiveLight
from .wire import curtain_lights
from .wled import TOGETHER_S

if TYPE_CHECKING:
    from .hue import HueStream
    from .room_lamps import RoomLamps

_LOGGER = logging.getLogger(__name__)

EPS = 1e-3
JOIN_S = 0.3  # from the room's light into the show, and after a jump in the song or with other light for it
STALE_S = 0.08  # a flash that would come so late is left out (docs/adr/005)
DARK = 0.01  # a level below this is no light
OFF_S = 2.0  # a lamp that stays dark for less gets its lowest brightness instead: switched off, it looks as if somebody had done it
ECHO_S = 3.0  # Home Assistant may still report the state before a command for so long
SETTLE_S = 1.5  # after a lamp was given back, its state in Home Assistant is the old one again after this time at the latest
GLIDE_S = 1.0  # one glide to the light of the moment, while nobody knows what comes
CALM_GLIDE_S = 2.5
MESSAGES_PER_S = 18  # Philips names 55 ms for one message and 95 ms for the two of a command with a colour, on its own bridge
FAILURES = 4  # so many commands without success in a row, and the lamp counts as not reached
TRY_AGAIN_S = 10.0
CAN_GLIDE = 32  # LightEntityFeature.TRANSITION
AHEAD_S = 0.03  # a Hue lamp shows a packet of the stream so much later
OFF_S = 1.0  # Home Assistant knows after this time at the latest that a lamp is off
STRIKE_S = 0.2  # how long a flash of a live light lasts in the stream

COLOURS = {"xy", "hs", "rgb", "rgbw", "rgbww"}
SAME_COLOUR = 0.012  # as a distance in xy
WHITE = 0.015  # so near to the light of a glowing body, a colour is a white


# ------------------------------------------------------------------ colours
def _xy(share: Level) -> tuple[float, float]:
    """Linear light with the colours of a screen (sRGB) as a point in the CIE diagram."""
    r, g, b = share
    x, y, z = 0.4124 * r + 0.3576 * g + 0.1805 * b, 0.2126 * r + 0.7152 * g + 0.0722 * b, 0.0193 * r + 0.1192 * g + 0.9505 * b
    total = max(1e-9, x + y + z)
    return x / total, y / total


def _glowing(kelvin: float) -> tuple[float, float]:
    """Where a glowing body of this temperature lies in the diagram (Kim et al., 1667 to 25000 K)."""
    t = 1000 / kelvin
    x = (-0.2661239 * t**3 - 0.2343589 * t**2 + 0.8776956 * t + 0.179910) if kelvin <= 4000 else (-3.0258469 * t**3 + 2.1070379 * t**2 + 0.2226347 * t + 0.24039)
    if kelvin <= 2222:
        return x, -1.1063814 * x**3 - 1.34811020 * x**2 + 2.18555832 * x - 0.20219683
    if kelvin <= 4000:
        return x, -0.9549476 * x**3 - 1.37418593 * x**2 + 2.09137015 * x - 0.16748867
    return x, 3.0817580 * x**3 - 5.87338670 * x**2 + 3.75112997 * x - 0.37001483


def colour_of(share: Level, attributes: dict[str, Any]) -> tuple[tuple[float, float], dict[str, Any]]:
    """A colour (linear light, any brightness) as a lamp with these attributes takes it, and where it lies in the diagram.

    A lamp with whites of its own gets white as a colour temperature: its white LEDs are brighter and show colours better than red, green and blue."""
    modes = set(attributes.get("supported_color_modes") or [])
    x, y = _xy(share)
    if "color_temp" in modes:
        low, high = attributes.get("min_color_temp_kelvin") or 2000, attributes.get("max_color_temp_kelvin") or 6500
        kelvin = color_util.color_xy_to_temperature(x, y) if y > 0.2 else high
        white = 1700 <= kelvin <= 15000 and math.dist((x, y), _glowing(kelvin)) < WHITE
        if white or not modes & COLOURS:
            kelvin = kelvin if white else high if share[2] > share[0] else low
            return (x, y), {"color_temp_kelvin": round(min(high, max(low, kelvin)))}
    if "xy" in modes:
        return (x, y), {"xy_color": [round(x, 4), round(y, 4)]}
    if modes & COLOURS:
        top = max(*share, 1e-9)
        rgb = [_for_screens(value / top) for value in share]
        if modes & {"rgb", "rgbw", "rgbww"}:
            return (x, y), {"rgb_color": rgb}
        return (x, y), {"hs_color": list(color_util.color_RGB_to_hs(*rgb))}
    return (x, y), {}


def _for_screens(share: float) -> int:
    """Linear light as a byte of an sRGB colour, which is what Home Assistant's rgb_color means."""
    return round(255 * (12.92 * share if share <= 0.0031308 else 1.055 * share ** (1 / 2.4) - 0.055))


# ------------------------------------------------------------------ the network
class Airtime:
    """What all lamps together have sent through the Zigbee network in the last second. Beats come on all lamps at once, so three messages at the same
    moment are fine, but over a second the network must keep up."""

    def __init__(self, time: TimeSource, per_s: float) -> None:
        self.time, self.per_s = time, per_s
        self._sent: deque[tuple[float, int]] = deque()

    def wait(self, messages: int, keep: int = 0) -> float:
        """Seconds until so many messages fit, while `keep` more would still fit for somebody else."""
        now = self.time.now()
        while self._sent and self._sent[0][0] <= now - 1.0 + 1e-9:
            self._sent.popleft()
        over = sum(count for _, count in self._sent) + min(messages + keep, self.per_s) - self.per_s
        for at, count in self._sent:
            if over <= 0:
                break
            over -= count
            if over <= 0:
                return at + 1.0 - now
        return 0.0

    def use(self, messages: int) -> None:
        self._sent.append((self.time.now(), messages))


# ------------------------------------------------------------------ one lamp
class Bulb:
    """One lamp from `begin` until `give_back`, over as many songs as follow each other. Once somebody has taken it, it can begin again only after
    `free`."""

    def __init__(self, room: RoomLamps, lamp: dict[str, Any]) -> None:
        self.room, self.lamp = room, lamp
        self.hass: HomeAssistant = room.hass
        self.time = room.time
        self.entity_id: str = lamp["light"]
        self.state, self.problem = IDLE, ""
        self.commands = 0
        self.context = Context()  # of all its commands
        self.wake = asyncio.Event()
        self.again: float | None = JOIN_S  # the lamp has to find its place in the song, and may take so many seconds for it
        self._steps: list[Step] = []
        self._times: list[float] = []
        self._planned = -1  # the room's `version` that the steps are for
        self._next = 0
        self._glide_at = -1e9  # when the next glide of a live light is due
        self._bar: float | None = None  # the last bar that the lamp jumped on
        self._rest: Step | None = None  # what is left of a glide that the lamp joined in its middle
        self._asked: tuple[str, int] | None = None  # the last command: on or off, and how bright
        self._colour: tuple[float, float] | None = None
        self._sent_at = -1e9
        self._switched_by = -1e9  # when the lamp is on or off as a command last asked: at once, or at the end of its glide
        self._failed = 0
        self._snapshot: LightSnapshot | None = None
        self._before: State | None = None  # the same as a state, for after a stream
        self.stays_dark = False  # at the end, it goes off instead (ambience.py)
        self._task: asyncio.Task | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._others: deque[str] = deque(maxlen=50)  # contexts of other people's light actions
        self._slow = False  # the fast stream has failed in this song
        self._shown: Level | None = None  # what the stream gave last
        self._from: tuple[Level, float, float] | None = None  # a level to come from, since when, and in how many seconds
        self._strike: Level | None = None  # how bright the flash on this bar is
        self._fast: HueStream | None = None  # the one that it played through
        self.ordinary = False  # somebody has it on as normal light, and until it is switched off it takes part in nothing
        self.taken_at = 0.0  # when somebody switched it on or off
        self._unsub_off: CALLBACK_TYPE | None = None

    # ---------------------------------------------------------------- begin and give back
    def begin(self) -> None:
        """Join the song."""
        if self._task is None and self.state not in (TAKEN, FAILED):
            self.again, self._asked, self._colour = JOIN_S, None, None
            self._slow, self._shown, self._from = False, None, None
            self._task = self.hass.async_create_background_task(self._live(), name=f"curtain_studio lamp {self.entity_id}")

    async def give_back(self) -> None:
        """The lamp returns to what it was before, unless somebody else has it. Safe to call more than once."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._unwatch()
        fast, self._fast = self._fast, None
        if fast is not None and self.state != TAKEN:
            await fast.quiet()
        snapshot, self._snapshot = self._snapshot, None
        if snapshot is None:
            return
        try:
            if self.state == TAKEN:
                await snapshot.forget()
            elif self.stays_dark:
                await snapshot.forget()
                await self.hass.services.async_call("light", "turn_off", {"entity_id": self.entity_id}, blocking=True, context=self.context)
                self._given_back()[self.entity_id] = self.time.now()
                self._tell(IDLE)
            else:
                await snapshot.restore()
                if fast is not None and self._before is not None:
                    await show(self.hass, self._before, self.context)
                self._given_back()[self.entity_id] = self.time.now()
                if self.state != FAILED:
                    self._tell(IDLE)
        except (HomeAssistantError, vol.Invalid) as err:
            self._tell(NOT_REACHED, f"This lamp did not return to its earlier state after the song: {err}")

    async def free(self) -> None:
        """A new song: a lamp that somebody switched off in the one before may play again. What he made of it is the state that it returns to. One that
        he uses as normal light stays his until he switches it off."""
        if self.state in (TAKEN, FAILED) and not self.ordinary:
            self.forget()
            await self.give_back()
            self._tell(IDLE)

    async def rejoin(self) -> None:
        """He is done with it as normal light: it goes off for Home Assistant and plays along again at once."""
        self.ordinary = False
        try:
            await self.hass.services.async_call("light", "turn_off", {"entity_id": self.entity_id}, blocking=True, context=self.context)
        except (HomeAssistantError, vol.Invalid) as err:
            _LOGGER.warning("%s could not be switched off before it plays along again: %s", self.entity_id, err)
        until = self.time.now() + OFF_S  # what it is then is the state that it returns to
        while (state := self.hass.states.get(self.entity_id)) is not None and state.state == STATE_ON and self.time.now() < until:
            await self.time.sleep(0.05)
        if self.state == TAKEN and not self.ordinary:
            await self.free()
            self.room.wake.set()

    def forget(self) -> None:
        """This lamp plays here no more."""
        self.ordinary = False
        if self._unsub_off is not None:
            self._unsub_off()
            self._unsub_off = None

    def _given_back(self) -> dict[str, float]:
        """When each lamp was given back the last time, also by the song before."""
        return self.hass.data.setdefault(DOMAIN, {}).setdefault("lamps_given_back", {})

    def _tell(self, state: str, problem: str = "") -> None:
        if (state, problem) == (self.state, self.problem):
            return
        self.state, self.problem = state, problem
        if problem:
            _LOGGER.warning("%s: %s", self.entity_id, problem)
        self.room.changed()

    # ---------------------------------------------------------------- the song
    async def _live(self) -> None:
        try:
            if not await self._get_ready():
                return
            while self.state != TAKEN:
                if not self._slow and (fast := self.room.fast(self.entity_id)) is not None:
                    await self._go_fast(*fast)
                else:
                    await self._go_on()
        except Exception as err:  # noqa: BLE001 - a mistake with one lamp must not stay unseen, and the others go on
            _LOGGER.exception("%s: the lamp stopped playing", self.entity_id)
            self._tell(FAILED, f"This lamp stopped playing along: {err}")

    async def _go_fast(self, stream: HueStream, lamp: str) -> None:
        """Play through the bridge's stream until the lamp is taken or the stream fails."""
        self._fast = stream
        stream.join(lamp, self._draw)
        try:
            await self.time.wait([stream.settled], None)
            while stream.works and self.state != TAKEN:
                await self._sleep(None)
        finally:
            await stream.leave(lamp, taken=self.state == TAKEN)
        self._slow, self.again = True, JOIN_S

    def _draw(self) -> Level | None:
        """The lamp's level for the next packet. None: leave it alone."""
        if self.state == TAKEN:
            return None
        if not self.room.plays:
            return self._shown
        now, at = self.time.now(), self.room.place(self.offset + AHEAD_S)
        to = self._struck(self.room.file, at) if isinstance(self.room.file, LiveLight) else self._level_at(at)
        if self.again is not None:
            self._from, self.again = (self._shown or to, now, self.again), None
        if self._from is not None:
            start, since, seconds = self._from
            share = min(1.0, (now - since) / max(EPS, seconds))
            to = (start[0] + (to[0] - start[0]) * share, start[1] + (to[1] - start[1]) * share, start[2] + (to[2] - start[2]) * share)
            self._from = None if share >= 1 else self._from
        self._shown = to
        self.commands += 1
        return to

    def _struck(self, live: LiveLight, at: float) -> Level:
        """In a dark party, a live light only flashes on the first beat of each bar (`_go_live`)."""
        if not live.strikes(self.room.mode.id):
            return self._level_at(at)
        bar = live.next_bar(at - STRIKE_S)
        if bar is None or bar > at:
            return 0.0, 0.0, 0.0
        if bar != self._bar or self._strike is None:
            self._bar, self._strike = bar, self._level_at(at)
        r, g, b = self._strike
        left = 1 - (at - bar) / STRIKE_S
        return r * left, g * left, b * left

    async def _get_ready(self) -> bool:
        while (state := self.hass.states.get(self.entity_id)) is not None and state.state == STATE_UNAVAILABLE:
            self._tell(NOT_REACHED, "This lamp is unavailable in Home Assistant.")
            await self._sleep(TRY_AGAIN_S)
        if why := self._cannot(state):
            self._tell(FAILED, why)
            return False
        await self.time.sleep(self._given_back().get(self.entity_id, -1e9) + SETTLE_S - self.time.now())
        self._before = self.hass.states.get(self.entity_id)
        self._snapshot = LightSnapshot(self.hass, f"curtain_studio_lamp_{self.context.id.lower()}", [self.entity_id], context=self.context)
        try:
            await self._snapshot.take()
        except (HomeAssistantError, vol.Invalid) as err:
            self._tell(FAILED, f"This lamp stays as it is because its state could not be saved: {err}")
            return False
        self._watch()
        self._tell(PLAYING)
        return True

    def _cannot(self, state: State | None) -> str:
        if state is None:
            return "This lamp does not exist in Home Assistant. It may have been renamed or removed."
        if curtain := curtain_lights(self.hass).get(self.entity_id):
            return f"This lamp is the light of the curtain {curtain.title}, which shows its own pictures."
        if not set(state.attributes.get("supported_color_modes") or []) - {"onoff"}:
            return "This lamp cannot be dimmed."
        return ""

    @property
    def offset(self) -> float:
        return self.lamp["offset_ms"] / 1000

    @property
    def gap(self) -> float:
        return 1 / self.lamp["budget"]

    @property
    def _light(self) -> Light | None:
        return self.room.light(self.lamp)

    async def _plan(self) -> None:
        """The commands for the whole song. If other light comes meanwhile, `_go_on` sees it by the version."""
        room, mode, version = self.room, self.room.mode, self.room.version
        lamp_light, most, gap = self._light, room.brightest(self.lamp), self.gap * room.rate
        beats, bars, flashes = room.beats, room.bars, room.flashes / room.rate

        def work() -> list[Step]:
            return plan(levels(mode, lamp_light, most), mode.fps, top=level(most), gap=gap, beats=beats, bars=bars, flashes=flashes)

        steps = await self.time.work(work)
        self._steps, self._times, self._planned = steps, [step.t for step in steps], version
        self.again = max(self.again or 0.0, JOIN_S)

    def _level_at(self, t: float) -> Level:
        if self._light is None:
            return 0.0, 0.0, 0.0
        out: list[float] = []
        self.room.mode.shares(t, out, self._light)
        most = self.room.brightest(self.lamp)
        r, g, b = mean(out)
        return level(r * most), level(g * most), level(b * most)

    async def _go_on(self) -> None:
        """Do the next thing, or sleep until it is due."""
        if not self.room.plays:
            await self._sleep(None)
            return
        if self._gone():
            await self._sleep(TRY_AGAIN_S)
            return
        if isinstance(self.room.file, LiveLight):
            await self._go_live(self.room.file)
            return
        if self._planned != self.room.version:
            await self._plan()
            return
        at, rate, gap = self.room.place(self.offset), self.room.rate, self.gap * self.room.rate
        rested = self._sent_at + self.gap - self.time.now()  # until the lamp takes another command
        if self.again is not None:
            if rested > EPS:
                await self._sleep(rested)
                return
            into, self.again = self.again * rate, None
            first, self._rest = joined(self._steps, self._level_at(at + into), at, gap, into)
            self._next = bisect.bisect_right(self._times, at + EPS)
            await self._send(first, at, self._until())
            return
        step = self._after()
        if step is None:
            await self._sleep(None)
            return
        if step.t > at + EPS:
            await self._sleep(self.room.due(step.t, self.offset) - self.time.now())
            return
        until = self._until(1)
        if until <= at + EPS:
            self._advance()  # the next one is due as well
            return
        if step.jump or step.seconds < APART_S:  # its brightness has to be there in time, and its colour comes with it if the network has room
            wait = max(rested, self.room.air.wait(1))
        else:
            wait = max(rested, self.room.air.wait(1 if self._colour_for(step) is None else 2, self.room.bulb_count))
        late = (at - step.t) / rate + max(0.0, wait)
        if step.jump and until - step.t < 2 * gap and late > STALE_S:
            self._advance()  # a flash that comes too late is worse than none
            return
        if wait > EPS:
            await self._sleep(wait)
            return
        self._advance()
        await self._send(step, at, until)

    async def _go_live(self, live: LiveLight) -> None:
        """Glide to the light of this moment, jump there on the first beat of a bar, or sleep until one of these is due."""
        room, now, calm = self.room, self.time.now(), self.room.mode.id == CALM
        at, rested = room.place(self.offset), self._sent_at + self.gap - now
        if self.again is not None:
            if rested > EPS:
                await self._sleep(rested)
                return
            into, self.again, self._bar = max(self.again, CALM_GLIDE_S if calm else 0.0), None, None
            self._glide_at = now + into
            await self._send(Step(at, into, self._level_at(at)), at, self._dark_until(at))
            return
        bar = None if calm else live.next_bar(at - STALE_S)
        if bar is not None and bar == self._bar:
            bar = live.next_bar(bar + EPS)
        if bar is not None and bar <= at + EPS:
            self._bar = bar
            if rested <= EPS and room.air.wait(1) <= EPS:  # else the lamp glides through this bar
                self._glide_at = now + self.gap
                await self._send(Step(at, 0.0, self._level_at(at), True), at, self._dark_until(at))
            return
        if bar is not None and live.strikes(room.mode.id):  # a flash on the first beat of the bar, and nothing until the next one
            if (wait := max(self._glide_at - now, rested)) <= EPS:
                if self._asked is not None and self._asked[0] == "turn_off":
                    await self._sleep(room.due(bar, self.offset) - now)
                    return
                if (wait := room.air.wait(1)) <= EPS:
                    await self._send(Step(at, 0.0, (0.0, 0.0, 0.0), True), at, math.inf)
                    return
            await self._sleep(wait)
            return
        until_bar = math.inf if bar is None else room.due(bar, self.offset) - now
        wait = max(self._glide_at - now, rested)
        if wait <= EPS:
            wait = room.air.wait(2, room.bulb_count)
        if wait > EPS or until_bar < self.gap:  # a glide right before the bar would take its place
            await self._sleep(min(wait if wait > EPS else math.inf, until_bar))
            return
        seconds = CALM_GLIDE_S if calm else GLIDE_S
        self._glide_at = now + seconds
        await self._send(Step(at, seconds, self._level_at(at)), at, self._dark_until(at))

    def _dark_until(self, at: float) -> float:
        """Nobody knows how long a live light stays dark. The lamp is switched off if it still is at the next glide."""
        return math.inf if self._asked is not None and self._asked[1] <= 1 else at

    def _until(self, more: int = 0) -> float:
        """When the next step comes, or one behind it."""
        step = self._after(more)
        return math.inf if step is None else step.t

    def _after(self, more: int = 0) -> Step | None:
        """The next step, or one behind it. The rest of a joined glide comes first, unless the plan has gone on by then."""
        i = self._next
        if self._rest is not None and (i >= len(self._steps) or self._rest.t < self._steps[i].t - self.gap * self.room.rate):
            if more == 0:
                return self._rest
            more -= 1
        return self._steps[i + more] if i + more < len(self._steps) else None

    def _advance(self) -> None:
        if self._after() is not self._rest:
            self._next += 1
        self._rest = None

    async def _sleep(self, seconds: float | None) -> None:
        await self.time.wait([self.wake], seconds)
        self.wake.clear()

    # ---------------------------------------------------------------- commands
    def _colour_for(self, step: Step) -> tuple[tuple[float, float], dict[str, Any]] | None:
        """The colour that a step needs, or None if the lamp has it already."""
        if max(step.to) < DARK:
            return None
        state = self.hass.states.get(self.entity_id)
        place, data = colour_of((light(step.to[0]), light(step.to[1]), light(step.to[2])), dict(state.attributes) if state else {})
        if not data or (self._colour is not None and math.dist(place, self._colour) < SAME_COLOUR):
            return None
        return place, data

    async def _send(self, step: Step, at: float, until: float) -> None:
        """Tell the lamp to be at the step's light when the step ends. `until`: when the next one comes."""
        top, colour = max(step.to), self._colour_for(step)
        data: dict[str, Any] = {}
        if top < DARK and (self.room.mode.id == PARTY or until - at >= OFF_S * self.room.rate):  # in party, its lowest brightness is a glow (docs/adr/040)
            asked = ("turn_off", 0)
        else:
            asked = ("turn_on", max(1, round(255 * min(1.0, top))))
            data["brightness"] = asked[1]
            if colour is not None and (self._asked is None or self.room.air.wait(2, self.room.bulb_count) <= EPS):
                data.update(colour[1])
            else:
                colour = None
        if asked == self._asked and colour is None:
            return
        state = self.hass.states.get(self.entity_id)
        if state is not None and int(state.attributes.get("supported_features") or 0) & CAN_GLIDE:
            data["transition"] = round(max(0.0, step.end - at) / self.room.rate, 1)
        now = self.time.now()
        if self._asked is None or self._asked[0] != asked[0]:
            self._switched_by = now + (data.get("transition", 0.0) if asked[0] == "turn_off" else 0.0)
        self._asked, self._sent_at = asked, now
        if colour is not None:
            self._colour = colour[0]
        self.room.air.use(1 if colour is None else 2)
        self.commands += 1
        try:
            await self.hass.services.async_call("light", asked[0], {"entity_id": self.entity_id, **data}, blocking=True, context=self.context)
        except (HomeAssistantError, vol.Invalid) as err:
            await self._did_not_take(err)
        else:
            if self.state == NOT_REACHED:  # and not when somebody took the lamp meanwhile
                self._tell(PLAYING)
            self._failed = 0

    async def _did_not_take(self, err: Exception) -> None:
        if self.state == TAKEN:
            return  # somebody took the lamp while the command was on its way
        self._failed += 1
        self._asked = self._colour = None  # nobody knows what the lamp shows now
        if self._failed >= FAILURES:
            self._tell(NOT_REACHED, f"This lamp does not accept commands: {err}")
            await self._sleep(TRY_AGAIN_S)
            self.again = JOIN_S
        else:
            _LOGGER.debug("%s did not take a command: %s", self.entity_id, err)

    def _gone(self) -> bool:
        """Whether the lamp is away. When it comes back, it finds its place in the song again."""
        state = self.hass.states.get(self.entity_id)
        if state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            if self.state == NOT_REACHED and self._failed < FAILURES:
                self._tell(PLAYING)
            return False
        self._tell(NOT_REACHED, "This lamp is unavailable in Home Assistant.")
        self.again, self._asked, self._colour = JOIN_S, None, None
        return True

    # ---------------------------------------------------------------- whose lamp it is
    def _watch(self) -> None:
        self._unsubs = [
            async_track_state_change_event(self.hass, [self.entity_id], self._reported),
            self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._somebody_calls),
        ]

    def _unwatch(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    @callback
    def _somebody_calls(self, event: Event) -> None:
        if event.context.id == self.context.id or event.data.get("domain") not in ("light", "homeassistant"):
            return
        if event.data.get("service") not in ("turn_on", "turn_off", "toggle"):
            return
        if event.context.id not in self._others:
            self._others.append(event.context.id)  # an action for a whole area does not name the lamp, but its state will have this context
        named = (event.data.get("service_data") or {}).get("entity_id") or []
        named = [name.strip() for name in named.split(",")] if isinstance(named, str) else named
        if "all" in named or self.entity_id in named or any(self._is_in(group) for group in named):
            now = self.hass.states.get(self.entity_id)
            service = event.data["service"]
            self.take(ordinary=service == "turn_on" or (service == "toggle" and (now is None or now.state != STATE_ON)))

    def _is_in(self, group: str) -> bool:
        state = self.hass.states.get(group)
        return state is not None and self.entity_id in (state.attributes.get("entity_id") or [])

    @callback
    def _reported(self, event: Event[EventStateChangedData]) -> None:
        state = event.data["new_state"]
        if state is None or state.state not in (STATE_ON, STATE_OFF):
            self.wake.set()  # _gone tells it
            return
        old = event.data["old_state"]
        if old is not None and old.state not in (STATE_ON, STATE_OFF):
            self.wake.set()  # it is back, and how it comes back is nobody's choice
            return
        lit = state.state == STATE_ON
        if event.context.id in self._others:
            self.take(ordinary=lit)
            return
        if self._fast is not None and self._fast.works:
            return  # the bridge reports what the stream does, and Home Assistant takes that for the result of somebody's last action before it
        if event.context.id != self.context.id and (event.context.user_id or event.context.parent_id):
            self.take(ordinary=lit)
            return
        if self._asked is None or lit == (self._asked[0] == "turn_on"):
            return
        if self.time.now() - self._switched_by > ECHO_S:
            self.take(ordinary=lit)

    @callback
    def take(self, *, ordinary: bool) -> None:
        """Somebody uses the lamp: it gets no more commands and is not put back afterwards. `ordinary`: he wants it on as normal light, so it stays his
        until he switches it off. If he switched it off, it plays again with the next song."""
        self._unwatch()
        self.ordinary, self.taken_at = ordinary, self.room.time.now()
        if self._unsub_off is None:
            self._unsub_off = async_track_state_change_event(self.hass, [self.entity_id], self._used)
        self._tell(TAKEN)
        self.wake.set()

    @callback
    def _used(self, event: Event[EventStateChangedData]) -> None:
        """What somebody does with a lamp that is his."""
        old, new = event.data["old_state"], event.data["new_state"]
        if self.state != TAKEN or old is None or new is None or {old.state, new.state} != {STATE_ON, STATE_OFF}:
            return
        if new.state == STATE_ON:
            self.ordinary = True
        elif self.ordinary:
            self.ordinary = False
            self.hass.async_create_background_task(self._come_back(), name=f"curtain_studio lamp {self.entity_id} back", eager_start=False)

    async def _come_back(self) -> None:
        """Play along again, unless he has switched off the whole room."""
        await self.time.sleep(TOGETHER_S)
        if self.state == TAKEN and not self.ordinary and self.room.others_play(self):
            await self.free()
            self.room.wake.set()
