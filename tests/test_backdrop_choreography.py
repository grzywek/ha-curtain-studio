"""A song sung in Wokal plays its choreography (docs/adr/010, plan slice 8).

Reported by the owner on 2026-12-27: "why doesn't the curtain change when I play a song in Wokal?" The song had a choreography, but the
session showed only the cover's slowly flowing colours for 17 minutes, because nothing looked the song up."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.backdrop import SONG_SCHEMA, BackdropManager
from custom_components.curtain_studio.choreography import FPS, OWN, SCENE
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.wired_player import START_FADE_S

from .conftest import HOME
from .fakes import FakeLink
from .test_backdrop import song as sung
from .test_choreography import file
from .test_choreography_plays import number, shelf
from .test_runner import run_out
from .test_wired_player import rig as wired  # noqa: F401 - a fixture
from .wire_fakes import BOARD

MADE = {"title": "Test Song (Piano Version)", "artist": "Test Artist, Guest", "duration": 60.4, "uris": []}


@pytest.fixture
async def rig(hass: HomeAssistant, wired, tmp_path):  # noqa: F811
    store = await shelf(hass, wired, tmp_path)
    manager = BackdropManager(hass, wired.manager, wired.time, choreographies=store)
    await manager.async_load()

    async def opened(playing: bool = True, **more: Any) -> dict[str, Any]:
        return await run_out(wired.time, manager.open(SONG_SCHEMA(sung(**{"curtains": [BOARD], "playing": playing, **more}))))

    async def at(position: float, playing: bool = True) -> dict[str, Any]:
        return await run_out(wired.time, manager.position({"session": "one", "position": position, "playing": playing}))

    yield SimpleNamespace(hass=hass, time=wired.time, board=wired.board, engine=wired.engine, store=store, settings=wired.store, manager=manager, open=opened, at=at)
    await run_out(wired.time, manager.shutdown())


def look(rig, lane: int = 0) -> dict[str, Any]:
    return rig.manager.session.runner.show["lanes"][lane]["cues"][0]["look"]


def second(rig) -> float:
    """Which second of the choreography is on the curtain."""
    return number(rig.board.rows()) / FPS


@pytest.mark.parametrize("scene", ["ground", "vortex"])
async def test_the_song_plays_its_choreography(rig, scene: str) -> None:
    """Whatever look is chosen for Wokal, and although Wokal's title lacks the version."""
    key = await rig.store.store(file(MADE))
    await rig.settings.save_settings({"wokal_scene": scene})
    began = rig.time.now()
    assert (await rig.open())["state"] == "showing"
    assert look(rig)["type"] == "choreography" and look(rig)["id"] == key
    await rig.time.advance(START_FADE_S + 4)
    assert second(rig) == pytest.approx(rig.board.times[-1] - began + rig.engine.ahead, abs=0.2)
    jumped = rig.time.now()
    await rig.at(40.0)
    await rig.time.advance(3)
    assert second(rig) == pytest.approx(40 + rig.board.times[-1] - jumped + rig.engine.ahead, abs=0.2)
    assert rig.manager.status()["session"]["plays"] == OWN


async def test_at_another_tempo_the_pictures_stay_with_the_song(rig) -> None:
    await rig.store.store(file(MADE))
    for rate, position in ((0.8, 10.0), (1.25, 18.0)):
        began = rig.time.now()
        await rig.open(rate=rate, position=position)
        await rig.time.advance(8)
        assert second(rig) == pytest.approx(position + (rig.board.times[-1] - began + rig.engine.ahead) * rate, abs=0.2)


async def test_another_recording_shows_the_colours(rig) -> None:
    await rig.store.store(file({**MADE, "duration": 75.0}))
    await rig.open()
    assert look(rig)["type"] == "ground" and rig.manager.status()["session"]["plays"] is None


async def test_the_owners_choice_counts(rig) -> None:
    key = await rig.store.store(file(MADE))
    await rig.store.pick(key, SCENE)
    await rig.open()
    assert look(rig)["type"] == "ground"
    await rig.store.pick(key, None)  # during the song, in the panel
    await rig.time.advance(3)
    assert look(rig)["type"] == "choreography"
    await rig.store.pick(key, SCENE)
    await rig.time.advance(3)
    assert look(rig)["type"] == "ground"


async def test_a_choreography_that_arrives_during_the_song_plays_from_there(rig) -> None:
    await rig.open()
    await rig.time.advance(5)
    await rig.store.store(file(MADE))
    await rig.time.advance(5)
    assert look(rig)["type"] == "choreography" and second(rig) == pytest.approx(10, abs=0.3)


async def test_a_file_that_cannot_be_read_leaves_the_colours(rig, tmp_path) -> None:
    key = await rig.store.store(file(MADE))
    next((tmp_path / "choreographies").glob("*.csch")).write_bytes(b"CSCH broken")
    rig.store._pictures.clear()
    assert (await rig.open())["state"] == "showing"
    assert look(rig)["type"] == "ground" and rig.store.has(key)


async def test_a_curtain_on_bluetooth_keeps_its_colours(hass: HomeAssistant, rig) -> None:
    await rig.store.store(file(MADE))
    link = FakeLink(rig.time, HOME)
    engine = CurtainEngine(hass, link, "Home")
    engine.time, engine.profile = rig.time, "fast"
    hass.data[DOMAIN]["engines"][HOME] = engine
    await rig.open(curtains=[BOARD, HOME])
    assert sorted(ln["cues"][0]["look"]["type"] for ln in rig.manager.session.runner.show["lanes"]) == ["choreography", "ground"]
    await run_out(rig.time, engine.stop())


async def test_the_beat_light_follows_the_choreographys_bars(rig) -> None:
    """Its pictures move on them. Wokal's own beats count only without them."""
    beats = {"times": [1.0, 1.5, 2.0, 2.5, 3.0], "bars": [0, 4]}
    await rig.store.store(file(MADE, beats=beats))
    await rig.open(rate=0.5)
    assert rig.manager.session.runner.show["analysis"]["bars"] == [2.0, 6.0]
