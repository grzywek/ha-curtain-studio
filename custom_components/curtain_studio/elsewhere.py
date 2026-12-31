"""Lamps in other rooms that play along calmly (docs/adr/047).

A bathroom or a hallway joins the music of the living room, but never its party: these lamps always play the light of calm, whatever mode the home has.
They are no lamps of the room (lamps.py): no design knows them, so each one shows the light of one that the designs know (`like`).

Somebody in the bathroom needs light. So a show never switches such a lamp on or off by itself. It only colours a lamp that is on, and only while the entity
in `only_while` is on, for example a helper that a button in that room toggles. A lamp that somebody switches off stays off, also in the next songs, and
one that is switched on again plays along again. Without music, the lamp is the normal light that it was before.

The commands go through Home Assistant and never through the fast mode of a Hue bridge. Calm glides so slowly that it needs few of them, and the bathroom
keeps its light and its true white when the stream of the living room fails.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event

from .clock import TimeSource
from .lamps import IDLE, TAKEN
from .lights_file import CALM, SPOT, LightsFile
from .live_light import LiveLight
from .room_lamps import RoomLamps

if TYPE_CHECKING:
    from .runner import ShowRunner

_LOGGER = logging.getLogger(__name__)

MOST = 20  # lamps
FULL = 100  # they are the only light in their room, so the owner's brightness for calm does not dim them
COMMANDS_PER_S = 1.0  # for each lamp; the bridge has little time for commands while it streams to other lamps



def _helper(value: Any) -> str | None:
    if value is not None and not (isinstance(value, str) and re.fullmatch(r"(input_boolean|switch|binary_sensor|schedule)\.[a-z0-9_]+", value)):
        raise vol.Invalid("an entity like input_boolean.colours is needed")
    return value


LAMP = vol.Schema(
    {
        vol.Required("light"): vol.All(str, vol.Match(r"^light\.[a-z0-9_]+$", msg="an entity like light.shelf is needed")),
        vol.Required("like"): vol.All(str, vol.Length(min=1, max=100)),  # the id of a lamp of the room, whose light it shows
        vol.Optional("only_while", default=None): _helper,
    }
)
LAMPS = vol.All([LAMP], vol.Length(max=MOST))


def check(raw: Any, room: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The lamps with every setting filled in. `room`: the lamps of the room. Raises ValueError with the place of the first mistake."""
    try:
        lamps = LAMPS(raw)
    except vol.Invalid as err:
        first = err.errors[0] if isinstance(err, vol.MultipleInvalid) else err
        where = " → ".join(str(step + 1) if isinstance(step, int) else str(step) for step in first.path)
        raise ValueError(f"The lamps in other rooms cannot be saved{f': {where}' if where else ''}: {first.msg}.") from err
    known, taken = {lamp["id"] for lamp in room}, {lamp.get("light") for lamp in room}
    for lamp in lamps:
        if lamp["light"] in taken:
            raise ValueError(f"{lamp['light']} is there twice. A lamp plays either with the room or like one of its lamps.")
        if lamp["like"] not in known:
            raise ValueError(f"{lamp['light']} should shine like {lamp['like']}, but the room has no such lamp. It has: {', '.join(sorted(known)) or 'none'}.")
        taken.add(lamp["light"])
    return lamps


