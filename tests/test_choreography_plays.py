"""A song's own choreography on the curtain (docs/adr/016): the right picture at every moment, and when it plays instead of the scene."""

from __future__ import annotations

import asyncio
import random
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.choreography import FPS, STORE_KEY, Choreographies, read_file, song_key
from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.dossier import DossierStore
from custom_components.curtain_studio.moods import Setting
from custom_components.curtain_studio.runner import BETWEEN_S, LOOK_FADE_S
from custom_components.curtain_studio.showing import showing
from custom_components.curtain_studio.sources import preview_action
from custom_components.curtain_studio.view import CurtainView
from custom_components.curtain_studio.wire import PICTURE_S
from custom_components.curtain_studio.wired_player import START_FADE_S

from .conftest import HOME
from .fakes import SONG, FakeScenes, set_player
from .ma_fakes import MA_PLAYER, SPOTIFY_ID, SPOTIFY_INSTANCE, FakeMass, add_music_assistant, set_ma_player, track, unload_music_assistant
from .test_autoshow import curve
from .test_choreography import file, picture_of, stored_by_2_17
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


async def test_no_picture_is_left_out_when_every_wait_ends_late(hass: HomeAssistant, rig, monkeypatch) -> None:
    """Home Assistant wakes up a few milliseconds late each time. Those added up: 14.2 pictures a second instead of 15, and 40 of 900 were left out (2026-12-28)."""
    chance, sleep = random.Random(1), rig.time.sleep
    monkeypatch.setattr(rig.time, "sleep", lambda s: sleep(s + chance.uniform(0, 0.007) if s > 0 else s))
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 40)
    shown = [number(rig.board.rows(k)) for k, at in enumerate(rig.board.times) if at - start > START_FADE_S + 0.1]
    assert len(shown) > 550 and {b - a for a, b in zip(shown, shown[1:], strict=False)} == {1}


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
    now = showing(hass, stage.engine)
    assert (now["kind"], now["choreography"], now["title"]) == ("own", None, track()["name"])
    (runner,) = stage.manager.runners.values()
    await stage.time.run_until(stage.started + 6)
    assert list(stage.manager.runners.values()) == [runner] and stage.mass.calls == []  # no draft follows that would start it again
    assert abs(number(stage.board.rows()) / FPS - (stage.board.times[-1] - stage.started + stage.engine.ahead)) < 1 / FPS


async def test_a_choreography_that_2_17_stored_plays(hass: HomeAssistant, stage, hass_storage) -> None:
    """Its store has four fields for a song, and its files have no beats."""
    song = song_of(track())
    data = file(song)
    assert "beats" not in read_file(data)[0]
    old, key = stage.choreographies, song_key(song)
    hass_storage[STORE_KEY] = {"version": 1, "minor_version": 1, "key": STORE_KEY, "data": {"songs": {key: stored_by_2_17(song)}}}
    (old.dir / f"{key}.csch").write_bytes(data)
    store = Choreographies(hass, old.dossiers, stage.time, directory=str(old.dir))
    await store.async_load()
    stage.auto.choreographies = hass.data[DOMAIN]["choreographies"] = store
    await start_song(hass, stage)
    await settle(stage, "choreography")
    await stage.time.run_until(stage.started + 6)
    assert abs(number(stage.board.rows()) / FPS - (stage.board.times[-1] - stage.started + stage.engine.ahead)) < 1 / FPS


async def test_it_plays_before_music_assistant_has_analysed_the_song(hass: HomeAssistant, stage) -> None:
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage, analysed=False)
    status = await settle(stage, "choreography")
    assert status["label"] == "Own choreography" and look_of(stage)["type"] == "choreography"


async def test_a_song_without_one_keeps_its_scene(hass: HomeAssistant, stage) -> None:
    assert showing(hass, stage.engine) == {"kind": None, "choreography": None, "title": None, "artist": None, "room_light": None}
    await start_song(hass, stage)
    await settle(stage, "draft")
    assert look_of(stage)["type"] == "prelude" and showing(hass, stage.engine)["kind"] == "scene"


async def test_a_saved_show_comes_first(hass: HomeAssistant, stage) -> None:
    song = song_of(track())
    show = await stage.store.save_show({"name": "By hand", "song": song, "lanes": [lane((0, SCENE))]})
    await stage.choreographies.store(file(song))
    await start_song(hass, stage)
    await settle(stage, "show")
    (runner,) = stage.manager.runners.values()
    assert runner.show["id"] == show["id"]
    hass.data[DOMAIN]["shows"] = stage.store
    assert (showing(hass, stage.engine)["kind"], showing(hass, stage.engine)["choreography"]) == ("saved_show", "By hand")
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
    assert any("own choreography can't play" in line for line in status["details"])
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


