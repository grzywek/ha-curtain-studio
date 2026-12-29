"""Fixtures: what a show drives. A curtain over its CurtainEngine, a Home Assistant light.

A fixture knows its limits (FixtureProfile, see budget.py) and how to turn a
look into commands. Timing is the runner's job (runner.py).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .budget import FixtureProfile
from .showmodel import KIND_CURTAIN, KIND_LIGHT

if TYPE_CHECKING:
    from .player import CurtainEngine

_LOGGER = logging.getLogger(__name__)

COLOR_MODES = ("hs", "xy", "rgb", "rgbw", "rgbww")


class CurtainFixture:
    """A curtain in a show. The whole show runs on it as one engine job."""

    kind = KIND_CURTAIN

    def __init__(self, engine: CurtainEngine, settings: dict[str, Any], *, brightness_packet: bool) -> None:
        self.engine = engine
        self.id = engine.address
        # A curtain by wire always dims its picture cleanly, whatever the Brightness test once found on Bluetooth.
        by_wire = not engine.capabilities["brightness_test"]
        self.settings = {**settings, "brightness_flicker": False} if by_wire else settings
        self.brightness_packet = brightness_packet or by_wire

    @property
    def name(self) -> str:
        return self.engine.display_name

    @property
    def offset(self) -> float:
        return self.settings.get("offset_ms", 0) / 1000.0

    def profile(self) -> FixtureProfile:
        return FixtureProfile(
            id=self.id,
            name=self.name,
            kind=KIND_CURTAIN,
            budget=self.settings["budget"],
            relay=False,
            strobe_max_hz=self.settings["strobe_max_hz"],
            offset_ms=self.settings.get("offset_ms", 0),
            brightness_packet=self.brightness_packet,
            upload=self.engine.upload_model,
            profile=self.engine.profile,
            scenes=self.engine.capabilities["scenes"],
        )


def light_capabilities(hass: HomeAssistant, entity_id: str, *, relay: bool = False) -> frozenset[str]:
    """What a light can do, from its supported_color_modes (and effect_list)."""
    if relay:
        return frozenset()
    state = hass.states.get(entity_id)
    if state is None:
        return frozenset()
    modes = set(state.attributes.get("supported_color_modes") or [])
    caps: set[str] = set()
    if modes - {"onoff"}:
        caps.add("brightness")
    if modes & set(COLOR_MODES):
        caps.add("color")
    if "color_temp" in modes:
        caps.add("color_temp")
    if state.attributes.get("effect_list"):
        caps.add("effect")
    return frozenset(caps)


class LightFixture:
    """A Home Assistant light (or light group) in a show, driven through light.turn_on/turn_off."""

    kind = KIND_LIGHT

    def __init__(self, hass: HomeAssistant, entity_id: str, settings: dict[str, Any]) -> None:
        self.hass = hass
        self.id = entity_id
        self.entity_id = entity_id
        self.settings = settings
        self.relay = bool(settings.get("relay"))
        self.capabilities = light_capabilities(hass, entity_id, relay=self.relay)

    @property
    def name(self) -> str:
        state = self.hass.states.get(self.entity_id)
        return state.name if state is not None else self.entity_id

    @property
    def offset(self) -> float:
        return self.settings.get("offset_ms", 0) / 1000.0

    def profile(self) -> FixtureProfile:
        return FixtureProfile(
            id=self.id,
            name=self.name,
            kind=KIND_LIGHT,
            budget=self.settings["budget"],
            relay=self.relay,
            strobe_max_hz=self.settings["strobe_max_hz"],
            offset_ms=self.settings.get("offset_ms", 0),
            capabilities=self.capabilities,
        )

    # ----------------------------------------------------------- commands
    def look_call(
        self, look: dict[str, Any], level: float | None, *, transition: float | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The light service call for a look; `level` (0-100 %) comes from the brightness track."""
        if look["type"] == "off" or (level is not None and level <= 0 and "brightness" in self.capabilities):
            data: dict[str, Any] = {}
            if transition and "brightness" in self.capabilities:
                data["transition"] = transition
            return "turn_off", data
        data = {}
        caps = self.capabilities
        if level is None:
            level = look.get("brightness")
        if level is not None and "brightness" in caps:
            data["brightness_pct"] = round(max(0.0, min(100.0, level)))
        color = look.get("color")
        if color is not None and "color" in caps:
            if isinstance(color, list):
                data["rgb_color"] = list(color)
            elif color.startswith("#"):
                data["rgb_color"] = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
            else:
                data["color_name"] = color
        elif look.get("kelvin") is not None and "color_temp" in caps:
            data["color_temp_kelvin"] = look["kelvin"]
        if look.get("effect") and "effect" in caps:
            data["effect"] = look["effect"]
        if transition is None:
            transition = look.get("transition")
        if transition is not None and "brightness" in caps:
            data["transition"] = transition
        return "turn_on", data

    def level_call(self, level: float, transition: float) -> tuple[str, dict[str, Any]]:
        """A brightness step or fade; 0 % switches the light off."""
        if level <= 0:
            return "turn_off", ({"transition": transition} if transition else {})
        data: dict[str, Any] = {"brightness_pct": round(min(100.0, level))}
        if transition:
            data["transition"] = transition
        return "turn_on", data

    def flash_calls(self, peak: float, base: float, fall: float) -> list[tuple[str, dict[str, Any]]]:
        """An accent: up to `peak` at once, then back to `base` (off when base is 0)."""
        if "brightness" not in self.capabilities:
            return [("turn_on", {}), ("turn_off", {})] if base <= 0 else [("turn_off", {}), ("turn_on", {})]
        up = ("turn_on", {"brightness_pct": round(min(100.0, peak)), "transition": 0})
        if base <= 0:
            return [up, ("turn_off", {"transition": round(fall, 2)})]
        return [up, ("turn_on", {"brightness_pct": round(min(100.0, base)), "transition": round(fall, 2)})]

    async def call(self, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(
            "light", service, {"entity_id": self.entity_id, **data}, blocking=True
        )


class LightSnapshot:
    """The lights' state before a show, kept as a scene (scene.create) and restored at its end."""

    def __init__(self, hass: HomeAssistant, scene_id: str, entities: list[str], *, context: Context | None = None) -> None:
        self.hass = hass
        self.scene_id = scene_id
        self.context = context  # so that whoever watches the lights knows these calls
        self.entities = list(dict.fromkeys(entities))
        self.taken = False

    async def take(self) -> None:
        if not self.entities:
            return
        if not self.hass.services.has_service("scene", "create"):
            raise HomeAssistantError(
                "Shows with lights restore them afterwards through scene.create; "
                "add the scene integration (scene: in configuration.yaml, part of default_config)"
            )
        await self.hass.services.async_call(
            "scene", "create", {"scene_id": self.scene_id, "snapshot_entities": self.entities}, blocking=True, context=self.context
        )
        self.taken = True

    async def restore(self) -> None:
        """Put the lights back and remove the temporary scene. Raises when the restore failed."""
        if not self.taken:
            return
        self.taken = False
        await self.hass.services.async_call("scene", "turn_on", {"entity_id": f"scene.{self.scene_id}"}, blocking=True, context=self.context)
        await self._remove()

    async def forget(self) -> None:
        """Remove the temporary scene and leave the lights as they are."""
        if self.taken:
            self.taken = False
            await self._remove()

    async def _remove(self) -> None:
        scene = f"scene.{self.scene_id}"
        try:
            await self.hass.services.async_call("scene", "delete", {"entity_id": scene}, blocking=True, context=self.context)
        except HomeAssistantError as err:
            # Only the temporary scene stays, until the next restart.
            _LOGGER.warning("Curtain Studio could not remove %s: %s", scene, err)
