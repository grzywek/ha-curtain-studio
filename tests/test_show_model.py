"""Show model, storage and settings (.storage/curtain_studio.shows)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.showmodel import (
    ShowStore,
    beat_grid,
    downbeats,
    level_at,
    normalize_show,
    track_matches,
)

from .conftest import HOME
from .fakes import SONG, picture


def a_show(**extra: Any) -> dict[str, Any]:
    show = {
        "name": "Last Christmas",
        "song": dict(SONG),
        "analysis": {"source": "tap", "bpm": 107.0, "phase": 0.2, "sections": [{"start": 0, "end": 30, "energy": 0.4, "label": "verse"}]},
        "lanes": [
            {
                "name": "Home curtain",
                "fixtures": [HOME.lower()],
                "cues": [{"t": 8, "look": picture(30)}, {"t": 0, "look": {"type": "scene", "scene": 18}}],
                "brightness": [{"t": 10, "level": 40, "fade": 2}],
            },
            {
                "name": "Cabinet LEDs",
                "fixtures": ["light.cabinet"],
                "cues": [{"t": 0, "look": {"type": "light", "brightness": 60, "color": "red"}}],
                "accents": [{"start": 10, "end": 20, "pattern": "beat", "intensity": 0.8}],
            },
        ],
    }
    show.update(extra)
    return show


async def test_a_show_is_normalised(hass: HomeAssistant) -> None:
    show = normalize_show(hass, a_show())
    curtain, light = show["lanes"]
    assert curtain["kind"] == "curtain" and light["kind"] == "light"
    assert curtain["fixtures"] == [HOME]  # addresses are kept upper case
    assert [c["t"] for c in curtain["cues"]] == [0, 8]  # cues sorted by time
    assert show["analysis"]["bpm"] == 107.0 and show["analysis"]["beats_per_bar"] == 4
    assert show["analysis"]["sections"][0]["label"] == "verse"
    assert set(show["analysis"]) == {
        "source", "beat_source", "bpm", "bpm_reported", "beats", "phase", "first_downbeat", "beats_per_bar", "bars", "confidence",
        "duration", "duration_reported", "sections", "energy", "energy_rate", "lyrics",
    }
    assert show["origin"] == {"kind": "manual", "label": "", "notes": []}


@pytest.mark.parametrize(
    ("lane", "message"),
    [
        ({"fixtures": [HOME, "light.cabinet"], "cues": []}, "either curtains or lights"),
        ({"fixtures": [], "cues": []}, "at least one fixture"),
        ({"fixtures": ["light.cabinet"], "cues": [{"t": 0, "look": {"type": "effect", "effect": "fire"}}]}, "light lane"),
        ({"fixtures": ["light.cabinet"], "cues": [{"t": 0, "look": {"type": "light", "color": "notacolour"}}]}, "colour"),
        ({"fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "effect", "effect": "no_such_effect"}}]}, "effect"),
        ({"fixtures": [HOME], "cues": [{"t": 0, "look": {"type": "playlist", "id": "x"}}]}, "playlist"),
        ({"fixtures": [HOME], "accents": [{"start": 0, "end": 5, "pattern": "wobble"}]}, "accent pattern"),
        ({"fixtures": [HOME], "brightness": [{"t": 0, "level": 140}]}, "brightness level"),
    ],
)
async def test_invalid_lanes_are_refused(hass: HomeAssistant, lane: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        normalize_show(hass, {"name": "x", "lanes": [lane]})


async def test_a_curtains_own_light_entity_counts_as_the_curtain(hass: HomeAssistant, curtains) -> None:
    show = normalize_show(hass, {"name": "x", "lanes": [{"fixtures": [curtains["home"].light], "cues": [{"t": 0, "look": {"type": "scene", "scene": 3}}]}]})
    assert show["lanes"][0]["kind"] == "curtain"


async def test_shows_are_stored_and_loaded(hass: HomeAssistant, hass_storage) -> None:
    store = ShowStore(hass)
    await store.async_load()
    saved = await store.save_show(a_show())
    assert hass_storage["curtain_studio.shows"]["data"]["shows"][0]["id"] == saved["id"]

    again = ShowStore(hass)
    await again.async_load()
    loaded = again.show("last christmas")  # by name, any case
    assert loaded["lanes"] == saved["lanes"] and loaded["analysis"] == saved["analysis"]

    saved["name"] = "Renamed"
    await again.save_show(saved)
    assert [s["name"] for s in again.summary()] == ["Renamed"]
    await again.delete_show(saved["id"])
    assert again.summary() == []


async def test_offsets_are_kept_per_player_and_fixture(hass: HomeAssistant, hass_storage) -> None:
    store = ShowStore(hass)
    await store.save_settings({"players": {"media_player.kitchen": {"offset_ms": 1800}}, "fixtures": {HOME.lower(): {"offset_ms": 120}}})
    assert store.player_offset("media_player.kitchen") == pytest.approx(1.8)
    assert store.fixture_settings(HOME)["offset_ms"] == 120
    assert store.fixture_settings("light.unknown") == {
        "offset_ms": 0, "budget": 4.0, "relay": False, "strobe_max_hz": 3.0, "strobe_warning_accepted": False,
    }


async def test_raising_the_strobe_cap_needs_the_warning_accepted(hass: HomeAssistant, hass_storage) -> None:
    """WCAG 2.3.1: more than three flashes a second only on purpose."""
    store = ShowStore(hass)
    with pytest.raises(ValueError, match="seizures"):
        await store.save_settings({"fixtures": {"light.cabinet": {"strobe_max_hz": 5}}})
    await store.save_settings({"fixtures": {"light.cabinet": {"strobe_max_hz": 5, "strobe_warning_accepted": True}}})
    assert store.fixture_settings("light.cabinet")["strobe_max_hz"] == 5


async def test_a_settings_save_keeps_the_brightness_test_answer(hass: HomeAssistant, hass_storage) -> None:
    store = ShowStore(hass)
    await store.record_brightness_test(HOME, works=True, flicker=False)
    await store.save_settings({"fixtures": {HOME: {"offset_ms": 50}}})
    assert store.brightness_packet(HOME) is True


def test_beat_grid_from_bpm_and_phase() -> None:
    grid = beat_grid({"bpm": 120.0, "phase": 0.25, "beats": []}, 1.0, 3.0)
    assert grid == pytest.approx([1.25, 1.75, 2.25, 2.75])
    assert beat_grid({"beats": [0.5, 1.1, 1.6], "bpm": 120.0}, 1.0, 2.0) == [1.1, 1.6]
    assert beat_grid({"bpm": None, "beats": []}, 0, 10) == []
    assert downbeats({"bpm": 120.0, "phase": 0.0, "beats": [], "bars": [], "beats_per_bar": 4}, 0.0, 5.0) == pytest.approx([0.0, 2.0, 4.0])


def test_brightness_fades_from_the_level_before() -> None:
    track = [{"t": 10, "level": 40, "fade": 2}, {"t": 20, "level": 100, "fade": 0}]
    assert level_at(track, 5, 80) == 80
    assert level_at(track, 11, 80) == pytest.approx(60)
    assert level_at(track, 15, 80) == 40
    assert level_at(track, 20, 80) == 100


@pytest.mark.parametrize(
    ("song", "track", "expected"),
    [
        ({"match": ["spotify://track/*"]}, Track("spotify://track/abc", "", "", "", None), True),
        ({"match": ["spotify://track/x*"]}, Track("spotify://track/abc", "Last Christmas", "Wham!", "", None), False),
        ({"uris": ["spotify://track/abc"]}, Track("spotify://track/abc", "", "", "", None), True),
        # A whole id, wherever it stands in what the player reports: song 4 of a library is not its song 42.
        ({"uris": ["library://track/4"]}, Track("library://track/42", "Other", "", "", None), False),
        ({"uris": ["library://track/4"]}, Track("library://track/4", "", "", "", None), True),
        ({"uris": ["library://track/42", "library://track/4"]}, Track("library://track/42", "", "", "", None), True),
        # Typed by hand, it may be a part: an id alone, a link with more behind it, or the beginning up to a separator.
        ({"uris": ["Abc123"]}, Track("x-sonos-spotify:spotify%3atrack%3aabc123?sid=9", "", "", "", None), True),
        ({"uris": ["https://example.com/song"]}, Track("https://example.com/song.mp3?token=1", "", "", "", None), True),
        ({"uris": ["file://media/party/"]}, Track("file://media/party/one.mp3", "", "", "", None), True),
        ({"title": "Last Christmas", "artist": "Wham!"}, Track("", "last christmas", "Wham!", "", None), True),
        ({"title": "Last Christmas", "artist": "Wham!"}, Track("", "Last Christmas", "Taylor Swift", "", None), False),
        ({}, Track("anything", "", "", "", None), True),
    ],
)
def test_which_track_is_the_shows_song(song: dict[str, Any], track: Track, expected: bool) -> None:
    show = normalize_show(None, {"name": "x", "song": song, "lanes": [{"fixtures": ["light.a"], "cues": []}]})
    assert track_matches(show, track) is expected


def test_bars_count_from_the_first_downbeat() -> None:
    """Music Assistant's grid starts on any beat of the bar; bar accents must land on the downbeats."""
    analysis = {"bpm": 120.0, "phase": 0.1, "beats_per_bar": 4, "first_downbeat": 1.1, "bars": []}
    assert downbeats(analysis, 0, 10) == [1.1, 3.1, 5.1, 7.1, 9.1]  # beats at 0.1 and 0.6 are a pickup
    assert downbeats({**analysis, "first_downbeat": None}, 0, 10)[:2] == [0.1, 2.1]