class Elsewhere:
    """These lamps, over all shows until `stop`."""

    def __init__(self, hass: HomeAssistant, time: TimeSource, changed: Callable[[], None], **drivers: Any) -> None:
        """`drivers`: how the lamps are reached, for tests (RoomLamps)."""
        self.hass = hass
        self.lamps: list[dict[str, Any]] = []  # as they are saved
        self.room = RoomLamps(hass, [], time=time, changed=self._told, brightness=lambda _lamp, _mode: FULL, **drivers)
        self.runner: ShowRunner | None = None  # the show that they play with
        self._models: dict[str, dict[str, Any]] = {}  # the lamps of the room, by id
        self._changed = changed
        self._his: set[str] = set()  # lamps that somebody changed while they played: normal light until they are switched off
        self._unsub: CALLBACK_TYPE | None = None
        self._task: asyncio.Task | None = None

    # ---------------------------------------------------------------- the settings
    async def change(self, lamps: list[dict[str, Any]], room: list[dict[str, Any]]) -> None:
        """Other lamps, from `check`, or other lamps in the room."""
        self.lamps, self._models = lamps, {lamp["id"]: lamp for lamp in room}
        self._his &= {lamp["light"] for lamp in lamps}
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if watched := {entity for lamp in lamps for entity in (lamp["light"], lamp["only_while"]) if entity}:
            self._unsub = async_track_state_change_event(self.hass, sorted(watched), self._switched)
        await self._keep_up()

    def status(self) -> list[dict[str, Any]]:
        """The settings, and what each lamp does now."""
        return [{**lamp, "state": bulb.state if (bulb := self.room.bulb(lamp["light"])) is not None else IDLE} for lamp in self.lamps]

    async def stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self.room.stop()

    # ---------------------------------------------------------------- which of them play
    @callback
    def _switched(self, event: Event[EventStateChangedData]) -> None:
        entity, old, new = event.data["entity_id"], event.data["old_state"], event.data["new_state"]
        if new is not None and new.state == STATE_OFF:
            self._his.discard(entity)
        elif new is not None and new.state == STATE_ON and old is not None and old.state == STATE_OFF:  # somebody wants the colours now
            self._his -= {lamp["light"] for lamp in self.lamps if lamp["only_while"] == entity}
        self._look()

    @callback
    def _told(self) -> None:
        """A lamp's state in the show has changed."""
        for lamp in self.lamps:
            entity, bulb = lamp["light"], self.room.bulb(lamp["light"])
            if bulb is not None and bulb.state == TAKEN and self._is_on(entity):  # it is off already if he switched it off at the lamp or in another app
                self._his.add(entity)
        self._look()
        self._changed()

    def _is_on(self, entity: str) -> bool:
        return self.hass.states.is_state(entity, STATE_ON)

    def _wanted(self) -> list[dict[str, Any]]:
        """The lamps that may play now, as `RoomLamps` takes them."""
        out = []
        for lamp in self.lamps:
            entity, bulb, model = lamp["light"], self.room.bulb(lamp["light"]), self._model(lamp["like"])
            if model is None or entity in self._his or (lamp["only_while"] is not None and not self._is_on(lamp["only_while"])):
                continue
            if (bulb is not None and bulb.state not in (IDLE, TAKEN)) or self._is_on(entity):  # a show may switch off a lamp that plays, and it still plays
                out.append({**model, "light": entity, "name": entity, "enabled": True, "budget": COMMANDS_PER_S, "offset_ms": 0, "party": None})
        return out

    def _model(self, like: str) -> dict[str, Any] | None:
        """The lamp of the room that a lamp shines like. If the light that plays does not have it, another one: a lamp without light would be dark."""
        file = self.room.file
        if isinstance(file, LightsFile) and like not in file.by_id:
            others = sorted(file.by_id.values(), key=lambda light: light.kind != SPOT)
            like = next((light.id for light in others if light.id in self._models), "")
        model = self._models.get(like)
        return None if model is None else {key: value for key, value in model.items() if key != "wled"}

    @callback
    def _look(self) -> None:
        if self._task is None and self._wanted() != self.room.lamps:
            # Not eager: it clears the attribute that stores it.
            self._task = self.hass.async_create_background_task(self._catch_up(), name="curtain_studio lamps elsewhere", eager_start=False)

    async def _catch_up(self) -> None:
        try:
            await self._keep_up()
        except Exception:  # noqa: BLE001 - nobody waits for this task, and the next change tries again
            _LOGGER.exception("Curtain Studio: the lamps in other rooms could not be changed")
        finally:
            self._task = None

    async def _keep_up(self) -> None:
        while (wanted := self._wanted()) != self.room.lamps and not self.room.finished:
            await self.room.change_lamps(wanted)
            self.room.forget_gone()  # `_his` says whose they are

    # ---------------------------------------------------------------- shows
    def live(self, *args: Any, **more: Any) -> LiveLight:
        """Light from the curtain's picture for them, with the arguments of `LiveLight` besides the lamps."""
        look, rest = args[0], args[1:]
        return LiveLight(look, self._wanted(), *rest, **more)

    async def play(self, runner: ShowRunner, file: LightsFile | LiveLight, **more: Any) -> None:
        """Play the calm light of a show from now on, with the arguments of `RoomLamps.play`."""
        self.runner = runner
        await self._keep_up()  # nothing that was switched off a moment ago may begin
        await self.room.play(runner, file, CALM, **more)
        await self._keep_up()  # the light may have other lamps than the one before

    @callback
    def poke(self, runner: ShowRunner, kind: str) -> None:
        if runner is self.runner:
            self.room.poke(kind)

    async def end(self, runner: ShowRunner, *, between_songs: bool = False) -> None:
        if runner is not self.runner:
            return
        self.runner = None
        if between_songs:
            self.room.leave(runner)
        else:
            await self.room.give_back(runner)
