"""The album's colours from a song's first second (cover.py, docs/adr/011).

The owner, 2026-12-22: "it takes ages before anything shows, and I have to start the same song several times".
His Music Assistant saved no analysis of songs from Spotify, so every play was a first play: up to 45 s of
waiting for beats with nothing new on the curtain."""

from __future__ import annotations

import asyncio
import io
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.media_player import MediaPlayerEntity
from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from PIL import Image

from custom_components.curtain_studio.autoshow import AutoShows
from custom_components.curtain_studio.const import HEIGHT, OFF, WHITE, WIDTH
from custom_components.curtain_studio.cover import COVER_LABEL, CoverMissing, cover_ground, player_cover
from custom_components.curtain_studio.draft import FALLBACK_LABEL, RULES_LABEL
from custom_components.curtain_studio.milkdrop import RelayBeats

from .conftest import HOME
from .ma_fakes import MA_PLAYER, FakeMass, add_music_assistant, set_ma_player, track, unload_music_assistant
from .test_autoshow import OTHER, curve
from .test_runner import rig, run_out  # noqa: F401 - rig is a fixture

BLUE, RED = 120, 0  # an LED's hue byte is half the degrees


def picture(left: tuple[int, int, int], right: tuple[int, int, int], kind: str = "JPEG") -> bytes:
    img = Image.new("RGB", (300, 300), left)
    img.paste(right, (150, 0, 300, 300))
    out = io.BytesIO()
    img.save(out, kind)
    return out.getvalue()


COVER = picture((190, 30, 30), (30, 40, 180))


def near(byte: int, hue: int) -> bool:
    return byte <= 180 and min((byte - hue) % 180, (hue - byte) % 180) <= 8


# ----------------------------------------------------------------- the picture
def test_the_cover_keeps_its_colours_where_they_are() -> None:
    frame = cover_ground(COVER).frame(0)
    left = Counter(frame[y * WIDTH + x] for y in range(HEIGHT) for x in range(4))
    right = Counter(frame[y * WIDTH + x] for y in range(HEIGHT) for x in range(16, WIDTH))
    assert all(near(b, RED) for b in left if b != OFF) and len(left) > 1
    assert all(near(b, BLUE) for b in right if b != OFF) and len(right) > 1


def test_a_grey_cover_becomes_white_points_and_transparency_is_read() -> None:
    assert set(cover_ground(picture((120, 120, 120), (90, 90, 90))).frame(0)) == {OFF, WHITE}
    out = io.BytesIO()
    Image.new("RGBA", (40, 40), (200, 30, 30, 128)).save(out, "PNG")
    assert any(near(b, RED) for b in cover_ground(out.getvalue()).frame(0))


def test_a_file_that_is_no_picture_is_named() -> None:
    with pytest.raises(CoverMissing, match="cannot be read"):
        cover_ground(b"<html>not found</html>")


async def test_a_slow_or_missing_cover_is_given_up(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CoverMissing, match="no album cover"):
        await player_cover(hass, MA_PLAYER)
    show_cover(hass, None)
    with pytest.raises(CoverMissing, match="no album cover"):
        await player_cover(hass, MA_PLAYER)
    monkeypatch.setattr("custom_components.curtain_studio.cover.COVER_WAIT_S", 0.05)
    show_cover(hass, COVER, delay=5)
    with pytest.raises(CoverMissing, match="did not arrive"):
        await player_cover(hass, MA_PLAYER)


async def test_the_cover_comes_from_home_assistants_own_media_player(hass: HomeAssistant) -> None:
    """The other tests fake the component. This one finds a real entity in the real one."""

    class Speaker(MediaPlayerEntity):
        _attr_should_poll = False
        entity_id = MA_PLAYER

        async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
            return COVER, "image/jpeg"

    assert await async_setup_component(hass, MEDIA_PLAYER, {})
    await hass.data[MEDIA_PLAYER].async_add_entities([Speaker()])
    assert await player_cover(hass, MA_PLAYER) == COVER


