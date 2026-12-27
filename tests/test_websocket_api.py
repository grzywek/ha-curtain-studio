"""The panel's websocket commands, through Home Assistant's own websocket API.

Regression (2026-12-12, 2.6.0): "Save and play" on a draft showed "expected str at 'id'. Got 85". In Home
Assistant's websocket API `id` is the message id, which its client sets to its message counter, so a
command whose schema takes a show `id` can never receive one. The tests called the handlers directly
and never saw it. The class guard below checks every Curtain Studio command; the round trip goes through
the real websocket client."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from custom_components.curtain_studio.const import DOMAIN

from .conftest import HOME
from .fakes import PLAYER, SONG, picture, set_player
from .test_runner import rig  # noqa: F401 - rig is a fixture
from .test_setup import setup_two_curtains

WS_DOMAIN = "websocket_api"


def id_keys(schema: Any) -> list[Any]:
    """The keys named "id" in a websocket command's schema (False: a command without fields)."""
    if schema is False or schema is None:
        return []
    inner = schema.validators[0] if isinstance(schema, vol.All) else schema
    return [key for key in inner.schema if str(key) == "id"]


async def test_no_command_takes_a_field_called_id(hass: HomeAssistant) -> None:
    """Every curtain_studio/* command leaves `id` to Home Assistant's message id (a positive integer)."""
    await setup_two_curtains(hass)
    commands = {c: s for c, (_h, s) in hass.data[WS_DOMAIN].items() if c.startswith(f"{DOMAIN}/")}
    assert len(commands) > 30  # every command of the panel is registered
    wrong = []
    for command, schema in sorted(commands.items()):
        inner = schema.validators[0] if isinstance(schema, vol.All) else schema
        for key in id_keys(schema):
            if type(key) is not vol.Required or inner.schema[key] is not cv.positive_int:
                wrong.append(command)
    assert wrong == []


async def test_save_a_draft_and_play_it_by_show_id(hass: HomeAssistant, rig, hass_ws_client) -> None:
    from homeassistant.components import websocket_api

    from custom_components.curtain_studio.ws_shows import SHOW_WS

    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    draft = {
        "name": "Wham! – Last Christmas",
        "origin": {"kind": "rules", "label": "Rule-based draft", "notes": []},
        "song": dict(SONG),
        "lanes": [{"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": picture(30)}]}],
    }
    await client.send_json_auto_id({"type": "curtain_studio/shows/save", "show": draft})
    saved = await client.receive_json()
    assert saved["success"], saved
    show_id = saved["result"]["show"]["id"]

    await client.send_json_auto_id({"type": "curtain_studio/shows/get", "show_id": show_id})
    got = await client.receive_json()
    assert got["success"] and got["result"]["origin"]["label"] == "Rule-based draft"

    set_player(hass, rig.time, position=0.0)
    await client.send_json_auto_id({"type": "curtain_studio/shows/play", "show_id": show_id, "media_player": PLAYER, "start": "follow"})
    played = await client.receive_json()
    assert played["success"], played
    assert played["result"]["show"] == show_id and played["result"]["mode"] == "follow"

    await client.send_json_auto_id({"type": "curtain_studio/shows/check", "show_id": show_id})
    checked = await client.receive_json()
    assert checked["success"] and checked["result"]["issues"] == []

    await client.send_json_auto_id({"type": "curtain_studio/shows/stop", "media_player": PLAYER})
    assert (await client.receive_json())["result"] == {"stopped": 1}
    await client.send_json_auto_id({"type": "curtain_studio/shows/delete", "show_id": show_id})
    assert (await client.receive_json())["success"]
    assert rig.store.summary() == []


async def test_the_which_came_first_answer_goes_through_the_websocket(hass: HomeAssistant, rig, hass_ws_client) -> None:
    """The panel's answer buttons: the command's schema, through the real client."""
    from homeassistant.components import websocket_api

    from custom_components.curtain_studio.ws_shows import SHOW_WS

    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "curtain_studio/calibration/click/answer", "media_player": PLAYER, "fixture": HOME, "answer": "screen_first"}
    )
    reply = await client.receive_json()
    assert not reply["success"] and "Press Play click track first" in reply["error"]["message"]
    await client.send_json_auto_id(
        {"type": "curtain_studio/calibration/click/answer", "media_player": PLAYER, "fixture": HOME, "answer": "sooner"}
    )
    reply = await client.receive_json()
    assert not reply["success"] and reply["error"]["code"] == "invalid_format"


async def test_the_volume_slider_goes_through_the_websocket(hass: HomeAssistant, rig, hass_ws_client) -> None:
    """The sync section's Volume slider: the command's schema, through the real client."""
    from homeassistant.components import websocket_api

    from custom_components.curtain_studio.ws_shows import SHOW_WS

    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    levels: list[float] = []

    async def record(call) -> None:
        levels.append(call.data["volume_level"])

    hass.services.async_register("media_player", "volume_set", record)
    set_player(hass, rig.time, state="idle", position=None)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "curtain_studio/calibration/click/volume", "media_player": PLAYER, "volume": 35})
    reply = await client.receive_json()
    assert reply["success"] and reply["result"] == {"volume": 35, "unmuted": False} and levels == [0.35]
    await client.send_json_auto_id({"type": "curtain_studio/calibration/click/volume", "media_player": PLAYER, "volume": 140})
    reply = await client.receive_json()
    assert not reply["success"] and reply["error"]["code"] == "invalid_format"