async def test_auto_show_settings(hass: HomeAssistant, hass_storage) -> None:
    store = ShowStore(hass)
    await store.save_settings({"auto": {"media_player.a26": {"enabled": True, "fixtures": [HOME.lower(), "light.cabinet"],
                                                             "fallback": {"type": "music", "mode": 1}}}})
    auto = store.auto_settings()["media_player.a26"]
    assert auto == {"enabled": True, "fixtures": [HOME, "light.cabinet"], "draft": True,
                    "fallback": {"type": "music", "mode": 1}, "cover": True}
    await store.save_settings({"auto": {"media_player.a26": {"draft": False}}})  # merged into what is stored
    assert store.auto_settings()["media_player.a26"]["fixtures"] == [HOME, "light.cabinet"]
    assert store.auto_settings()["media_player.a26"]["draft"] is False
    with pytest.raises(ValueError, match="playlist"):
        await store.save_settings({"auto": {"media_player.a26": {"fallback": {"type": "playlist", "id": "x"}}}})
    with pytest.raises(ValueError, match="not a media player"):
        await store.save_settings({"auto": {"light.cabinet": {"enabled": True}}})
    await store.save_settings({"auto": {"media_player.a26": None}})
    assert store.auto_settings() == {}


async def test_a_show_says_who_made_it(hass: HomeAssistant, hass_storage) -> None:
    show = normalize_show(hass, a_show(origin={"kind": "rules", "label": "Rule-based draft", "notes": ["no accents"]}))
    assert show["origin"] == {"kind": "rules", "label": "Rule-based draft", "notes": ["no accents"]}
    with pytest.raises(ValueError, match="show origin"):
        normalize_show(hass, a_show(origin={"kind": "robot"}))
    # Shows saved before origins existed load as made by hand.
    hass_storage["curtain_studio.shows"] = {"version": 1, "data": {"shows": [{k: v for k, v in show.items() if k != "origin"}]}}
    store = ShowStore(hass)
    await store.async_load()
    assert store.summary()[0]["origin"]["kind"] == "manual"
