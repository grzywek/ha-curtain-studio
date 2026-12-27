"""The colours of a choreography, for the projector behind the singer and the room (docs/adr/010).

Asked for by the owner on 2026-12-27: when a song has a choreography, Wokal's projector takes its colours, so that the screen, the curtain and the
room go together."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.backdrop import API, BACKDROP_VIEWS
from custom_components.curtain_studio.choreography import FPS, SCENE
from custom_components.curtain_studio.choreography_colours import colours_of
from custom_components.curtain_studio.const import DOMAIN

from .test_backdrop import song as sung
from .test_backdrop_choreography import MADE, rig  # noqa: F401 - a fixture
from .test_choreography import file
from .test_runner import run_out
from .test_wired_player import rig as wired  # noqa: F401 - a fixture
from .wire_fakes import BOARD

RED, BLUE, GREEN, WHITE, OFF = (180, 0, 0), (0, 0, 90), (0, 120, 0), (100, 100, 100), (0, 0, 0)


def picture(*colours: tuple[int, int, int]) -> bytes:
    """Rows of these colours in turn."""
    return b"".join(bytes(colours[y % len(colours)]) * 20 for y in range(20))


def hue(colour: str) -> str:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return "white" if min(r, g, b) > 200 else "red" if r == 255 else "green" if g == 255 else "blue"


def test_every_change_of_the_colours_is_named() -> None:
    parts = [(20.0, picture(BLUE, OFF, OFF)), (15.0, picture(RED, RED, GREEN)), (25.0, picture(BLUE, WHITE))]
    found = colours_of(b"".join(p * round(s * FPS) for s, p in parts))
    assert [e["at"] for e in found] == pytest.approx([0, 20, 35], abs=0.5)
    assert [{hue(c) for c in e["colours"]} for e in found] == [{"blue"}, {"red", "green"}, {"blue", "white"}]
    assert hue(found[1]["colours"][0]) == "red"  # the most common first
    assert max(e["light"] for e in found) == 1 and found[0]["light"] < 0.4


def test_a_flash_and_moving_shapes_change_nothing() -> None:
    """The screen behind the lyrics must not flicker."""
    pictures = [picture(RED, OFF) if k % 30 < 15 else picture(OFF, RED) for k in range(40 * FPS)]
    for k in range(20 * FPS, 20 * FPS + 6):
        pictures[k] = picture(WHITE)
    assert [e["at"] for e in colours_of(b"".join(pictures))] == [0]


def test_the_dark_has_no_colours() -> None:
    assert colours_of(picture(OFF) * 10 * FPS) == []
    found = colours_of(picture(OFF) * 10 * FPS + picture(RED) * 10 * FPS)
    assert len(found) == 1 and hue(found[0]["colours"][0]) == "red"


# ---------------------------------------------------------------------- the API
def wholly(colour: tuple[int, int, int]) -> bytes:
    """The song's choreography in one colour."""
    return file(MADE, body=picture(colour) * round(MADE["duration"] * FPS))


@pytest.fixture
async def api(hass: HomeAssistant, rig, hass_client_no_auth):  # noqa: F811
    assert await async_setup_component(hass, "http", {})
    hass.data[DOMAIN]["backdrop"] = rig.manager
    for view in BACKDROP_VIEWS:
        hass.http.register_view(view())
    client = await hass_client_no_auth()
    headers = {"Authorization": f"Bearer {rig.manager.token}"}

    async def call(method: str, path: str, body=None):
        return await run_out(rig.time, getattr(client, method)(f"{API}/{path}", **({"json": body} if body else {}), headers=headers))

    async def report() -> dict:
        return await (await call("post", "position", {"session": "one", "position": 5, "playing": True})).json()

    async def colours() -> dict:
        return await (await call("get", "colours?session=one")).json()

    return SimpleNamespace(client=client, call=call, report=report, colours=colours)


async def test_the_app_gets_the_colours_of_what_plays(rig, api) -> None:  # noqa: F811
    key = await rig.store.store(wholly(RED))
    told = await (await api.call("put", "song", sung(curtains=[BOARD], playing=True))).json()
    assert told["choreography"] and (await api.report())["choreography"] == told["choreography"]
    answer = await api.colours()
    assert answer["choreography"] == told["choreography"] and [hue(c) for e in answer["colours"] for c in e["colours"]] == ["red"]

    await rig.store.store(wholly(BLUE))  # designed again: the same song's key
    await rig.time.advance(3)
    assert (await api.report())["choreography"] != told["choreography"]
    assert hue((await api.colours())["colours"][0]["colours"][0]) == "blue"

    await rig.store.pick(key, SCENE)  # nothing of it is on the curtain any more
    await rig.time.advance(3)
    assert (await api.report())["choreography"] is None
    assert await api.colours() == {"session": "one", "choreography": None, "colours": []}


async def test_a_song_without_a_choreography_has_no_colours(rig, api) -> None:  # noqa: F811
    told = await (await api.call("put", "song", sung(curtains=[BOARD]))).json()
    assert told["choreography"] is None and (await api.colours())["colours"] == []


async def test_only_the_key_and_the_open_session_get_them(rig, api) -> None:  # noqa: F811
    assert (await api.client.get(f"{API}/colours?session=one")).status == 401
    assert (await api.call("get", "colours?session=one")).status == 409
    assert (await api.call("get", "colours")).status == 409
