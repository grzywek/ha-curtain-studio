"""Songs that are played often go to a playlist, and its songs get their own choreography (docs/adr/018).

Time is virtual, and Music Assistant is the fake of ma_fakes.py. Songs, artists and ids are made up."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.choreography import Choreographies
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.dossier import DossierStore, dossier_key
from custom_components.curtain_studio.plays import NotAdded, Plays, Songs, counts_after, same_song, song_id
from custom_components.curtain_studio.showmodel import ShowStore
from custom_components.curtain_studio.ws_plays import PLAYS_WS
from custom_components.curtain_studio.ws_shows import SHOW_WS

from .fakes import FakeTime
from .ma_fakes import (
    MA_PLAYER,
    PLAYLIST,
    PLAYLIST_ID,
    FakeMass,
    FakePlaylist,
    MusicAssistantError,
    add_music_assistant,
    provider_track,
    set_ma_player,
    unload_music_assistant,
)
from .test_choreography import file

DAY = 86400.0
SONG = provider_track("n1", "Neon Harbour", duration=200)
OTHER = provider_track("p1", "Paper Satellites", "Nobody Real", 180)
READ = "music/playlists/playlist_tracks"
ADD = "music/playlists/add_playlist_tracks"


async def plays_of(hass: HomeAssistant, desk: SimpleNamespace) -> Plays:
    """The counted plays, as they are after Home Assistant starts."""
    plays = Plays(hass, desk.shows, desk.choreographies, desk.time)
    await plays.async_load()
    plays.start()
    plays.follow((MA_PLAYER,))
    return plays


@pytest.fixture
async def desk(hass: HomeAssistant, hass_storage, tmp_path):
    time, mass = FakeTime(), FakeMass()
    entry = add_music_assistant(hass, mass)
    for t in (SONG, OTHER):
        mass.add(t, None)
    mass.playlists[PLAYLIST_ID] = FakePlaylist("Curtain Studio", [])
    shows, dossiers = ShowStore(hass), DossierStore(hass)
    await shows.save_settings({"music_list": {"player": MA_PLAYER, "uri": PLAYLIST}})
    choreographies = Choreographies(hass, dossiers, time, directory=str(tmp_path / "choreographies"))
    desk = SimpleNamespace(time=time, mass=mass, playlist=mass.playlists[PLAYLIST_ID], shows=shows, dossiers=dossiers, choreographies=choreographies)
    desk.plays = await plays_of(hass, desk)
    hass.data.setdefault(DOMAIN, {}).update(shows=shows, dossiers=dossiers, plays=desk.plays)
    yield desk
    await desk.plays.shutdown()
    unload_music_assistant(hass, entry)


async def play(hass: HomeAssistant, desk, t: dict[str, Any] = SONG, seconds: float | None = None, player: str = MA_PLAYER) -> None:
    """The player plays a song from its start for `seconds` (the whole song), then stops."""
    set_ma_player(hass, desk.time, t, player=player)
    await desk.time.advance(t["duration"] if seconds is None else seconds)
    set_ma_player(hass, desk.time, None, state="idle", player=player)
    await desk.time.advance(5)


def counted(desk, t: dict[str, Any] = SONG) -> int:
    song = desk.plays.songs.get(song_id(t["name"], t["artists"][0]["name"]))
    return len(song["plays"]) if song else 0


def block_of(t: dict[str, Any]) -> dict[str, Any]:
    """A song as requests and playlists name it."""
    return {"title": t["name"], "artist": t["artists"][0]["name"], "duration": float(t["duration"]), "uris": [t["uri"]]}


def on_playlist(desk) -> list[str]:
    return [t["name"] for t in desk.playlist.items]


# --------------------------------------------------------------- when a play counts
def test_half_of_the_song_or_four_minutes() -> None:
    assert counts_after(200) == 100 and counts_after(480) == 240 and counts_after(900) == 240
    assert counts_after(None) == 240  # a player that gives no length


async def test_a_play_counts_after_half_of_the_song(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    await play(hass, desk, seconds=99)
    assert counted(desk) == 0
    await play(hass, desk, seconds=101)
    assert counted(desk) == 1


async def test_a_long_song_counts_after_four_minutes(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    long = provider_track("l1", "Slow River", duration=1200)
    await play(hass, desk, long, seconds=239)
    assert counted(desk, long) == 0
    await play(hass, desk, long, seconds=241)
    assert counted(desk, long) == 1


async def test_a_pause_is_not_listening_and_does_no_harm(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    set_ma_player(hass, desk.time, SONG)
    await desk.time.advance(60)
    set_ma_player(hass, desk.time, SONG, state="paused", position=60)
    await desk.time.advance(1000)
    set_ma_player(hass, desk.time, SONG, position=60)
    await desk.time.advance(39)
    assert counted(desk) == 0
    await desk.time.advance(2)
    assert counted(desk) == 1


async def test_a_skipped_part_does_not_count(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    set_ma_player(hass, desk.time, SONG)
    await desk.time.advance(10)
    set_ma_player(hass, desk.time, SONG, position=150)
    await desk.time.advance(50)
    set_ma_player(hass, desk.time, OTHER)
    await desk.time.advance(1)
    assert counted(desk) == 0


async def test_one_start_counts_once(hass: HomeAssistant, desk) -> None:
    """Also when the owner goes back to the beginning, or the player stops and goes on in the middle of the song."""
    await desk.plays.save_settings({"add": True})
    set_ma_player(hass, desk.time, SONG)
    await desk.time.advance(150)
    set_ma_player(hass, desk.time, SONG, position=0)
    await desk.time.advance(150)
    set_ma_player(hass, desk.time, SONG, state="unavailable", position=None)
    await desk.time.advance(5)
    set_ma_player(hass, desk.time, SONG, position=40)
    await desk.time.advance(150)
    assert counted(desk) == 1


async def test_a_song_on_repeat_counts_each_time(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True, "plays": 20})
    for _ in range(3):
        set_ma_player(hass, desk.time, SONG)
        await desk.time.advance(200)
    assert counted(desk) == 3


async def test_a_restart_does_not_count_a_start_twice(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    long = provider_track("l1", "Slow River", duration=1200)
    set_ma_player(hass, desk.time, long)
    await desk.time.advance(300)
    await desk.plays.shutdown()
    desk.plays = await plays_of(hass, desk)
    await desk.time.advance(800)
    assert counted(desk, long) == 1


async def test_speakers_that_play_together_count_once(hass: HomeAssistant, desk) -> None:
    """Each of them reports the song, a moment apart."""
    await desk.plays.save_settings({"add": True, "plays": 20})
    garage = "media_player.garage"
    desk.plays.follow((MA_PLAYER, garage))
    for _ in range(2):
        set_ma_player(hass, desk.time, SONG)
        await desk.time.advance(0.7)
        set_ma_player(hass, desk.time, SONG, player=garage)
        await desk.time.advance(199.3)
    assert counted(desk) == 2


async def test_only_players_with_auto_shows_count(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    desk.plays.follow(())
    auto = AutoShows(hass, desk.shows, SimpleNamespace(time=desk.time, running_on=lambda p: [], testing=None), plays=desk.plays)
    kitchen = "media_player.kitchen"
    await desk.shows.save_settings({"auto": {kitchen: {"enabled": True, "draft": False}, MA_PLAYER: {"enabled": False}}})
    auto.start()
    await play(hass, desk)
    assert counted(desk) == 0
    await play(hass, desk, player=kitchen)
    assert counted(desk) == 1
    await auto.shutdown()


async def test_only_songs_of_music_assistant_count(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    radio = {**provider_track("r1", "Some Radio", duration=400), "uri": "library://radio/3"}
    await play(hass, desk, radio)
    assert counted(desk, radio) == 0


async def test_nothing_is_kept_while_the_setting_is_off(hass: HomeAssistant, desk) -> None:
    assert desk.plays.settings == {"add": False, "plays": 3, "days": 30, "choreographies": False, "per_day": 2, "skip": False}
    for _ in range(4):
        await play(hass, desk)
    assert desk.plays.songs == {} and on_playlist(desk) == [] and desk.mass.commands(READ) == []


async def test_plays_are_kept_for_30_days(hass: HomeAssistant, desk, hass_storage) -> None:
    await desk.plays.save_settings({"add": True, "plays": 20, "days": 7})
    await play(hass, desk)
    kept = hass_storage[f"{DOMAIN}.plays"]["data"]["songs"][song_id("Neon Harbour", "The Fake Lanterns")]
    assert kept["title"] == "Neon Harbour" and kept["artist"] == "The Fake Lanterns" and kept["uri"] == SONG["uri"] and len(kept["plays"]) == 1
    await desk.time.advance(29 * DAY)
    await play(hass, desk, OTHER)
    assert counted(desk) == 1
    await desk.time.advance(2 * DAY)
    await play(hass, desk, OTHER)
    assert counted(desk) == 0 and counted(desk, OTHER) == 2


# ------------------------------------------------------------------ enough plays
async def test_the_third_play_adds_the_song(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    await play(hass, desk)
    await play(hass, desk)
    assert on_playlist(desk) == [] and desk.plays.status()["close"] == [{"title": "Neon Harbour", "artist": "The Fake Lanterns", "plays": 2}]
    await play(hass, desk)
    assert on_playlist(desk) == ["Neon Harbour"]
    status = desk.plays.status()
    assert [s["title"] for s in status["added"]] == ["Neon Harbour"] and status["close"] == [] and status["error"] is None


@pytest.mark.parametrize(("days", "added"), [(7, False), (30, True)])
async def test_the_period_counts_back_from_now(hass: HomeAssistant, desk, days: int, added: bool) -> None:
    await desk.plays.save_settings({"add": True, "days": days})
    for _ in range(3):
        await play(hass, desk)
        await desk.time.advance(4 * DAY)
    assert bool(on_playlist(desk)) is added


async def test_two_recordings_of_a_song_count_together(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True})
    again = provider_track("n2", "NEON   Harbour!", "The Fake Lanterns", 260)
    cover = provider_track("n3", "Neon Harbour", "Nobody Real", 200)
    for t in (again, cover):
        desk.mass.add(t, None)
    await play(hass, desk)
    await play(hass, desk, cover)
    await play(hass, desk, again)
    assert counted(desk) == 2 and counted(desk, cover) == 1 and on_playlist(desk) == []
    await play(hass, desk)
    assert on_playlist(desk) == ["Neon Harbour"]


def test_a_title_of_punctuation_is_a_title() -> None:
    assert song_id("???", "A") != song_id("!!!", "A")


# ----------------------------------------------------------------- the playlist
@pytest.mark.parametrize("there", [
    SONG,  # by its URI
    provider_track("n9", "neon harbour", "The Fake Lanterns", 202),  # by title, artist and length
])
async def test_a_song_that_is_there_is_not_added(hass: HomeAssistant, desk, there: dict[str, Any]) -> None:
    desk.playlist.items = [*(provider_track(f"s{n}", f"Song {n}") for n in range(600)), there]
    await desk.plays.save_settings({"add": True, "plays": 2})
    await play(hass, desk)
    await play(hass, desk)
    assert desk.mass.commands(ADD) == [] and len(desk.plays.status()["added"]) == 1


async def test_another_recording_does_not_stand_for_the_song(hass: HomeAssistant, desk) -> None:
    desk.playlist.items = [provider_track("n9", "Neon Harbour", "The Fake Lanterns", 320)]
    await desk.plays.save_settings({"add": True, "plays": 2})
    await play(hass, desk)
    await play(hass, desk)
    assert len(desk.playlist.items) == 2


async def test_a_song_that_the_owner_takes_off_stays_off(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True, "plays": 2})
    for _ in range(2):
        await play(hass, desk)
    desk.playlist.items.clear()
    await desk.time.advance(40 * DAY)
    for _ in range(3):
        await play(hass, desk)
    assert on_playlist(desk) == [] and len(desk.mass.commands(ADD)) == 1


@pytest.mark.parametrize("trouble", ["refused", "no provider", "never answers"])
async def test_a_playlist_that_cannot_be_read_gets_nothing(hass: HomeAssistant, desk, trouble: str, monkeypatch) -> None:
    """The song may be there: adding it without knowing could put it there twice."""
    await desk.plays.save_settings({"add": True, "plays": 2})
    await play(hass, desk)
    ask = desk.mass.send_command
    if trouble == "refused":
        desk.mass.fail[READ] = MusicAssistantError("Spotify said 502")
    elif trouble == "no provider":
        desk.mass.spotify = False
    else:

        async def silent(command, **args):
            if command == READ:
                await hass.loop.create_future()
            return await ask(command, **args)

        monkeypatch.setattr(desk.mass, "send_command", silent)
    await play(hass, desk)
    assert desk.mass.commands(ADD) == []
    error = desk.plays.status()["error"]
    assert error["song"] == "The Fake Lanterns – Neon Harbour" and "next time this song plays" in error["action"]

    # The next play tries again, even when the plays before are too old to count.
    desk.mass.fail.clear()
    desk.mass.spotify = True
    monkeypatch.setattr(desk.mass, "send_command", ask)
    await desk.time.advance(31 * DAY)
    await play(hass, desk)
    assert on_playlist(desk) == ["Neon Harbour"] and desk.plays.status()["error"] is None


async def test_a_lost_answer_does_not_add_the_song_twice(hass: HomeAssistant, desk) -> None:
    """The connection breaks after Music Assistant got the request, and the playlist cannot be read for a while either."""
    await desk.plays.save_settings({"add": True, "plays": 2})
    await play(hass, desk)
    desk.mass.lose_answer = True
    ask, broken = desk.mass.send_command, []

    async def breaks(command, **args):
        if command == ADD:
            broken.append(command)
        elif broken:
            raise MusicAssistantError("Not connected")
        return await ask(command, **args)

    desk.mass.send_command = breaks
    await play(hass, desk)
    assert on_playlist(desk) == ["Neon Harbour"]  # it is there, and Curtain Studio cannot know
    error = desk.plays.status()["error"]
    assert "may not have been added" in error["message"] and "check the playlist" in error["action"]

    desk.mass.send_command = ask
    await play(hass, desk)
    assert on_playlist(desk) == ["Neon Harbour"] and len(desk.mass.commands(ADD)) == 1
    assert desk.plays.status()["error"] is None and len(desk.plays.status()["added"]) == 1


async def test_a_lost_answer_is_looked_up_at_once(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True, "plays": 2})
    desk.mass.lose_answer = True
    await play(hass, desk)
    await play(hass, desk)
    assert desk.plays.status()["error"] is None and len(desk.plays.status()["added"]) == 1


async def test_a_song_that_the_provider_does_not_have_is_no_success(hass: HomeAssistant, desk) -> None:
    """Music Assistant ends its task with "success" although it added nothing."""
    desk.mass.not_at_provider.add(SONG["uri"])
    await desk.plays.save_settings({"add": True, "plays": 2})
    for _ in range(2):
        await play(hass, desk)
    status = desk.plays.status()
    assert status["added"] == [] and "without adding" in status["error"]["message"]


async def test_the_version_of_another_provider_counts_as_added(hass: HomeAssistant, desk) -> None:
    """A song from Tidal goes to a Spotify playlist as Spotify's version, with its own URI, title and length."""
    tidal = provider_track("t1", "Glass Tram", "Nobody Real", 200)
    tidal.update(provider="tidal--1", uri="tidal--1://track/t1")
    tidal["provider_mappings"][0]["provider_instance"] = "tidal--1"
    desk.mass.add(tidal, None)
    ask = desk.mass._run_add

    def matched(playlist, uris, task):
        ask(playlist, [], task)
        playlist.items.append(provider_track("g7", "Glass Tram (Remastered)", "Nobody Real", 207))

    desk.mass._run_add = matched
    await desk.plays.save_settings({"add": True, "plays": 2})
    for _ in range(2):
        await play(hass, desk, tidal)
    assert desk.plays.status()["error"] is None and len(desk.plays.status()["added"]) == 1


