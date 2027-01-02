"""Ambience: light for the whole living room without music, in one of several moods (docs/adr/050).

The owner on 2027-01-02: "make me mood lighting that I can switch on without music". He chooses a mood, and the curtain, the strips and the lamps show it
together until he switches it off.

- **Who has the lights.** The ambience comes last: music and the television take the lights from it without asking (background.py), and it goes on after
  them. Its text says what it waits for.
- **The lamps join in,** also those that are on as normal light: whoever chooses a mood wants the room in it. At the end, they get back what they showed
  before. One that somebody switches on during a mood is normal light and stays his, as during a song (docs/adr/045).
- **Dusk ends in the dark,** after half an hour: everything goes off, and lamps that were on before stay off, because people are asleep by then.
- **Dawn stays bright** after its half hour, until somebody switches it off: whoever wakes up by it needs the light.
- **A restart** of Home Assistant does not end a mood. It goes on, and Dusk and Dawn go on where they would be by now.

`ambience_light.py` reads the moods and makes the light from them.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .ambience_light import AmbienceLight, Mood, heads, on_curtain, read
from .background import LOOK_S, Background, BackgroundShow, Paint
from .const import DOMAIN
from .lighting import AMBIENCE, Lighting, of_all
from .lamps import MIDDLE

if TYPE_CHECKING:
    from .autoshow import AutoShows
    from .runner import ShowManager
    from .scheduler import Scheduler

_LOGGER = logging.getLogger(__name__)

STORE_KEY = f"{DOMAIN}.ambience"
STORE_VERSION = 1
ITEM = "Ambience: "  # what the curtain says that it shows, before the mood's name

OFF, PLAYING, WAITING = "off", "playing", "waiting"


class Ambience(Background):
    """The chosen mood, and the light while nothing else has the room."""

    trigger = AMBIENCE
    title = "Ambience"

    def __init__(self, hass: HomeAssistant, manager: ShowManager, lighting: Lighting, scheduler: Scheduler | None = None, auto_shows: AutoShows | None = None) -> None:
        super().__init__(hass, manager, lighting, scheduler, auto_shows)
        self.moods: list[dict[str, Any]] = []  # all there are: id, name, about, colours, minutes
        self.chosen: str | None = None
        self.brightness = MIDDLE  # as designed
        self.levels = of_all(self.brightness)
        self.state, self._waits_for = OFF, ""
        self.select_of: str | None = None  # the config entry that has the mood as an entity (select.py)
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self._began = 0.0  # when the mood was chosen, in seconds since 1970: it counts through restarts
        self._mood: Mood | None = None
        self._since = 0.0  # the same in the time of the room
        self._closed = False  # Home Assistant is going down

    # ---------------------------------------------------------------- the settings
    async def async_load(self) -> None:
        self.moods = await self.hass.async_add_executor_job(heads)
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        kept = stored.get("brightness")
        if isinstance(kept, int) and not isinstance(kept, bool) and 0 <= kept <= 100:
            self._set_brightness(kept)
        if stored.get("mood") in self.names:
            self.chosen, self._began = stored["mood"], float(stored.get("began") or dt_util.utcnow().timestamp())

    async def _save(self) -> None:
        await self._store.async_save({"mood": self.chosen, "began": self._began, "brightness": self.brightness})

    def _set_brightness(self, brightness: int) -> None:
        self.brightness = brightness
        self.levels.update(of_all(brightness))

    @property
    def names(self) -> dict[str, str]:
        return {mood["id"]: mood["name"] for mood in self.moods}

    @property
    def waits(self) -> bool:
        """Whether it takes the lights as soon as they are free."""
        return self.chosen is not None and not self._closed

    async def start(self) -> None:
        """Once Home Assistant has started: the lamps and curtains are there."""
        if self.chosen is not None:
            self._follow()

    async def choose(self, mood: str | None) -> None:
        """Show this mood from now on, or nothing. Raises ValueError for one that does not exist. Choosing it once more begins Dusk or Dawn anew, and gets the
        curtain back if it shows something else."""
        if mood is not None and mood not in self.names:
            raise ValueError(f"There is no mood {mood}. Choose one of {', '.join(self.names)}.")
        if mood is not None and mood == self.chosen and not self._taken and not self._ends():
            return
        self.chosen, self._began = mood, dt_util.utcnow().timestamp()
        await self._save()
        if mood is None:
            await self._stop_following()
            self.state, self._mood = OFF, None
        else:
            self._follow()
            self._wake()
        self._tell()

    def _ends(self) -> bool:
        """Whether the chosen mood takes its time from a beginning to an end."""
        return any(mood["id"] == self.chosen and mood["minutes"] is not None for mood in self.moods)

    async def set_brightness(self, brightness: float) -> None:
        """How bright all moods are, from 0 to 100. At 50 they are as designed. Raises ValueError."""
        if isinstance(brightness, bool) or not isinstance(brightness, (int, float)) or not 0 <= brightness <= 100:
            raise ValueError("Brightness is a number from 0 to 100.")
        self._set_brightness(round(brightness))
        if self.show is not None and self.lighting.runner is self.show:
            self.lighting.room.brightness_changed()
        await self._save()
        self._wake()
        self._tell()

    async def shutdown(self) -> None:
        """Give all lights back. Safe to call more than once. What was chosen stays chosen."""
        self._closed = True
        await self._stop_following()

    # ---------------------------------------------------------------- what pages show
    def status(self) -> dict[str, Any]:
        return {"mood": self.chosen, "moods": self.moods, "brightness": self.brightness, "state": self.state, "text": self._says()}

    def _says(self) -> str:
        if self.state == WAITING:
            return f"The lights are following the {self._waits_for}. {self.names.get(self.chosen or '', 'The mood')} comes back when it ends."
        if self.state == PLAYING and self._taken:
            return "The curtain is now showing something else that was started in the meantime."
        return ""

    # ---------------------------------------------------------------- when it has the lights
    def _pause_s(self) -> float | None:
        return LOOK_S

    async def _look(self) -> None:
        if self.chosen is None:
            return
        now = self.time.now()
        if self._mood is None or self._mood.id != self.chosen or self._began != self._read_for:
            await self._change(now)
        assert self._mood is not None  # _change raises otherwise
        television = self.lighting.television
        if self._mood.over(now - self._since):
            await self._finish()
        elif (music := self._music(now)) or (television is not None and television.show is not None):
            await self._give_way()
            self.state, self._waits_for = WAITING, "music" if music else "television"
        else:
            if self.show is None:
                await self._take_over()
                self.show = BackgroundShow(AMBIENCE, self.time, self.levels)
                self._light = AmbienceLight(self._mood, self._since, self.lighting.lamps, time=self.time)
            if any(lamp["enabled"] for lamp in self.lighting.lamps) and self._light is not None and (self.lighting.runner is not self.show or self.lighting.room.file is not self._light):
                await self.lighting.follow(self.show, self._light, set())
            await self._keep_curtain(now)
            self.state = PLAYING

    _read_for = -1.0  # what `_began` was when the mood was read

    async def _change(self, now: float) -> None:
        """Another mood, or the same one from its beginning. The lights pass over from one to the other."""
        mood = await self.hass.async_add_executor_job(read, self.chosen)
        self._mood, self._read_for, self._since = mood, self._began, now - max(0.0, dt_util.utcnow().timestamp() - self._began)
        if self.show is not None:
            self._light = AmbienceLight(mood, self._since, self.lighting.lamps, time=self.time)
            self._serial, self._taken, self._tried_at = None, False, -1e9  # the curtain gets a new job, and with it the new mood's name

    async def _finish(self) -> None:
        """The mood has come to its end, and the room is dark. It stays dark."""
        await self._end(dark=True)
        self.chosen, self.state, self._mood = None, OFF, None
        await self._save()

    async def _resting(self) -> bool:
        if self.chosen is not None:
            return False
        self._task = None
        return True

    def _painter(self) -> Paint:
        mood, since = self._mood, self._since
        assert mood is not None
        return lambda now, share: on_curtain(mood, now - since, share)

    def _item(self) -> str:
        return ITEM + self.names.get(self.chosen or "", "")


__all__ = ["Ambience"]
