"""Switches: the schedule on or off for one curtain, and for the home the light that follows the music, the light that follows the television and the countdown."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .countdown import SIGNAL_COUNTDOWN, Countdown
from .entity import EngineEntity
from .lamps import PLAYING
from .lighting import Lighting
from .lights_file import SIGNAL_LIGHTING
from .scheduler import SIGNAL_SCHEDULE
from .showmodel import SIGNAL_SHOWS, ShowStore
from .tv import Television


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([ScheduleSwitch(entry.runtime_data)])
    lighting = hass.data[DOMAIN].get("lighting")
    television = lighting.television if lighting is not None else None
    if television is not None and television.switch_of in (None, entry.entry_id):  # the home has one, however many curtains there are
        television.switch_of = entry.entry_id
        add([TelevisionSwitch(television), MusicSwitch(hass.data[DOMAIN]["shows"], lighting)])
    countdown = hass.data[DOMAIN].get("countdown")
    if countdown is not None and countdown.switch_of in (None, entry.entry_id):
        countdown.switch_of = entry.entry_id
        add([CountdownSwitch(countdown)])


class TelevisionSwitch(SwitchEntity):
    """Whether the lights of the home follow the picture of the projector (docs/adr/044)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "television"
    _attr_unique_id = "television"
    _attr_icon = "mdi:television-ambient-light"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, television: Television) -> None:
        self.television = television

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        self.television.switch_of = None

    @property
    def is_on(self) -> bool:
        return self.television.on

    async def async_turn_on(self, **kwargs) -> None:
        await self.television.set(on=True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.television.set(on=False)


class MusicSwitch(SwitchEntity):
    """Whether songs get their lights by themselves (docs/adr/045). For buttons, it also tells which lamps play along right now."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "light_with_music"
    _attr_unique_id = "light_with_music"
    _attr_icon = "mdi:music-circle"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, store: ShowStore, lighting: Lighting) -> None:
        self.store, self.lighting = store, lighting

    async def async_added_to_hass(self) -> None:
        for signal in (SIGNAL_LIGHTING, SIGNAL_SHOWS):
            self.async_on_remove(async_dispatcher_connect(self.hass, signal, self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self.store.light_with_music

    @property
    def extra_state_attributes(self) -> dict:
        room = self.lighting.room
        return {"active": room.plays, "playing": [each["id"] for each in room.status() if each["state"] == PLAYING], "normal_light": room.normal_light()}

    async def async_turn_on(self, **kwargs) -> None:
        await self.store.save_settings({"light_with_music": True})

    async def async_turn_off(self, **kwargs) -> None:
        await self.store.save_settings({"light_with_music": False})


class CountdownSwitch(SwitchEntity):
    """The countdown to the New Year over what the curtain shows (docs/adr/046). `phase` is for automations: "dark" comes ten seconds before midnight."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "countdown"
    _attr_unique_id = "countdown"
    _attr_icon = "mdi:party-popper"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, countdown: Countdown) -> None:
        self.countdown = countdown

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_COUNTDOWN, self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        self.countdown.switch_of = None

    @property
    def is_on(self) -> bool:
        return self.countdown.on

    @property
    def extra_state_attributes(self) -> dict:
        now = self.countdown.status()
        return {key: now[key] for key in ("phase", "late", "by_itself", "half_hours", "test")}

    async def async_turn_on(self, **kwargs) -> None:
        await self.countdown.set(on=True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.countdown.set(on=False)


class ScheduleSwitch(EngineEntity, SwitchEntity):
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, engine) -> None:
        super().__init__(engine, "schedule")

    @property
    def _scheduler(self):
        return self.hass.data[DOMAIN]["scheduler"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SCHEDULE, self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        """Whether this curtain follows the schedule (its own switch, else the default)."""
        return self._scheduler.enabled_for(self.engine.address)

    @property
    def extra_state_attributes(self) -> dict:
        own = self._scheduler.status.get("curtains", {}).get(self.engine.address, {})
        return {k: own.get(k) for k in ("active", "until", "next", "next_at")}

    async def async_turn_on(self, **kwargs) -> None:
        await self._scheduler.set_enabled(True, [self.engine.address])
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self._scheduler.set_enabled(False, [self.engine.address])
        self.async_write_ha_state()