async def test_the_song_is_known_by_its_uri_whatever_the_playlist_calls_it(hass: HomeAssistant, desk) -> None:
    ask = desk.mass._run_add

    def renamed(playlist, uris, task):
        ask(playlist, [], task)
        playlist.items.append(provider_track("n1", "Port of Light", "Nobody Real", 200))

    desk.mass._run_add = renamed
    await desk.plays.save_settings({"add": True, "plays": 2})
    for _ in range(2):
        await play(hass, desk)
    assert desk.plays.status()["error"] is None and len(desk.plays.status()["added"]) == 1


async def test_what_was_added_is_known_after_a_restart(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"add": True, "plays": 2})
    for _ in range(2):
        await play(hass, desk)
    desk.playlist.items.clear()
    await desk.plays.shutdown()
    desk.plays = await plays_of(hass, desk)
    assert desk.plays.settings["add"] is True
    await play(hass, desk)
    assert on_playlist(desk) == []


# ------------------------------------------------------------------- settings
async def test_nothing_can_be_switched_on_without_a_playlist(hass: HomeAssistant, desk) -> None:
    await desk.shows.save_settings({"music_list": {}})
    for change in ({"add": True}, {"choreographies": True}):
        with pytest.raises(ValueError, match="Choose a playlist first"):
            await desk.plays.save_settings(change)
    with pytest.raises(ValueError, match="Choose a playlist first"):
        await desk.plays.add_playing(MA_PLAYER)


