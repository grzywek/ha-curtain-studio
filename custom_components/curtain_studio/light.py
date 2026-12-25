"""The curtain as a light: power, solid colour, brightness and effects.

Effects are Curtain Studio's animated effects plus, on Bluetooth, the curtain's own
built-in scenes ("Built-in 17 · Fireworks").
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as proto
from .ble import CurtainLinkError
from .effects import effect_list
from .entity import EngineEntity


def _scene_label(number: int) -> str:
    name = proto.SCENE_NAMES.get(number)
    return f"Built-in {number} · {name}" if name else f"Built-in {number}"


EFFECTS: dict[str, dict[str, Any]] = {e["name"]: {"type": "effect", "effect": e["id"]} for e in effect_list()}
SCENES: dict[str, int] = {_scene_label(n): n for n in range(1, proto.SCENES + 1)}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([CurtainLight(entry.runtime_data)])


class CurtainLight(EngineEntity, LightEntity):
    _attr_name = None  # the device's name
    _attr_color_mode = ColorMode.HS
    _attr_supported_color_modes = {ColorMode.HS}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = [*EFFECTS, *SCENES]

    def __init__(self, engine) -> None:
        super().__init__(engine, "light")
        if not engine.capabilities["scenes"]:
            self._attr_effect_list = list(EFFECTS)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.engine.link.add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.engine.link.available

    @property
    def is_on(self) -> bool | None:
        power = self.engine.link.state.get("power")
        if power is None and self.engine.running:
            return True
        return power

    @property
    def brightness(self) -> int:
        return round(self.engine.brightness * 255 / 100)

    @property
    def hs_color(self) -> tuple[float, float] | None:
        state = self.engine.link.state
        if state.get("mode") == proto.MODE_COLOR and "hue" in state:
            return float(state["hue"]), float(state.get("saturation", 100))
        return None

    @property
    def effect(self) -> str | None:
        engine = self.engine
        job = engine.status.get("job") or ""
        if engine.running and job.startswith("effect "):
            effect_id = job.split(" ", 1)[1]
            for name, action in EFFECTS.items():
                if action["effect"] == effect_id:
                    return name
        scene = engine.link.state.get("scene")
        if engine.link.state.get("mode") == proto.MODE_SCENE and scene in range(1, proto.SCENES + 1):
            return _scene_label(scene)
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        engine = self.engine
        try:
            if ATTR_BRIGHTNESS in kwargs:
                level = max(1, round(kwargs[ATTR_BRIGHTNESS] * 100 / 255))
                if ATTR_HS_COLOR in kwargs or ATTR_EFFECT in kwargs:
                    engine.brightness = level
                else:
                    if engine.link.state.get("power") is False:
                        await engine.turn_on()
                    await engine.set_brightness(level)
            if ATTR_EFFECT in kwargs:
                name = kwargs[ATTR_EFFECT]
                if name in SCENES:
                    await engine.play({"type": "scene", "scene": SCENES[name]}, name=name)
                elif name in EFFECTS:
                    await engine.play(EFFECTS[name], name=name)
                else:
                    raise HomeAssistantError(f"Unknown effect {name!r}")
            elif ATTR_HS_COLOR in kwargs:
                hue, saturation = kwargs[ATTR_HS_COLOR]
                await engine.set_color(hue, saturation)
            elif ATTR_BRIGHTNESS not in kwargs:
                await engine.turn_on()
        except CurtainLinkError as err:
            raise HomeAssistantError(str(err)) from err
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self.engine.turn_off()
        except CurtainLinkError as err:
            raise HomeAssistantError(str(err)) from err
        self.async_write_ha_state()
