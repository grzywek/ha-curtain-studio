"""The beat light (docs/adr/015) in the shows that start by themselves: whose beats it follows, and what the page says when there are none."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.choreography import ChoreographyError, read_file, song_key
from custom_components.curtain_studio.const import WHITE
from custom_components.curtain_studio.wire import BEAT_LIGHT, PICTURE_S

from .conftest import HOME
from .fakes import FakeScenes, picture
from .ma_fakes import MA_PLAYER, FakeMass, add_music_assistant, set_live_player, track, unload_music_assistant
from .test_choreography import file
from .test_choreography_plays import (  # noqa: F401 - rig, stage, air and wired are fixtures
    SCENE,
    air,
    draw,
    playing,
    rig,
    settle,
    shelf,
    song_of,
    stage,
    start_song,
    wired,
)
from .test_runner import CABINET, run_out
from .test_worker_api import example
from .wire_fakes import BOARD


def beats(first: float, step: float = 0.5, count: int = 390) -> dict[str, list[Any]]:
    """The header's beats: 120 BPM in fours. `first` tells the songs' choreographies apart."""
    return {"times": [round(first + k * step, 3) for k in range(count)], "bars": list(range(0, count, 4))}


async def light(stage, on: bool = True) -> None:  # noqa: F811
    await run_out(stage.time, stage.store.save_settings({"beat_light": on}))


async def found(stage, reason: str | None = None) -> Any:  # noqa: F811
    """The runner, once it knows its beats, or once it says why it has none."""
    for _ in range(500):
        runners = list(stage.manager.runners.values())
        if runners and (runners[0].no_beats if reason else runners[0].downbeats):
            break
        await asyncio.sleep(0.01)
        await stage.time.advance(0.02)
    (runner,) = stage.manager.runners.values()
    if reason:
        assert not runner.downbeats and reason in runner.beat_note
    else:
        assert runner.downbeats and runner.beat_note is None
        await stage.time.advance(0.5)  # beats that come right after a bar began light it late (BEAT_LATE_S)
    return runner


async def lit_at(stage, seconds: float = 6) -> list[float]:  # noqa: F811
    """When the light goes on in the next seconds, in song time."""
    begin = stage.time.now()
    await stage.time.advance(seconds)
    on, was = [], True
    for k, at in enumerate(stage.board.times):
        rows = stage.board.rows(k)
        now = rows[:3] == BEAT_LIGHT
        if now and not was and at > begin:
            on.append(at + stage.link.seconds(rows) - stage.started)
        was = now
    return on


def on_bars(times: list[float], first: float, bar: float = 2.0) -> bool:
    """The picture nearest to the beat carries the light."""
    return len(times) >= 2 and all(abs((t - first + bar / 2) % bar - bar / 2) < PICTURE_S / 2 + 0.012 for t in times)


def mark(stage) -> list[str]:  # noqa: F811
    return [command for command, _args in stage.mass.calls]


# ------------------------------------------------------------------ the file
def test_the_file_may_say_where_the_beats_are() -> None:
    assert read_file(file())[0].get("beats") is None  # the files that are on the owner's Home Assistant already
    assert read_file(file(beats=beats(0.3, count=8)))[0]["beats"]["bars"] == [0, 4]
    for wrong in (
        [], {"times": [1.0]}, {"times": [2.0, 1.0], "bars": []}, {"times": [1.0, 1.0], "bars": []}, {"times": [-1.0], "bars": []}, {"times": [1.0], "bars": [1]},
        {"times": [1.0, 2.0], "bars": [1, 0]}, {"times": [1.0], "bars": [0.0]}, {"times": [1.0], "bars": [True]}, {"times": ["1"], "bars": []},
        {"times": [float("nan")], "bars": []}, beats(0, 0.1, 10_001),
    ):
        with pytest.raises(ChoreographyError, match="header is wrong"):
            read_file(file(beats=wrong))
    assert len(read_file(file(beats=beats(0.1234, 0.0123, 10_000)))[0]["beats"]["times"]) == 10_000


# ------------------------------------------------------------------ by wire
async def test_it_lights_while_a_choreography_plays(hass: HomeAssistant, stage) -> None:  # noqa: F811
    """The owner's report of 2026-12-27: with the beat light on, it stayed dark while songs played from Music Assistant.

    The show around a choreography had no beats, and none were looked for."""
    await light(stage)
    await stage.choreographies.store(file(song_of(track()), beats=beats(0.3)))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    await found(stage)
    assert on_bars(await lit_at(stage), 0.3)
    assert mark(stage) == []  # the file knows them: nothing is asked for


async def test_a_change_of_choreography_brings_its_beats(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await light(stage)
    song = song_of(track())
    key = await stage.choreographies.store(file(song, beats=beats(0.3)))
    await draw(stage, "tide")
    dim = bytes((3, 0, 7)) * 400 * 3000  # brighter ones are dimmed as a whole when the light comes on top
    drawing = file(song, body=dim, beats=beats(1.1), universal={"id": "tide", "name": "Tide", "version": "1"})
    await stage.choreographies.universal_store(drawing)
    await start_song(hass, stage)
    await playing(stage, key)
    assert on_bars(await lit_at(stage), 0.3)
    await stage.choreographies.pick(key, "tide")
    await playing(stage, f"{key}:tide")
    assert on_bars(await lit_at(stage), 1.1)


async def test_without_beats_in_the_file_it_takes_those_of_the_songs_analysis(hass: HomeAssistant, stage) -> None:  # noqa: F811
    song = song_of(track())
    dossier = example()
    dossier["song"] = {**dossier["song"], **song}
    dossier["tempo"].update(
        beats=[{"t": t, "downbeat": k % 4 == 0} for k, t in enumerate(beats(0.7)["times"])],
        bars=[{"start": beats(0.7)["times"][k], "first_beat": k, "beats": 4} for k in beats(0.7)["bars"]],
    )
    await stage.choreographies.dossiers.async_save(song_key(song), dossier)
    await light(stage)
    await stage.choreographies.store(file(song))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    await found(stage)
    assert on_bars(await lit_at(stage), 0.7) and mark(stage) == []


@pytest.mark.parametrize(("longer", "told"), [(1.004, True), (1.0, False)])
async def test_a_choreography_from_a_faster_recording_keeps_to_the_song(hass: HomeAssistant, stage, longer: float, told: bool) -> None:  # noqa: F811
    """The pictures and the beats of a file that ran 0.4 % faster than the song in Spotify (2026-12-29)."""
    song = song_of(track())
    await stage.choreographies.store(file(song, beats=beats(0.3)))
    dossier = example()
    dossier["song"] = {**dossier["song"], **song}
    times = [round((0.3 + k * 0.5) * longer, 4) for k in range(380)]
    dossier["tempo"].update(
        beats=[{"t": t, "downbeat": k % 4 == 0} for k, t in enumerate(times)],
        bars=[{"start": t, "beats": 4, "first_beat": 4 * k, "confidence": 0.9} for k, t in enumerate(times[::4])],
    )
    await stage.choreographies.dossiers.async_save(song_key(song), dossier)
    await start_song(hass, stage)
    await settle(stage, "choreography")
    (runner,) = stage.manager.running_on(MA_PLAYER)
    look = next(w for w in runner.workers).cues[0]["look"]
    assert look.get("rate", 1) == pytest.approx(1 / longer, abs=1e-5) and ("rate" in look) is told
    assert runner.downbeats[40] == pytest.approx(times[160], abs=0.002)


async def test_a_file_from_the_owners_computer_keeps_to_the_song_in_spotify(hass: HomeAssistant, stage) -> None:  # noqa: F811
    """Its file has no URI and another length, and the song's analysis has a key of its own (2026-12-29)."""
    longer, song = 1.004, song_of(track())
    hand = {**song, "uris": [], "duration": round(song["duration"] / longer, 2)}
    await stage.choreographies.store(file(hand, beats=beats(0.3, count=370)))
    dossier = example()
    dossier["song"] = {**dossier["song"], **song}
    times = [round((0.3 + k * 0.5) * longer, 4) for k in range(370)]
    dossier["tempo"].update(
        beats=[{"t": t, "downbeat": k % 4 == 0} for k, t in enumerate(times)],
        bars=[{"start": t, "beats": 4, "first_beat": 4 * k, "confidence": 0.9} for k, t in enumerate(times[::4])],
    )
    await stage.choreographies.dossiers.async_save(song_key(song), dossier)
    set_live_player(hass, stage.time, track(bpm=None))
    await settle(stage, "choreography")
    (runner,) = stage.manager.running_on(MA_PLAYER)
    assert runner.workers[0].cues[0]["look"]["rate"] == pytest.approx(1 / longer, abs=1e-5) and stage.choreographies.is_analysed(runner.clock.track)