async def test_adding_needs_a_playlist_that_can_be_changed(hass: HomeAssistant, desk) -> None:
    desk.playlist.editable = False
    with pytest.raises(ValueError, match="can't change"):
        await desk.plays.save_settings({"add": True})
    assert desk.plays.settings["add"] is False


async def test_without_a_playlist_both_settings_go_off(hass: HomeAssistant, desk) -> None:
    """Otherwise a playlist chosen weeks later would start to cost him choreographies."""
    await desk.plays.save_settings({"add": True, "choreographies": True, "plays": 5})
    await desk.shows.save_settings({"music_list": {}})
    await desk.plays.playlist_changed()
    assert desk.plays.settings == {"add": False, "plays": 5, "days": 30, "choreographies": False, "per_day": 2, "skip": False}


# --------------------------------------------------------- the button for this song
async def test_the_button_adds_the_playing_song_at_once(hass: HomeAssistant, desk) -> None:
    set_ma_player(hass, desk.time, SONG)
    task = hass.async_create_task(desk.plays.add_playing(MA_PLAYER))
    await desk.time.advance(5)
    assert await task == "Added to the playlist." and on_playlist(desk) == ["Neon Harbour"]
    assert await desk.plays.add_playing(MA_PLAYER) == "This song is already on the playlist."
    desk.playlist.items.clear()  # he took it off, and now asks for it himself
    task = hass.async_create_task(desk.plays.add_playing(MA_PLAYER))
    await desk.time.advance(5)
    await task
    assert on_playlist(desk) == ["Neon Harbour"]


