"""The ticking of the countdown on a speaker (docs/adr/046): one tick with every second of the countdown's clock.

- **It plays all the time, and only the volume says whether anybody hears it.** Music Assistant needs three seconds or more until a speaker plays, and the countdown shows itself for
  20 seconds at a time. So the sound runs from the moment when it is switched on, at volume 0, and gets loud with the countdown.
- **It begins with silence.** A speaker that plays nothing may ignore its volume (a HomePod did on 2026-12-31, and ticked at 76 %). No tick is sent before the speaker reports that it is
  silent. If it never does, the ticks themselves stop and start instead, which comes some seconds late.
- **In time.** The sound is made while it is sent, LEAD_S ahead. The player reports when it began, and each tick is put where the next second falls. What is left is how much later the
  speaker is heard than it reports: the owner moves the ticks by ear (`shift`).
- **Three sounds, each with a volume of its own:** the evening, the last five minutes, the last half minute. After midnight, nothing ticks. Owners can put their own into My media: `curtain-studio-evening.wav`,
  `curtain-studio-minute.wav` and `curtain-studio-last.wav`, 44,100 samples a second with 16 bits, a whole number of seconds long, with a tick at the beginning of each second.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import struct
import sys
import wave
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .clock import MediaClock, TimeSource, Track, in_music_assistant
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

NAME = "curtain-studio-ticks"
URL = f"/{NAME}.wav"
RATE = 44100
LEAD_S = 6.0  # so much sound is on its way: enough for a slow moment of the network
PIECE_S = 0.25
STAGES = ("evening", "minute", "last")
LAST, MINUTE = 30, 300  # the numbers from which the other two sounds tick
VOLUMES = {"evening": 30, "minute": 45, "last": 60}  # from 0 to 100
MAX_SOUND_BYTES = 20_000_000
STARTS_S = 25.0  # so long the player may take until it plays
AGAIN_S = 30.0  # before it is asked once more
QUIET_S = 4.0  # so long the speaker may take to say that it is silent
SILENT = 0.02
FREE_S = 10.0  # after so long without a sound, a speaker with something else on pause is free


# ------------------------------------------------------------------ the sounds
def _strike(out: array, at: float, *partials: tuple[float, float, float], noise: float = 0.0) -> None:
    """A short sound: `partials` are pitch, loudness and how fast each one is gone."""
    dice, first = random.Random(round(at * 1000)), round(at * RATE)
    longest = max(gone for _pitch, _loud, gone in partials)
    for n in range(min(len(out) - first, round(longest * 7 * RATE))):
        t = n / RATE
        value = sum(loud * math.exp(-t / gone) * math.sin(2 * math.pi * pitch * t) for pitch, loud, gone in partials)
        value += noise * math.exp(-t / 0.003) * (2 * dice.random() - 1)
        out[first + n] = max(-32767, min(32767, out[first + n] + int(32767 * value)))


def made(stage: str) -> array:
    """Our own sound for a part of the evening: two seconds, tick and tock."""
    out = array("h", bytes(2 * RATE * 2))
    for second, high in ((0, 1.0), (1, 0.8)):
        if stage == "evening":  # a wrist watch
            for quarter in range(4):
                _strike(out, second + quarter / 4, (3400 * high, 0.10 if quarter % 2 == 0 else 0.05, 0.006), noise=0.10 if quarter % 2 == 0 else 0.05)
        elif stage == "minute":  # a clock on the wall
            _strike(out, second, (1900 * high, 0.30, 0.012), (720 * high, 0.22, 0.03), noise=0.25)
        else:  # and a heart
            _strike(out, second, (1700 * high, 0.30, 0.012), (58, 0.60, 0.11), noise=0.25)
            _strike(out, second + 0.28, (52, 0.40, 0.09))
    return out


def read(path: Path) -> array:
    """An owner's sound as mono. Raises ValueError with what is wrong."""
    if path.stat().st_size > MAX_SOUND_BYTES:
        raise ValueError(f"{path.name} is larger than {MAX_SOUND_BYTES // 1_000_000} MB.")
    try:
        with wave.open(str(path)) as file:
            rate, width, channels, count = file.getframerate(), file.getsampwidth(), file.getnchannels(), file.getnframes()
            if rate != RATE or width != 2 or channels not in (1, 2):
                raise ValueError(f"{path.name} needs {RATE} samples a second with 16 bits, in one or two channels.")
            whole = array("h", file.readframes(count // RATE * RATE))
    except (wave.Error, EOFError) as err:
        raise ValueError(f"{path.name} cannot be read: {err}.") from err
    if not whole:
        raise ValueError(f"{path.name} is shorter than a second.")
    if sys.byteorder == "big":
        whole.byteswap()
    return whole if channels == 1 else array("h", [(a + b) // 2 for a, b in zip(whole[::2], whole[1::2], strict=True)])


def load(folder: Path | None) -> tuple[dict[str, array], list[str]]:
    """The three sounds, the owner's if they are there, and what is wrong with those that cannot be used. For an executor."""
    sounds, wrong = {}, []
    for stage in STAGES:
        path = folder / f"curtain-studio-{stage}.wav" if folder is not None else None
        try:
            sounds[stage] = read(path) if path is not None and path.is_file() else made(stage)
        except (OSError, ValueError) as err:
            wrong.append(str(err))
            sounds[stage] = made(stage)
    return sounds, wrong


def stage_of(number: int) -> str:
    """The sound for the second in which the countdown shows this number."""
    return "last" if number <= LAST else "minute" if number <= MINUTE else "evening"


def head() -> bytes:
    """Of a WAV file that never ends."""
    return b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16) + b"data" + struct.pack("<I", 0xFFFFFFFF - 36)


def is_ours(track: Track | None) -> bool:
    return track is not None and NAME in f"{track.content_id} {track.title}"


# ------------------------------------------------------------------ the speaker
class Ticks:
    """The sound on one speaker. `left_at`: how long it is to midnight at a moment (monotonic seconds). `shows_at`: whether the countdown shows then."""

    def __init__(self, hass: HomeAssistant, time: TimeSource, left_at: Callable[[float], float], shows_at: Callable[[float], bool], changed: Callable[[], None],
                 offset: Callable[[str], float] = lambda _player: 0.0) -> None:
        """`offset`: how much later than it reports a speaker is heard, as its owner has set it for songs."""
        self.hass, self.time, self.left_at, self.shows_at, self.changed, self.offset = hass, time, left_at, shows_at, changed, offset
        self.on, self.player, self.volumes, self.shift = False, None, dict(VOLUMES), 0.0
        self.problem = ""
        self.sounds: dict[str, array] = {}
        self.obeys: bool | None = None  # whether the speaker got silent when it was asked, since it plays this time: then ticks may be sent while nobody should hear them
        self.loud = False  # somebody hears it now
        self._level_asked: float | None = None  # the volume that was set last
        self.busy = False  # the speaker plays something else
        self._other_at = -1e9  # when it did so last
        self._before: float | None = None  # the speaker's volume
        self._clock: MediaClock | None = None
        self._asked_at = -1e9
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None

    def players(self) -> list[dict[str, str]]:
        """The speakers in Music Assistant, without its groups."""
        states = [s for s in self.hass.states.async_all("media_player") if in_music_assistant(s) and s.state not in ("unavailable", "unknown")]
        return [{"id": s.entity_id, "name": s.name} for s in sorted(states, key=lambda s: s.name.casefold())]

    @property
    def plays(self) -> bool:
        return self._clock is not None and self._clock.playing and is_ours(self._clock.track)

    @property
    def running(self) -> bool:
        return self._task is not None

    @property
    def line(self) -> str:
        """For the card: "off", "problem", "busy", "starting", "ready" or "loud"."""
        if not self.on:
            return "off"
        if self.busy:
            return "busy"
        if self.problem:
            return "problem"
        return "starting" if not self.plays else "loud" if self.loud else "ready"

    @callback
    def look(self) -> None:
        """The settings or the countdown have changed."""
        self._wake.set()
        if self.on and self.player and self._task is None:
            self._task = self.hass.async_create_background_task(self._run(), name="curtain_studio ticks", eager_start=False)

    async def stop(self) -> None:
        """End the sound and give the speaker its volume back. Safe to call more than once."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._end()

    async def _call(self, service: str, **data: Any) -> None:
        await self.hass.services.async_call("media_player", service, {"entity_id": self.player, **data}, blocking=True)

    async def _end(self) -> None:
        plays, clock, self._clock = self.plays, self._clock, None
        if clock is not None:
            clock.stop()
        self.obeys, self.loud, self.busy, self._other_at = None, False, False, -1e9
        before, self._before = self._before, None
        if not plays:
            return
        try:
            await self._call("media_stop")
            if before is not None:
                await self._call("volume_set", volume_level=before)
        except HomeAssistantError as err:
            _LOGGER.warning("The ticking did not stop as it should: %s", err)

    async def _run(self) -> None:
        self.sounds, wrong = await self.time.work(load, folder(self.hass))
        if wrong:
            _LOGGER.warning("The countdown uses its own ticks instead: %s", " ".join(wrong))
        while True:
            self._wake.clear()
            try:
                await self._keep()
            except HomeAssistantError as err:
                self._say(f"The speaker does not play the ticking: {err}")
            except Exception as err:  # noqa: BLE001 - the countdown goes on without a sound, and the next look tries again
                _LOGGER.exception("The ticking of the countdown stopped")
                self._say(f"The ticking stopped: {err}")
            await self.time.wait([self._wake], 1.0)

    def _say(self, problem: str) -> None:
        if problem != self.problem:
            self.problem = problem
            self.changed()

    async def _keep(self) -> None:
        """Have the sound on the speaker, and the volume that belongs to this moment."""
        if self._clock is None or self._clock.entity_id != self.player:
            if self._clock is not None:
                self._clock.stop()
            self._clock = MediaClock(self.hass, self.player, self.time)
            self._clock.add_listener(lambda _kind: self._wake.set())
            self._clock.start()
        now = self.time.now()
        if not self.plays:
            self.obeys, self.loud = None, False
            if self._clock.playing:
                self._other_at = now
            busy = now - self._other_at < FREE_S  # something on pause can stay there for hours, so it does not count
            if busy != self.busy:
                self.busy, self.problem = busy, ""
                self.changed()
            if busy:
                return
            if now - self._asked_at > AGAIN_S:
                self._asked_at = now
                await self._start()
            return
        self.busy = False
        self._say("")
        if self.obeys is None:
            self.obeys = await self._be_quiet()
            self._level_asked = 0.0
        left = self.left_at(now)
        loud = self.shows_at(now) and left > 0
        level = self.volumes[stage_of(math.ceil(left))] / 100 if loud or not self.obeys else 0.0
        if level != self._level_asked:
            self._level_asked = level
            await self._call("volume_set", volume_level=level)
        if loud != self.loud:
            self.loud = loud
            self.changed()

    def _level(self) -> float | None:
        state = self.hass.states.get(self.player)
        return state.attributes.get("volume_level") if state is not None else None

    async def _start(self) -> None:
        if self._before is None:
            self._before = self._level()
        try:
            address = get_url(self.hass, prefer_external=False, allow_cloud=False) + URL
        except NoURLAvailableError as err:
            raise HomeAssistantError("Home Assistant has no URL that Music Assistant can reach. Set one under Settings → System → Network.") from err
        await self._call("play_media", media_content_id=address, media_content_type="music")
        self.changed()

    async def _be_quiet(self) -> bool:
        """Set the volume to 0 and wait until the speaker says so."""
        await self._call("volume_set", volume_level=0.0)
        until = self.time.now() + QUIET_S
        while self.time.now() < until:
            if (level := self._level()) is not None and level <= SILENT:
                return True
            await self.time.sleep(0.2)
        _LOGGER.warning("%s does not get silent, so the ticks themselves stop and start with the countdown", self.player)
        return False

    # -------------------------------------------------------------- the sound itself
    def heard_at(self, sample: int) -> float | None:
        """When a sample of the stream is heard (monotonic seconds). None: the player has not said when it began."""
        if not self.plays:
            return None
        return self._clock.zero + self.offset(self.player) + self.shift + sample / RATE

    def piece(self, sample: int) -> bytes:
        """What comes at this sample: the rest of the second before, or a second with its tick at the beginning."""
        silence = bytes(2 * round(PIECE_S * RATE))
        at = self.heard_at(sample)
        if at is None or self.obeys is None or not self.sounds:
            return silence
        left = self.left_at(at)
        number = math.floor(left + 0.02)  # the second that begins now, or 20 ms ago
        wait = left - number
        if wait > 0.02:
            return bytes(2 * min(round(wait * RATE), RATE))
        length = max(RATE // 2, min(RATE * 3 // 2, round((left - (number - 1)) * RATE)))
        if number <= 0 or not (self.obeys or self.shows_at(at + 0.5)):
            return bytes(2 * length)
        sound = self.sounds[stage_of(number)]
        first = -number % (len(sound) // RATE) * RATE
        out = sound[first : first + min(length, RATE)]
        if sys.byteorder == "big":
            out.byteswap()
        return out.tobytes() + bytes(2 * max(0, length - RATE))


def folder(hass: HomeAssistant) -> Path | None:
    """Where the owner's sounds are: My media."""
    media = hass.config.media_dirs.get("local")
    return Path(media) if media else None


class TicksView(HomeAssistantView):
    """Serves this one sound, and nothing else, without a login: Music Assistant has no Home Assistant token."""

    url = URL
    name = "curtain_studio:ticks"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        countdown = request.app[KEY_HASS].data.get(DOMAIN, {}).get("countdown")
        if countdown is None or not countdown.ticks.on:
            raise web.HTTPNotFound
        ticks = countdown.ticks
        response = web.StreamResponse(headers={"Content-Type": "audio/wav", "Cache-Control": "no-store", "Accept-Ranges": "none"})
        await response.prepare(request)
        await response.write(head())
        began, sample = ticks.time.now(), 0
        while ticks.on:
            piece = ticks.piece(sample)
            await response.write(piece)
            sample += len(piece) // 2
            ahead = sample / RATE - (ticks.time.now() - began)
            if ahead > LEAD_S:
                await ticks.time.sleep(ahead - LEAD_S)
        return response


__all__ = ["Ticks", "TicksView"]