# ------------------------------------------------------------------ auto shows
def show_cover(hass: HomeAssistant, data: bytes | None, delay: float = 0.0) -> None:
    async def image() -> tuple[bytes | None, str | None]:
        await asyncio.sleep(delay)
        return data, "image/jpeg"

    entity = SimpleNamespace(async_get_media_image=image)
    hass.data[MEDIA_PLAYER] = SimpleNamespace(get_entity=lambda entity_id: entity if entity_id == MA_PLAYER else None)


@pytest.fixture
async def stage(hass: HomeAssistant, rig):
    """The rig with Music Assistant, a cover, and a relay whose answer the test gives."""
    mass = FakeMass()
    entry = add_music_assistant(hass, mass)
    answer: asyncio.Future[RelayBeats] = asyncio.get_running_loop().create_future()

    async def relay(_hass, _player, **_kwargs) -> RelayBeats:
        return await asyncio.shield(answer)

    show_cover(hass, COVER)
    rig.auto, rig.mass, rig.answer = AutoShows(hass, rig.store, rig.manager, relay=relay), mass, answer
    await rig.store.save_settings({"auto": {MA_PLAYER: {"enabled": True, "fixtures": [HOME]}}})
    rig.auto.start()
    yield rig
    await rig.auto.shutdown()
    await run_out(rig.time, rig.manager.shutdown())
    hass.data.pop(MEDIA_PLAYER, None)
    unload_music_assistant(hass, entry)


async def play(hass: HomeAssistant, stage, *, analysed: bool, **more: Any) -> None:
    t = track(**more) if analysed else track(bpm=None, **more)
    stage.mass.add(t, list(curve()) if analysed else None)
    stage.mass.play(t)
    set_ma_player(hass, stage.time, t, position=0.0)


async def until(stage, check) -> dict[str, Any]:
    """Wait until the status passes `check`: in real time, because the analysis runs in an executor, and a little in
    virtual time, because a show that ends first finishes the picture it is sending."""
    for _ in range(600):
        status = stage.auto.status.get(MA_PLAYER, {})
        if check(status):
            return status
        await asyncio.sleep(0.01)
        await stage.time.advance(0.02)
    raise AssertionError(stage.auto.status)


def labels(stage) -> list[str]:
    return [r.show["origin"]["label"] for r in stage.manager.runners.values()]


def uploads(stage) -> list[dict[str, Any]]:
    return [u for u in stage.link.uploads() if u["kind"] == "upload"]


async def test_a_first_play_shows_the_album_while_it_waits_for_beats(hass: HomeAssistant, stage) -> None:
    started = stage.time.now()
    await play(hass, stage, analysed=False)
    status = await until(stage, lambda s: s.get("state") == "waiting_beats")
    assert status["label"] == COVER_LABEL and labels(stage) == [COVER_LABEL]
    await stage.time.advance(4)
    assert uploads(stage)[0]["start"] - started < 0.5  # at once, while the relay has not answered
    assert any(near(b, RED) for b in stage.engine.last_frame) and any(near(b, BLUE) for b in stage.engine.last_frame)
    await stage.time.advance(10)
    assert len(uploads(stage)) >= 3  # and they flow


async def test_without_beats_the_album_stays_for_the_song(hass: HomeAssistant, stage) -> None:
    await play(hass, stage, analysed=False)
    await until(stage, lambda s: s.get("state") == "waiting_beats")
    stage.answer.set_result(RelayBeats("no_beats", "No beats came."))
    status = await until(stage, lambda s: s.get("state") == "cover")
    assert status["label"] == COVER_LABEL and labels(stage) == [COVER_LABEL]
    set_ma_player(hass, stage.time, None, state="idle")
    await stage.time.advance(3)
    assert stage.manager.runners == {}