async def test_the_button_says_that_the_playlist_cannot_be_changed(hass: HomeAssistant, desk) -> None:
    desk.playlist.editable = False
    set_ma_player(hass, desk.time, SONG)
    with pytest.raises(NotAdded, match="can't change the playlist “Curtain Studio”") as err:
        await desk.plays.add_playing(MA_PLAYER)
    assert "you can edit" in err.value.action and desk.mass.commands(ADD) == []


async def test_a_player_of_another_music_assistant_cannot_add(hass: HomeAssistant, desk) -> None:
    """Its ids mean other songs there."""
    second = FakeMass()
    entry = add_music_assistant(hass, second, player="media_player.cabin", player_id="cabin")
    set_ma_player(hass, desk.time, SONG, player="media_player.cabin")
    with pytest.raises(NotAdded, match="different Music Assistants"):
        await desk.plays.add_playing("media_player.cabin")
    unload_music_assistant(hass, entry)


# ------------------------------------------------------------ choreographies
def songs(count: int) -> list[dict[str, Any]]:
    return [provider_track(f"s{n}", f"Song {n}") for n in range(count)]


def requested(desk) -> list[str]:
    return [e["song"]["title"] for e in desk.choreographies.songs.values() if e["request"]]


async def next_day(desk) -> None:
    await desk.time.advance(DAY)


