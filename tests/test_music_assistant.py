"""Reading the playing track from Music Assistant (ma.py), against a fake shaped like Music Assistant 2.10.16.

Contract tests from the owner's captured responses replace the shapes in ma_fakes.py once
the owner captures them (Settings → Capture Music Assistant data)."""

from __future__ import annotations

import functools
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.ma import (
    MusicAssistantMissing,
    analysis_for,
    capture,
    fetch_playing,
    parse_lrc,
    parse_uri,
)

from .fakes import FakeTime
from .ma_fakes import (
    LIBRARY_ID,
    MA_PLAYER,
    SPOTIFY_ID,
    SPOTIFY_INSTANCE,
    FakeMass,
    MusicAssistantError,
    add_music_assistant,
    set_ma_player,
    track,
    unload_music_assistant,
)
from .test_analysis import synth_energy


@functools.cache
def curve(bpm: float = 120.0, phase: float = 0.23, duration: float = 200.0) -> tuple[float, ...]:
    return tuple(synth_energy(bpm, phase, duration, sections=[(0.0, 0.35), (40.23, 1.0), (100.23, 0.4), (140.23, 1.0)]))


@pytest.fixture
def ma(hass: HomeAssistant):
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    yield mass
    unload_music_assistant(hass, entry)


def play(hass: HomeAssistant, mass: FakeMass, t: dict, wave: list[float] | None) -> None:
    mass.add(t, wave)
    mass.play(t)
    set_ma_player(hass, FakeTime(), t)


async def test_a_library_track_is_read_through_the_provider_ids(hass: HomeAssistant, ma: FakeMass) -> None:
    """The player reports library://track/412; the energy curve is stored under the Spotify id that streams."""
    play(hass, ma, track(), list(curve()))
    playing = await fetch_playing(hass, MA_PLAYER)
    assert playing.uri == f"library://track/{LIBRARY_ID}"
    assert (playing.title, playing.artist, playing.album) == ("Neon Harbour", "The Fake Lanterns", "Fake Harbour Lights")
    assert playing.duration == 200.0 and playing.bpm == 120.0 and playing.musical_key == "A minor"
    assert playing.energy is not None and len(playing.energy) == 1800
    assert playing.energy_from == (SPOTIFY_ID, SPOTIFY_INSTANCE)  # the queue item's streamdetails
    asked = ma.commands("audio_analysis/wave_form")
    assert asked == [{"item_id": SPOTIFY_ID, "provider_instance_id_or_domain": SPOTIFY_INSTANCE}]
    assert ma.commands("music/tracks/get") == [{"item_id": LIBRARY_ID, "provider_instance_id_or_domain": "library"}]
    assert playing.uris == [f"library://track/{LIBRARY_ID}", f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}"]
    assert [line["t"] for line in playing.lyrics] == [12.5, 15.0, 62.25]


async def test_without_streamdetails_the_provider_mappings_are_tried(hass: HomeAssistant, ma: FakeMass) -> None:
    t = track()
    ma.add(t, list(curve()))
    ma.play(t)
    ma.queues["up7f3c2a1b"]["current_item"]["streamdetails"] = None
    set_ma_player(hass, FakeTime(), t)
    playing = await fetch_playing(hass, MA_PLAYER)
    assert playing.energy_from == (SPOTIFY_ID, SPOTIFY_INSTANCE)
    # A library id is never asked for: Music Assistant has no analysis under it.
    assert all(args["provider_instance_id_or_domain"] != "library" for args in ma.commands("audio_analysis/wave_form"))


async def test_the_analysis_has_a_grid_sections_and_lyrics(hass: HomeAssistant, ma: FakeMass) -> None:
    play(hass, ma, track(), list(curve()))
    analysis = analysis_for(await fetch_playing(hass, MA_PLAYER))
    assert analysis["source"] == "music_assistant"
    assert analysis["bpm"] == pytest.approx(120.0, abs=0.05)
    assert analysis["confidence"] > 0.3
    assert [s["level"] for s in analysis["sections"]] == ["low", "high", "low", "high"]
    assert len(analysis["lyrics"]) == 3


async def test_a_song_not_analysed_yet_says_so(hass: HomeAssistant, ma: FakeMass) -> None:
    """A streamed song has no analysis before its first play: no grid is invented."""
    play(hass, ma, track(bpm=None), None)
    playing = await fetch_playing(hass, MA_PLAYER)
    assert playing.energy is None and playing.bpm is None
    with pytest.raises(MusicAssistantMissing, match="has not analysed The Fake Lanterns – Neon Harbour yet.*first time it plays") as err:
        analysis_for(playing)
    assert err.value.reason == "not_analysed"


async def test_an_energy_curve_without_a_tempo_gives_no_grid(hass: HomeAssistant, ma: FakeMass) -> None:
    play(hass, ma, track(bpm=None), list(curve()))
    with pytest.raises(MusicAssistantMissing, match="no tempo") as err:
        analysis_for(await fetch_playing(hass, MA_PLAYER))
    assert err.value.reason == "no_tempo"


async def test_a_curve_outside_0_1_is_refused(hass: HomeAssistant, ma: FakeMass) -> None:
    play(hass, ma, track(), [v * 2 for v in curve()])
    with pytest.raises(MusicAssistantMissing, match="normalised to 0-1"):
        analysis_for(await fetch_playing(hass, MA_PLAYER))


