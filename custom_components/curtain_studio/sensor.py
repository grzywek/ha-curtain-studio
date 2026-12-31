"""Engine status sensor."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import EngineEntity
from .showing import showing


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([StatusSensor(entry.runtime_data), NowShowingSensor(entry.runtime_data)])


class StatusSensor(EngineEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "playing", "testing"]
    _attr_icon = "mdi:led-strip-variant"

    def __init__(self, engine) -> None:
        super().__init__(engine, "status")

    @property
    def native_value(self) -> str:
        return self.engine.status["state"]

    @property
    def extra_state_attributes(self) -> dict:
        s = self.engine.status
        return {
            "job": s["job"],
            "fps": s["fps"],
            "last_upload_s": s["last_upload_s"],
            "avg_upload_s": s["avg_upload_s"],
            "frames_sent": s["frames_sent"],
            "error": s["error"],
            "profile": self.engine.profile,
            "brightness": self.engine.brightness,
            "address": self.engine.address,
            "origin": s.get("origin"),
            "item": s.get("item"),
        }


class NowShowingSensor(EngineEntity, SensorEntity):
    """What the curtain shows: library item, playlist step, effect, scene..."""

    _attr_icon = "mdi:television-play"

    def __init__(self, engine) -> None:
        super().__init__(engine, "now_showing")

    @property
    def native_value(self) -> str | None:
        s = self.engine.status
        return (s.get("item") or s.get("job") or "")[:250] or None

    @property
    def extra_state_attributes(self) -> dict:
        return {"origin": self.engine.status.get("origin"), "job": self.engine.status.get("job"), **showing(self.hass, self.engine)}