async def test_without_any_of_these_music_assistant_is_asked_and_the_choreography_goes_on(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await light(stage)
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    (runner,) = stage.manager.runners.values()
    assert await found(stage) is runner  # the same show, not started again
    assert on_bars(await lit_at(stage), 0.23)  # `curve` has its beats there


async def test_the_setting_can_change_during_the_song(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage)
    await settle(stage, "choreography")
    await stage.time.advance(5)
    assert mark(stage) == []  # nobody needs the beats
    (runner,) = stage.manager.runners.values()
    assert runner.beat_note is None
    await light(stage)
    assert await found(stage) is runner
    assert on_bars(await lit_at(stage), 0.23)
    await light(stage, False)
    await stage.time.advance(0.5)
    assert await lit_at(stage) == []


async def test_a_song_without_known_beats_is_explained(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await light(stage)
    await stage.choreographies.store(file(song_of(track())))
    await start_song(hass, stage, analysed=False)
    await settle(stage, "choreography")
    runner = await found(stage, "has not analysed")
    assert runner.beat_note.startswith("The beat light stays off because this song's beats aren't known: ")
    assert stage.manager.status()[0]["beat_note"] == runner.beat_note
    asked = len(mark(stage))
    await run_out(stage.time, stage.store.save_settings({"scene_colours": "own"}))  # another setting asks nothing again
    await stage.time.advance(1)
    assert len(mark(stage)) == asked
    await light(stage, False)
    assert runner.beat_note is None


async def test_with_lights_in_the_room_the_files_beats_still_count(hass: HomeAssistant, stage) -> None:  # noqa: F811
    """The draft for the lights has beats of its own. The choreography was drawn for those in its file."""
    FakeScenes(hass)
    hass.states.async_set(CABINET, "on", {"supported_color_modes": ["xy", "color_temp"], "color_mode": "xy", "brightness": 100, "xy_color": (0.3, 0.3)})
    await stage.store.save_settings({"beat_light": True, "auto": {MA_PLAYER: {"enabled": True, "fixtures": [BOARD, CABINET], "fallback": SCENE}}})
    await stage.choreographies.store(file(song_of(track()), beats=beats(1.1)))
    await start_song(hass, stage)
    for _ in range(300):
        runners = list(stage.manager.runners.values())
        if runners and len(runners[0].show["lanes"]) == 2:
            break
        await asyncio.sleep(0.01)
        await stage.time.advance(0.02)
    assert len(runners[0].show["lanes"]) == 2
    await stage.time.advance(1)
    assert on_bars(await lit_at(stage), 1.1)


async def test_a_scene_without_a_draft_gets_the_songs_beats_too(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await stage.store.save_settings({"beat_light": True, "auto": {MA_PLAYER: {"enabled": True, "fixtures": [BOARD], "fallback": SCENE, "draft": False}}})
    await start_song(hass, stage)
    await settle(stage, "fallback")
    await found(stage)
    assert on_bars(await lit_at(stage), 0.23)


async def test_a_first_play_without_beats_from_the_relay_is_explained(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await light(stage)
    await start_song(hass, stage, analysed=False)
    await settle(stage, "fallback")
    await found(stage, "has not analysed")


# ------------------------------------------------------------------ on Bluetooth
@pytest.fixture
async def home(hass: HomeAssistant, air, tmp_path):  # noqa: F811
    air.choreographies = await shelf(hass, air, tmp_path)
    air.mass = FakeMass()
    entry = add_music_assistant(hass, air.mass)
    air.auto = AutoShows(hass, air.store, air.manager, choreographies=air.choreographies)
    air.auto.start()
    yield air
    await air.auto.shutdown()
    await run_out(air.time, air.manager.shutdown())
    unload_music_assistant(hass, entry)


async def test_on_bluetooth_a_still_picture_gets_the_light(hass: HomeAssistant, home) -> None:
    await home.store.save_settings({"beat_light": True, "auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": picture(0), "draft": False}}})
    await start_song(hass, home)
    await settle(home, "fallback")
    await found(home)
    seen: list[tuple[float, int]] = []
    home.engine._listeners.add(lambda: seen.append((home.time.now() - home.started, home.engine.last_frame[0])))
    await home.time.advance(9)
    on = [at for (at, led), (_at, before) in zip(seen[1:], seen, strict=False) if led == WHITE != before]
    assert len(on) >= 3 and all(abs((t - 0.23 + 1) % 2 - 1) < 0.1 for t in on)


async def test_on_bluetooth_a_moving_scene_leaves_it_dark_and_the_page_says_so(hass: HomeAssistant, home) -> None:
    await home.store.save_settings({"beat_light": True, "auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": SCENE, "draft": False}}})
    await home.choreographies.store(file(song_of(track()), beats=beats(0.3)))
    await start_song(hass, home)
    await settle(home, "fallback")
    for _ in range(300):
        (runner,) = home.manager.runners.values()
        if runner.downbeats:
            break
        await asyncio.sleep(0.01)
        await home.time.advance(0.02)
    assert runner.beat_note == "The beat light stays off on Home curtain because the picture moves. Over Bluetooth, it needs a still one."
