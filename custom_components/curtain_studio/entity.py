"""Shared entity base: one device per curtain."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, SIGNAL_STATUS
from .player import CurtainEngine


class EngineEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, engine: CurtainEngine, key: str) -> None:
        self.engine = engine
        self._attr_unique_id = f"{engine.address}_{key}"
        self._attr_translation_key = key
        info = engine.link.info
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, engine.address)},
            connections={(CONNECTION_BLUETOOTH, engine.address)},
            # The config entry's title ("Hello Fairy-1A2B"), so two curtains get
            # two names; the owner renames the device to "Home", "Garage"...
            name=engine.name,
            manufacturer="Hello Fairy",
            model="20x20 LED curtain",
            sw_version=info.firmware if info else None,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_STATUS.format(self.engine.address), self.async_write_ha_state
            )
        )