# ------------------------------------------------------------------ universal choreographies (docs/adr/017)
BODIES = {uid: bytes((7 * k + 5, 0, 200)) for k, uid in enumerate(("tide", "ember"))}  # the colour that a drawing fills the curtain with


async def draw(stage, *uids: str, song: dict[str, Any] | None = None) -> str:
    """The worker sends drawings of a song; the song's key. A picture's colour says whose it is."""
    song = song or song_of(track())
    names = {uid: {"id": uid, "name": uid.title(), "version": "1"} for uid in BODIES}
    await stage.choreographies.universal_next([{**n, "designer": "", "idea": ""} for n in names.values()])
    key = ""
    for uid in uids:
        body = BODIES[uid] * 400 * round(song["duration"] * FPS)
        key, _uid = await stage.choreographies.universal_store(file(song, body=body, universal=names[uid]))
    return key


def colour(stage) -> str:
    """Which drawing the curtain shows."""
    data = stage.board.rows()
    return next((uid for uid, one in BODIES.items() if data == one * 400), "")


async def playing(stage, look: str) -> None:
    """Wait until the curtain shows a look, and check that the page says the same."""
    for _ in range(300):
        if stage.manager.runners and look_of(stage).get("id", look_of(stage)["type"]) == look:
            break
        await asyncio.sleep(0.01)
        await stage.time.advance(0.02)
    assert look_of(stage).get("id", look_of(stage)["type"]) == look
    await stage.time.advance(2)


async def test_a_song_without_its_own_gets_a_universal_one(hass: HomeAssistant, stage) -> None:
    key = await draw(stage, "tide")
    await start_song(hass, stage)
    status = await settle(stage, "choreography")
    assert status["line"] == "Playing the universal choreography “Tide”." and status["label"] == "Universal choreography"
    assert (showing(hass, stage.engine)["kind"], showing(hass, stage.engine)["choreography"]) == ("default", "Tide")
    await playing(stage, f"{key}:tide")
    assert colour(stage) == "tide" and stage.auto.shows(MA_PLAYER) == "tide"


async def test_the_owner_changes_what_plays_during_the_song(hass: HomeAssistant, stage) -> None:
    """The curtain fades to it at the same place in the song, and the song keeps the choice."""
    key = await stage.choreographies.store(file(song_of(track())))
    await draw(stage, "tide", "ember")
    await start_song(hass, stage)
    await settle(stage, "choreography")
    await stage.time.run_until(stage.started + 20)
    sent = len(stage.board.packets)
    await stage.choreographies.pick(key, "ember")
    await playing(stage, f"{key}:ember")
    assert colour(stage) == "ember"
    between = [rows for rows in map(stage.board.rows, range(sent, len(stage.board.packets))) if 200 > rows[2] > 7]
    assert len(between) >= 5  # it fades
    await stage.choreographies.pick(key, "scene")
    await playing(stage, "prelude")
    assert stage.auto.shows(MA_PLAYER) is None
    await stage.choreographies.pick(key, "own")
    await playing(stage, key)
    assert abs(number(stage.board.rows()) / FPS - (stage.board.times[-1] - stage.started + stage.engine.ahead)) < 2 / FPS
    await stage.choreographies.pick(key, "tide")
    await playing(stage, f"{key}:tide")
    set_ma_player(hass, stage.time, None, state="idle")
    await stage.time.advance(15)
    await start_song(hass, stage)
    await playing(stage, f"{key}:tide")


async def test_a_choice_for_another_song_changes_nothing(hass: HomeAssistant, stage) -> None:
    await draw(stage, "tide")
    other = await draw(stage, "tide", song=SONG)
    await start_song(hass, stage)
    await settle(stage, "choreography")
    (runner,) = stage.manager.runners.values()
    await stage.choreographies.pick(other, "scene")
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner]


