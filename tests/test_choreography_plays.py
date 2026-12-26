"""A song's own choreography on the curtain (docs/adr/016): the right picture at every moment, and when it plays instead of the scene."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.choreography import FPS, Choreographies
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.dossier import DossierStore
from custom_components.curtain_studio.runner import BETWEEN_S, LOOK_FADE_S
from custom_components.curtain_studio.sources import preview_action
from custom_components.curtain_studio.view import CurtainView
from custom_components.curtain_studio.wire import PICTURE_S
from custom_components.curtain_studio.wired_player import START_FADE_S

from .conftest import HOME
from .fakes import SONG, FakeScenes, set_player
from .ma_fakes import MA_PLAYER, FakeMass, add_music_assistant, set_ma_player, track, unload_music_assistant
from .test_autoshow import curve
from .test_choreography import file, picture_of
from .test_runner import CABINET, rig as air, run_out  # noqa: F401 - a fixture
from .test_wired_player import play_show, rig as wired  # noqa: F401 - a fixture
from .wire_fakes import BOARD

SCENE = {"type": "prelude", "style": "vortex"}


async def shelf(hass: HomeAssistant, rig, tmp_path) -> Choreographies:
    dossiers = DossierStore(hass)
    await dossiers.async_load()
    store = Choreographies(hass, dossiers, rig.time, directory=str(tmp_path / "choreographies"))
    await store.async_load()
    hass.data[DOMAIN]["choreographies"] = store
    return store


def number(data: bytes) -> int:
    """Which picture of `file` this is."""
    assert data == picture_of(data[0] * 256 + data[1]), "this is no whole picture of the choreography"
    return data[0] * 256 + data[1]


# ------------------------------------------------------------------ by wire
@pytest.fixture
async def rig(hass: HomeAssistant, wired, tmp_path):  # noqa: F811
    wired.choreographies = await shelf(hass, wired, tmp_path)
    wired.key = await wired.choreographies.store(file(SONG))
    wired.look = {"type": "choreography", "id": wired.key, "style": "vortex"}
    return wired


def lane(*cues: tuple[float, dict]) -> dict:
    return {"name": "Home", "fixtures": [BOARD], "cues": [{"t": t, "look": look} for t, look in cues]}


async def test_every_picture_reaches_the_curtain_at_its_moment(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 40)
    sent = [(at - start + rig.engine.ahead, number(rig.board.rows(k))) for k, at in enumerate(rig.board.times) if at - start > START_FADE_S + 0.1]
    off = [abs(n / FPS - at) for at, n in sent]
    assert max(off) < 0.6 / FPS  # the nearest one, all through the song
    shown = [n for _at, n in sent]
    steps = [b - a for a, b in zip(shown, shown[1:], strict=False)]
    assert min(steps) >= 0 and max(steps) <= 2 and len(set(shown)) > 0.97 * (shown[-1] - shown[0])
    assert rig.engine.status["error"] is None and rig.runner.late == []


async def test_after_a_jump_the_pictures_there_come(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 5)
    set_player(hass, rig.time, position=40.0)
    jumped = rig.time.now()
    await rig.time.advance(3)
    n = number(rig.board.rows())
    assert abs(n / FPS - (40 + rig.board.times[-1] - jumped + rig.engine.ahead)) < 1 / FPS


async def test_a_pause_does_not_run_through_the_song(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 5)
    set_player(hass, rig.time, "paused", position=5.0)
    await rig.time.advance(1)
    before = number(rig.board.rows())
    set_player(hass, rig.time, "playing", position=5.0)
    resumed = rig.time.now()
    await rig.time.advance(3)
    assert abs(number(rig.board.rows()) / FPS - (5 + rig.board.times[-1] - resumed + rig.engine.ahead)) < 1 / FPS
    assert before / FPS < 6.5


async def test_it_fades_in_from_the_scene_that_was_there(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, SCENE), (10, rig.look)))
    await rig.time.run_until(start + 9.9)
    sent = len(rig.board.packets)
    await rig.time.run_until(start + 13)
    rows = [(at - start, rig.board.rows(k)) for k, at in enumerate(rig.board.times) if k >= sent]
    whole = [at for at, data in rows if data[:3] * 400 == data and data[2] == 7]
    assert whole[0] == pytest.approx(10 + LOOK_FADE_S, abs=2 * PICTURE_S)
    assert len([1 for at, _data in rows if 10 <= at < 10 + LOOK_FADE_S]) >= 8  # it moves on the way


async def test_after_the_song_it_goes_on_until_the_next_one_starts(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 20)
    set_player(hass, rig.time, position=0.0, title="Another Song", content_id="spotify://track/2")
    ended = rig.time.now()
    await rig.time.advance(3)
    assert abs(number(rig.board.rows()) / FPS - (rig.board.times[-1] - start + rig.engine.ahead)) < 2 / FPS
    await rig.time.run_until(ended + BETWEEN_S + 1)
    assert not rig.engine.running


async def test_a_curtain_seen_from_outside_shows_it_mirrored(hass: HomeAssistant, rig) -> None:
    half = b"".join((bytes((90, 0, 0)) * 10 + bytes(30)) * 20 for _ in range(900))
    await rig.choreographies.store(file(SONG, body=half))
    rig.engine.view = CurtainView(mirror=True)
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 4)
    assert rig.board.rows() == (bytes(30) + bytes((90, 0, 0)) * 10) * 20


async def test_the_preview_starts_where_the_designer_says(hass: HomeAssistant, rig) -> None:
    got = await preview_action(hass, rig.look, 20, rgb=rig.engine.board())
    assert [number(bytes(f)) for f in got["frames"]] == [60 + 2 * k for k in range(20)]  # `strongest` is 4 s
    assert got["durations"] == [133] * 20 and got["native"] is False


# ------------------------------------------------------------------ over Bluetooth
async def test_on_bluetooth_the_song_keeps_its_scene(hass: HomeAssistant, air, tmp_path) -> None:  # noqa: F811
    """Bluetooth takes about five pictures a second in pure colours, so the choreography would only stutter."""
    store = await shelf(hass, air, tmp_path)
    look = {"type": "choreography", "id": await store.store(file(SONG)), "style": "vortex"}
    seen = []
    for action in (look, SCENE):
        source = air.engine.source(action, position=lambda: 3.0)
        seen.append((await source.__anext__()).frame)
        await source.aclose()
    assert seen[0] == seen[1] and len(seen[0]) == 400


# ------------------------------------------------------------------ auto shows
@pytest.fixture
async def stage(hass: HomeAssistant, rig):
    """Music Assistant plays on the A26, and auto shows run for the curtain by wire."""
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    rig.mass = mass
    rig.auto = AutoShows(hass, rig.store, rig.manager, choreographies=rig.choreographies)
    await rig.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [BOARD], "fallback": SCENE}}})
    rig.auto.start()
    yield rig
    await rig.auto.shutdown()
    await run_out(rig.time, rig.manager.shutdown())
    unload_music_assistant(hass, entry)


async def start_song(hass: HomeAssistant, stage, *, analysed: bool = True, position: float = 0.0) -> dict[str, Any]:
    t = track() if analysed else track(bpm=None)
    stage.mass.add(t, list(curve()) if analysed else None)
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t, position=position)
    stage.started = stage.time.now() - position
    return t


async def settle(stage, *states: str) -> dict[str, Any]:
    """Wait for a status. The analysis runs in a thread, in real time; the show before ends in virtual time."""
    for _ in range(500):
        status = stage.auto.status.get(MA_PLAYER, {})
        if status.get("state") in states:
            break
        await asyncio.sleep(0.01)
        await stage.time.advance(0.02)
    assert status.get("state") in states, status
    await stage.time.advance(0.05)
    return status


def song_of(t: dict[str, Any]) -> dict[str, Any]:
    return {"title": t["name"], "artist": t["artists"][0]["name"], "duration": float(t["duration"]), "uris": [t["uri"]]}


def look_of(stage) -> dict[str, Any]:
    (runner,) = stage.manager.runners.values()
    return next(one for one in runner.show["lanes"] if one["kind"] == "curtain")["cues"][0]["look"]


async def test_a_song_with_its_own_choreography_plays_it(hass: HomeAssistant, stage) -> None:
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage)
    status = await settle(stage, "choreography")
    assert status["line"] == "Playing the song's own choreography." and status["action"] is None
    (runner,) = stage.manager.runners.values()
    await stage.time.run_until(stage.started + 6)
    assert list(stage.manager.runners.values()) == [runner] and stage.mass.calls == []  # no draft follows that would start it again
    assert abs(number(stage.board.rows()) / FPS - (stage.board.times[-1] - stage.started + stage.engine.ahead)) < 1 / FPS


async def test_it_plays_before_music_assistant_has_analysed_the_song(hass: HomeAssistant, stage) -> None:
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage, analysed=False)
    status = await settle(stage, "choreography")
    assert status["label"] == "Own choreography" and look_of(stage)["type"] == "choreography"


async def test_a_song_without_one_keeps_its_scene(hass: HomeAssistant, stage) -> None:
    await start_song(hass, stage)
    await settle(stage, "draft")
    assert look_of(stage)["type"] == "prelude"


async def test_a_saved_show_comes_first(hass: HomeAssistant, stage) -> None:
    song = song_of(track())
    show = await stage.store.save_show({"name": "By hand", "song": song, "lanes": [lane((0, SCENE))]})
    await stage.choreographies.store(file(song))
    await start_song(hass, stage)
    await settle(stage, "show")
    (runner,) = stage.manager.runners.values()
    assert runner.show["id"] == show["id"]
    await stage.choreographies.store(file(song))  # another version arrives while it plays
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner]


async def test_a_choreography_that_arrives_during_its_song_starts_at_once(hass: HomeAssistant, stage) -> None:
    await start_song(hass, stage)
    await settle(stage, "draft")
    await stage.time.run_until(stage.started + 30)
    await stage.choreographies.store(file(song_of(track())))
    await stage.time.settle()
    await settle(stage, "choreography")
    await stage.time.advance(3)
    assert abs(number(stage.board.rows()) / FPS - (stage.board.times[-1] - stage.started + stage.engine.ahead)) < 2 / FPS
    # Another song's choreography changes nothing.
    (runner,) = stage.manager.runners.values()
    await stage.choreographies.store(file({**SONG, "uris": ["spotify://track/none"]}))
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner]


async def test_switched_off_it_gives_the_scene_back(hass: HomeAssistant, stage) -> None:
    key = await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    await stage.choreographies.switch(key, False)
    await stage.time.settle()
    await settle(stage, "draft")
    assert look_of(stage)["type"] == "prelude"
    await stage.choreographies.switch(key, True)
    await stage.time.settle()
    await settle(stage, "choreography")


async def test_an_unreadable_file_gives_the_scene_and_the_reason(hass: HomeAssistant, stage) -> None:
    key = await stage.choreographies.store(file(song_of(track())))
    stage.choreographies._path(key).write_bytes(b"broken")
    stage.choreographies._pictures.clear()
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [BOARD], "fallback": SCENE, "draft": False}}})
    await start_song(hass, stage)
    status = await settle(stage, "fallback")
    assert any("own choreography cannot play" in line for line in status["details"])
    assert look_of(stage)["type"] == "prelude"


async def test_the_lights_in_the_room_keep_their_draft(hass: HomeAssistant, stage) -> None:
    FakeScenes(hass)
    hass.states.async_set(CABINET, "on", {"supported_color_modes": ["xy", "color_temp"], "color_mode": "xy", "brightness": 100, "xy_color": (0.3, 0.3)})
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [BOARD, CABINET], "fallback": SCENE}}})
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage)
    for _ in range(300):
        runners = list(stage.manager.runners.values())
        if runners and len(runners[0].show["lanes"]) == 2:
            break
        await asyncio.sleep(0.01)
        await stage.time.advance(0.02)
    (runner,) = stage.manager.runners.values()
    assert {one["kind"] for one in runner.show["lanes"]} == {"curtain", "light"}
    assert look_of(stage)["type"] == "choreography"
    status = stage.auto.status[MA_PLAYER]
    assert status["state"] == "choreography"
    curtain = next(one for one in runner.show["lanes"] if one["kind"] == "curtain")
    assert not curtain["accents"] and len(curtain["cues"]) == 1  # nothing flashes or changes it


async def test_without_a_curtain_by_wire_the_page_says_why_it_does_not_play(hass: HomeAssistant, air, tmp_path) -> None:  # noqa: F811
    store = await shelf(hass, air, tmp_path)
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    air.mass, air.auto = mass, AutoShows(hass, air.store, air.manager, choreographies=store)
    await air.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": SCENE, "draft": False}}})
    air.auto.start()
    try:
        await store.store(file(song_of(track())))
        await start_song(hass, air)
        status = await settle(air, "fallback")
        assert any("no curtain here is connected by wire" in line for line in status["details"])
    finally:
        await air.auto.shutdown()
        await run_out(air.time, air.manager.shutdown())
        unload_music_assistant(hass, entry)


