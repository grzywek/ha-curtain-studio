"""One lighting mode for all light of the home, and the lamps of the room that play next to the curtain (docs/adr/033).

The owner on 2026-12-29: the curtain, the strips and the lamps are one light system, and he switches it while people are there. So there is one setting:

- **calm**: in the background, for people who sit and talk: slow, soft, and nothing goes dark suddenly;
- **normal**: the choreography as it is, and the picture flows out of the curtain into the room;
- **party**: everything the lamps can do. The room may flash, so the first time needs a confirmation.

More settings belong to each mode, and it remembers its own (docs/adr/034): a brightness each for the **curtain**, the LED **strips** and the **lamps**
in Home Assistant, so that one can be dim while the others are bright. In normal and party also **Darkness**, how much of a song the room is dark, and in
calm **White**, how much white is in the lamps' colours.

The mode reaches everything that plays: the curtains (`runner.CurtainWorker`, `moods.py`), the lamps (`room_lamps.py`) and every kind of show. A change takes
effect in the middle of a song.

`Lighting` keeps the setting and the lamps, and owns the one `RoomLamps`. A show tells it when a song begins, jumps and ends.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, TypeGuard

import voluptuous as vol
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.storage import Store

from . import darkness
from . import lamps as lamp_settings
from .choreography import LIT, SIGNAL_CHOREOGRAPHY, ChoreographyError
from .clock import REAL_TIME, TimeSource
from .color import frame_light
from .const import DOMAIN
from .elsewhere import Elsewhere
from .elsewhere import check as check_elsewhere
from .hue import Bridges
from .lamps import IDLE, MIDDLE, PLAYING, lift
from .lights_file import CALM, MODES, NORMAL, PARTY, SIGNAL_LIGHTING
from .struck import FROM as AS_DESIGNED
from .live_light import LiveLight
from .moods import Setting
from .party import Run, run_of
from .room_lamps import RoomLamps

if TYPE_CHECKING:
    from .choreography import Choreographies
    from .countdown import Midnight
    from .lights_file import LightsFile
    from .runner import CurtainWorker, ShowRunner
    from .ambience import Ambience
    from .background import BackgroundShow
    from .tv import Television

_LOGGER = logging.getLogger(__name__)

STORE_KEY = f"{DOMAIN}.lighting"
STORE_VERSION = 1

PARTY_WARNING = (
    "In Party mode, lights across the whole room can briefly flash up to 10 times a second. This can trigger seizures in people with photosensitive "
    "epilepsy. Make sure that nobody in the room has this condition."
)
LIGHTS = {"curtain": 100, "strips": MIDDLE, "lamps": MIDDLE}  # the kinds of light with a brightness of their own
LEVELS = {CALM: {**LIGHTS, "white": 0}, **{mode: {**LIGHTS, "darkness": dark} for mode, dark in darkness.DEFAULT.items()}}
CURTAIN_DIMS, CURTAIN_LEAST = 1.5, 0.03  # its light has few steps close to dark, so it does not go as low as the lamps
SETTINGS = ("brightness", *LIGHTS, "darkness", "white")  # what `set_levels` takes
TELEVISION = "television"  # the trigger of what tv.py gives the lamps in place of a show
AMBIENCE = "ambience"  # and of what ambience.py gives them
COUNTDOWN = "countdown"  # and of what countdown.py gives them at midnight
CONFIRM_PARTY = 'The mode stays as it is for now. To confirm, choose Party once in Curtain Studio, or call the action "Set lighting mode" with "I have read the warning" switched on.'


def curtain_share(brightness: float) -> float:
    """The share of its light that a curtain gives at a brightness from 0 to 100."""
    return max(CURTAIN_LEAST, min(1.0, brightness / 100) ** CURTAIN_DIMS)


def of_all(brightness: float) -> dict[str, int]:
    """One brightness for the curtain, the strips and the lamps together, as before 2.32. At MIDDLE, everything is as it was designed."""
    return {"curtain": min(100, 2 * _level(brightness)), "strips": _level(brightness), "lamps": _level(brightness)}


def _level(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise ValueError("Brightness, Darkness and White are numbers from 0 to 100.")
    return round(value)


def kind_of(lamp: dict[str, Any]) -> str:
    """Which brightness counts for a lamp."""
    return "strips" if "wled" in lamp else "lamps"


class NeedsConfirmation(ValueError):
    """Party for the first time: the owner has to read the warning."""


class Lighting:
    """The mode and the lamps, saved in Home Assistant's storage."""

    def __init__(self, hass: HomeAssistant, choreographies: Choreographies | None = None, time_source: TimeSource = REAL_TIME, **drivers: Any) -> None:
        """`drivers`: how the lamps are reached, for tests (RoomLamps)."""
        self.hass, self.choreographies, self.time = hass, choreographies, time_source
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self.mode = NORMAL
        self.levels: dict[str, dict[str, int]] = {mode: dict(levels) for mode, levels in LEVELS.items()}
        self.party_accepted = False
        self.lamps: list[dict[str, Any]] = []
        self.curtain: str | None = None  # the address of the curtain that hangs in the lamps' room; None: any
        self.hue = Bridges(hass, time_source, lambda: self.room.stream_changed(), **{key: drivers.pop(f"hue_{key}") for key in ("call", "connect") if f"hue_{key}" in drivers})
        self.room = RoomLamps(hass, self.lamps, time=time_source, changed=self._told, fast=self.hue.stream, brightness=self._brightness, **drivers)
        self.elsewhere = Elsewhere(hass, time_source, self._told, **drivers)  # lamps in other rooms, which always play calm (elsewhere.py)
        self._elsewhere_begins: asyncio.Task | None = None
        self.show: ShowRunner | None = None  # the last one that began to follow its song
        self.runner: ShowRunner | BackgroundShow | Midnight | None = None  # the same, if the lamps play with it, or the television or the ambience
        self.dimmed = 1.0  # the share of their light that the lamps keep while the countdown shows
        self.held: Midnight | None = None  # it has all lamps, and what else wants them has to wait (countdown.py)
        self.select_of: str | None = None  # the config entry that has the mode as an entity (select.py)
        self.numbers_of: str | None = None  # and the one that has its settings (number.py)
        self.television: Television | None = None  # the lights follow the television's picture (tv.py)
        self.ambience: Ambience | None = None  # light without music (ambience.py)
        self._begins: asyncio.Task | None = None
        self._unsub = async_dispatcher_connect(hass, SIGNAL_CHOREOGRAPHY, self._choreography_changed)

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        self.party_accepted = stored.get("party_accepted") is True
        mode = stored.get("mode")
        self.mode = mode if mode in MODES and (mode != PARTY or self.party_accepted) else NORMAL
        for name, levels in self.levels.items():
            kept = (stored.get("levels") or {}).get(name) or {}
            if "brightness" in kept and "strips" not in kept:  # saved before 2.32
                try:
                    kept = {**kept, **of_all(kept["brightness"])}
                except ValueError as err:
                    _LOGGER.warning("The brightness of the mode %s cannot be read, so it is as at the beginning: %s", name, err)
            for key in levels.keys() & kept.keys():
                try:
                    levels[key] = _level(kept[key])
                except ValueError as err:
                    _LOGGER.warning("The setting %s of the mode %s cannot be read, so it is %s again: %s", key, name, levels[key], err)
        self.curtain = stored.get("curtain")
        try:
            self.lamps = lamp_settings.check(stored.get("lamps") or [])
        except ValueError as err:
            # They stay in the store as they are until the owner saves others.
            _LOGGER.error("The lamps of the room cannot be read, so they do not play: %s", err)
            self._unread = stored["lamps"]
        self.hue.keys = {bridge: keys for bridge, keys in (stored.get("hue") or {}).items() if isinstance(keys, dict) and keys.get("key") and keys.get("client_key")}
        self._arrange_hue()
        await self.room.change_lamps(self.lamps)
        try:
            elsewhere = check_elsewhere(stored.get("elsewhere") or [], self.lamps)
        except ValueError as err:
            _LOGGER.error("The lamps in other rooms cannot be read, so they do not play: %s", err)
            self._unread_elsewhere = stored["elsewhere"]
        else:
            await self.elsewhere.change(elsewhere, self.lamps)

    _unread: Any = None
    _unread_elsewhere: Any = None

    async def _save(self) -> None:
        await self._store.async_save(
            {
                "mode": self.mode, "levels": self.levels, "party_accepted": self.party_accepted, "curtain": self.curtain,
                "lamps": self.lamps if self._unread is None else self._unread, "hue": self.hue.keys,
                "elsewhere": self.elsewhere.lamps if self._unread_elsewhere is None else self._unread_elsewhere,
            }
        )

    @callback
    def _told(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_LIGHTING)

    def _brightness(self, lamp: dict[str, Any], mode: str) -> float:
        """The owner's setting for a lamp, from 0 to 100. The television and the ambience have their own."""
        if self._tests(self.runner) or self.held is not None:
            return 100
        return (self.runner.levels if self._background(self.runner) else self.levels[mode])[kind_of(lamp)]

    def status(self) -> dict[str, Any]:
        now = {each["id"]: each for each in self.room.status()}  # while the owner saves other lamps, these are still the old ones for a moment
        return {
            "mode": self.mode, "modes": list(MODES), "levels": {mode: dict(levels) for mode, levels in self.levels.items()}, "party_accepted": self.party_accepted, "warning": PARTY_WARNING, "curtain": self.curtain, "hue": self.hue.status(),
            "television": self.television.status() if self.television is not None else None,
            "ambience": self.ambience.status() if self.ambience is not None else None,
            "lamps": [{**lamp, "now": now.get(lamp["id"], {"id": lamp["id"], "name": lamp["name"], "state": IDLE, "problem": "", "sent": 0})} for lamp in self.lamps],
            "elsewhere": self.elsewhere.status(),
        }

    async def release(self, names: list[str]) -> None:
        """Take lamps out of the show because somebody switches them on as normal light now. `names`: their ids or entities. Raises ValueError."""
        await self.room.hand_over(self._ids(names))

    async def rejoin(self, names: list[str]) -> None:
        """The way back. Raises ValueError."""
        await self.room.hand_back(self._ids(names))

    def _ids(self, names: list[str]) -> set[str]:
        known = {name: lamp["id"] for lamp in self.lamps for name in (lamp["id"], lamp.get("light")) if name}
        if unknown := [name for name in names if name not in known]:
            raise ValueError(f"There is no lamp {', '.join(unknown)}. These lamps play along: {', '.join(lamp['id'] for lamp in self.lamps) or 'none'}.")
        return {known[name] for name in names}

    # ---------------------------------------------------------------- Hue bridges
    def _arrange_hue(self) -> None:
        self.hue.arrange([lamp["light"] for lamp in self.lamps if "light" in lamp and lamp["enabled"]])

    async def connect_hue(self, bridge: str) -> None:
        """Play a Hue bridge's lamps through its fast mode from now on. Somebody has just pressed its button. Raises HueError."""
        await self.hue.pair(bridge)
        await self._save()
        self._told()

    async def forget_hue(self, bridge: str) -> None:
        """Play them through Home Assistant again. The bridge keeps our key until somebody removes it in the Hue app."""
        self.hue.forget(bridge)
        await self._save()
        self._told()

    # ---------------------------------------------------------------- the owner's settings
    async def set_mode(self, mode: str, *, accept_warning: bool = False) -> None:
        """Change the mode everywhere, at once. Raises NeedsConfirmation for the first party, and ValueError for an unknown mode."""
        if mode not in MODES:
            raise ValueError(f"There is no lighting mode {mode}. Choose {', '.join(MODES)}.")
        if mode == PARTY and not self.party_accepted:
            if not accept_warning:
                raise NeedsConfirmation(PARTY_WARNING)
            self.party_accepted = True
        if mode != self.mode:
            self.mode = mode
            if self.runner is not None and not self._tests(self.runner) and self.held is None:
                if self.room.file is not None and mode in self.room.file.modes:
                    self.room.set_mode(mode)
                else:
                    self.begin(self.runner)  # its light has to be made for this mode
        self._told()  # the curtains' workers look at it too
        await self._save()

    @property
    def setting(self) -> Setting:
        """The mode of the moment for a curtain."""
        levels = self.levels[self.mode]
        return Setting(self.mode, levels.get("darkness", 0), curtain_share(levels["curtain"]))

    async def set_levels(self, mode: str | None = None, *, brightness: float | None = None, **levels: float | None) -> None:
        """Change settings of a mode (LEVELS). `brightness` stands for all three kinds of light. Without a mode, the one that is on. Raises ValueError."""
        mode = mode or self.mode
        if mode not in MODES:
            raise ValueError(f"There is no lighting mode {mode}. Choose {', '.join(MODES)}.")
        given = {key: value for key, value in levels.items() if value is not None}
        for key in given.keys() - self.levels[mode].keys():
            if key == "darkness":
                raise ValueError("Calm has no Darkness setting. To make the room darker, use the brightness of the strips and lamps.")
            raise ValueError("Only Calm has the setting White." if key == "white" else f"There is no setting {key}.")
        wanted = {**(of_all(brightness) if brightness is not None else {}), **{key: _level(value) for key, value in given.items()}}
        before = dict(self.levels[mode])
        self.levels[mode].update(wanted)
        if self.levels[mode] == before:
            return
        if mode == self.mode and self.runner is not None and self.held is None and not self._tests(self.runner) and not self._background(self.runner):
            now = self.levels[mode]
            if before.get("darkness") != now.get("darkness") or self._made_for(mode, before) != self._made_for(mode, now):
                self.begin(self.runner)  # its light has to be made again
            elif any(before[kind] != now[kind] for kind in ("strips", "lamps")):
                self.room.brightness_changed()
        self._told()
        await self._save()

    @staticmethod
    def _made_for(mode: str, levels: dict[str, int]) -> tuple[float, ...]:
        """What the light of calm is made of besides the design (`lamps.fuller`)."""
        return (lift(levels["strips"]), lift(levels["lamps"]), levels["white"] / 100) if mode == CALM else ()

    def runs(self) -> dict[str, Run]:
        """How the strips lie to the curtain."""
        return {lamp["id"]: run_of(lamp["way"], lamp["side"]) for lamp in self.lamps if "wled" in lamp}

    def has(self, kind: str) -> bool:
        """Whether there is a light of this kind: "strips" or "lamps". The curtain is always there."""
        return kind not in ("strips", "lamps") or any(kind_of(lamp) == kind for lamp in self.lamps)

    async def save_lamps(self, lamps: Any, curtain: str | None = None) -> None:
        """Other lamps or other settings for them, also during a song: a new strip joins in at once. Raises ValueError with the first mistake."""
        checked = lamp_settings.check(lamps)
        elsewhere = self._elsewhere_with(checked)
        self.lamps, self.curtain, self._unread = checked, curtain, None
        self._arrange_hue()
        await self.elsewhere.change(elsewhere, checked)
        await self._save()
        await self.room.change_lamps(checked)
        show = self.show
        if self.held is not None:
            pass
        elif show is not None and not show.done and self._belongs(show):
            self.begin(show)
        elif self.runner is not None:
            await self._let_go(self.runner)
        self._told()

    def _elsewhere_with(self, room: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The lamps in other rooms, for other lamps in this room. One whose model is gone shines like another lamp. Raises ValueError."""
        ids = [lamp["id"] for lamp in sorted(room, key=lambda lamp: "wled" in lamp)]
        kept = [lamp if lamp["like"] in ids or not ids else {**lamp, "like": ids[0]} for lamp in self.elsewhere.lamps]
        return check_elsewhere(kept, room) if ids else kept

    async def save_elsewhere(self, lamps: Any) -> None:
        """Other lamps in other rooms, also during a song. Raises ValueError with the first mistake."""
        checked = check_elsewhere(lamps, self.lamps)
        self._unread_elsewhere = None
        await self.elsewhere.change(checked, self.lamps)
        await self._save()
        if self.show is not None and not self.show.done:
            self._begin_elsewhere(self.show)
        self._told()

    # ---------------------------------------------------------------- shows
    @staticmethod
    def _tests(runner: ShowRunner | None) -> bool:
        """The light test looks the same whatever is set: it shows what the lights can do."""
        from .runner import LIGHT_TEST  # noqa: PLC0415

        return runner is not None and runner.trigger == LIGHT_TEST

    @staticmethod
    def _background(runner: ShowRunner | BackgroundShow | None) -> TypeGuard[BackgroundShow]:
        """Whether the lamps follow the television or the ambience now, which are no shows (background.py)."""
        return runner is not None and runner.trigger in (TELEVISION, AMBIENCE)

    async def follow(self, show: BackgroundShow, light: LiveLight, left_out: set[str]) -> None:
        """The lamps play the light of the television or the ambience until `end`, or until a show begins. `left_out`: the ids of lamps that stay as
        they are."""
        if self.held is not None:
            return  # it asks again and again until it has them
        if self._begins is not None:
            self._begins.cancel()
            self._begins = None
        self.runner = show
        lamps = [{**lamp, "enabled": False} if lamp["id"] in left_out else lamp for lamp in self.lamps]
        if lamps != self.room.lamps:
            await self.room.change_lamps(lamps)
        if self.runner is show:  # else a show has begun meanwhile
            await self.room.play(show, light, self.mode)

    # ---------------------------------------------------------------- the countdown to the New Year
    @callback
    def dim(self, share: float) -> None:
        """The lamps that play give this share of their light from now on."""
        if share != self.dimmed:
            self.dimmed = share
            if self.held is None:
                self.room.dim(share)

    def playing(self, light: str) -> bool:
        """Whether a light of Home Assistant is one that plays along now, or the own light of a strip that does. A command would take it out of the show."""
        entry = er.async_get(self.hass).async_get(light)
        source = self.hass.config_entries.async_get_entry(entry.config_entry_id) if entry is not None and entry.config_entry_id else None
        host = source.data.get("host") if source is not None else None
        states = {each["id"]: each["state"] for each in self.room.status()}
        return any(states.get(lamp["id"]) == PLAYING and (lamp.get("light") == light or (host is not None and lamp.get("wled", {}).get("host") == host)) for lamp in self.lamps)

    async def hold(self, show: Midnight, light: LightsFile, mode: str) -> None:
        """All lamps play this light until `let_go_of`, whatever begins or ends meanwhile, also those that somebody uses as normal light."""
        if self._begins is not None:
            self._begins.cancel()
            self._begins = None
        self.held = self.runner = show
        self.room.dim(1.0, 0.0)
        if self.lamps != self.room.lamps:
            await self.room.change_lamps(self.lamps)
        await self.room.play(show, light, mode)
        await self.room.hand_back({lamp["id"] for lamp in self.lamps})

    async def let_go_of(self, show: Midnight) -> None:
        """The lamps go back to the show or whatever else would have them now, or else to what they were before."""
        if self.held is not show:
            return
        self.held = None
        self.room.dim(self.dimmed, 0.0)
        follows = self.show is not None and not self.show.done and self._belongs(self.show)
        await self._let_go(show, between_songs=follows or any(each is not None and each.show is not None for each in (self.television, self.ambience)))
        if follows and self.show is not None:
            self.begin(self.show)

    def _curtain_of(self, runner: ShowRunner) -> CurtainWorker | None:
        """The curtain in the lamps' room, if the show plays on it."""
        from .runner import CurtainWorker  # noqa: PLC0415

        curtains = [w for w in runner.workers if isinstance(w, CurtainWorker)]
        if self.curtain is not None:
            return next((w for w in curtains if w.engine.address == self.curtain), None)
        return next((w for w in curtains if w.by_wire), curtains[0] if curtains else None)

    def _belongs(self, runner: ShowRunner) -> bool:
        return runner.trigger != "calibration" and any(lamp["enabled"] for lamp in self.lamps) and self._curtain_of(runner) is not None

    @callback
    def begin(self, runner: ShowRunner) -> None:
        """A show follows its song now."""
        self.show = runner
        self._begin_elsewhere(runner)
        if self.held is not None or not self._belongs(runner):
            return
        if self._begins is not None:
            self._begins.cancel()
        self.runner = runner
        self._begins = self.hass.async_create_background_task(self._begin(runner), name="curtain_studio lamps begin")

    @callback
    def _begin_elsewhere(self, runner: ShowRunner) -> None:
        if not self.elsewhere.lamps or runner.trigger == "calibration" or self._tests(runner) or self._curtain_of(runner) is None:
            return
        if self._elsewhere_begins is not None:
            self._elsewhere_begins.cancel()
        self._elsewhere_begins = self.hass.async_create_background_task(self._elsewhere_plays(runner), name="curtain_studio lamps elsewhere begin")

    async def _elsewhere_plays(self, runner: ShowRunner) -> None:
        """Lamps in other rooms get the calm light of the show, whatever mode the home has."""
        if (curtain := self._curtain_of(runner)) is None:
            return
        look, file, more = curtain.cues[-1]["look"] if curtain.cues else {}, None, {}
        made_for = (lift(100), lift(100), 0.0)
        if look.get("type") == "choreography" and self.choreographies is not None:
            try:
                file = await self.choreographies.lights.shaped(look["id"], CALM, 0, made_for)
                more = {"rate": look.get("rate", 1.0)}
            except ChoreographyError as err:
                _LOGGER.warning("The lamps in other rooms cannot follow the choreography %s: %s", look["id"], err)
        if runner.done or self.show is not runner:
            return
        if file is None or CALM not in file.modes or not file.by_id:
            file = self.elsewhere.live(lambda: self._picture(curtain), beats=lambda: self._beats(runner), time=self.time, calm=lambda: made_for)
            more = {}
        await self.elsewhere.play(runner, file, **more)

    async def _begin(self, runner: ShowRunner) -> None:
        curtain = self._curtain_of(runner)
        if curtain is None:
            return
        look = curtain.cues[-1]["look"] if curtain.cues else {}
        file, rate, beats, bars = None, 1.0, [], []
        mode, levels = (PARTY, {"darkness": AS_DESIGNED}) if self._tests(runner) else (self.mode, self.levels[self.mode])
        if look.get("type") == "choreography" and self.choreographies is not None:
            try:
                there = tuple(lamp["id"] for lamp in self.lamps if lamp["enabled"])
                file = await self.choreographies.lights.shaped(
                    look["id"], mode, levels.get("darkness", 0), self._made_for(mode, levels), self.runs(), there
                )
                found = await self.choreographies.beats(look["id"]) if file is not None else {}
            except ChoreographyError as err:
                _LOGGER.warning("The lamps cannot follow the choreography %s: %s", look["id"], err)
                file = None
            else:
                rate = look.get("rate", 1.0)
                beats = list(found.get("times", []))
                bars = [beats[n] for n in found.get("bars", [])]
        if runner.done or self.runner is not runner:
            return
        if self._tests(runner) and file is None:
            return
        if file is None or mode not in file.modes:
            # A lamp's place in the song and the curtain's picture come from the same clock, so this light needs no speed of its own.
            file = LiveLight(
                lambda: self._picture(curtain), self.lamps, beats=lambda: self._beats(runner), time=self.time,
                dark=lambda mode: self.levels[mode].get("darkness", 0), calm=lambda: self._made_for(CALM, self.levels[CALM]),
            )
            rate, beats, bars = 1.0, [], []
        shown = [{**lamp, "enabled": False} if lamp.get("light") in self._own_lights(runner) else lamp for lamp in self.lamps]
        if shown != self.room.lamps:
            await self.room.change_lamps(shown)
        await self.room.play(runner, file, mode, rate=rate, beats=beats, bars=bars)

    @staticmethod
    def _own_lights(runner: ShowRunner) -> set[str]:
        """The lamps that a saved show switches itself. It knows better what they do in this song."""
        from .runner import LightWorker  # noqa: PLC0415

        return {w.fixture.entity_id for w in runner.workers if isinstance(w, LightWorker)}

    @staticmethod
    def _picture(curtain: CurtainWorker) -> bytes | None:
        """What the audience sees on the curtain now, in linear light. None: it is dark."""
        engine = curtain.engine
        if engine.resting or engine.showing != "picture" or engine._content is None:  # noqa: SLF001
            return None
        return frame_light(engine._content[0])  # noqa: SLF001

    @staticmethod
    def _beats(runner: ShowRunner) -> tuple[list[float], list[float]]:
        return runner.beats, runner.downbeats

    @callback
    def poke(self, runner: ShowRunner, kind: str) -> None:
        """The song jumped, paused or goes on."""
        self.elsewhere.poke(runner, kind)
        if runner is self.runner:
            self.room.poke(kind)

    async def end(self, runner: ShowRunner | BackgroundShow, *, between_songs: bool = False, dark: bool = False) -> None:
        """The show is over. Between two songs, the lamps keep their light for a moment. `dark`: they stay off, whatever they showed before."""
        if runner is self.show:
            self.show = None
        if self._elsewhere_begins is not None and self.show is None:
            self._elsewhere_begins.cancel()
            self._elsewhere_begins = None
        await self.elsewhere.end(runner, between_songs=between_songs)
        if runner is self.runner:
            await self._let_go(runner, between_songs=between_songs, dark=dark)

    async def _let_go(self, runner: ShowRunner | BackgroundShow | Midnight, *, between_songs: bool = False, dark: bool = False) -> None:
        self.runner = None
        if self._begins is not None:
            self._begins.cancel()
            self._begins = None
        if between_songs:
            self.room.leave(runner)
        else:
            if dark:
                await self._switch_strips_off()
            await self.room.give_back(runner, dark=dark)

    async def _switch_strips_off(self) -> None:
        """WLED and ESPHome show a strip's own light again after a stream, so it has to be off before. They do it below the stream, and nobody sees it."""
        registry, off = er.async_get(self.hass), []
        for host in {lamp["wled"]["host"] for lamp in self.lamps if "wled" in lamp and lamp["enabled"]}:
            sources = {entry.entry_id for entry in self.hass.config_entries.async_entries() if entry.data.get("host") == host}
            off += [e.entity_id for e in registry.entities.values() if e.domain == "light" and e.config_entry_id in sources and not e.disabled]
        off = [entity for entity in off if (state := self.hass.states.get(entity)) is not None and state.state == STATE_ON]
        if off:
            try:
                await self.hass.services.async_call("light", "turn_off", {"entity_id": off}, blocking=True)
            except (HomeAssistantError, vol.Invalid) as err:
                _LOGGER.warning("The strips could not be switched off at the end, so they show their own light again: %s", err)

    @callback
    def _choreography_changed(self, _key: str | None, change: str) -> None:
        if change == LIT and self.runner is not None and self.held is None and not self.runner.done and not self._background(self.runner):
            self.begin(self.runner)  # the light for the song that plays has come

    async def shutdown(self) -> None:
        self._unsub()
        for begins in (self._begins, self._elsewhere_begins):
            if begins is not None:
                begins.cancel()
        await self.elsewhere.stop()
        await self.room.stop()


__all__ = ["CALM", "NORMAL", "PARTY", "SIGNAL_LIGHTING", "Lighting", "NeedsConfirmation"]