async def test_switched_off_while_it_plays_it_makes_room_for_the_next(hass: HomeAssistant, stage) -> None:
    key = await draw(stage, "tide", "ember")
    await start_song(hass, stage)
    await settle(stage, "choreography")
    first = stage.auto.shows(MA_PLAYER)
    other = next(uid for uid in BODIES if uid != first)
    (runner,) = stage.manager.runners.values()
    await stage.choreographies.universal_switch(other, False)
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner]  # it does not play
    await stage.choreographies.universal_switch(other, True)
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner]  # one that plays goes on
    await stage.choreographies.universal_switch(first, False)
    await playing(stage, f"{key}:{other}")
    await stage.choreographies.universal_switch(other, False)
    await playing(stage, "prelude")
    await stage.choreographies.universal_switch(first, True)
    await playing(stage, f"{key}:{first}")


async def test_a_drawing_that_arrives_replaces_the_scene_only(hass: HomeAssistant, stage) -> None:
    await start_song(hass, stage)
    await settle(stage, "draft")
    await stage.time.run_until(stage.started + 10)
    key = await draw(stage, "tide")
    await playing(stage, f"{key}:tide")
    (runner,) = stage.manager.runners.values()
    await draw(stage, "ember", "tide")
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner]
    await stage.choreographies.store(file(song_of(track())))  # the owner asked for this one, and Automatic prefers it
    await playing(stage, key)


async def test_what_arrives_does_not_replace_the_owners_choice(hass: HomeAssistant, stage) -> None:
    key = await draw(stage, "tide")
    await stage.choreographies.pick(key, "scene")
    await start_song(hass, stage)
    await settle(stage, "draft")
    await stage.time.advance(2)  # the draft has taken over the scene
    (runner,) = stage.manager.runners.values()
    await draw(stage, "ember")
    await stage.choreographies.store(file(song_of(track())))
    await stage.time.advance(1)
    assert list(stage.manager.runners.values()) == [runner] and look_of(stage)["type"] == "prelude"


async def test_a_deleted_choreography_makes_room_at_once(hass: HomeAssistant, stage) -> None:
    key = await stage.choreographies.store(file(song_of(track())))
    await draw(stage, "tide")
    await start_song(hass, stage)
    await playing(stage, key)
    await stage.choreographies.delete(key)
    await playing(stage, f"{key}:tide")


async def test_a_choice_that_cannot_play_is_explained(hass: HomeAssistant, stage) -> None:
    key = await draw(stage, "tide")
    await stage.choreographies.pick(key, "ember")
    await start_song(hass, stage)
    status = await settle(stage, "choreography")
    assert status["details"] == ["Your choice for this song, “Ember”, can't play: This song isn't analysed yet. Play it from start to end in Music Assistant, not in the Spotify app."]
    assert stage.auto.shows(MA_PLAYER) == "tide"


async def test_an_unreadable_own_one_gives_the_universal_one(hass: HomeAssistant, stage) -> None:
    key = await stage.choreographies.store(file(song_of(track())))
    await draw(stage, "tide")
    stage.choreographies._path(key).write_bytes(b"broken")
    stage.choreographies._pictures.clear()
    await start_song(hass, stage)
    status = await settle(stage, "choreography")
    assert "The song's own choreography can't play" in status["details"][0]
    await playing(stage, f"{key}:tide")


async def test_a_saved_show_comes_before_the_owners_choice(hass: HomeAssistant, stage) -> None:
    show = await stage.store.save_show({"name": "By hand", "song": song_of(track()), "lanes": [lane((0, SCENE))]})
    key = await draw(stage, "tide")
    await start_song(hass, stage)
    await settle(stage, "show")
    await stage.choreographies.pick(key, "tide")
    await stage.time.advance(1)
    (runner,) = stage.manager.runners.values()
    assert runner.show["id"] == show["id"]


async def test_a_song_that_plays_is_drawn_first(hass: HomeAssistant, stage) -> None:
    song = song_of(track())
    await stage.choreographies.store(file(song))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    assert list(stage.choreographies.played) == [song_key(song)]


async def test_one_sent_by_hand_takes_on_the_uris_that_music_assistant_knows(hass: HomeAssistant, stage) -> None:
    """The player names the library's URI. The recording is kept under the streaming service's, so that one gives the key."""
    old = await stage.choreographies.store(file({**song_of(track()), "uris": []}))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    (key,) = set(stage.choreographies.songs) - {stage.key}  # the fixture has another song
    uris = ["library://track/412", f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}"]
    assert key != old and stage.choreographies.songs[key]["song"]["uris"] == uris and key == song_key({"uris": uris})
    await playing(stage, key)
    asked = len(stage.mass.commands("music/tracks/get"))
    set_ma_player(hass, stage.time, None, state="idle")
    await stage.time.advance(15)
    await start_song(hass, stage)
    await playing(stage, key)
    assert stage.choreographies.without_uris(Track.from_state(hass.states.get(MA_PLAYER))) == [] and asked == 1  # once is enough


