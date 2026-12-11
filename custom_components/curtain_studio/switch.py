"""Switch: the schedule on or off for one curtain."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import EngineEntity
from .scheduler import SIGNAL_SCHEDULE


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([ScheduleSwitch(entry.runtime_data)])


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
