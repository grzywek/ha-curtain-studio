"""The other lights of the home while the countdown shows (docs/adr/046): those that are on get dimmer, go out for midnight, and come back afterwards.

These are lights that Home Assistant switches: a lamp in the kitchen, or one of the room's lamps that somebody uses as normal light. Lamps that play along with music or the television
get dimmer through `Lighting.dim`, and a command here would take them out of the show, so they are left out. A light that somebody touches meanwhile stays as he left it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

import voluptuous as vol
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)

SOFTLY_S = 1.0
SAME = 6  # of 255: a light may report another brightness than it was asked for
OUT = 0


class Others:
    """What the lights were like, and what they were asked for."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._before: dict[str, State] = {}
        self._asked: dict[str, int] = {}  # a brightness, or OUT

    def _lit(self, lights: Iterable[str]) -> list[State]:
        return [state for light in lights if (state := self.hass.states.get(light)) is not None and state.state == STATE_ON]

    async def dim(self, lights: Iterable[str], share: float) -> None:
        """Those that are on give this share of their light, also those that `out` has switched off. One that can only be on or off stays on."""
        steps = []
        for light in [light for light, asked in self._asked.items() if asked == OUT]:
            was, now = self._before[light], self.hass.states.get(light)
            bright = was.attributes.get("brightness")
            if now is None or now.state != STATE_OFF or bright is None:
                del self._before[light], self._asked[light]  # it is as he wants it, or it only has to be on again
                if now is not None and now.state == STATE_OFF:
                    steps.append(self._call(light, "turn_on"))
                continue
            self._asked[light] = max(1, round(bright * share))
            steps.append(self._call(light, "turn_on", brightness=self._asked[light], transition=SOFTLY_S))
        for state in self._lit(lights):
            bright = state.attributes.get("brightness")
            if bright is None or state.entity_id in self._before:
                continue
            self._before[state.entity_id], self._asked[state.entity_id] = state, max(1, round(bright * share))
            steps.append(self._call(state.entity_id, "turn_on", brightness=self._asked[state.entity_id], transition=SOFTLY_S))
        await asyncio.gather(*steps)

    async def out(self, lights: Iterable[str]) -> None:
        """All that are on go out."""
        steps = []
        for state in self._lit(lights):
            self._before.setdefault(state.entity_id, state)
            self._asked[state.entity_id] = OUT
            steps.append(self._call(state.entity_id, "turn_off"))
        await asyncio.gather(*steps)

    async def back(self) -> None:
        """Every light as it was. Safe to call more than once."""
        before, asked = self._before, self._asked
        self._before, self._asked = {}, {}
        steps = []
        for light, was in before.items():
            now = self.hass.states.get(light)
            if now is None:
                continue
            if asked[light] == OUT:
                untouched = now.state == STATE_OFF
            else:
                untouched = now.state == STATE_ON and abs((now.attributes.get("brightness") or 0) - asked[light]) <= SAME
            if untouched:
                bright = was.attributes.get("brightness")
                steps.append(self._call(light, "turn_on", **({} if bright is None else {"brightness": bright, "transition": SOFTLY_S})))
        await asyncio.gather(*steps)

    async def _call(self, light: str, service: str, **data: float) -> None:
        try:
            await self.hass.services.async_call("light", service, {"entity_id": light, **data}, blocking=True, context=Context())
        except (HomeAssistantError, vol.Invalid) as err:
            _LOGGER.warning("%s did not follow the countdown: %s", light, err)


__all__ = ["Others"]
