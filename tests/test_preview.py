"""The page's stage mirrors the curtain during a show (owner feedback on 2.6.0: the stage did not show what the
curtain showed). Through Home Assistant's real websocket client: the runner's uploads, a show's native looks and
its brightness steps reach a subscriber, and the show status carries what the show card and light chips need."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio import ws_subscribe
from custom_components.curtain_studio.ws_shows import SHOW_WS

from .conftest import HOME
from .fakes import PLAYER, picture, set_player
from .test_runner import CABINET, rig, save  # noqa: F401 - rig is a fixture

ANALYSIS = {
    "bpm": 120.0,
    "phase": 0.0,
    "beat_source": "fitted",
    "sections": [{"start": 0, "end": 6, "level": "high"}, {"start": 6, "end": 60, "level": "low"}],
}


async def latest(client) -> dict[str, Any] | None:
    """The newest snapshot event that arrives within a short real-time window (pushes are throttled to ~10/s)."""
    last = None
    while True:
        try:
            msg = await asyncio.wait_for(client.receive_json(), 0.3)
        except TimeoutError:
            return last
        if msg.get("type") == "event":
            last = msg["event"]


async def ws_call(client, **msg: Any) -> dict[str, Any]:
    await client.send_json_auto_id(msg)
    while True:
        reply = await client.receive_json()
        if reply.get("type") == "result":
            assert reply["success"], reply
            return reply["result"]


async def test_the_stage_sees_the_shows_pictures_native_looks_and_pulses(hass: HomeAssistant, rig, hass_ws_client) -> None:
    for handler in (ws_subscribe, *SHOW_WS):
        websocket_api.async_register_command(hass, handler)
    await rig.store.record_brightness_test(HOME, works=True, flicker=False)
    await rig.store.save_settings({"auto": {PLAYER: {"enabled": True, "fixtures": [HOME, CABINET]}}})
    show = await save(
        rig,
        {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}, {"t": 6, "look": {"type": "scene", "scene": 18}}],
         "brightness": [{"t": 0, "level": 40, "fade": 0}], "accents": [{"start": 1.9, "end": 5, "pattern": "beat", "intensity": 1.0}]},
        {"name": "Cabinet", "fixtures": [CABINET], "cues": [{"t": 0, "look": {"type": "light", "brightness": 50, "color": "red"}}]},
        analysis=ANALYSIS,
    )
    snapshots = await hass_ws_client(hass)
    await snapshots.send_json_auto_id({"type": "curtain_studio/subscribe", "curtain": HOME})
    first = await snapshots.receive_json()
    assert first["success"]
    await latest(snapshots)

    set_player(hass, rig.time, position=0.0)
    t0 = rig.time.now()
    await rig.manager.play(show["id"], PLAYER, start="follow")

    await rig.time.run_until(t0 + 1.5)
    snap = await latest(snapshots)
    assert snap["frame"] == picture(30)["frame"]  # the runner's upload reached the page
    assert snap["showing"] == "picture" and snap["native"] is None and snap["level"] == 40

    await rig.time.run_until(t0 + 2.05)  # just after the pulse on the beat at 2.0 s
    assert (await latest(snapshots))["level"] == 100
    await rig.time.run_until(t0 + 2.4)  # and back
    assert (await latest(snapshots))["level"] == 40

    client = await hass_ws_client(hass)
    status = await ws_call(client, type="curtain_studio/shows/status")
    (run,) = status["running"]
    assert run["song"] == "Wham! – Last Christmas" and run["beat_source"] == "fitted"
    assert run["section"] == "high" and 3.0 <= run["next_cue_in"] <= 4.0
    assert run["lights"] == [CABINET]
    assert status["auto_lights"] == [CABINET]

    await rig.time.run_until(t0 + 6.5)
    snap = await latest(snapshots)
    assert snap["showing"] == "scene"
    assert snap["native"] == {"type": "scene", "label": "Built-in scene 18 · Xmas · the curtain animates it itself"}
    run = (await ws_call(client, type="curtain_studio/shows/status"))["running"][0]
    assert run["section"] == "low" and run["next_cue_in"] is None

    assert (await ws_call(client, type="curtain_studio/shows/stop", show_id=show["id"])) == {"stopped": 1}


async def test_a_colour_look_and_off_reach_the_stage(hass: HomeAssistant, rig, hass_ws_client) -> None:
    websocket_api.async_register_command(hass, ws_subscribe)
    show = await save(rig, {"name": "Home", "fixtures": [HOME], "cues": [
        {"t": 0, "look": {"type": "color", "color": "blue"}}, {"t": 3, "look": {"type": "off"}},
    ]})
    snapshots = await hass_ws_client(hass)
    await snapshots.send_json_auto_id({"type": "curtain_studio/subscribe", "curtain": HOME})
    await snapshots.receive_json()
    set_player(hass, rig.time, position=0.0)
    t0 = rig.time.now()
    await rig.manager.play(show["id"], PLAYER, start="follow")
    await rig.time.run_until(t0 + 1)
    snap = await latest(snapshots)
    assert snap["native"] == {"type": "color", "label": "Solid colour", "fill": 120}  # blue: hue 240°, byte 120
    await rig.time.run_until(t0 + 4)
    assert (await latest(snapshots))["native"] == {"type": "off", "label": "The curtain is off"}
    await rig.manager.stop()
