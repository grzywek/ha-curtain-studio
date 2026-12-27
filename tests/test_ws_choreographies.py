"""The panel's commands for choreographies, through Home Assistant's websocket API (docs/adr/017). Songs are invented."""

from __future__ import annotations

import base64
import zlib
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.choreography import FPS
from custom_components.curtain_studio.color import ON_SCREEN

from .test_choreography import OTHER, analysed, desk, file, picture_of  # noqa: F401 - desk is a fixture
from .test_universal import EMBER, TIDE, drawing, drawn
from .test_worker_api import KEY, SONG


@pytest.fixture
async def ask(hass: HomeAssistant, desk, hass_ws_client):  # noqa: F811
    client = await hass_ws_client(hass)

    async def send(command: str, **fields: Any) -> Any:
        await client.send_json_auto_id({"type": f"curtain_studio/choreographies{command}", **fields})
        reply = await client.receive_json()
        return reply["result"] if reply["success"] else reply["error"]["message"]

    return send


async def test_the_list_says_what_there_is_and_what_plays(desk, ask) -> None:  # noqa: F811
    await analysed(desk)
    await analysed(desk, OTHER)
    await desk.store.universal_next([TIDE, EMBER])
    await desk.store.universal_store(drawing("tide"))
    assert (await ask("/pick", song_key=KEY, pick="ember"))["plays"] == "tide"
    got = await ask("")
    mine = next(s for s in got["songs"] if s["key"] == KEY)
    assert (mine["pick"], mine["plays"], mine["drawn"]) == ("ember", "tide", ["tide"])
    assert mine["why"] == mine["unavailable"]["ember"] and set(mine["unavailable"]) == {"own", "ember"}
    tide, ember = got["universal"]
    assert (tide["id"], tide["name"], tide["idea"], tide["on"], tide["songs"]) == ("tide", "Tide", "The idea of tide.", True, 1)
    assert tide["preview"] == {"song_key": KEY, "title": "Test Song", "artist": "Test Artist"} and ember["preview"] is None
    await desk.store.store(file())
    await desk.store.pick(KEY, "tide")
    assert desk.store.line(KEY) == "Its own choreography is ready."  # another one plays
    await desk.store.pick(KEY, None)
    assert desk.store.line(KEY) == "Plays with the song."
    assert await ask("/universal/switch", universal_id="tide", on=False) == {}
    assert (await ask(""))["universal"][0]["on"] is False
    assert "does not know" in await ask("/universal/switch", universal_id="none", on=False)


async def test_the_list_describes_the_song_that_plays(hass: HomeAssistant, desk, ask) -> None:  # noqa: F811
    player = "media_player.kitchen"
    assert (await ask("", media_player=player))["playing"] is None
    hass.states.async_set(player, "playing", {"media_content_id": SONG["uris"][0], "media_title": "Test Song", "media_artist": "Test Artist", "media_duration": 18})
    now = (await ask("", media_player=player))["playing"]
    assert now["key"] is None and now["title"] == "Test Song" and now["auto"] is False
    await analysed(desk)
    await drawn(desk, "tide")
    now = (await ask("", media_player=player))["playing"]
    assert (now["key"], now["pick"], now["plays"], now["now"]) == (KEY, None, "tide", None)
    assert (await ask("/pick", media_player=player, pick="scene")) == {"key": KEY, "pick": "scene", "plays": "scene", "why": ""}
    assert "song_key or media_player" in await ask("/pick", pick="scene")
    hass.states.async_set(player, "idle", {})
    assert "plays no song" in await ask("/pick", media_player=player, pick=None)


async def test_delete_through_the_websocket(desk, ask) -> None:  # noqa: F811
    await desk.store.store(file())
    assert await ask("/delete", song_key=KEY) == {}
    assert "does not know" in await ask("/delete", song_key=KEY) and not list(desk.dir.iterdir())