async def test_without_music_assistant(hass: HomeAssistant) -> None:
    set_ma_player(hass, FakeTime(), track())
    with pytest.raises(MusicAssistantMissing, match="Music Assistant is not set up") as err:
        await fetch_playing(hass, MA_PLAYER)
    assert err.value.reason == "not_set_up"


async def test_a_player_of_another_integration(hass: HomeAssistant, ma: FakeMass) -> None:
    t = track()
    ma.add(t, list(curve()))
    set_ma_player(hass, FakeTime(), t, player="media_player.a26_cast")
    with pytest.raises(MusicAssistantMissing, match="not a Music Assistant player"):
        await fetch_playing(hass, "media_player.a26_cast")


@pytest.mark.parametrize(
    ("state", "content_id", "reason"),
    [("idle", "library://track/412", "nothing_playing"), ("playing", "library://radio/9", "not_a_track"), ("playing", "", "not_a_track")],
)
async def test_nothing_to_read(hass: HomeAssistant, ma: FakeMass, state: str, content_id: str, reason: str) -> None:
    hass.states.async_set(MA_PLAYER, state, {"media_content_id": content_id, "active_queue": "up7f3c2a1b"})
    with pytest.raises(MusicAssistantMissing) as err:
        await fetch_playing(hass, MA_PLAYER)
    assert err.value.reason == reason


async def test_a_refused_command_is_reported(hass: HomeAssistant, ma: FakeMass) -> None:
    play(hass, ma, track(), list(curve()))
    ma.fail["audio_analysis/wave_form"] = MusicAssistantError("Invalid command: audio_analysis/wave_form")
    with pytest.raises(MusicAssistantMissing, match="did not respond to audio_analysis/wave_form: Invalid command") as err:
        await fetch_playing(hass, MA_PLAYER)
    assert err.value.reason == "refused"


async def test_lyrics_are_looked_up_only_when_asked(hass: HomeAssistant, ma: FakeMass) -> None:
    t = track(lrc=None)
    play(hass, ma, t, list(curve()))
    ma.lyrics[t["uri"]] = "[00:01.00]Looked up"
    assert (await fetch_playing(hass, MA_PLAYER)).lyrics == []
    assert ma.commands("metadata/get_track_lyrics") == []
    playing = await fetch_playing(hass, MA_PLAYER, lookup_lyrics=True)
    assert playing.lyrics == [{"t": 1.0, "text": "Looked up"}]
    assert ma.commands("metadata/get_track_lyrics")[0]["track"]["uri"] == t["uri"]


async def test_a_capture_keeps_the_raw_responses_without_lyric_words(hass: HomeAssistant, ma: FakeMass) -> None:
    play(hass, ma, track(), list(curve()))
    out = await capture(hass, MA_PLAYER)
    assert out["music_assistant"]["server_version"] == "2.10.16"
    assert out["state"]["attributes"]["media_content_id"] == "library://track/412"
    responses = out["responses"]
    assert responses["queue"]["current_item"]["streamdetails"]["item_id"] == SPOTIFY_ID
    assert len(responses["wave_form"][f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}"]) == 1800
    assert responses["track"]["metadata"]["lrc_lyrics"] == "[00:12.50]line 1\n[00:15.00]line 2\n[01:02.25]line 3"
    assert out["lyrics_redacted"] is True
    assert out["analysis"]["bpm"] == pytest.approx(120.0, abs=0.05)
    assert "error" not in out


async def test_a_capture_of_a_song_without_analysis_keeps_what_came(hass: HomeAssistant, ma: FakeMass) -> None:
    play(hass, ma, track(bpm=None), None)
    out = await capture(hass, MA_PLAYER)
    assert out["analysis_error"]["reason"] == "not_analysed"
    assert out["responses"]["track"]["audio_metadata"] is None
    assert out["responses"]["wave_form"] == {f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}": None}


async def test_position_samples_measure_the_whole_second_position(hass: HomeAssistant, ma: FakeMass) -> None:
    """The player reports int(elapsed); the client's queue keeps the float. The capture measures the gap."""
    time = FakeTime()
    t = track()
    ma.add(t, list(curve()))
    ma.play(t)
    start_ts = time.utcnow().timestamp()
    ma.player_queues = SimpleNamespace(get=lambda _q: SimpleNamespace(elapsed_time=12.7, elapsed_time_last_updated=start_ts))
    set_ma_player(hass, time, t, position=12.7)  # reported as 12
    task = hass.async_create_task(capture(hass, MA_PLAYER, sample_s=3, time_source=time))
    await time.advance(4)
    out = await task
    positions = out["positions"]
    assert positions["position_vs_queue_s"]["min"] == pytest.approx(-0.7, abs=0.01)
    assert len(positions["samples"]) >= 3


def test_uris_and_lrc_parse() -> None:
    assert parse_uri("library://track/412") == ("library", "track", "412")
    assert parse_uri(f"{SPOTIFY_INSTANCE}://track/{SPOTIFY_ID}") == (SPOTIFY_INSTANCE, "track", SPOTIFY_ID)
    assert parse_uri("http://192.0.2.10:8097/single/x.flac") is None  # a stream URL, not a Music Assistant item
    assert parse_uri("not a uri") is None
    assert parse_lrc("[ar:Someone]\n[00:12.50]One\n[1:02:25]Two\nno time\n[00:03]Three") == [
        {"t": 3.0, "text": "Three"}, {"t": 12.5, "text": "One"}, {"t": 62.25, "text": "Two"},
    ]
