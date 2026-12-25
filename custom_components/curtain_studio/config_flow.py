"""Config flow: a Hello Fairy curtain over Home Assistant's Bluetooth, or by wire through a light from ESPHome.

*Reconfigure* changes the connection of a curtain that exists (docs/adr/014). Its address stays, so its schedule, shows,
visible area and delays stay with it."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak, async_discovered_service_info
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigFlow, ConfigFlowResult
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import protocol as proto
from .const import (
    CONF_ADDRESS,
    CONF_CONNECTION,
    CONF_FEEDS,
    CONF_FIRST_STRAND,
    CONF_LED_BOOST,
    CONF_LIGHT,
    CONNECTION_ESPHOME,
    DOMAIN,
    HF_DOMAIN,
)
from .wire import EFFECT, LEFT, RIGHT, board_entry, curtain_lights, is_by_wire


def is_curtain(info: BluetoothServiceInfoBleak) -> bool:
    """Hello Fairy name, or the address-based service UUID nameless units send."""
    if (info.name or "").startswith(proto.NAME_PREFIX):
        return True
    mac = info.address.replace(":", "").lower()
    return any(
        uuid.lower().startswith(proto.UUID_PREFIX)
        and uuid.lower().endswith(proto.UUID_SUFFIX)
        and mac in uuid.replace("-", "").lower()
        for uuid in info.service_uuids
    )


def _label(info: BluetoothServiceInfoBleak) -> str:
    name = info.name if info.name and info.name != info.address else "Hello Fairy"
    return f"{name} ({info.address})"


class CurtainStudioConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovered: BluetoothServiceInfoBleak | None = None
        self._found: dict[str, str] = {}

    def _in_hello_fairy(self, address: str) -> bool:
        for entry in self.hass.config_entries.async_entries(HF_DOMAIN):
            ids = {str(entry.unique_id or "").upper(), str(entry.data.get(CONF_ADDRESS, "")).upper()}
            if address.upper() in ids and entry.disabled_by is None:
                return True
        return False

    def _create(self, address: str, name: str) -> ConfigFlowResult:
        return self.async_create_entry(title=name, data={CONF_ADDRESS: address.upper()})

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()
        if not is_curtain(discovery_info):
            return self.async_abort(reason="not_supported")
        self._discovered = discovery_info
        self.context["title_placeholders"] = {"name": _label(discovery_info)}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._discovered is not None
        info = self._discovered
        if self._in_hello_fairy(info.address):
            return self.async_abort(reason="hello_fairy_in_use")
        if user_input is not None:
            return self._create(info.address, info.name or "Hello Fairy curtain")
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm", description_placeholders={"name": _label(info)}
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["nearby", "esphome"])

    async def async_step_nearby(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A curtain on Bluetooth, from those in range."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address.upper(), raise_on_progress=False)
            self._abort_if_unique_id_configured()
            if self._in_hello_fairy(address):
                return self.async_abort(reason="hello_fairy_in_use")
            return self._create(address, self._found[address].rsplit(" (", 1)[0])

        configured = self._async_current_ids(include_ignore=False)
        self._found = {
            info.address.upper(): _label(info)
            for info in async_discovered_service_info(self.hass, connectable=True)
            if is_curtain(info) and info.address.upper() not in configured
        }
        if not self._found:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="nearby",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(self._found)}),
        )

    # ------------------------------------------------------------------ by wire
    def _board_lights(self) -> dict[str, er.RegistryEntry]:
        """The lights from ESPHome that take pictures and belong to no other curtain, by registry id."""
        own = self._get_reconfigure_entry().entry_id if self.source == SOURCE_RECONFIGURE else None
        taken = {light for light, entry in curtain_lights(self.hass).items() if entry.entry_id != own}
        return {
            light.id: light
            for light in er.async_get(self.hass).entities.values()
            if light.domain == "light" and light.platform == CONNECTION_ESPHOME and light.disabled_by is None
            and light.entity_id not in taken and EFFECT in self._effects(light) and board_entry(self.hass, light) is not None
        }

    def _effects(self, light: er.RegistryEntry) -> list[str]:
        """From the registry, which also knows them while the board is offline."""
        state = self.hass.states.get(light.entity_id)
        return (light.capabilities or {}).get("effect_list") or (state.attributes.get("effect_list") if state else None) or []

    def _light_name(self, light: er.RegistryEntry) -> str:
        device = dr.async_get(self.hass).async_get(light.device_id) if light.device_id else None
        return light.name or (device.name_by_user or device.name if device else None) or light.original_name or light.entity_id

    def _board_mac(self, light: er.RegistryEntry) -> str | None:
        device = dr.async_get(self.hass).async_get(light.device_id) if light.device_id else None
        macs = [value for kind, value in device.connections if kind == dr.CONNECTION_NETWORK_MAC] if device else []
        return macs[0].upper() if macs else None

    async def async_step_esphome(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The board's light and how the curtain hangs on it: for a new curtain, or for one that moves to the wire."""
        lights = self._board_lights()
        reconfigure = self.source == SOURCE_RECONFIGURE
        if not lights:
            return self.async_abort(reason="no_lights_found")
        if user_input is not None and user_input[CONF_LIGHT] in lights:
            light = lights[user_input[CONF_LIGHT]]
            data = {
                CONF_CONNECTION: CONNECTION_ESPHOME,
                CONF_LIGHT: light.id,
                CONF_FIRST_STRAND: user_input[CONF_FIRST_STRAND],
                CONF_FEEDS: int(user_input[CONF_FEEDS]),
                CONF_LED_BOOST: float(user_input[CONF_LED_BOOST]),
            }
            if reconfigure:
                entry = self._get_reconfigure_entry()
                return self.async_update_reload_and_abort(entry, data={CONF_ADDRESS: entry.data[CONF_ADDRESS], **data})
            address = self._board_mac(light)
            if address is None:
                return self.async_abort(reason="no_address")
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=self._light_name(light), data={CONF_ADDRESS: address, **data})

        now = self._get_reconfigure_entry().data if reconfigure else {}
        light = now.get(CONF_LIGHT) if now.get(CONF_LIGHT) in lights else next(iter(lights))
        choice = [SelectOptionDict(value=key, label=f"{self._light_name(e)} ({e.entity_id})") for key, e in lights.items()]
        schema = vol.Schema(
            {
                vol.Required(CONF_LIGHT, default=light): SelectSelector(
                    SelectSelectorConfig(options=choice, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_FIRST_STRAND, default=now.get(CONF_FIRST_STRAND, RIGHT)): SelectSelector(
                    SelectSelectorConfig(options=[RIGHT, LEFT], translation_key="first_strand", mode=SelectSelectorMode.LIST)
                ),
                vol.Required(CONF_FEEDS, default=str(now.get(CONF_FEEDS, 1))): SelectSelector(
                    SelectSelectorConfig(options=["1", "2"], translation_key="feeds", mode=SelectSelectorMode.LIST)
                ),
                vol.Required(CONF_LED_BOOST, default=now.get(CONF_LED_BOOST, 1.5)): NumberSelector(
                    NumberSelectorConfig(min=1, max=3, step=0.1, mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="esphome", data_schema=schema)

    # ------------------------------------------------------------------ another connection
    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if is_by_wire(self._get_reconfigure_entry()):
            return self.async_show_menu(step_id="reconfigure", menu_options=["esphome", "back_to_bluetooth"])
        return await self.async_step_esphome()

    async def async_step_back_to_bluetooth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only for a curtain whose controller is there: the address of one that was added by wire is its board's."""
        entry = self._get_reconfigure_entry()
        address = entry.data[CONF_ADDRESS].upper()
        in_range = {i.address.upper() for i in async_discovered_service_info(self.hass, connectable=True) if is_curtain(i)}
        if address not in in_range:
            return self.async_abort(reason="not_in_range")
        if self._in_hello_fairy(address):
            return self.async_abort(reason="hello_fairy_in_use")
        return self.async_update_reload_and_abort(entry, data={CONF_ADDRESS: address})
