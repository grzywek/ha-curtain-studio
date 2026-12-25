"""A fake board: ESPHome's light in Home Assistant and the network port that receives the pictures. Nothing leaves the test."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio.clock import TimeSource
from custom_components.curtain_studio.wire import EFFECT, WiredLink

BOARD = "CC:CC:CC:CC:CC:03"
HOST = "192.0.2.7"  # an address for documentation: it belongs to nobody
EFFECTS = ["None", EFFECT, "Rainbow", "Twinkle"]


class FakeBoard:
    """Takes pictures only while its light runs the effect "Curtain Studio", as the real one does.

    `deaf`: it refuses them although the light says so. `calls` are the light's service calls, `packets` what arrived."""

    def __init__(self, hass: HomeAssistant, time: TimeSource, *, name: str = "Living room curtain", mac: str = BOARD) -> None:
        self.hass = hass
        self.time = time
        self.deaf = self.unreachable = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.packets: list[tuple[float, bytes]] = []
        self.refused: Any = None
        self.opened: list[tuple[str, int]] = []
        self.closed = 0
        self.entry = MockConfigEntry(domain="esphome", unique_id=mac.lower(), data={"host": HOST, "port": 6053}, title=name)
        self.entry.add_to_hass(hass)
        self.device = dr.async_get(hass).async_get_or_create(
            config_entry_id=self.entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, mac)}, name=name
        )
        self.light = er.async_get(hass).async_get_or_create(
            "light", "esphome", f"{mac}-light-curtain", config_entry=self.entry, device_id=self.device.id,
            original_name="Curtain", capabilities={"effect_list": EFFECTS}, suggested_object_id=name,
        )
        self.entity_id = self.light.entity_id
        self.report("off")
        self.listen()

    def listen(self) -> None:
        """Take light.turn_on and turn_off, also from a light platform that is set up later (call it again then)."""
        for service in ("turn_on", "turn_off"):
            self.hass.services.async_register("light", service, self._serve)

    def report(self, state: str, effect: str | None = None, brightness: int | None = None) -> None:
        """The light's state, as ESPHome reports it. A test calls it for what a person does."""
        attributes = {} if state == "unavailable" else {"effect_list": EFFECTS, "effect": effect, "brightness": brightness}
        self.hass.states.async_set(self.entity_id, state, attributes)

    async def _serve(self, call: ServiceCall) -> None:
        entities = call.data["entity_id"]
        assert self.entity_id in ([entities] if isinstance(entities, str) else entities)
        data = {k: v for k, v in call.data.items() if k != "entity_id"}
        self.calls.append((call.service, data))
        if call.service == "turn_off":
            self.report("off")
        else:
            self.report("on", data.get("effect"), data.get("brightness"))

    @property
    def takes_pictures(self) -> bool:
        state = self.hass.states.get(self.entity_id)
        return state.state == "on" and state.attributes["effect"] == EFFECT and not self.deaf

    # ------------------------------------------------------------------ the network port
    async def open(self, host: str, port: int, refused: Any) -> FakeBoard:
        self.opened.append((host, port))
        if self.unreachable:
            raise OSError("no route to host")
        self.refused = refused
        return self

    def sendto(self, data: bytes) -> None:
        if self.takes_pictures:
            self.packets.append((self.time.now(), bytes(data)))
        else:
            self.refused(ConnectionRefusedError("[Errno 111] Connection refused"))

    def close(self) -> None:
        self.closed += 1

    # ------------------------------------------------------------------ reading
    def link(self, address: str = BOARD, **options: Any) -> WiredLink:
        return WiredLink(self.hass, address, "Living room", self.light.id, connect=self.open, time=self.time, **options)

    @property
    def times(self) -> list[float]:
        return [at for at, _data in self.packets]

    def lit(self, number: int = -1, first: str = "right") -> dict[tuple[int, int], tuple[int, int, int]]:
        """The LEDs of a picture that are not dark, by column and row as seen from the front."""
        data = self.packets[number][1]
        assert data[:2] == bytes((2, 255)) and len(data) == 1202
        out = {}
        for i in range(400):
            strand, y = divmod(i, 20)
            color = tuple(data[2 + i * 3 : 5 + i * 3])
            if any(color):
                out[strand if first == "left" else 19 - strand, y] = color
        return out

    def rows(self, number: int = -1, first: str = "right") -> bytes:
        """A picture as it was before the wiring: red, green and blue in rows from the top left."""
        data = self.packets[number][1][2:]
        out = bytearray(1200)
        for i in range(400):
            strand, y = divmod(i, 20)
            x = strand if first == "left" else 19 - strand
            out[(y * 20 + x) * 3 : (y * 20 + x) * 3 + 3] = data[i * 3 : i * 3 + 3]
        return bytes(out)

    def showing(self, at: float, first: str = "right") -> bytes:
        """The last picture that was sent at `at` or before."""
        return self.rows(max(k for k, sent in enumerate(self.times) if sent <= at + 1e-9), first)

    def light_sum(self, number: int = -1) -> int:
        return sum(self.packets[number][1][2:])
