"""Two curtains set up side by side: separate devices, entities and schedule switches."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio.const import DOMAIN

from .conftest import GARAGE, HOME


class FakeLink:
    """CurtainLink without Bluetooth: never connects, reports nothing."""

    def __init__(self, hass: HomeAssistant, address: str, name: str) -> None:
        self.address = address
        self.name = name
        self.info = None
        self.state: dict[str, Any] = {}
        self.available = False
        self.connected = False
        self.last_error = None

    def add_listener(self, cb):
        return lambda: None

    def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass


async def setup_two_curtains(hass: HomeAssistant) -> list[MockConfigEntry]:
    # Curtain Studio's dependencies serve the page; they are not under test here.
    hass.config.components.update({"bluetooth_adapters", "frontend", "panel_custom", "http", "websocket_api"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    entries = []
    for address, title in ((HOME, "Hello Fairy-0001"), (GARAGE, "Hello Fairy-0002")):
        entry = MockConfigEntry(domain=DOMAIN, unique_id=address, data={"address": address}, title=title)
        entry.add_to_hass(hass)
        entries.append(entry)
    with (
        patch("custom_components.curtain_studio.CurtainLink", FakeLink),
        patch("custom_components.curtain_studio.panel_custom.async_register_panel", AsyncMock()),
    ):
        # Setting up the integration sets up every entry it has.
        assert await hass.config_entries.async_setup(entries[0].entry_id)
        await hass.async_block_till_done()
    return entries


async def test_each_curtain_gets_its_own_device_and_switch(hass: HomeAssistant) -> None:
    entries = await setup_two_curtains(hass)
    assert all(e.state is ConfigEntryState.LOADED for e in entries)

    devices = dr.async_get(hass)
    names = {devices.async_get_device_by_identifier((DOMAIN, e.unique_id), e.entry_id).name for e in entries}
    # Before 2.4 both devices were called "Curtain Studio".
    assert names == {"Hello Fairy-0001", "Hello Fairy-0002"}

    entities = er.async_get(hass)
    switches = sorted(
        e.entity_id for e in entities.entities.values() if e.platform == DOMAIN and e.domain == "switch" and e.unique_id not in ("television", "light_with_music", "countdown")  # the home has one of each
    )
    assert len(switches) == 2

    scheduler = hass.data[DOMAIN]["scheduler"]
    await scheduler.save({"enabled": True, "rules": []})
    await hass.services.async_call("switch", "turn_off", {"entity_id": switches[1]}, blocking=True)
    await hass.async_block_till_done()
    states = [hass.states.get(s).state for s in switches]
    assert sorted(states) == ["off", "on"]


async def test_renamed_device_name_reaches_the_page(hass: HomeAssistant) -> None:
    entries = await setup_two_curtains(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_device_by_identifier((DOMAIN, GARAGE), entries[1].entry_id)
    devices.async_update_device(device.id, name_by_user="Garage")
    engine = hass.data[DOMAIN]["engines"][GARAGE]
    assert engine.snapshot()["name"] == "Garage"
