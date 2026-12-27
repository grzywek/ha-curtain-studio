"""How Curtain Studio reads and changes a Music Assistant playlist: the requests, against a fake that follows the source of
Music Assistant 2.10.16 (`controllers/music/media/playlists.py`, `controllers/tasks/controller.py`; see ma_fakes.py)."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.ma import (
    MusicAssistantMissing,
    add_to_playlist,
    check_editable,
    fetch_track,
    music_list,
    playlist_songs,
)

from .fakes import FakeTime
from .ma_fakes import (
    LIBRARY_ID,
    MA_PLAYER,
    PLAYLIST,
    PLAYLIST_ID,
    SPOTIFY_ID,
    SPOTIFY_INSTANCE,
    FakeMass,
    FakePlaylist,
    MusicAssistantError,
    add_music_assistant,
    provider_track,
    track,
    unload_music_assistant,
)

URI = f"library://track/{LIBRARY_ID}"


@pytest.fixture
def mass(hass: HomeAssistant):
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    mass.add(track(), None)
    mass.playlists[PLAYLIST_ID] = FakePlaylist("Curtain Studio", [provider_track("s1", "Paper Satellites")])
    yield mass
    unload_music_assistant(hass, entry)


async def add(hass: HomeAssistant, time: FakeTime, seconds: float = 60) -> str | None:
    task = asyncio.ensure_future(add_to_playlist(hass, MA_PLAYER, PLAYLIST, URI, time))
    await time.advance(seconds)
    return await task


async def test_the_request_to_add_a_song(hass: HomeAssistant, mass: FakeMass) -> None:
    """add_playlist_tracks(db_playlist_id, uris) starts a background task; only tasks/get says when it is done."""
    assert await add(hass, FakeTime()) is None
    assert mass.calls == [
        ("music/playlists/add_playlist_tracks", {"db_playlist_id": PLAYLIST_ID, "uris": [URI]}),
        ("tasks/get", {"task_id": "task0"}),
        ("tasks/get", {"task_id": "task0"}),
    ]
    assert [t["item_id"] for t in mass.playlists[PLAYLIST_ID].items] == ["s1", SPOTIFY_ID]


async def test_the_reason_of_a_failed_task_is_returned(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.playlists[PLAYLIST_ID].editable = False
    assert await add(hass, FakeTime()) == "Playlist Curtain Studio is not editable"


async def test_a_task_that_does_not_end_is_unknown(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.task_polls = 1000
    with pytest.raises(MusicAssistantMissing) as err:
        await add(hass, FakeTime())
    assert err.value.reason == "no_answer"


async def test_a_lost_connection_does_not_look_like_a_stopped_task(hass: HomeAssistant, mass: FakeMass) -> None:
    """Music Assistant's client cancels the answers it waits for when the connection breaks. That must not end the caller silently."""
    mass.lose_answer = True
    with pytest.raises(MusicAssistantMissing) as err:
        await add(hass, FakeTime())
    assert err.value.reason == "no_answer"


async def test_a_task_that_is_stopped_stays_stopped(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.task_polls = 1000
    task = asyncio.ensure_future(add_to_playlist(hass, MA_PLAYER, PLAYLIST, URI, FakeTime()))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_playlist_is_read_whole_and_anew(hass: HomeAssistant, mass: FakeMass) -> None:
    """Music Assistant 2.10 answers from a cache that is up to 3 hours old. From 2.11 on it gives 500 items unless the limit is 0."""
    playlist = mass.playlists[PLAYLIST_ID]
    playlist.items = [provider_track(f"s{n}", f"Song {n}") for n in range(730)]
    songs = await playlist_songs(hass, MA_PLAYER, PLAYLIST)
    assert len(songs) == 730 and songs[729]["title"] == "Song 729"
    assert mass.commands("music/playlists/playlist_tracks") == [
        {"item_id": PLAYLIST_ID, "provider_instance_id_or_domain": "library", "force_refresh": True, "limit": 0}
    ]


async def test_an_empty_playlist_is_empty_only_when_its_provider_is_there(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.playlists[PLAYLIST_ID].items = []
    assert await playlist_songs(hass, MA_PLAYER, PLAYLIST) == []
    mass.spotify = False
    with pytest.raises(MusicAssistantMissing, match="Spotify is not available"):
        await playlist_songs(hass, MA_PLAYER, PLAYLIST)


async def test_a_refused_read_is_an_error(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.fail["music/playlists/playlist_tracks"] = MusicAssistantError("Spotify said 502")
    with pytest.raises(MusicAssistantMissing, match="502"):
        await playlist_songs(hass, MA_PLAYER, PLAYLIST)


async def test_an_answer_with_something_else_in_it_is_an_error(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.playlists[PLAYLIST_ID].items = [provider_track("s1", "Paper Satellites"), None]
    with pytest.raises(ValueError, match="Unexpected playlist response"):
        await playlist_songs(hass, MA_PLAYER, PLAYLIST)


@pytest.mark.parametrize("missing", ["not editable", "no feature"])
async def test_which_playlists_can_be_changed(hass: HomeAssistant, mass: FakeMass, monkeypatch, missing: str) -> None:
    assert await check_editable(hass, MA_PLAYER, PLAYLIST) == "Curtain Studio"
    if missing == "not editable":
        mass.playlists[PLAYLIST_ID].editable = False
    else:
        whole = mass.send_command

        async def without(command, **args):
            answer = await whole(command, **args)
            return [{**p, "supported_features": []} for p in answer] if command == "providers" else answer

        monkeypatch.setattr(mass, "send_command", without)
    with pytest.raises(MusicAssistantMissing) as err:
        await check_editable(hass, MA_PLAYER, PLAYLIST)
    assert err.value.reason == "not_editable"


async def test_the_list_says_which_playlists_can_be_changed(hass: HomeAssistant, mass: FakeMass) -> None:
    mass.playlists["8"] = FakePlaylist("Daily Mix", [], editable=False)
    assert (await music_list(hass, MA_PLAYER))["items"] == [
        {"title": "Curtain Studio", "uri": PLAYLIST, "editable": True}, {"title": "Daily Mix", "uri": "library://playlist/8", "editable": False}]


async def test_the_pages_of_a_long_playlist_do_not_repeat(hass: HomeAssistant, mass: FakeMass) -> None:
    """Regression (2026-12-27): Music Assistant 2.10 ignores limit and offset for a playlist's tracks, so "More tracks" showed the first 100 again and again."""
    playlist = mass.playlists[PLAYLIST_ID]
    playlist.items = playlist.cached = [provider_track(f"s{n}", f"Song {n}") for n in range(230)]
    titles, offset = [], 0
    while offset is not None:
        page = await music_list(hass, MA_PLAYER, PLAYLIST, offset)
        titles += [s["title"] for s in page["items"]]
        offset = page["next"]
        assert len(titles) <= 230
    assert titles == [f"Song {n}" for n in range(230)]


async def test_a_track_has_the_uris_of_all_its_providers(hass: HomeAssistant, mass: FakeMass) -> None:
    assert await fetch_track(hass, MA_PLAYER, URI) == {
        "title": "Neon Harbour", "artist": "The Fake Lanterns", "duration": 200, "uris": [URI, f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}"]}
    with pytest.raises(MusicAssistantMissing):
        await fetch_track(hass, MA_PLAYER, "library://radio/3")
