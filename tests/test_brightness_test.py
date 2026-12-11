"""Settings → Brightness test: one D0 packet with another brightness, no upload (hardware check 3)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.budget import FULL_MESSAGES
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.showmodel import ShowStore
from custom_components.curtain_studio.ws_shows import ws_brightness_answer, ws_brightness_test

from .conftest import HOME
from .fakes import FakeLink, FakeTime, frame_of
from .test_runner import run_out


@pytest.fixture
async def curtain(hass: HomeAssistant, hass_storage):
    time = FakeTime()
    link = FakeLink(time, HOME)
    engine = CurtainEngine(hass, link, "Home curtain")
    engine.time = time
    engine.profile = "fast"
    data = hass.data.setdefault(DOMAIN, {})
    data["engines"] = {HOME: engine}
    data["shows"] = ShowStore(hass)
    yield engine, link, time
    await run_out(time, engine.stop())


async def ws(hass: HomeAssistant, time: FakeTime, handler, **msg: Any) -> tuple[str, Any]:
    connection = MagicMock()
    handler(hass, connection, {"id": 1, **msg})
    for _ in range(40):
        await time.advance(0.25)
        if connection.send_result.called or connection.send_error.called:
            break
    if connection.send_error.called:
        return "error", connection.send_error.call_args.args[2]
    return "result", connection.send_result.call_args.args[1]


async def show_picture(engine: CurtainEngine, time: FakeTime) -> None:
    await engine.play({"type": "picture", "frame": frame_of(30)})
    while engine.running:
        await time.advance(0.25)


async def test_the_test_sends_one_packet_and_no_pixels(hass: HomeAssistant, curtain) -> None:
    engine, link, time = curtain
    await show_picture(engine, time)
    before = len(link.sent)
    kind, result = await ws(hass, time, ws_brightness_test)
    assert kind == "result" and result == {"curtain": HOME, "level": 15, "previous": 100}
    sent = [msg for _at, msg in link.sent[before:]]
    assert len(sent) == 1
    assert sent[0][1] == 0xD0 and list(sent[0][3:-1]) == [0, 15, 40, 1]  # still, 15 %, the picture's own speed, show


async def test_the_answer_is_kept_and_the_old_brightness_goes_back(hass: HomeAssistant, curtain) -> None:
    engine, link, time = curtain
    await show_picture(engine, time)
    await ws(hass, time, ws_brightness_test)
    kind, result = await ws(hass, time, ws_brightness_answer, works=True, flicker=False)
    assert kind == "result" and result["brightness_packet"] is True
    assert hass.data[DOMAIN]["shows"].brightness_packet(HOME) is True
    assert list(link.sent[-1][1][3:-1]) == [0, 100, 40, 1]
    # The curtain's brightness is not known for sure after a test: the next picture is a full one.
    await engine.play({"type": "picture", "frame": frame_of(30, lit=399)})
    while engine.running:
        await time.advance(0.25)
    assert link.uploads()[-1]["messages"] == FULL_MESSAGES


async def test_a_no_keeps_curtain_brightness_on_uploads(hass: HomeAssistant, curtain) -> None:
    engine, _link, time = curtain
    await show_picture(engine, time)
    await ws(hass, time, ws_brightness_test)
    await ws(hass, time, ws_brightness_answer, works=False, flicker=True)
    stored = hass.data[DOMAIN]["shows"].settings()["fixtures"][HOME]
    assert stored["brightness_packet"] is False and stored["brightness_flicker"] is True
    assert hass.data[DOMAIN]["shows"].brightness_packet(HOME) is False


async def test_the_test_needs_a_picture_that_stays(hass: HomeAssistant, curtain) -> None:
    engine, link, time = curtain
    kind, message = await ws(hass, time, ws_brightness_test)
    assert kind == "error" and "Show a picture" in message
    await engine.play({"type": "effect", "effect": "fire"})
    await time.advance(0.5)
    kind, message = await ws(hass, time, ws_brightness_test)
    assert kind == "error" and "First stop what's playing" in message
