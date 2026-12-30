"""Only the songs that nobody has heard yet play to their end (docs/adr/037)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.curtain_studio import collect
from custom_components.curtain_studio.choreography import PLAYLIST
from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.dossier import dossier_key

from .ma_fakes import LIVE_SOURCE, MA_PLAYER, provider_track, set_live_player
from .test_plays import block_of, desk  # noqa: F401 - a fixture

READY, NEW, NEXT = (provider_track(f"c{n}", title, duration=200 + 10 * n) for n, title in enumerate(("Old Harbour", "New Lantern", "Second Harbour")))
GROUP = "media_player.group"


class Player:
    """A playlist in the Spotify app, on one or more players of a group that report the same song."""

    def __init__(self, hass: HomeAssistant, desk, songs: list[dict[str, Any]], players=(MA_PLAYER,)) -> None:  # noqa: F811
        self.hass, self.time, self.songs, self.players, self.at, self.skips = hass, desk.time, songs, players, 0, []
        hass.services.async_register("media_player", "media_next_track", self._next)

    async def _next(self, call) -> None:
        self.skips.append(self.songs[self.at % len(self.songs)]["name"])
        self.at += 1
        self.show()

    def show(self) -> None:
        song = self.songs[self.at % len(self.songs)]
        for player in self.players:
            set_live_player(self.hass, self.time, song, player=player)

    async def play(self, seconds: float) -> None:
        self.show()
        await self.time.advance(seconds)

    async def to_the_end(self) -> None:
        self.at += 1
        await self.play(10)


@pytest.fixture
async def ready(desk):  # noqa: F811
    for song in (READY, NEXT):
        desk.dossiers.index[dossier_key([song["uri"]])] = {"song": {**block_of(song), "album": ""}, "created": "2026-12-01"}
    await desk.plays.save_settings({"skip": True})
    return desk


async def test_songs_that_are_ready_are_skipped_until_a_new_one_comes(hass: HomeAssistant, ready) -> None:
    """2026-12-30: "think of something so that I don't play the songs that we have already"."""
    player = Player(hass, ready, [READY, NEXT, NEW, READY])
    await player.play(30)
    assert player.skips == ["Old Harbour", "Second Harbour"] and player.at == 2
    assert "New Lantern" in ready.plays.status()["skip_note"]
    await ready.time.advance(170)
    assert len(player.skips) == 2, "a new song plays to its end"
    await player.to_the_end()
    assert player.skips[2:] == ["Old Harbour"]


async def test_nothing_is_skipped_while_the_setting_is_off(hass: HomeAssistant, ready) -> None:
    await ready.plays.save_settings({"skip": False})
    player = Player(hass, ready, [READY, NEW])
    await player.play(60)
    assert player.skips == []
    await ready.plays.save_settings({"skip": True})
    await ready.time.advance(5)
    assert player.skips == ["Old Harbour"], "also the song that plays already"


async def test_it_switches_itself_off_when_nothing_is_missing(hass: HomeAssistant, ready) -> None:
    player = Player(hass, ready, [READY, NEXT])
    await player.play(30)
    assert ready.plays.settings["skip"] is False and ready.plays.status()["skip_note"] == collect.ALL_READY
    assert len(player.skips) == 2, "the music goes on"


async def test_two_players_of_a_group_skip_a_song_once(hass: HomeAssistant, ready) -> None:
    ready.plays.follow((MA_PLAYER, GROUP))
    player = Player(hass, ready, [READY, NEW, NEXT], players=(MA_PLAYER, GROUP))
    await player.play(30)
    assert player.skips == ["Old Harbour"]


async def test_the_length_of_the_song_before_is_not_believed(hass: HomeAssistant, ready) -> None:
    """A live source gives a new song the length of the last one for a moment (docs/adr/024)."""
    version = provider_track("c9", "Old Harbour", duration=320)  # the same title and artist, but another recording
    player = Player(hass, ready, [version])
    set_live_player(hass, ready.time, dict(version, duration=READY["duration"]))
    await ready.time.advance(1)
    player.show()
    await ready.time.advance(20)
    assert player.skips == []


async def test_a_song_that_waits_for_the_analysis_needs_no_second_play(hass: HomeAssistant, ready) -> None:
    ready.choreographies.recordings = SimpleNamespace(data={"jobs": [{"key": "x", "song": block_of(NEW)}]}, step=lambda key: None)
    player = Player(hass, ready, [NEW, provider_track("c8", "Third Lantern", duration=250)])
    await player.play(10)
    assert player.skips == ["New Lantern"]


async def test_a_release_that_waits_is_not_taken_for_the_one_that_is_ready(hass: HomeAssistant, ready) -> None:
    """2026-12-30: two releases of a song were 4 s apart. Spotify fades songs, so either could be the one that plays. The other one was ready, so the
    playlist's was skipped each time and waited for ever."""
    his = provider_track("c9", READY["name"], duration=READY["duration"] + 5)
    key = await ready.choreographies.request(block_of(his), by=PLAYLIST)
    player = Player(hass, ready, [dict(his, duration=READY["duration"] - 1), NEXT, NEW])  # as Spotify reports it
    await player.play(30)
    assert player.skips == []
    ready.choreographies.recordings = SimpleNamespace(data={"jobs": [{"key": key, "song": block_of(his)}]}, step=lambda key: None)
    assert ready.plays.collector.is_ready(Track("", READY["name"], his["artists"][0]["name"], "", READY["duration"] - 1, LIVE_SOURCE))


async def test_a_player_that_cannot_skip_is_named(hass: HomeAssistant, ready) -> None:
    player = Player(hass, ready, [READY])

    async def refuse(call) -> None:
        raise HomeAssistantError("no such button")

    hass.services.async_register("media_player", "media_next_track", refuse)
    await player.play(10)
    assert ready.plays.status()["skip_note"] == collect.REFUSED and ready.plays.settings["skip"]


async def test_it_does_not_stay_on_for_another_day(hass: HomeAssistant, ready) -> None:
    await ready.time.advance(collect.LONGEST_S + 60)
    player = Player(hass, ready, [READY])
    await player.play(10)
    assert player.skips == [] and ready.plays.settings["skip"] is False