async def test_without_music_assistants_answer_one_sent_by_hand_plays_all_the_same(hass: HomeAssistant, stage) -> None:
    old = await stage.choreographies.store(file({**song_of(track()), "uris": []}))
    stage.mass.fail["music/tracks/get"] = RuntimeError("offline")
    await start_song(hass, stage)
    await playing(stage, old)


async def test_on_bluetooth_a_drawing_that_arrives_does_not_start_the_scene_again(hass: HomeAssistant, air, tmp_path) -> None:  # noqa: F811
    air.choreographies = await shelf(hass, air, tmp_path)
    air.mass = FakeMass()
    entry = add_music_assistant(hass, air.mass)
    air.auto = AutoShows(hass, air.store, air.manager, choreographies=air.choreographies)
    await air.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": SCENE, "draft": False}}})
    air.auto.start()
    try:
        await start_song(hass, air)
        await settle(air, "fallback")
        (runner,) = air.manager.runners.values()
        await air.choreographies.pick(await draw(air, "tide"), "tide")
        await air.time.advance(1)
        assert list(air.manager.runners.values()) == [runner] and look_of(air)["type"] == "prelude"
    finally:
        await air.auto.shutdown()
        await run_out(air.time, air.manager.shutdown())
        unload_music_assistant(hass, entry)


async def test_a_song_from_the_spotify_app_is_not_said_to_need_another_play_there(hass: HomeAssistant, stage) -> None:
    """2026-12-27: the owner had played a song to its end from the Spotify app, and the panel told him to play it from start
    to end. Such a song is never recorded, so it can't be analysed however often it plays there."""
    await draw(stage, "tide")
    playing_now = Track("", "Another Song", "Somebody", "", 200.0, "spotify_connect://audio_source/x")
    reason = stage.choreographies.of_track(playing_now)["unavailable"]["tide"]
    assert "in Music Assistant, not in the Spotify app" in reason


# ------------------------------------------------------------------ the lighting modes
def in_mode(rig, mode: str) -> None:
    """What lighting.py does when the owner changes the mode."""
    rig.runner.manager.lighting.mode = mode
    rig.runner._light_changed()  # noqa: SLF001


class Switch:
    """The part of lighting.Lighting that a show asks."""

    def __init__(self, mode: str = "normal") -> None:
        self.mode, self.told = mode, []

    @property
    def setting(self) -> Setting:
        return Setting(self.mode)

    def begin(self, runner) -> None:
        self.told.append("begin")

    def poke(self, runner, kind: str) -> None:
        self.told.append(kind)

    async def end(self, runner, *, between_songs: bool = False) -> None:
        self.told.append(("end", between_songs))


async def test_the_mode_changes_in_the_middle_of_a_song(hass: HomeAssistant, rig) -> None:
    """The owner on 2026-12-29: he wants to switch during a party. The curtain passes over within a second, and stays in time."""
    even = file(SONG, body=bytes([160]) * 1200 * round(SONG["duration"] * FPS))
    rig.key = await rig.choreographies.store(even)
    switch = Switch()
    rig.manager.lighting = switch
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 10)
    assert switch.told[0] == "begin" and rig.board.rows(-1)[0] == 160
    in_mode(rig, "calm")
    before = len(rig.board.times)
    await rig.time.run_until(start + 13)
    lit = [rig.board.rows(k)[0] for k in range(before, len(rig.board.times))]
    assert lit[-1] == 160 * 11 // 16 and lit[0] == 160
    assert all(0 <= a - b <= 8 for a, b in zip(lit, lit[1:], strict=False))
    in_mode(rig, "normal")
    await rig.time.run_until(start + 16)
    assert rig.board.rows(-1)[0] == 160 and rig.runner.late == []


async def test_after_a_jump_the_old_modes_pictures_stay_away(hass: HomeAssistant, rig) -> None:
    even = file(SONG, body=bytes([160]) * 1200 * round(SONG["duration"] * FPS))
    rig.key = await rig.choreographies.store(even)
    rig.manager.lighting = Switch()
    start = await play_show(hass, rig, lane((0, rig.look)))
    await rig.time.run_until(start + 20)
    in_mode(rig, "calm")
    await rig.time.run_until(start + 23)
    set_player(hass, rig.time, position=5.0)
    await rig.time.run_until(start + 26)
    assert rig.board.rows(-1)[0] == 160 * 11 // 16