async def test_compile_a_plan_and_save_it_through_the_websocket(hass: HomeAssistant, rig, hass_ws_client) -> None:
    """curtain_studio/shows/compile returns the lanes without saving; shows/save compiles a show that has a plan."""
    import json
    from pathlib import Path

    from homeassistant.components import websocket_api

    from custom_components.curtain_studio.ws_shows import SHOW_WS

    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    dossier = json.loads((Path(__file__).parent / "fixtures" / "dossier" / "example.json").read_text())
    planned = {
        "name": "Planned",
        "song": {**SONG, "duration": 18.0},
        "lanes": [{"id": "home", "name": "Home", "fixtures": [HOME]}],
        "plan": {"scenes": [{"at": {"t": 0}, "lanes": {"home": {"look": picture(30)}}},
                            {"at": {"word": 1}, "lanes": {"home": {"look": picture(90)}}}]},
    }
    await client.send_json_auto_id({"type": "curtain_studio/shows/compile", "show": planned, "dossier": dossier})
    reply = await client.receive_json()
    assert reply["success"], reply
    assert [c["t"] for c in reply["result"]["lanes"][0]["cues"]] == [0.0, 5.5]
    assert reply["result"]["report"] == [] and "issues" in reply["result"]
    assert rig.store.summary() == []  # nothing saved

    await client.send_json_auto_id({"type": "curtain_studio/shows/save", "show": planned})
    saved = await client.receive_json()
    assert saved["success"], saved
    show = saved["result"]["show"]
    assert [c["t"] for c in show["lanes"][0]["cues"]] == [0.0]  # no dossier yet: the word anchor is dropped
    assert [r["kind"] for r in saved["result"]["report"]] == ["dropped"]
    assert rig.store.show(show["id"])["plan"]["scenes"][1]["at"] == {"word": 1}  # the plan is kept for the next compile


async def test_scene_colours_and_the_beat_light_are_saved_from_the_page(hass: HomeAssistant, rig, hass_ws_client) -> None:
    from homeassistant.components import websocket_api

    from custom_components.curtain_studio.ws_shows import SHOW_WS

    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    for change in ({"scene_colours": "cover_light"}, {"beat_light": True}, {"wokal_scene": "auto"}):
        await client.send_json_auto_id({"type": "curtain_studio/shows/settings/save", **change})
        assert (await client.receive_json())["success"]
    await client.send_json_auto_id({"type": "curtain_studio/shows/settings"})
    settings = (await client.receive_json())["result"]
    assert (settings["scene_colours"], settings["beat_light"], settings["wokal_scene"]) == ("cover_light", True, "auto")
    await client.send_json_auto_id({"type": "curtain_studio/shows/settings/save", "scene_colours": "neon"})
    assert not (await client.receive_json())["success"]


async def test_wokal_scene_survives_an_auto_settings_save(hass: HomeAssistant, rig, hass_ws_client) -> None:
    from homeassistant.components import websocket_api

    from custom_components.curtain_studio.ws_shows import SHOW_WS

    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    for change in ({"wokal_scene": "ribbons"}, {"auto": {PLAYER: {"fallback": {"type": "prelude", "style": "auto"}}}}):
        await client.send_json_auto_id({"type": "curtain_studio/shows/settings/save", **change})
        result = await client.receive_json()
        assert result["success"] and result["result"]["wokal_scene"] == "ribbons"
    assert result["result"]["auto"][PLAYER]["fallback"]["style"] == "auto"


async def test_music_playlist_read_only_metadata_and_selection(hass, rig, hass_ws_client, monkeypatch):
    from unittest.mock import AsyncMock

    from homeassistant.components import websocket_api

    from custom_components.curtain_studio import ma
    from custom_components.curtain_studio.ws_shows import SHOW_WS

    mass = AsyncMock()
    monkeypatch.setattr(ma, "find_client", lambda h, p: mass)
    mass.send_command.side_effect = [
        [{"item_id": 7, "name": "Shows", "is_editable": True}],
        [{"uri": "sample://track/42", "name": "Song", "artists": [{"name": "Band"}], "metadata": {"lyrics": "omitted"}},
         {"media_type": "podcast_episode", "name": "Episode"}],
        {"item_id": 7, "name": "Shows", "is_editable": True, "provider_mappings": [{"provider_instance": "sample"}]},
        [{"instance_id": "sample", "available": True, "supported_features": ["playlist_tracks_edit"]}],
    ]
    for handler in SHOW_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)

    async def request(**fields):
        await client.send_json_auto_id({"type": "curtain_studio/music/list", "media_player": PLAYER, **fields})
        return await client.receive_json()

    uri = "library://playlist/7"
    assert (await request())["result"]["items"] == [{"title": "Shows", "uri": uri, "editable": True}]
    assert not (await request(playlist="sample://track/42", remember=True))["success"]
    tracks = (await request(playlist=uri, remember=True))["result"]["items"]
    assert tracks == [{"title": "Song", "artist": "Band", "duration": None, "uris": ["sample://track/42"], "analysed": False}]
    await client.send_json_auto_id({"type": "curtain_studio/shows/settings/save", "wokal_scene": "auto"})
    assert (await client.receive_json())["result"]["music_list"] == {"player": PLAYER, "uri": uri}
    assert mass.send_command.await_count == 4  # the last two: can songs be added to it
