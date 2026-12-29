"""Numbers: the brightness of each curtain, and for the home how bright and how dark the lighting mode is (docs/adr/034)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import EngineEntity
from .lighting import Lighting
from .lights_file import SIGNAL_LIGHTING


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    numbers: list[NumberEntity] = [BrightnessNumber(entry.runtime_data)]
    lighting = hass.data[DOMAIN].get("lighting")
    if lighting is not None and lighting.numbers_of in (None, entry.entry_id):  # like the mode itself (select.py): once for the home
        lighting.numbers_of = entry.entry_id
        numbers += [LevelNumber(lighting, "brightness"), LevelNumber(lighting, "darkness")]
    add(numbers)


class LevelNumber(NumberEntity):
    """Brightness or Darkness of the lighting mode that is on. Each mode remembers its own."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, lighting: Lighting, key: str) -> None:
        self.lighting, self.key = lighting, key
        self._attr_translation_key = self._attr_unique_id = f"lighting_{key}"
        self._attr_icon = "mdi:brightness-6" if key == "brightness" else "mdi:weather-night"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        self.lighting.numbers_of = None

    @property
    def available(self) -> bool:
        return self.key in self.lighting.levels[self.lighting.mode]  # Calm has no Darkness

    @property
    def native_value(self) -> float | None:
        return self.lighting.levels[self.lighting.mode].get(self.key)

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.lighting.set_levels(**{self.key: value})
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err


class BrightnessNumber(EngineEntity, RestoreNumber, NumberEntity):
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER
    _attr_icon = "mdi:brightness-6"

    def __init__(self, engine) -> None:
        super().__init__(engine, "brightness")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value:
            self.engine.brightness = int(last.native_value)

    @property
    def native_value(self) -> float:
        return self.engine.brightness

    async def async_set_native_value(self, value: float) -> None:
        await self.engine.set_brightness(int(value))