async def test_a_scene_follows_the_mode_too(hass: HomeAssistant, rig) -> None:
    rig.manager.lighting = Switch("calm")
    start = await play_show(hass, rig, lane((0, SCENE)))
    await rig.time.run_until(start + 8)
    calm = [sum(rig.board.rows(k)) for k in range(len(rig.board.times) - 60, len(rig.board.times))]
    in_mode(rig, "normal")
    await rig.time.run_until(start + 16)
    usual = [sum(rig.board.rows(k)) for k in range(len(rig.board.times) - 60, len(rig.board.times))]
    assert max(calm) < 0.85 * max(usual)
    assert max(abs(a - b) for a, b in zip(calm, calm[1:], strict=False)) < 0.5 * max(abs(a - b) for a, b in zip(usual, usual[1:], strict=False))


# ------------------------------------------------------------------ from the first beat
SPEAKER = "media_player.speaker_of_the_group"


def spotify(hass: HomeAssistant, stage, state: str, speaker: str, *, position: int = 0, at: Any = None) -> None:
    """A song from the Spotify app on a group with one speaker."""
    t, attrs = track(), {}
    attrs = {
        "media_content_id": "spotify_connect://audio_source/group", "media_title": t["name"], "media_artist": t["artists"][0]["name"], "media_duration": t["duration"],
        "media_position": position, "media_position_updated_at": at or stage.time.utcnow(), "mass_player_type": "group", "group_members": [SPEAKER],
    }
    hass.states.async_set(SPEAKER, speaker, {**attrs, "mass_player_type": "player"})
    hass.states.async_set(MA_PLAYER, state, attrs)


async def test_the_lights_begin_with_the_speaker_and_not_with_its_group(hass: HomeAssistant, stage) -> None:
    """Order (owner, 2027-01-01): "I hear music, and only after a longer moment the lights come in". The group says 0.9 s later than its speaker that it plays,
    and after a pause 2.1 s."""
    await stage.choreographies.store(file(song_of(track())))
    spotify(hass, stage, "idle", "idle")
    await hass.async_block_till_done()
    await stage.time.advance(5)
    assert not stage.manager.runners
    pressed, began = stage.time.utcnow(), stage.time.now()
    spotify(hass, stage, "idle", "playing", at=pressed)
    await hass.async_block_till_done()
    await settle(stage, "choreography")
    (runner,) = stage.manager.runners.values()
    await stage.time.advance(0.5)
    assert stage.board.times[0] - began < 0.25  # 0.2 s of it is for the board, whose light was off
    assert number(stage.board.rows()) > 0  # and it shows the song's own light by now, not a slow way out of the dark
    await stage.time.run_until(began + 0.93)
    spotify(hass, stage, "playing", "playing", at=pressed)
    await hass.async_block_till_done()
    await stage.time.run_until(began + 6)
    assert list(stage.manager.runners.values()) == [runner] and runner.jumps == 0
    assert abs(number(stage.board.rows()) / FPS - (stage.board.times[-1] - began + 0.5 + stage.engine.ahead)) < 2 / FPS


@pytest.mark.parametrize("other", [False, True])
async def test_a_curtain_that_is_switched_off_during_a_pause_comes_back_with_the_music(hass: HomeAssistant, stage, other: bool) -> None:
    """Pause, everything off, play. `other`: somebody puts something else on the curtain meanwhile, and it stays."""
    await stage.choreographies.store(file(song_of(track())))
    spotify(hass, stage, "playing", "playing")
    await settle(stage, "choreography")
    await stage.time.advance(5)
    spotify(hass, stage, "paused", "paused", position=5)
    await hass.async_block_till_done()
    await stage.time.advance(3)
    stage.board.report("off")
    await hass.async_block_till_done()
    await stage.time.advance(4)
    assert not stage.manager.runners and hass.states.get(stage.board.entity_id).state == "off"
    if other:
        await stage.engine.start("his own picture", lambda: stage.time.wait([stage.engine.stopping], None))
        await stage.time.advance(1)
    sent, played = len(stage.board.times), stage.time.now()
    spotify(hass, stage, "paused", "playing", position=5, at=stage.time.utcnow())
    await hass.async_block_till_done()
    await stage.time.advance(2)
    assert bool(stage.manager.runners) is not other
    if not other:
        assert stage.board.times[sent] - played < 0.3
