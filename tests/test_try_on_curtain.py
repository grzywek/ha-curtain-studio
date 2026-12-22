"""tools/try_on_curtain.py, the script that shows a song's colours on the real curtain before Wokal can.

It speaks to the real views in Home Assistant's own HTTP server; only the sound and the curtain are fakes."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import pytest

from custom_components.curtain_studio.backdrop import SONG_SCHEMA

from .conftest import HOME
from .test_backdrop import api, rig, uploads  # noqa: F401 - api and rig are fixtures
from .test_ground import ground, halves

_spec = importlib.util.spec_from_file_location("try_on_curtain", Path(__file__).parents[1] / "tools" / "try_on_curtain.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


def body(**more: Any) -> dict[str, Any]:
    return {"session": "try", "app": "try_on_curtain", "song": {"title": "Test Song", "artist": "", "duration": 60.0}, "ground": ground(halves),
            "beats": None, "curtains": [HOME], "position": 0.0, "playing": False, **more}


def test_loud_moments_are_the_rises_that_stand_out() -> None:
    level = [100.0] * 200
    for k, rise in ((40, 500.0), (45, 20.0), (90, 200.0), (140, 300.0)):
        level[k] += rise
    found = tool.loud_moments(level)
    assert found == {"source": "onsets", "times": [4.0, 9.0, 14.0], "strong": [4.0]}  # the small one next to 4.0 does not
    assert tool.loud_moments([100.0] * 200) is None  # silence and drones have none
    SONG_SCHEMA(body(beats=found))


def test_a_song_without_a_cover_is_gold_and_blue() -> None:
    SONG_SCHEMA(body(ground=tool.ground(None)))


def test_a_curtain_is_chosen_by_its_name() -> None:
    curtains = [{"id": "A", "name": "Home"}, {"id": "B", "name": "Garage"}]
    assert tool.choose(curtains, None) == curtains
    assert tool.choose(curtains, "garage") == curtains[1:]
    with pytest.raises(tool.Trouble, match="Home, Garage"):
        tool.choose(curtains, "Attic")


async def in_thread(rig, work) -> Any:  # noqa: F811
    """Run the script's blocking code in a thread while virtual time moves on."""
    task = asyncio.ensure_future(asyncio.to_thread(work))
    while not task.done():
        await asyncio.sleep(0.001)
        await rig.time.advance(0.05)
    return task.result()


async def test_a_song_reaches_the_curtain_and_is_closed_at_its_end(rig, api) -> None:  # noqa: F811
    studio = tool.Studio(str(api.client.make_url("")), rig.manager.token)
    home = await in_thread(rig, lambda: studio.call("GET"))
    assert [c["name"] for c in tool.choose(home["curtains"], "home")] == ["Home"]
    said, left = [], iter([True] * 40)
    seen: list[tuple[bool, float]] = []

    def going() -> bool:
        session = rig.manager.session
        seen.append((session.clock.playing, uploads(rig.link)[0]["start"] if uploads(rig.link) else -1.0))
        return next(left, False)

    await in_thread(rig, lambda: tool.perform(studio, body(), lambda: going, said.append))
    assert said == ["The colours are on the curtain."]
    assert seen[0][0] is False and any(playing for playing, _start in seen)  # the colours first, then the song
    assert seen[-1][1] >= 0  # something was sent to the curtain
    assert rig.manager.session.closing is not None


async def test_what_goes_wrong_says_what_to_do(rig, api) -> None:  # noqa: F811
    url = str(api.client.make_url(""))
    with pytest.raises(tool.Trouble, match="Copy it again"):
        await in_thread(rig, lambda: tool.Studio(url, "wrong").call("GET"))
    with pytest.raises(tool.Trouble, match="Update it in HACS"):
        await in_thread(rig, lambda: tool.Studio(url + "/elsewhere", "x").call("GET"))
    with pytest.raises(tool.Trouble, match="Check the address"):
        await in_thread(rig, lambda: tool.Studio("http://127.0.0.1:9", "x").call("GET"))
