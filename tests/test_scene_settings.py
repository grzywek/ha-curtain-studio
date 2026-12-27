"""Scene colours and the beat light as settings, and the cover's colours on their way to the curtain (docs/adr/015).

Invented songs and covers."""

from __future__ import annotations

import io
import re
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from PIL import Image

from custom_components.curtain_studio.milkdrop import RelayBeats
from custom_components.curtain_studio.scene_colors import PALETTES, cover_palette, scene_palette
from custom_components.curtain_studio.showmodel import ShowStore

from .conftest import HOME
from .ma_fakes import MA_PLAYER
from .test_autoshow import OTHER
from .test_backdrop import rig as wokal  # noqa: F401 - a fixture
from .test_cover import COVER, play, show_cover, stage, until  # noqa: F401 - stage is a fixture
from .test_runner import rig  # noqa: F401 - a fixture

SCENE = {"type": "prelude", "style": "prism"}


# ------------------------------------------------------------------ the settings
async def test_settings_saved_before_get_the_defaults(hass: HomeAssistant, hass_storage) -> None:
    hass_storage["curtain_studio.shows"] = {
        "version": 1, "key": "curtain_studio.shows", "data": {"shows": [], "settings": {"players": {}, "wokal_scene": "auto"}}}
    store = ShowStore(hass)
    await store.async_load()
    assert (store.settings()["scene_colours"], store.settings()["beat_light"], store.settings()["wokal_scene"]) == ("own", False, "auto")


async def test_a_saved_scene_that_was_retired_becomes_auto(hass: HomeAssistant, hass_storage) -> None:
    """The owner had the four picture scenes removed on 2026-12-27 (docs/adr/026)."""
    auto = {MA_PLAYER: {"enabled": True, "fallback": {"type": "prelude", "style": "highway"}}, "media_player.other": {"enabled": True}}
    hass_storage["curtain_studio.shows"] = {
        "version": 1, "key": "curtain_studio.shows", "data": {"shows": [], "settings": {"players": {}, "wokal_scene": "saturn", "auto": auto}}}
    store = ShowStore(hass)
    await store.async_load()
    assert store.settings()["wokal_scene"] == "auto" and store.auto_settings()[MA_PLAYER]["fallback"] == {"type": "prelude", "style": "auto"}


async def test_the_settings_are_kept_and_checked(hass: HomeAssistant, hass_storage) -> None:
    store = ShowStore(hass)
    await store.async_load()
    await store.save_settings({"scene_colours": "cover_strong", "beat_light": True})
    await store.save_settings({"wokal_scene": "auto", "players": {MA_PLAYER: {"offset_ms": 20}}})  # another part of the page
    await store.record_brightness_test(HOME, works=True, flicker=False)
    again = ShowStore(hass)
    await again.async_load()
    assert again.settings()["scene_colours"] == "cover_strong" and again.settings()["beat_light"] is True
    for wrong in ({"scene_colours": "neon"}, {"beat_light": "yes"}):
        with pytest.raises(ValueError):
            await store.save_settings(wrong)