async def test_pictures_come_in_pieces_and_as_a_screen_shows_them(desk, ask) -> None:  # noqa: F811
    await drawn(desk, "tide")
    await desk.store.store(file())
    total = round(SONG["duration"] * FPS)
    for fields in ({}, {"universal_id": "tide"}):
        got = await ask("/pictures", song_key=KEY, start=260, count=450, **fields)
        assert (got["start"], got["count"], got["total"], got["fps"], got["strongest"]) == (260, total - 260, total, 15, 4.0)
        data = zlib.decompress(base64.b64decode(got["pictures"]))
        assert data == b"".join(map(picture_of, range(260, total))).translate(ON_SCREEN)
    assert (await ask("/pictures", song_key=KEY, start=total, count=10))["count"] == 0
    assert "no such choreography" in await ask("/pictures", song_key=KEY, universal_id="../x", start=0, count=1)
    assert "no choreography" in await ask("/pictures", song_key="../x", start=0, count=1)
    assert "450" in await ask("/pictures", song_key=KEY, start=0, count=451)


def test_the_screens_table_is_the_panels() -> None:
    """The panel turns the light of the short preview into screen colours by itself, with the same formula (ui.js, SCREEN)."""
    assert (ON_SCREEN[0], ON_SCREEN[1], ON_SCREEN[55], ON_SCREEN[128], ON_SCREEN[255]) == (0, 13, 128, 188, 255)


async def test_only_an_admin_changes_something(hass: HomeAssistant, desk, hass_ws_client, hass_read_only_access_token) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide")
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for command, fields in (
        ("/delete", {"song_key": KEY}), ("/pick", {"song_key": KEY, "pick": None}), ("/universal/switch", {"universal_id": "tide", "on": False}),
    ):
        await client.send_json_auto_id({"type": f"curtain_studio/choreographies{command}", **fields})
        assert (await client.receive_json())["error"]["code"] == "unauthorized", command
    await client.send_json_auto_id({"type": "curtain_studio/choreographies/pictures", "song_key": KEY, "universal_id": "tide", "start": 0, "count": 1})
    assert (await client.receive_json())["success"]


# ------------------------------------------------------------------ the page Playing
@pytest.fixture
async def page(hass: HomeAssistant, desk, hass_ws_client):  # noqa: F811
    client = await hass_ws_client(hass)

    async def send(**fields: Any) -> Any:
        await client.send_json_auto_id({"type": "curtain_studio/playing", "media_player": "media_player.kitchen", **fields})
        reply = await client.receive_json()
        return reply["result"] if reply["success"] else reply["error"]["message"]

    return send


async def test_the_page_playing_tells_what_is_known_and_why_this_plays(hass: HomeAssistant, desk, page, monkeypatch) -> None:  # noqa: F811
    assert await page() == {"playing": None}
    hass.states.async_set("media_player.kitchen", "playing", {"media_content_id": SONG["uris"][0], "media_title": "Test Song", "media_artist": "Test Artist", "media_duration": 18})
    told = await page()
    assert told["playing"]["title"] == "Test Song" and told["analysis"] is None and told["story"] is None
    await analysed(desk)
    await desk.store.universal_next([TIDE, EMBER])
    await desk.store.universal_store(file(SONG, universal={"id": "tide", "name": "Tide", "version": "1", "diary": {"variant": "wide", "events": [[2.0, "Started."]]}}))
    auto = SimpleNamespace(
        snapshot=lambda: {"media_player.kitchen": {"state": "choreography", "line": "Playing.", "details": []}}, shows=lambda _player: "tide", by_wire=lambda _player: True,
    )
    monkeypatch.setitem(hass.data["curtain_studio"], "auto_shows", auto)
    told = await page()
    assert told["story"]["from"] == "file" and told["story"]["events"] == [[2.0, "Started."]]
    assert told["analysis"]["bpm"] and told["analysis"]["sections"][0]["label"] and "analysis" in told
    assert "2 default choreographies" in told["playing"]["reason"]
    assert (await page(known=KEY))["analysis"] is None  # the page has it already
    await desk.store.pick(KEY, "tide")
    assert (await page())["playing"]["reason"] == "You chose it for this song."
