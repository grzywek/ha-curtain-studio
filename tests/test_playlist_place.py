"""Playlist steps with their own size, position and mirror, and Duplicate playlist (docs/adr/009).

Owner, 2026-12-13: each picture or animation in a playlist gets its own placement on the curtain's
visible area, so he can set every item neatly; and a playlist can be copied to start a variant."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.library import MAX_PLAYLISTS, Library

from .fakes import frame_of


@pytest.fixture
async def library(hass: HomeAssistant, hass_storage) -> Library:
    lib = Library(hass)
    hass.data.setdefault(DOMAIN, {})["library"] = lib
    return lib


async def two_items(library: Library) -> tuple[str, str]:
    a = await library.save_item("Tree", {"type": "picture", "frame": frame_of(60)})
    b = await library.save_item("Star", {"type": "picture", "frame": frame_of(30)})
    return a["id"], b["id"]


async def test_a_step_keeps_its_checked_placement(hass: HomeAssistant, library: Library) -> None:
    tree, star = await two_items(library)
    saved = await library.save_playlist(
        "Window",
        [
            {"item": tree, "seconds": 30, "place": {"size": 8, "x": 2.0, "y": None, "mirror": False}},
            {"item": star, "seconds": 20, "place": {"size": None, "x": None}},
            {"item": star, "seconds": 20},
        ],
    )
    assert [s.get("place") for s in saved["steps"]] == [{"size": 8, "x": 2, "mirror": False}, None, None]
    # Steps without a placement are stored as before.
    assert saved["steps"][1] == {"item": star, "seconds": 20.0}


async def test_a_wrong_placement_is_refused(hass: HomeAssistant, library: Library) -> None:
    tree, _star = await two_items(library)
    with pytest.raises(ValueError, match="size"):
        await library.save_playlist("Window", [{"item": tree, "seconds": 30, "place": {"size": 40}}])
    assert library.data["playlists"] == []


async def test_adding_an_item_keeps_the_other_steps_placement(hass: HomeAssistant, library: Library) -> None:
    """The library's "Add to playlist" saves the summary's steps plus one: placements must survive it."""
    tree, star = await two_items(library)
    saved = await library.save_playlist("Window", [{"item": tree, "seconds": 30, "place": {"size": "original", "x": 0, "y": 0}}])
    steps = library.summary()["playlists"][0]["steps"]
    again = await library.save_playlist("Window", [*steps, {"item": star, "seconds": 10}], playlist_id=saved["id"])
    assert again["steps"][0]["place"] == {"size": "original", "x": 0, "y": 0}


async def test_duplicate_copies_the_steps_under_a_new_name(hass: HomeAssistant, library: Library) -> None:
    tree, star = await two_items(library)
    original = await library.save_playlist(
        "Window", [{"item": tree, "seconds": 30, "place": {"size": 8}}, {"item": star, "seconds": 20}], loop=False, shuffle=True
    )
    copy = await library.duplicate_playlist(original["id"])
    assert copy["id"] != original["id"]
    assert copy["name"] == "Window (copy)"
    assert copy["steps"] == original["steps"] and copy["loop"] is False and copy["shuffle"] is True
    # The copy is its own: changing it leaves the original alone.
    copy["steps"][0]["place"]["size"] = 12
    assert library.playlist(original["id"])["steps"][0]["place"] == {"size": 8}
    assert [p["name"] for p in library.summary()["playlists"]] == ["Window", "Window (copy)"]


async def test_duplicate_names_another_copy_and_takes_a_given_name(hass: HomeAssistant, library: Library) -> None:
    tree, _star = await two_items(library)
    original = await library.save_playlist("Window", [{"item": tree, "seconds": 30}])
    await library.duplicate_playlist(original["id"])
    second = await library.duplicate_playlist(original["id"])
    assert second["name"] == "Window (copy 2)"
    named = await library.duplicate_playlist(original["id"], name="  Garage  ")
    assert named["name"] == "Garage"
    long = await library.save_playlist("x" * 80, [{"item": tree, "seconds": 30}])
    assert len((await library.duplicate_playlist(long["id"]))["name"]) <= 80


async def test_duplicate_refuses_a_missing_playlist_and_a_full_list(hass: HomeAssistant, library: Library) -> None:
    tree, _star = await two_items(library)
    with pytest.raises(ValueError, match="not found"):
        await library.duplicate_playlist("nope")
    first = await library.save_playlist("P0", [{"item": tree, "seconds": 30}])
    for n in range(1, MAX_PLAYLISTS):
        await library.save_playlist(f"P{n}", [{"item": tree, "seconds": 30}])
    with pytest.raises(ValueError, match=str(MAX_PLAYLISTS)):
        await library.duplicate_playlist(first["id"])
    assert len(library.data["playlists"]) == MAX_PLAYLISTS
