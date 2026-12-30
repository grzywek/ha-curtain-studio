"""Songs from the Spotify app through Music Assistant's Spotify Connect (docs/adr/021).

Incident (2026-12-27): the owner's curtain said "Fallback look: Spotify Connect" and stayed there for every song. All songs of such a source have
one address, and Curtain Studio told songs apart by their address. The states are from his player (ma_2_11_2_spotify_connect.json)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant, State

from custom_components.curtain_studio.autoshow import ACTION_PLAY_FROM_MA, LIVE_NAME_S, song_key
from custom_components.curtain_studio.capture import LIVE_NOT_RECORDED, PlayerCapture
from custom_components.curtain_studio.choreography import PLAYLIST, Choreographies, same_recording
from custom_components.curtain_studio.clock import Track, short_title
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.dossier import DossierStore
from custom_components.curtain_studio.ma import MusicAssistantMissing, fetch_playing, fetch_song
from custom_components.curtain_studio.showmodel import track_matches
from custom_components.curtain_studio.ws_sync import ws_sync_delay

from .conftest import HOME
from .ma_fakes import MA_PLAYER, SPOTIFY_INSTANCE, FakeMass, add_music_assistant, provider_track, set_live_player, set_ma_player, unload_music_assistant
from .test_autoshow import call_ws, curve, settle, song, stage  # noqa: F401 - stage is a fixture
from .test_plays import OTHER, SONG, desk  # noqa: F401 - desk is a fixture
from .test_runner import rig  # noqa: F401 - stage needs it

CAPTURE = json.loads((Path(__file__).parent / "fixtures" / "ma_2_11_2_spotify_connect.json").read_text(encoding="utf-8"))
FALLBACK = {"type": "scene", "scene": 54}
REMASTER = "Neon Harbour - 2011 Remaster"


def live(title: str, artist: str = "The Fake Lanterns", duration: float | None = 200.0) -> Track:
    return Track("", title, artist, "", duration, "spotify_connect://audio_source/x")


def shown(stage) -> list[str]:  # noqa: F811
    return [r.show["name"] for r in stage.manager.runners.values()]


# ------------------------------------------------------------- which song it is
def test_the_owners_songs_are_told_apart() -> None:
    tracks = [Track.from_state(State(CAPTURE["media_player"], s["state"], s["attributes"])) for s in CAPTURE["states"]]
    assert len({t.source for t in tracks}) == 1 and {t.content_id for t in tracks} == {""}
    named, first, second = tracks[1:]
    assert len({song_key(t) for t in (named, first, second)}) == 3
    assert not first.same_song(second) and not named.artist


def test_a_queue_song_keeps_its_address() -> None:
    track = Track.from_state(State(MA_PLAYER, "playing", {"media_content_id": "library://track/4", "media_title": "Song"}))
    assert (track.content_id, track.source) == ("library://track/4", "")


@pytest.mark.parametrize(("spotify", "short"), [
    ("Song - 2011 Remaster", "Song"), ("Song (feat. Somebody) - Radio Edit", "Song"), ("Song [Live]", "Song"), ("Re-Song", "Re-Song"), ("(Song)", "(Song)"),
])
def test_what_spotify_adds_to_a_title(spotify: str, short: str) -> None:
    assert short_title(spotify) == short


def test_the_same_recording_under_spotifys_title() -> None:
    known = {"title": "Neon Harbour", "artist": "The Fake Lanterns / Guest", "duration": 200.0, "uris": ["library://track/1"], "match": []}
    assert same_recording(known, live(REMASTER)) and track_matches({"song": known}, live(REMASTER))
    assert not same_recording(known, live(REMASTER, duration=260.0))  # another recording of the song
    assert not same_recording(known, live("Neon Harbours")) and not same_recording(known, live("Neon Harbour", "Nobody Real"))
    assert not same_recording(known, Track("library://track/9", REMASTER, "The Fake Lanterns", "", 200.0))  # Music Assistant's own titles are exact


@pytest.mark.parametrize(("one", "other", "same"), [
    ("Lantern / Harbour", "Harbour / Lantern", True), ("Lantern / Harbour", "Lantern / 灯", True), ("Lantern", "Harbour / Lantern", True),
    ("Lantern, Harbour", "Harbour / Lantern", True), ("Harbour & Lantern", "Lantern / Harbour", True), ("", "Lantern", True),
    ("Lantern / Harbour", "Pier / 灯", False), ("Lantern", "Harbour", False), ("Old Lantern / Pier", "Lantern Two / Harbour", False),
])
def test_one_artist_in_common_is_enough(one: str, other: str, same: bool) -> None:
    """2026-12-30: two releases of a song named its guests in another order, or other guests."""
    assert live("Song", one).called("Song", other) is same and live("Song", other).called("Song", one) is same


@pytest.mark.parametrize(("one", "other", "same"), [
    ("Song - Piano Version", "Song - Summer Rework", False), ("Song - Live", "Song - Radio Edit", False), ("Song - 2011 Remaster", "Song - Remastered 2011", True),
    ("Song", "Song - 2011 Remaster", True), ("Song - Piano Version", "Song - Piano", True), ("Song (feat. Somebody)", "Song - Live", True),
])
def test_two_versions_of_a_song_are_two_songs(one: str, other: str, same: bool) -> None:
    """2026-12-29: a rework was as long as the piano version may be with a crossfade, so it counted as the same song."""
    assert live(one).called(other, "The Fake Lanterns") is same and live(other).called(one, "The Fake Lanterns") is same


# ------------------------------------------------------------------ auto shows
async def test_every_song_from_the_spotify_app_gets_its_own_look(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": FALLBACK, "draft": False}}})
    set_live_player(hass, stage.time, None)
    await stage.time.advance(0.27)
    assert shown(stage) == []  # it has only said its own name
    set_live_player(hass, stage.time, SONG)
    assert (await settle(hass, stage))["song"] == "The Fake Lanterns – Neon Harbour"
    first = next(iter(stage.manager.runners.values()))
    await stage.time.advance(35)
    set_live_player(hass, stage.time, OTHER)
    for _ in range(100):
        await asyncio.sleep(0.01)
        await stage.time.advance(0.05)
        if stage.hass_auto.status[MA_PLAYER]["song"] == "Nobody Real – Paper Satellites" and shown(stage):
            break
    assert first.state == "ended" and [n for n in shown(stage) if "Paper Satellites" in n] == shown(stage) != []


async def test_another_version_of_the_song_gets_a_show_of_its_own(hass: HomeAssistant, stage) -> None:  # noqa: F811
    """Incident 2026-12-29: the show of the song before fitted the title of the next one too. So it counted as running for it, ended with its own song, and
    the curtain was dark for the whole next one."""
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": FALLBACK, "draft": False}}})
    set_live_player(hass, stage.time, SONG)
    await settle(hass, stage)
    first = next(iter(stage.manager.runners.values()))
    await stage.time.advance(35)
    set_live_player(hass, stage.time, SONG, title=f"{SONG['name']} - Live")
    for _ in range(100):
        await asyncio.sleep(0.01)
        await stage.time.advance(0.05)
        if first.state == "ended" and shown(stage):
            break
    assert first.state == "ended" and len(shown(stage)) == 1


async def test_a_source_that_names_no_song_gets_the_fallback_look(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": FALLBACK, "draft": False}}})
    set_live_player(hass, stage.time, None)
    state = hass.states.get(MA_PLAYER)
    hass.states.async_set(MA_PLAYER, "playing", {**state.attributes, "media_position": 0, "media_position_updated_at": stage.time.utcnow()})
    await stage.time.advance(LIVE_NAME_S - 0.1)
    assert shown(stage) == []
    await stage.time.advance(0.2)
    await settle(hass, stage)
    assert len(shown(stage)) == 1


async def test_a_song_that_music_assistant_knows_gets_its_beats(hass: HomeAssistant, stage) -> None:  # noqa: F811
    stage.mass.add(song(), list(curve()))
    set_live_player(hass, stage.time, song(), position=20, title=REMASTER)
    status = await settle(hass, stage)
    assert status["state"] == "draft" and status["beats"] == "fitted" and "Spotify Connect" in status["beats_message"]
    runner = next(iter(stage.manager.runners.values()))
    assert runner.state == "playing" and runner.clock.position() == pytest.approx(20, abs=1.0)


async def test_a_song_without_analysis_does_not_wait_for_beats(hass: HomeAssistant, stage) -> None:  # noqa: F811
    asked = []

    async def relay(*args, **kwargs):
        asked.append(args)

    stage.hass_auto.relay = relay
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": FALLBACK}}})
    stage.mass.add(song(bpm=None), None)
    set_live_player(hass, stage.time, song(bpm=None))
    status = await settle(hass, stage)
    assert (status["state"], status["action"], asked) == ("fallback", ACTION_PLAY_FROM_MA, [])


async def test_played_from_spotify_to_the_end_is_no_reason_to_ask_for_a_capture(hass: HomeAssistant, stage) -> None:  # noqa: F811
    set_live_player(hass, stage.time, SONG, position=195)
    await stage.time.advance(5)
    set_live_player(hass, stage.time, OTHER)
    await stage.time.advance(1)
    assert stage.hass_auto._played_through == {}


# ----------------------------------------------------------------- the delay
async def test_songs_from_spotify_connect_have_their_own_delay(hass: HomeAssistant, stage) -> None:  # noqa: F811
    """The position is where Spotify is, and the speaker plays that sound later (1 to 4 s on the owner's)."""
    await stage.store.save_settings({"auto": {MA_PLAYER: {"fallback": FALLBACK, "draft": False}}, "players": {MA_PLAYER: {"offset_ms": 50}}})
    set_live_player(hass, stage.time, SONG)
    await settle(hass, stage)
    runner = next(iter(stage.manager.runners.values()))
    assert runner.player_offset == pytest.approx(0.05)  # until it is set, the speaker's usual one
    kind, result = await call_ws(hass, stage, ws_sync_delay, media_player=MA_PLAYER, live=True, delay_ms=1250)
    assert (kind, result) == ("result", {"media_player": MA_PLAYER, "live": True, "delay_ms": 1250})
    assert runner.player_offset == pytest.approx(1.25)
    await call_ws(hass, stage, ws_sync_delay, media_player=MA_PLAYER, live=False, delay_ms=60)
    assert stage.store.settings()["players"][MA_PLAYER] == {"offset_ms": 60, "live_delay_ms": 1250}  # neither changes the other
    assert runner.player_offset == pytest.approx(1.25)
    set_ma_player(hass, stage.time, song())
    await stage.time.advance(0.1)
    assert runner.player_offset == pytest.approx(0.06)  # a song from the queue


# ------------------------------------------------------ Music Assistant's search
@pytest.fixture
async def mass(hass: HomeAssistant):
    fake = FakeMass()
    entry = add_music_assistant(hass, fake)
    yield fake
    unload_music_assistant(hass, entry)


async def test_the_search_takes_only_the_same_recording(hass: HomeAssistant, mass, rig) -> None:  # noqa: F811
    for item, name, seconds in (("long", "Neon Harbour", 260), ("radio", "Neon Harbour", 201), ("other", "Harbour", 200)):
        mass.add(provider_track(item, name, duration=seconds), None)
    set_live_player(hass, rig.time, SONG, title=REMASTER)
    assert (await fetch_playing(hass, MA_PLAYER)).uri == f"{SPOTIFY_INSTANCE}://track/radio"
    assert (await fetch_song(hass, MA_PLAYER))["song"]["title"] == "Neon Harbour"
    assert mass.commands("music/search")[0]["search_query"] == "The Fake Lanterns Neon Harbour"  # without what Spotify adds


async def test_the_same_album_comes_first(hass: HomeAssistant, mass, rig) -> None:  # noqa: F811
    for item, album in (("best", "The Best Of"), ("right", "Harbour Lights")):
        mass.add({**provider_track(item, "Neon Harbour", duration=200), "album": {"name": album}}, None)
    set_live_player(hass, rig.time, {**SONG, "album": {"name": "Harbour Lights"}})
    assert (await fetch_playing(hass, MA_PLAYER)).uri.endswith("/right")


async def test_a_song_that_is_not_found_is_said_so(hass: HomeAssistant, mass, rig) -> None:  # noqa: F811
    mass.add(provider_track("long", "Neon Harbour", duration=260), None)
    set_live_player(hass, rig.time, SONG)
    with pytest.raises(MusicAssistantMissing) as err:
        await fetch_playing(hass, MA_PLAYER)
    assert err.value.reason == "not_found" and "The Fake Lanterns – Neon Harbour" in str(err.value)
    set_live_player(hass, rig.time, None)
    with pytest.raises(MusicAssistantMissing) as err:
        await fetch_playing(hass, MA_PLAYER)
    assert err.value.reason == "not_a_track"


async def test_a_song_that_the_search_misses_is_known_from_the_list(hass: HomeAssistant, mass, rig) -> None:  # noqa: F811
    """On 2026-12-30, Music Assistant's search called a song of the playlist by its English title, so it played from start to end and was not recorded."""
    mass.add(provider_track("film", "Neon Harbour / Port of Lights", duration=200), None)
    known = Choreographies(hass, DossierStore(hass))
    hass.data.setdefault(DOMAIN, {})["choreographies"] = known
    set_live_player(hass, rig.time, SONG)
    with pytest.raises(MusicAssistantMissing):
        await fetch_song(hass, MA_PLAYER)
    uri = f"{SPOTIFY_INSTANCE}://track/film"
    known.songs["one"] = {"song": {"title": "Neon Harbour", "artist": "The Fake Lanterns", "duration": 200, "uris": [uri]}}
    assert uri in (await fetch_song(hass, MA_PLAYER))["song"]["uris"]
    known.songs["one"]["song"]["duration"] = 260  # another recording
    with pytest.raises(MusicAssistantMissing):
        await fetch_song(hass, MA_PLAYER)


async def test_the_release_that_waits_for_a_play_comes_first(hass: HomeAssistant, mass, rig) -> None:  # noqa: F811
    """On 2026-12-30, Spotify faded a song and reported 179 s. The playlist's release had 184 s, another one 180.5 s. The other one was recorded, and the
    playlist's went on waiting for a play."""
    for item, artist, seconds in (("other", "The Fake Lanterns / 灯", 201), ("his", "The Fake Lanterns / Guest", 206)):
        mass.add(provider_track(item, "Neon Harbour", artist, duration=seconds), None)
    songs = Choreographies(hass, DossierStore(hass))
    hass.data.setdefault(DOMAIN, {})["choreographies"] = songs
    set_live_player(hass, rig.time, SONG)
    uri = f"{SPOTIFY_INSTANCE}://track/his"
    entry = songs.songs["his"] = {"song": {"title": "Neon Harbour", "artist": "The Fake Lanterns / Guest", "duration": 206, "uris": [uri]},
                                  "request": {"state": "waiting", "by": PLAYLIST, "record_again": False}}
    assert (await fetch_playing(hass, MA_PLAYER)).uri == uri
    entry["request"] = None  # nobody waits for it: the length decides
    assert (await fetch_playing(hass, MA_PLAYER)).uri == f"{SPOTIFY_INSTANCE}://track/other"


# -------------------------------------------------------- recording and counting
def test_its_sound_is_not_recorded_without_a_listener(hass: HomeAssistant) -> None:
    capture = PlayerCapture(SimpleNamespace(hass=hass, spawn=lambda c: c.close(), notify=lambda: None, ears=None), MA_PLAYER)
    capture.song_started(live("Neon Harbour"))
    assert capture.status["state"] == "skipped" and capture.status["line"] == LIVE_NOT_RECORDED
    assert capture.session is None


async def test_a_play_from_the_spotify_app_counts_with_the_others(hass: HomeAssistant, desk) -> None:  # noqa: F811
    await desk.plays.save_settings({"add": True, "plays": 2})
    set_ma_player(hass, desk.time, SONG)
    await desk.time.advance(SONG["duration"])
    set_ma_player(hass, desk.time, None, state="idle")
    await desk.time.advance(60)
    set_live_player(hass, desk.time, SONG, title=REMASTER)
    await desk.time.advance(SONG["duration"])
    set_live_player(hass, desk.time, None, state="idle")
    await desk.time.advance(5)
    assert list(desk.plays.songs) == ["neonharbour|thefakelanterns"]
    assert [t["name"] for t in desk.playlist.items] == ["Neon Harbour"]


# ------------------------------------------------- songs that fade into the next one
FADED = {**SONG, "duration": 194}  # the source counts a song only until the next one starts


async def test_a_song_that_fades_into_the_next_one_is_found(hass: HomeAssistant, mass, rig) -> None:  # noqa: F811
    """Incident 2026-12-27: with a crossfade, Music Assistant reported 206 s for a song of 212 s. Ten songs in a row were not found, so none was
    recorded or counted. The nearest recording is the right one."""
    for item, seconds in (("live", 206), ("right", 200), ("short", 190)):
        mass.add(provider_track(item, "Neon Harbour", duration=seconds), None)
    set_live_player(hass, rig.time, FADED)
    assert (await fetch_playing(hass, MA_PLAYER)).uri.endswith("/right")


@pytest.mark.parametrize(("seconds", "same"), [(191, False), (192, True), (194, True), (200, True), (206, True), (207, False)])
def test_only_a_live_source_may_be_shorter(seconds: int, same: bool) -> None:
    track = Track("", "Neon Harbour", "The Fake Lanterns", "", 194.0, "spotify_connect://audio_source/x")
    assert track.lasts(seconds) is same
    assert Track("spotify://track/x", "Neon Harbour", "The Fake Lanterns", "", 194.0).lasts(seconds) is (abs(seconds - 194) <= 2)
    assert Track("", "Neon Harbour", "The Fake Lanterns", "", 194.0, "app").lasts(seconds) is (abs(seconds - 194) <= 2)  # Wokal knows the real length