async def test_songs_on_the_playlist_get_a_request_after_a_song_ends(hass: HomeAssistant, desk) -> None:
    desk.playlist.items = songs(5)
    await play(hass, desk)
    assert requested(desk) == []  # off by default
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    assert requested(desk) == ["Song 0", "Song 1"] and desk.plays.asked_today() == 2
    await play(hass, desk)
    assert len(requested(desk)) == 2  # the day's limit
    await next_day(desk)
    assert len(requested(desk)) == 2  # nothing by the clock alone
    await play(hass, desk)
    assert requested(desk) == [f"Song {n}" for n in range(4)]


async def test_refreshing_the_list_finds_new_songs_at_once(hass: HomeAssistant, desk) -> None:
    """On 2026-12-31 the owner added 89 songs and pressed Refresh. The list did not name them: only the end of a song and a restart looked for them."""
    await desk.plays.save_settings({"choreographies": True, "per_day": 3})
    await desk.time.advance(1)
    desk.playlist.items = songs(2)
    assert await desk.plays.ask_for_choreographies() == {"asked": 0, "left": 0, "error": None}  # opening the page: once a minute is enough
    assert await desk.plays.ask_for_choreographies(now=True) == {"asked": 2, "left": 0, "error": None}
    assert requested(desk) == ["Song 0", "Song 1"]
    assert await desk.plays.ask_for_choreographies(now=True) == {"asked": 0, "left": 0, "error": None}
    desk.playlist.items = songs(6)
    assert await desk.plays.ask_for_choreographies(now=True) == {"asked": 1, "left": 3, "error": None}  # the day's limit holds
    assert await desk.plays.ask_for_choreographies(now=True) == {"asked": 0, "left": 3, "error": None}
    await desk.plays.save_settings({"choreographies": False})
    assert await desk.plays.ask_for_choreographies(now=True) == {"asked": 0, "left": 0, "error": None}


async def test_the_limit_is_for_the_local_day(hass: HomeAssistant, desk) -> None:
    """It is 12:00 in the test's time zone, and midnight in UTC comes 4 hours later."""
    desk.playlist.items = songs(5)
    await desk.plays.save_settings({"choreographies": True, "per_day": 1})
    await desk.time.advance(5 * 3600)
    await play(hass, desk)
    assert len(requested(desk)) == 1
    await desk.time.advance(7 * 3600)
    await play(hass, desk)
    assert len(requested(desk)) == 2


