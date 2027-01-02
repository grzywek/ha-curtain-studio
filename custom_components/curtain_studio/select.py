"""Selects: the lighting mode and the ambience of the home, and for each curtain text mode, text colour, speed profile."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .ambience import OFF, PLAYING, Ambience
from .color import NAMED, RAINBOW
from .const import DEFAULT_PROFILE, DOMAIN, PROFILES
from .entity import EngineEntity
from .lighting import CONFIRM_PARTY, Lighting, NeedsConfirmation
from .lights_file import MODES, SIGNAL_LIGHTING

TEXT_MODES = ["auto", "static", "scroll", "native"]
TEXT_COLORS = [RAINBOW, *[c for c in NAMED if c not in ("black", "none", "off")]]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    engine = entry.runtime_data
    selects = [
        OptionSelect(engine, "text_mode", TEXT_MODES, "auto", "mdi:format-text"),
        OptionSelect(engine, "text_color", TEXT_COLORS, "white", "mdi:palette"),
    ]
    profile = OptionSelect(engine, "profile", list(PROFILES), DEFAULT_PROFILE, "mdi:speedometer", config=True)
    if engine.capabilities["profiles"]:
        selects.append(profile)
    else:
        # Left from the time this curtain was on Bluetooth.
        registry = er.async_get(hass)
        if old := registry.async_get_entity_id("select", DOMAIN, profile.unique_id):
            registry.async_remove(old)
    lighting = hass.data[DOMAIN].get("lighting")
    if lighting is not None and lighting.select_of in (None, entry.entry_id):  # the home has one, however many curtains there are
        lighting.select_of = entry.entry_id
        selects.append(LightingMode(lighting))
    ambience = lighting.ambience if lighting is not None else None
    if ambience is not None and ambience.select_of in (None, entry.entry_id):
        ambience.select_of = entry.entry_id
        selects.append(AmbienceMood(ambience))
    add(selects)


class LightingMode(SelectEntity):
    """The lighting mode of the home, for dashboards, automations and voice (docs/adr/033)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "lighting_mode"
    _attr_unique_id = "lighting_mode"
    _attr_options = list(MODES)
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, lighting: Lighting) -> None:
        self.lighting = lighting

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        self.lighting.select_of = None

    @property
    def current_option(self) -> str:
        return self.lighting.mode

    async def async_select_option(self, option: str) -> None:
        try:
            await self.lighting.set_mode(option)
        except NeedsConfirmation as err:
            raise ServiceValidationError(f"{err} {CONFIRM_PARTY}") from err


class AmbienceMood(SelectEntity):
    """The mood that the room shows without music, or "off" (docs/adr/050)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "ambience"
    _attr_unique_id = "ambience"
    _attr_icon = "mdi:candle"
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "home")}, name="Curtain Studio", entry_type=DeviceEntryType.SERVICE)

    def __init__(self, ambience: Ambience) -> None:
        self.ambience = ambience
        self._attr_options = [OFF, *ambience.names]

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_LIGHTING, self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        self.ambience.select_of = None

    @property
    def current_option(self) -> str:
        return self.ambience.chosen or OFF

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """`playing`: whether the lights show it now. Music and the television come first, and `note` says so."""
        status = self.ambience.status()
        return {"playing": status["state"] == PLAYING, "note": status["text"]}

    async def async_select_option(self, option: str) -> None:
        await self.ambience.choose(None if option == OFF else option)


class OptionSelect(EngineEntity, SelectEntity, RestoreEntity):
    def __init__(self, engine, key: str, options: list[str], default: str, icon: str, config: bool = False) -> None:
        super().__init__(engine, key)
        self._key = key
        self._attr_options = options
        self._attr_icon = icon
        self._default = default
        if config:
            self._attr_entity_category = EntityCategory.CONFIG

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        value = last.state if last and last.state in self.options else self._default
        self._apply(value)

    def _apply(self, value: str) -> None:
        if self._key == "profile":
            self.engine.profile = value
        else:
            setattr(self.engine, self._key, value)

    @property
    def current_option(self) -> str:
        if self._key == "profile":
            return self.engine.profile
        return getattr(self.engine, self._key, self._default)

    async def async_select_option(self, option: str) -> None:
        self._apply(option)
        self.engine._changed()  # noqa: SLF001
