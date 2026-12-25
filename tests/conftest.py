"""Shared fixtures: two fake curtains (home and garage) without Bluetooth."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.player import CurtainEngine

pytest_plugins = "pytest_homeassistant_custom_component"

HOME = "AA:AA:AA:AA:AA:01"
GARAGE = "BB:BB:BB:BB:BB:02"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class FakeEngine:
    """Stands in for CurtainEngine: records what it was asked to do."""

    def __init__(self, address: str, name: str) -> None:
        self.address = address
        self.name = name
        self.display_name = name
        self.job_serial = 0
        self.running = False
        self.status: dict[str, Any] = {"error": None}
        self.brightness = 100
        self.played: list[tuple[dict[str, Any], str, str | None, float | None]] = []
        self.stopped = 0
        self.fail: Exception | None = None
        self.link = SimpleNamespace(info=None)
        self.capabilities = CurtainEngine.capabilities

    async def play(self, action, *, duration=None, job=None, origin="manual", name=None) -> int:
        if self.fail is not None:
            if action.get("type") in ("off", "scene", "music"):
                # Like CurtainEngine.turn_off/native: the job serial moves before the Bluetooth call fails.
                self.job_serial += 1
            raise self.fail
        self.job_serial += 1
        self.played.append((action, origin, name, duration))
        return self.job_serial

    async def play_frames(self, frames, **kwargs) -> None:
        await self.play({"type": "frames", "count": len(frames)}, origin="manual")

    async def stop(self) -> None:
        if self.fail is not None:
            raise self.fail
        self.stopped += 1

    def _changed(self, **values: Any) -> None:
        self.status.update(values)


@pytest.fixture
def curtains(hass: HomeAssistant) -> dict[str, Any]:
    """Two fake curtains, each with a config entry, a device and a light entity."""
    pool = hass.data.setdefault(DOMAIN, {}).setdefault("engines", {})
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    out: dict[str, Any] = {}
    for key, address, name in (("home", HOME, "Home"), ("garage", GARAGE, "Garage")):
        entry = MockConfigEntry(domain=DOMAIN, unique_id=address, data={"address": address}, title=name)
        entry.add_to_hass(hass)
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, address)}, name=name
        )
        light = entities.async_get_or_create(
            "light", DOMAIN, f"{address}_light", device_id=device.id, config_entry=entry
        )
        engine = FakeEngine(address, name)
        pool[address] = engine
        out[key] = SimpleNamespace(engine=engine, device=device, light=light.entity_id, entry=entry)
    return out