async def test_at_start_up_the_playlist_is_checked(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    desk.playlist.items = songs(1)
    await desk.plays.shutdown()
    desk.plays = await plays_of(hass, desk)
    await desk.time.advance(1)
    assert requested(desk) == ["Song 0"]


async def test_skipping_through_songs_reads_the_playlist_once(hass: HomeAssistant, desk) -> None:
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(100)
    before = len(desk.mass.commands(READ))
    for _ in range(4):
        await play(hass, desk, seconds=2)
        await play(hass, desk, OTHER, seconds=2)
    assert len(desk.mass.commands(READ)) == before + 1


async def test_a_song_with_a_choreography_or_a_request_is_left_alone(hass: HomeAssistant, desk) -> None:
    first, second, third = (block_of(t) for t in songs(3))
    await desk.choreographies.request(first, "calmer")
    await desk.choreographies.request({**second, "uris": []})  # sent from a file: found by title, artist and length
    entry = next(e for e in desk.choreographies.songs.values() if e["song"]["title"] == "Song 1")
    entry.update(made={"stored": "2026-12-01T00:00:00+00:00"}, request=None, on=False)
    desk.playlist.items = songs(3)
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    assert desk.plays.asked_today() == 1 and requested(desk) == ["Song 0", "Song 2"]
    assert desk.choreographies.songs[dossier_key(first["uris"])]["request"]["note"] == "calmer"


@pytest.mark.parametrize("end", ["cancelled", "failed", "deleted", "his own, cancelled"])
async def test_each_song_gets_one_attempt(hass: HomeAssistant, desk, end: str) -> None:
    song = block_of(songs(1)[0])
    key = dossier_key(song["uris"])
    if end == "his own, cancelled":
        await desk.choreographies.request(song)
        await desk.choreographies.cancel(key)
        await desk.time.advance(1)
    desk.playlist.items = songs(1)
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    if end == "cancelled":
        await desk.choreographies.cancel(key)
    elif end == "failed":
        await desk.choreographies.fail(key, "The lines were blurred.")
    elif end == "deleted":
        del desk.choreographies.songs[key]
    for _ in range(2):
        await next_day(desk)
        await play(hass, desk)
    waiting = [e for e in desk.choreographies.songs.values() if (e["request"] or {}).get("state") == "waiting"]
    assert waiting == []
    await desk.choreographies.request(song)  # he can


async def test_a_choreography_he_deletes_does_not_come_back(hass: HomeAssistant, desk) -> None:
    """He asked for it himself, while its song was on the playlist."""
    song = block_of(songs(1)[0])
    key = await desk.choreographies.request(song)
    desk.playlist.items = songs(1)
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    del desk.choreographies.songs[key]
    await next_day(desk)
    await play(hass, desk)
    assert desk.choreographies.songs == {}


async def test_a_choreography_deleted_in_the_panel_is_not_asked_for_again(hass: HomeAssistant, desk) -> None:
    """It was sent from a file, so Curtain Studio had not noted an attempt for its song. Asking again would use up his paid limit."""
    song = block_of(songs(1)[0])
    key = await desk.choreographies.request(song)
    desk.choreographies.songs[key].update(made={"stored": "2026-12-01T00:00:00+00:00"}, request=None)
    await desk.choreographies.delete(key)
    desk.playlist.items = songs(1)
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    assert requested(desk) == [] and desk.plays.asked_today() == 0


async def test_the_attempt_is_saved_before_the_request(hass: HomeAssistant, desk, hass_storage, monkeypatch) -> None:
    """Home Assistant may stop in between. That costs the song its attempt, not the owner a second design."""
    desk.playlist.items = songs(1)
    saved: list[Any] = []

    async def stops(song, note="", by=None):
        saved.append(hass_storage[f"{DOMAIN}.plays"]["data"])
        raise ValueError("stopped")

    monkeypatch.setattr(desk.choreographies, "request", stops)
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    assert [a["song"]["title"] for a in saved[0]["attempts"]] == ["Song 0"] and len(saved[0]["asked"]) == 1


def analyse(desk, *titles: str) -> None:
    """The worker has analysed these songs of the playlist."""
    for t in desk.playlist.items:
        if t["name"] in titles or not titles:
            song = block_of(t)
            desk.dossiers.index[dossier_key(song["uris"])] = {"song": {**song, "album": ""}, "created": "2026-12-01"}


async def handed(desk) -> list[str]:
    """What the worker gets if it asks until there is nothing left."""
    out = []
    while (got := await desk.choreographies.next("worker")) is not None:
        out.append(got["song"]["title"])
    return out


def line(desk, title: str) -> str:
    return next(s["line"] for s in desk.choreographies.status() if s["title"] == title)


async def ten_waiting(hass: HomeAssistant, desk) -> None:
    """Two requests a day for songs that nobody plays: they wait, and pile up."""
    desk.playlist.items = songs(10)
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    for _ in range(4):
        await next_day(desk)
        await play(hass, desk)
    assert len(requested(desk)) == 10 and await handed(desk) == []
    await next_day(desk)


async def test_requests_that_pile_up_are_not_all_designed_on_one_day(hass: HomeAssistant, desk) -> None:
    """Each design uses part of his AI limit. Without this, a day of listening could start ten."""
    await ten_waiting(hass, desk)
    analyse(desk)
    assert line(desk, "Song 1") == "Waiting for the worker."
    assert line(desk, "Song 2") == "Today's playlist limit is reached. Waiting for another day."  # two others come first
    assert await handed(desk) == ["Song 0", "Song 1"] and desk.plays.status()["started_today"] == 2
    await desk.choreographies.fail(dossier_key(block_of(songs(1)[0])["uris"]), "The lines were blurred.")
    assert await handed(desk) == []  # it was tried, so it counts
    again = Choreographies(hass, desk.dossiers, desk.time)
    await again.async_load()
    again.playlist_limit = desk.choreographies.playlist_limit
    assert await again.next("worker") is None  # Home Assistant may start again in between
    await desk.plays.save_settings({"per_day": 3})
    assert await handed(desk) == ["Song 2"]
    await next_day(desk)
    assert desk.plays.status()["started_today"] == 0 and await handed(desk) == ["Song 3", "Song 4", "Song 5"]


async def test_the_limit_for_designs_is_for_the_local_day(hass: HomeAssistant, desk) -> None:
    """It is 12:00 in the test's time zone, and midnight in UTC comes 4 hours later."""
    await ten_waiting(hass, desk)
    analyse(desk)
    assert len(await handed(desk)) == 2
    await desk.time.advance(5 * 3600)
    assert await handed(desk) == []
    await desk.time.advance(7 * 3600)
    assert len(await handed(desk)) == 2


async def test_his_own_requests_are_never_held_back(hass: HomeAssistant, desk) -> None:
    await ten_waiting(hass, desk)
    analyse(desk)
    assert await handed(desk) == ["Song 0", "Song 1"]
    own = block_of(OTHER)
    desk.dossiers.index[dossier_key(own["uris"])] = {"song": {**own, "album": ""}, "created": "2026-12-01"}
    await desk.choreographies.request(own)
    assert await handed(desk) == ["Paper Satellites"] and desk.plays.status()["started_today"] == 2  # it does not count either
    # He asks for one that waits for the limit: then it is his.
    waiting = dossier_key(block_of(songs(8)[7])["uris"])
    await desk.choreographies.request_again(waiting, "calmer")
    assert line(desk, "Song 7") == "Waiting for the worker."
    got = await desk.choreographies.next("worker")
    assert (got["song"]["title"], got["note"]) == ("Song 7", "calmer") and desk.plays.status()["started_today"] == 2
    with pytest.raises(ValueError, match="already asked for"):
        await desk.choreographies.request_again(waiting)
    with pytest.raises(ValueError, match="already designing"):
        await desk.choreographies.request(block_of(songs(1)[0]))  # the playlist's, under way


async def test_switched_off_the_playlists_requests_wait(hass: HomeAssistant, desk) -> None:
    await ten_waiting(hass, desk)
    analyse(desk, "Song 0", "Song 1")
    first = await desk.choreographies.next("worker")
    await desk.plays.save_settings({"choreographies": False})
    assert await handed(desk) == []
    assert line(desk, "Song 1") == line(desk, "Song 9") == "Waiting: playlist choreographies are switched off."
    assert line(desk, first["song"]["title"]).startswith("Being designed")  # it is paid for
    await desk.plays.save_settings({"choreographies": True})
    assert line(desk, "Song 9") == "Waiting for you to play the song from start to end in Music Assistant, not in the Spotify app."
    assert await handed(desk) == ["Song 1"]
    # Without a playlist nothing is designed for it either.
    await next_day(desk)
    analyse(desk)
    await desk.shows.save_settings({"music_list": {}})
    await desk.plays.playlist_changed()
    assert await handed(desk) == []


async def test_songs_nobody_plays_do_not_block_the_others(hass: HomeAssistant, desk) -> None:
    """Analysed songs come first, by the URIs of their analysis."""
    desk.playlist.items = songs(6)
    ready = block_of(songs(6)[4])
    uris = ["library://track/9", "tidal--1://track/t4", ready["uris"][0]]  # it was analysed from another provider, which names it
    desk.dossiers.index[dossier_key(uris)] = {"song": {"title": "Song 4", "artist": ready["artist"], "album": "", "uris": uris}, "created": "2026-12-01"}
    await desk.plays.save_settings({"choreographies": True, "per_day": 1})
    await desk.time.advance(1)
    assert requested(desk) == ["Song 4"]
    assert (await desk.choreographies.next("worker"))["song"]["title"] == "Song 4"


async def test_a_song_that_cannot_get_one_costs_nothing(hass: HomeAssistant, desk) -> None:
    desk.playlist.items = [provider_track("x1", "Endless", duration=1000), *songs(3)]
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    assert requested(desk) == ["Song 0", "Song 1"] and desk.plays.asked_today() == 2
    assert "longer than 15 minutes" in desk.plays.status()["error"]["message"]


async def test_a_playlist_that_cannot_be_read_asks_for_nothing(hass: HomeAssistant, desk) -> None:
    desk.playlist.items = songs(1)
    desk.mass.fail[READ] = MusicAssistantError("Spotify said 502")
    await desk.plays.save_settings({"choreographies": True})
    await desk.time.advance(1)
    assert requested(desk) == [] and "502" in desk.plays.status()["error"]["message"]
    refreshed = await desk.plays.ask_for_choreographies(now=True)
    assert refreshed["asked"] == 0 and "502" in refreshed["error"]  # the page says so
    desk.mass.fail.clear()
    await desk.time.advance(100)
    await play(hass, desk)
    assert requested(desk) == ["Song 0"] and desk.plays.status()["error"] is None


# --------------------------------------------------------------- finding songs
def test_songs_are_found_by_uri_or_by_title_artist_and_length() -> None:
    song = block_of(SONG)
    assert same_song(song, {**song, "title": "Other", "uris": [SONG["uri"].upper()]})
    assert same_song({**song, "uris": []}, {**song, "duration": 201.5, "title": "NEON harbour"})
    assert not same_song({**song, "uris": []}, {**song, "duration": 203})
    assert not same_song({**song, "uris": []}, {**song, "artist": "Nobody Real"})
    assert same_song({**song, "uris": [], "duration": None}, song)
    found = Songs([block_of(OTHER), song])
    assert found.find({**song, "uris": []}) is song and found.find({**song, "title": "Unknown", "uris": []}) is None


# ------------------------------------------------------------------- websocket
async def test_the_panels_commands(hass: HomeAssistant, desk, hass_ws_client) -> None:
    assert await async_setup_component(hass, "websocket_api", {})
    for command in (*PLAYS_WS, *SHOW_WS):
        websocket_api.async_register_command(hass, command)
    client = await hass_ws_client(hass)

    async def ask(command: str, **fields: Any) -> dict[str, Any]:
        await client.send_json_auto_id({"type": f"{DOMAIN}/{command}", **fields})
        return await client.receive_json()

    status = (await ask("plays"))["result"]
    assert status == {
        "settings": {"add": False, "plays": 3, "days": 30, "choreographies": False, "per_day": 2, "skip": False},
        "playlist": {"player": MA_PLAYER, "uri": PLAYLIST}, "added": [], "added_count": 0, "close": [], "started_today": 0, "skip_note": "", "error": None,
    }
    assert (await ask("plays/settings", add=True, plays=2))["result"]["settings"]["plays"] == 2
    assert (await ask("plays/settings", days=7))["result"]["settings"] == {"add": True, "plays": 2, "days": 7, "choreographies": False, "per_day": 2, "skip": False}
    assert (await ask("plays/settings", per_day=100))["result"]["settings"]["per_day"] == 100  # 2026-12-29: "At most 10 a day" stopped the owner
    assert (await ask("plays/check"))["result"] == (await ask("plays/check", now=True))["result"] == {"asked": 0, "left": 0, "error": None}  # it is off
    for wrong in ({"plays": 1}, {"plays": 21}, {"days": 14}, {"per_day": 0}, {"per_day": 101}):
        assert not (await ask("plays/settings", **wrong))["success"]
    desk.playlist.items = [SONG]
    set_ma_player(hass, desk.time, SONG)
    assert (await ask("plays/add", media_player=MA_PLAYER))["result"] == {"line": "This song is already on the playlist."}
    desk.playlist.items, desk.playlist.editable = [], False
    refused = await ask("plays/add", media_player=MA_PLAYER)
    assert not refused["success"] and "can't change" in refused["error"]["message"] and "Choose one that you can edit" in refused["error"]["message"]

    # The playlist is chosen in the same place: only one that can be changed, and none switches everything off.
    refused = await ask("music/list", media_player=MA_PLAYER, playlist=PLAYLIST, remember=True)
    assert not refused["success"] and "can't change" in refused["error"]["message"]
    assert (await ask("music/list", media_player=MA_PLAYER, playlist="", remember=True))["success"]
    status = (await ask("plays"))["result"]
    assert status["playlist"] is None and status["settings"]["add"] is False


async def test_the_playlist_names_each_song_as_the_list_of_choreographies_does(hass: HomeAssistant, desk) -> None:
    """For the part Playlist of the page Custom. It is read at most once a minute, whoever asks."""
    made, asked, new = songs(3)
    desk.playlist.items = [new, asked, made]
    key = await desk.choreographies.store(file(block_of(made)))
    waits = await desk.choreographies.request(block_of(asked))
    told = await desk.plays.listed()
    assert told == {"error": None, "songs": [
        {"title": "Song 2", "artist": new["artists"][0]["name"], "key": None}, {"title": "Song 1", "artist": asked["artists"][0]["name"], "key": waits},
        {"title": "Song 0", "artist": made["artists"][0]["name"], "key": key},
    ]}
    desk.playlist.items = [made]
    assert len((await desk.plays.listed())["songs"]) == 3
    await desk.time.advance(61)
    assert [s["key"] for s in (await desk.plays.listed())["songs"]] == [key]
    await desk.shows.save_settings({"music_list": None})
    assert await desk.plays.listed() == {"songs": None, "error": None}


async def test_home_assistant_sets_it_up(hass: HomeAssistant) -> None:
    from .test_setup import setup_two_curtains  # noqa: PLC0415

    await setup_two_curtains(hass)
    data = hass.data[DOMAIN]
    assert data["auto_shows"].plays is data["plays"] and data["plays"].shows is data["shows"]
    assert data["plays"].choreographies is data["choreographies"]


async def test_only_an_administrator_changes_anything(hass: HomeAssistant, desk, hass_ws_client, hass_read_only_access_token) -> None:
    assert await async_setup_component(hass, "websocket_api", {})
    for command in PLAYS_WS:
        websocket_api.async_register_command(hass, command)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for command, allowed in (("plays", True), ("plays/songs", True), ("plays/settings", False), ("plays/check", False), ("plays/add", False)):
        await client.send_json_auto_id({"type": f"{DOMAIN}/{command}", **({"media_player": MA_PLAYER} if command == "plays/add" else {})})
        assert (await client.receive_json())["success"] is allowed