async def test_an_analysed_song_shows_the_album_until_its_draft_is_ready(hass: HomeAssistant, stage) -> None:
    await play(hass, stage, analysed=True)
    await until(stage, lambda _s: labels(stage) == [COVER_LABEL])
    await stage.time.advance(3)
    assert uploads(stage) and stage.auto.status[MA_PLAYER]["state"] == "preparing"
    stage.answer.set_result(RelayBeats("no_beats", "No beats came."))
    await until(stage, lambda s: s.get("state") == "draft")
    assert labels(stage) == [RULES_LABEL]


async def test_the_next_song_brings_its_own_colours(hass: HomeAssistant, stage) -> None:
    await play(hass, stage, analysed=False)
    await until(stage, lambda s: s.get("state") == "waiting_beats")
    await stage.time.advance(4)
    show_cover(hass, picture((20, 160, 40), (20, 160, 40)))
    await play(hass, stage, analysed=False, **OTHER)
    await until(stage, lambda s: s.get("state") == "waiting_beats" and OTHER["name"] in (s.get("song") or ""))
    await stage.time.advance(12)  # they grow out of the last album's
    assert {b for b in stage.engine.last_frame if b != OFF} and all(near(b, 63) for b in stage.engine.last_frame if b != OFF)


async def test_the_next_albums_colours_grow_out_of_the_last_songs_show(hass: HomeAssistant, stage, monkeypatch) -> None:
    """The owner, 2026-12-22: the next song has to be a smooth change of colours, not a cut."""
    stage.engine.profile = "max"
    stage.answer.set_result(RelayBeats("no_beats", "No beats came."))
    await play(hass, stage, analysed=True)
    await until(stage, lambda s: s.get("state") == "draft")
    await stage.time.advance(6)
    assert stage.engine.showing == "picture"
    pictures, send = [], stage.engine.send

    async def seen(frame: list[int], **kwargs: Any) -> None:
        pictures.append((labels(stage), list(frame)))
        await send(frame, **kwargs)

    monkeypatch.setattr(stage.engine, "send", seen)
    show_cover(hass, picture((20, 160, 40), (20, 160, 40)))
    await play(hass, stage, analysed=False, **OTHER)
    await until(stage, lambda s: OTHER["name"] in (s.get("song") or "") and labels(stage) == [COVER_LABEL])
    before = pictures[-1][1] if pictures else list(stage.engine.last_frame)
    await stage.time.advance(1)
    first = next(frame for label, frame in pictures if label == [COVER_LABEL])
    assert sum((a == OFF) != (b == OFF) for a, b in zip(before, first, strict=True)) <= 30


@pytest.mark.parametrize(("choice", "label"), [({"cover": False}, None), ({"fallback": {"type": "scene", "scene": 54}}, FALLBACK_LABEL)])
async def test_the_owners_other_choice_holds(hass: HomeAssistant, stage, choice: dict[str, Any], label: str | None) -> None:
    await stage.store.save_settings({"auto": {MA_PLAYER: choice}})
    await play(hass, stage, analysed=False)
    status = await until(stage, lambda s: s.get("state") == "waiting_beats")
    assert status.get("label") == label and labels(stage) == ([label] if label else [])


async def test_a_song_without_a_cover_still_gets_its_draft(hass: HomeAssistant, stage) -> None:
    show_cover(hass, b"not a picture")
    stage.answer.set_result(RelayBeats("no_beats", "No beats came."))
    await play(hass, stage, analysed=True)
    await until(stage, lambda s: s.get("state") == "draft")
    assert labels(stage) == [RULES_LABEL]


async def test_a_song_without_cover_and_show_says_why(hass: HomeAssistant, stage) -> None:
    show_cover(hass, None)
    stage.answer.set_result(RelayBeats("no_beats", "No beats came."))
    await play(hass, stage, analysed=False)
    status = await until(stage, lambda s: s.get("state") == "nothing")
    assert "The song has no album cover." in status["details"]
