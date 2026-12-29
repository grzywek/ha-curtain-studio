"""Adding a curtain and changing its connection (docs/adr/014), and what Home Assistant gets for each kind."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio import resolve_engine
from custom_components.curtain_studio.clock import REAL_TIME
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.wire import EFFECT
from custom_components.curtain_studio.wired_player import WiredEngine

from .conftest import HOME
from .test_setup import FakeLink, setup_two_curtains
from .wire_fakes import BOARD, FakeBoard

FLOW = "custom_components.curtain_studio.config_flow"
WIRE = {"first_strand": "left", "feeds": "2", "led_boost": 1.8}


def seen(address: str) -> SimpleNamespace:
    return SimpleNamespace(address=address, name="Hello Fairy-0001", service_uuids=[])


@pytest.fixture
def board(hass: HomeAssistant):
    """A board whose light and port are fakes, in a Home Assistant without Bluetooth and without the page."""
    hass.config.components.update({"bluetooth_adapters", "frontend", "panel_custom", "http", "websocket_api"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    board = FakeBoard(hass, REAL_TIME)
    board.in_range = []
    with (
        patch("custom_components.curtain_studio.wire.open_port", board.open),
        patch("custom_components.curtain_studio.CurtainLink", FakeLink),
        patch("custom_components.curtain_studio.panel_custom.async_register_panel", AsyncMock()),
        patch(f"{FLOW}.async_discovered_service_info", lambda *_a, **_k: board.in_range),
    ):
        yield board


async def start(hass: HomeAssistant, source: str = "user", **context: Any) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": source, **context})


async def choose(hass: HomeAssistant, flow: dict[str, Any], step: str) -> dict[str, Any]:
    return await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": step})


async def submit(hass: HomeAssistant, flow: dict[str, Any], **data: Any) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def add_by_wire(hass: HomeAssistant, board: FakeBoard) -> MockConfigEntry:
    form = await choose(hass, await start(hass), "esphome")
    result = await submit(hass, form, light=board.light.id, **WIRE)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    board.listen()  # the light platform has registered its own services meanwhile
    return result["result"]


# ------------------------------------------------------------------ adding
async def test_a_curtain_by_wire_takes_its_address_from_the_board(hass: HomeAssistant, board) -> None:
    menu = await start(hass)
    assert menu["type"] is FlowResultType.MENU and menu["menu_options"] == ["nearby", "esphome"]
    entry = await add_by_wire(hass, board)
    assert entry.title == "Living room curtain" and entry.unique_id == BOARD
    assert dict(entry.data) == {
        "address": BOARD, "connection": "esphome", "light": board.light.id, "first_strand": "left", "feeds": 2, "led_boost": 1.8,
    }
    engine = entry.runtime_data
    assert isinstance(engine, WiredEngine)
    assert (engine.link.first_strand, engine.link.feeds, engine.link.led_boost) == ("left", 2, 1.8)


async def test_a_curtain_on_bluetooth_is_added_as_before(hass: HomeAssistant, board) -> None:
    board.in_range = [seen(HOME)]
    form = await choose(hass, await start(hass), "nearby")
    result = await submit(hass, form, address=HOME)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(result["result"].data) == {"address": HOME}
    assert result["result"].title == "Hello Fairy-0001"


async def test_only_free_lights_that_take_pictures_are_offered(hass: HomeAssistant, board) -> None:
    registry = er.async_get(hass)
    other = registry.async_get_or_create(
        "light", "esphome", "lamp", config_entry=board.entry, device_id=board.device.id, capabilities={"effect_list": ["Rainbow"]}
    )
    registry.async_get_or_create("light", "hue", "bulb", capabilities={"effect_list": [EFFECT]})
    board.report("unavailable")  # the registry knows the effects also while the board is offline
    form = await choose(hass, await start(hass), "esphome")
    options = form["data_schema"].schema["light"].config["options"]
    assert [o["value"] for o in options] == [board.light.id] and other.id != board.light.id
    await submit(hass, form, light=board.light.id, **WIRE)
    again = await choose(hass, await start(hass), "esphome")
    assert (again["type"], again["reason"]) == (FlowResultType.ABORT, "no_lights_found")


# ------------------------------------------------------------------ changing the connection
async def test_a_curtain_moves_to_the_wire_and_back_and_stays_the_same_curtain(hass: HomeAssistant, board) -> None:
    view = {"x": 3, "y": 5, "width": 15, "height": 15, "mirror": True, "flip_vertical": False, "size": "fit"}
    entry = MockConfigEntry(domain=DOMAIN, unique_id=HOME, data={"address": HOME}, options={"view": view}, title="Hello Fairy-0001")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert type(entry.runtime_data) is CurtainEngine
    registry = er.async_get(hass)
    before = {e.unique_id: e.id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0].id

    form = await start(hass, "reconfigure", entry_id=entry.entry_id)
    assert form["step_id"] == "esphome"
    done = await submit(hass, form, light=board.light.id, **WIRE)
    assert done["reason"] == "reconfigure_successful"
    engine = entry.runtime_data
    assert isinstance(engine, WiredEngine) and entry.state is ConfigEntryState.LOADED
    assert engine.address == HOME and engine.view.as_dict() == view
    assert resolve_engine(hass, HOME) is engine
    after = {e.unique_id: e.id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    assert before.items() - after.items() == {(f"{HOME}_profile", before[f"{HOME}_profile"])}  # there is no speed profile by wire
    assert dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0].id == device

    # The settings can be changed the same way, starting from those stored.
    menu = await start(hass, "reconfigure", entry_id=entry.entry_id)
    assert menu["menu_options"] == ["esphome", "back_to_bluetooth"]
    form = await choose(hass, menu, "esphome")
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults == {"light": board.light.id, **WIRE}
    await submit(hass, form, light=board.light.id, first_strand="right", feeds="1", led_boost=1.5)
    assert entry.data["first_strand"] == "right" and entry.data["feeds"] == 1

    # Back: only when the controller is there.
    menu = await start(hass, "reconfigure", entry_id=entry.entry_id)
    assert (await choose(hass, menu, "back_to_bluetooth"))["reason"] == "not_in_range"
    board.in_range = [seen(HOME)]
    menu = await start(hass, "reconfigure", entry_id=entry.entry_id)
    assert (await choose(hass, menu, "back_to_bluetooth"))["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert dict(entry.data) == {"address": HOME} and entry.options["view"] == view
    assert type(entry.runtime_data) is CurtainEngine


# ------------------------------------------------------------------ in Home Assistant
async def test_old_entries_without_a_connection_stay_on_bluetooth(hass: HomeAssistant) -> None:
    entries = await setup_two_curtains(hass)
    assert all(type(e.runtime_data) is CurtainEngine and "connection" not in e.data for e in entries)


async def test_the_curtains_light_and_the_boards_light_are_two_devices(hass: HomeAssistant, board) -> None:
    entry = await add_by_wire(hass, board)
    devices = dr.async_get(hass)
    # The third one, "Curtain Studio", has the lighting mode, which belongs to the home and to no curtain.
    own = [d for d in dr.async_entries_for_config_entry(devices, entry.entry_id) if (DOMAIN, "home") not in d.identifiers]
    assert [d.id for d in own] != [board.device.id] and len(own) == 1
    registry = er.async_get(hass)
    light = next(e for e in er.async_entries_for_config_entry(registry, entry.entry_id) if e.domain == "light")
    effects = hass.states.get(light.entity_id).attributes["effect_list"]
    assert "Fire" in effects and not any(e.startswith("Built-in") for e in effects)
    assert not any(e.unique_id.endswith("_profile") for e in er.async_entries_for_config_entry(registry, entry.entry_id))
    # Both lights mean the curtain.
    assert resolve_engine(hass, light.entity_id) is resolve_engine(hass, board.entity_id) is entry.runtime_data


async def test_the_curtains_light_follows_the_board(hass: HomeAssistant, board) -> None:
    entry = await add_by_wire(hass, board)
    light = next(e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) if e.domain == "light")
    assert hass.states.get(light).state == "off"
    await entry.runtime_data.set_color(0, 100)
    await hass.async_block_till_done()
    assert hass.states.get(light).state == "on" and hass.states.get(light).attributes["hs_color"] == (0, 100)
    board.report("unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(light).state == "unavailable"


async def test_unloading_lets_go_of_the_board(hass: HomeAssistant, board) -> None:
    entry = await add_by_wire(hass, board)
    link = entry.runtime_data.link
    await entry.runtime_data.set_color(0, 100)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert board.closed == 1 and link._task is None and not link._unsubs


async def test_diagnostics_hold_no_network_address(hass: HomeAssistant, board) -> None:
    from custom_components.curtain_studio.diagnostics import async_get_config_entry_diagnostics

    entry = await add_by_wire(hass, board)
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["link"]["connection"] == "esphome" and data["link"]["light"] == board.entity_id
    assert "192.0.2" not in json.dumps(data, default=str)


# ------------------------------------------------------------------ texts
def test_every_step_reason_and_choice_has_a_text() -> None:
    folder = Path(__file__).parent.parent / "custom_components/curtain_studio"
    strings = json.loads((folder / "strings.json").read_text())
    assert strings == json.loads((folder / "translations/en.json").read_text())
    config, source = strings["config"], (folder / "config_flow.py").read_text()
    for step in ("user", "nearby", "esphome", "confirm", "reconfigure"):
        assert step in config["step"], step
    assert {"nearby", "esphome"} == config["step"]["user"]["menu_options"].keys()
    assert {"esphome", "back_to_bluetooth"} == config["step"]["reconfigure"]["menu_options"].keys()
    assert {"light", *WIRE} == config["step"]["esphome"]["data"].keys()
    for reason in {part.split('"')[0] for part in source.split('reason="')[1:]} | {"reconfigure_successful", "already_configured"}:
        assert reason in config["abort"], reason