# ------------------------------------------------------------------ Music Assistant
async def scene_on(hass: HomeAssistant, stage, strength: str, *, analysed: bool = False) -> Any:  # noqa: F811
    await stage.store.save_settings(
        {"scene_colours": strength, "auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME], "fallback": SCENE}}}
    )
    if analysed:
        stage.answer.set_result(RelayBeats("no_beats", "No beats came."))  # so the draft uses the fitted beats
    await play(hass, stage, analysed=analysed)


def runner(stage) -> Any:  # noqa: F811
    return next(iter(stage.manager.runners.values()))


async def test_the_scene_starts_without_waiting_for_the_cover(hass: HomeAssistant, stage) -> None:  # noqa: F811
    show_cover(hass, COVER, delay=0.4)
    await scene_on(hass, stage, "cover_strong")
    await until(stage, lambda s: stage.manager.runners and s.get("state") == "waiting_beats")
    first = runner(stage)
    assert first.palette is None and first.show["lanes"][0]["cues"][0]["look"]["type"] == "prelude"
    await until(stage, lambda _s: first.palette is not None)
    assert runner(stage) is first  # the same show: its scene goes on
    assert first.palette != PALETTES["prism"] and len(first.palette) == 5


async def test_the_draft_that_follows_keeps_the_colours(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await scene_on(hass, stage, "cover_medium", analysed=True)
    await until(stage, lambda s: s.get("state") == "draft" and runner(stage).palette is not None)
    assert runner(stage).show["origin"]["kind"] == "rules"
    own = PALETTES["prism"]
    assert [a == b for a, b in zip(runner(stage).palette, own, strict=True)] == [True, True, False, False, False]


async def test_with_its_own_colours_nobody_asks_for_the_cover(hass: HomeAssistant, stage) -> None:  # noqa: F811
    asked = []

    async def image():
        asked.append(1)
        return COVER, "image/jpeg"

    show_cover(hass, COVER)
    hass.data["media_player"].get_entity(MA_PLAYER).async_get_media_image = image
    await scene_on(hass, stage, "own", analysed=True)
    await until(stage, lambda s: s.get("state") == "draft")
    assert asked == [] and runner(stage).palette is None


@pytest.mark.parametrize(("cover", "why"), [(None, "no album cover"), ("grey", "no colours"), ("broken", "could not be read|cannot be read")])
async def test_without_a_colourful_cover_the_scene_keeps_its_own(hass: HomeAssistant, stage, cover: str | None, why: str) -> None:  # noqa: F811
    out = io.BytesIO()
    Image.new("RGB", (60, 60), (120, 120, 120)).save(out, "PNG")
    show_cover(hass, {None: None, "grey": out.getvalue(), "broken": b"<html>"}[cover])
    await scene_on(hass, stage, "cover_strong")
    await until(stage, lambda _s: len(stage.auto.snapshot().get(MA_PLAYER, {}).get("details", [])) and stage.auto._palette_notes)
    assert any(re.search(why, d) for d in stage.auto.snapshot()[MA_PLAYER]["details"])
    assert runner(stage).palette is None


async def test_the_next_song_does_not_get_the_last_ones_colours(hass: HomeAssistant, stage) -> None:  # noqa: F811
    await scene_on(hass, stage, "cover_strong", analysed=True)
    await until(stage, lambda s: s.get("state") == "draft" and runner(stage).palette is not None)
    show_cover(hass, None)
    await play(hass, stage, analysed=True, **OTHER)
    await until(stage, lambda s: OTHER["name"] in (s.get("song") or "") and s.get("state") == "draft" and stage.auto._palette_notes)
    assert runner(stage).show["song"]["title"] == OTHER["name"] and runner(stage).palette is None


# ------------------------------------------------------------------ Wokal
def look(wokal) -> dict[str, Any]:  # noqa: F811
    return wokal.manager.session.runner.show["lanes"][0]["cues"][0]["look"]


async def test_wokals_picture_gives_the_scene_its_colours(wokal) -> None:  # noqa: F811
    await wokal.shows.store.save_settings({"wokal_scene": "prism"})
    await wokal.open(playing=True)
    assert "palette" not in look(wokal)
    await wokal.shows.store.save_settings({"scene_colours": "cover_light"})
    await wokal.open(session="two", playing=True)
    pixels = wokal.manager.session.data["ground"].pixels
    assert look(wokal)["palette"] == scene_palette("prism", cover_palette(pixels), "cover_light") != PALETTES["prism"]


async def test_wokals_bars_give_the_beat_light_its_moments(wokal) -> None:  # noqa: F811
    """In seconds of the clock on the wall, as the show. Loud moments are no bars."""
    await wokal.shows.store.save_settings({"beat_light": True})
    await wokal.open(playing=True, rate=0.8, beats={"source": "beats", "times": [4, 5, 6, 7, 8], "strong": [4, 8]})
    assert wokal.manager.session.runner.downbeats == [5, 10]
    await wokal.open(session="two", playing=True, beats={"source": "onsets", "times": [4, 8], "strong": [4]})
    assert wokal.manager.session.runner.downbeats == []


async def test_a_closed_song_moves_on_and_a_reopened_one_stands_still(wokal) -> None:  # noqa: F811
    await wokal.shows.store.save_settings({"wokal_scene": "prism"})
    await wokal.open()
    await wokal.sing(5)
    await wokal.time.run_until(wokal.time.now())
    await wokal.manager.end({"session": "one"})
    before = len(wokal.link.sent)
    await wokal.time.advance(8)
    assert len(wokal.link.sent) > before + 10
    await wokal.time.advance(4)
    after = len(wokal.link.sent)
    await wokal.time.advance(4)
    assert len(wokal.link.sent) == after  # ten seconds; then its last picture stays
    await wokal.at(5, playing=False)
    await wokal.manager.end({"session": "one"})
    await wokal.time.advance(1)
    await wokal.at(5, playing=False)
    await wokal.time.advance(1)
    still = len(wokal.link.sent)
    await wokal.time.advance(5)
    assert len(wokal.link.sent) == still
