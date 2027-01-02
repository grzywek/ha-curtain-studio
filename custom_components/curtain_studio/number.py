"""Numbers: the brightness of each curtain, and for the home the settings of the lighting mode (docs/adr/034) and the brightness of the ambience."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .ambience import Ambience
from .const import DOMAIN
from .entity import EngineEntity
from .lighting import Lighting
from .lights_file import SIGNAL_LIGHTING

ICONS = {
    "curtain": "mdi:curtains", "strips": "mdi:led-strip-variant", "lamps": "mdi:lightbulb-spot", "darkness": "mdi:weather-night", "white": "mdi:white-balance-incandescent",
}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([BrightnessNumber(entry.runtime_data)])
    lighting = hass.data[DOMAIN].get("lighting")
    if lighting is None or lighting.numbers_of not in (None, entry.entry_id):  # like the mode itself (select.py): once for the home
        return
    lighting.numbers_of = entry.entry_id
    registry = er.async_get(hass)
    if (old := registry.async_get_entity_id("number", DOMAIN, "lighting_brightness")) is not None:
        registry.async_remove(old)  # one for everything, until 2.31
    waiting = list(ICONS)

    @callback
    def look() -> None:
        """A slider for strips or lamps comes with the first of them."""
        here = [key for key in waiting if lighting.has(key)]
        waiting[:] = [key for key in waiting if key not in here]
        if here:
            add([LevelNumber(lighting, key) for key in here])

    look()
    if lighting.ambience is not None:
        add([AmbienceBrightness(lighting.ambience)])
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_LIGHTING, look))


class LevelNumber(NumberEntity):
    """A setting of the lighting mode that is on (lighting.LEVELS). Each mode remembers its own."""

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
        self._attr_icon = ICONS[key]
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        self.lighting.numbers_of = None

    @property
    def available(self) -> bool:
        return self.key in self.lighting.levels[self.lighting.mode]  # Calm has no Darkness, and only Calm has White

    @property
    def native_value(self) -> float | None:
        return self.lighting.levels[self.lighting.mode].get(self.key)

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.lighting.set_levels(**{self.key: value})
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err


class AmbienceBrightness(NumberEntity):
    """How bright all moods are (docs/adr/050). At 50, they are as designed."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER
    _attr_translation_key = _attr_unique_id = "ambience_brightness"
    _attr_icon = "mdi:candle"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, ambience: Ambience) -> None:
        self.ambience = ambience

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self.async_write_ha_state))

    @property
    def native_value(self) -> float:
        return self.ambience.brightness

    async def async_set_native_value(self, value: float) -> None:
        await self.ambience.set_brightness(value)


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
