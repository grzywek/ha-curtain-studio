"""The light of the room beside each choreography: what the worker sends, what goes with it, and the pictures of each mode (docs/adr/033)."""

from __future__ import annotations

import base64

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.curtain_studio.choreography import LIT, PICTURE_BYTES, SIGNAL_CHOREOGRAPHY, Choreographies, song_key
from custom_components.curtain_studio import ws_choreography
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.worker_api import API

from .lamp_fakes import header, mode_bytes, pack
from .test_choreography import analysed, desk, file, track  # noqa: F401 - a fixture
from .test_universal import TIDE, drawn
from .test_worker_api import SONG

MADE = "2026-12-26T12:00:00+01:00"  # when `file` says its choreography was made
LIGHTS = [{"id": "shelf", "kind": "strip", "cells": 3}]
KEY = song_key(SONG)


def light(choreography: str = MADE, *, party: bool = False) -> bytes:
    """Calm brings its own pictures: 5 a second, all of brightness 40. In `party`, they are of brightness 200."""
    seconds = SONG["duration"]
    modes = [{"id": "calm", "fps": 5, "curtain": 5}, {"id": "normal", "fps": 5}, {"id": "party", "fps": 5, **({"curtain": 15} if party else {})}]
    lamps = mode_bytes(LIGHTS, seconds, 5, lambda *_: (9, 9, 9))
    body = lamps + bytes([40]) * round(seconds * 5) * PICTURE_BYTES + lamps + lamps + (bytes([200]) * round(seconds * 15) * PICTURE_BYTES if party else b"")
    return pack(header(LIGHTS, modes, song={**{k: SONG[k] for k in ("title", "artist", "duration", "uris")}}, choreography=choreography), body)


async def test_the_worker_learns_what_is_missing_and_sends_it(hass: HomeAssistant, desk) -> None:  # noqa: F811
    told: list = []
    async_dispatcher_connect(hass, SIGNAL_CHOREOGRAPHY, lambda key, change: told.append((key, change)))
    await desk.store.store(file(SONG))
    answer = await (await desk.client.get(API + "/lights/missing", headers=desk.headers)).json()
    assert answer == {"missing": [{"id": KEY, "made": MADE}]}
    sent = await desk.client.post(f"{API}/lights/{KEY}", data=light(), headers=desk.headers)
    assert (sent.status, await sent.json()) == (200, {"stored": KEY})
    assert (await (await desk.client.get(API + "/lights/missing", headers=desk.headers)).json()) == {"missing": []}
    assert told[-1] == (KEY, LIT)
    assert (await desk.store.lights.of(KEY)).by_id["shelf"].cells == 3
    assert desk.store.songs[KEY]["made"]["lights"]["modes"] == ["calm", "normal", "party"]


async def test_the_worker_learns_how_a_drawing_was_made(desk) -> None:  # noqa: F811
    """Its light needs the same program and as much of the cover's colours, or the lamps would have other colours than the curtain."""
    await analysed(desk)
    await drawn(desk, "tide")
    answer = await (await desk.client.get(API + "/lights/missing", headers=desk.headers)).json()
    assert [(one["id"], one["version"], one["cover"]) for one in answer["missing"]] == [(f"{KEY}:tide", "1", None)]
    desk.store.cover_share = lambda: 0.67
    assert (await desk.store.universal_next([TIDE], covers=True))["cover"] == 0.67
    await desk.store.universal_store(file(SONG, universal={"id": "tide", "name": "Tide", "version": "1", "cover": 0.67}))
    assert [(one["id"], one["cover"]) for one in desk.store.lights.missing()] == [(f"{KEY}:tide", 0.67)]


async def test_the_page_gets_the_light_as_the_worker_sent_it(hass: HomeAssistant, desk, hass_ws_client, monkeypatch) -> None:  # noqa: F811
    """The room's preview showed an idea of its own in place of the light that was designed for the song (2026-12-30)."""
    client = await hass_ws_client(hass)
    monkeypatch.setattr(ws_choreography, "LIGHT_PIECE_BYTES", 100)

    async def ask(**fields) -> dict:
        await client.send_json_auto_id({"type": f"{DOMAIN}/choreographies/lights", "song_key": KEY, **fields})
        return await client.receive_json()

    await desk.store.store(file(SONG))
    assert desk.store.status()[0]["lit"] == []
    assert (await ask(start=0))["error"]["message"] == "This choreography has no light for the room."
    sent = light()
    await desk.store.lights.take(KEY, sent)
    assert desk.store.status()[0]["lit"] == ["own"]
    pieces = [(await ask(start=at))["result"] for at in range(0, len(sent), 100)]
    assert b"".join(base64.b64decode(p["data"]) for p in pieces) == sent and {p["total"] for p in pieces} == {len(sent)} and len(pieces) > 1
    assert not (await ask(start=0, universal_id="tide"))["success"]
    await desk.store.store(file(SONG, made="2026-12-29T12:00:00+01:00"))  # that light belongs to the old one, which is still there (docs/adr/048)
    (earlier,) = desk.store.status()[0]["lit"]
    assert earlier.startswith("own-") and not (await ask(start=0))["success"]
    assert (await ask(start=0, universal_id=earlier))["result"]["total"] == len(sent)


async def test_light_for_another_version_is_refused(desk) -> None:  # noqa: F811
    await desk.store.store(file(SONG))
    sent = await desk.client.post(f"{API}/lights/{KEY}", data=light("2026-12-01T12:00:00+01:00"), headers=desk.headers)
    assert sent.status == 400 and "2026-12-01" in (await sent.json())["errors"][0]
    assert not (desk.dir / f"{KEY}.cslt").exists()


@pytest.mark.parametrize(("where", "why"), [("0123456789abcdef", "no such choreography"), ("not-an-id", "not the id")])
async def test_light_for_nothing_is_refused(desk, where: str, why: str) -> None:  # noqa: F811
    sent = await desk.client.post(f"{API}/lights/{where}", data=light(), headers=desk.headers)
    assert sent.status == 400 and why in (await sent.json())["errors"][0]


async def test_a_broken_file_is_refused_with_the_reason(desk) -> None:  # noqa: F811
    await desk.store.store(file(SONG))
    sent = await desk.client.post(f"{API}/lights/{KEY}", data=light()[:-9], headers=desk.headers)
    assert sent.status == 400 and (await sent.json())["errors"]
    assert desk.store.lights.missing()


async def test_the_light_goes_when_its_choreography_goes(desk) -> None:  # noqa: F811
    await desk.store.store(file(SONG))
    await desk.store.lights.take(KEY, light())
    await desk.store.store(file(SONG, made="2026-12-29T12:00:00+01:00"))
    assert await desk.store.lights.of(KEY) is None  # that light belongs to the old one
    assert desk.store.lights.missing() == [{"id": KEY, "made": "2026-12-29T12:00:00+01:00"}]
    await desk.store.lights.take(KEY, light("2026-12-29T12:00:00+01:00"))
    await desk.store.delete(KEY)
    assert sorted(f.suffix for f in desk.dir.iterdir()) == [".csch", ".cslt"]  # those of the one before, which plays again
    await desk.store.delete(KEY)
    assert list(desk.dir.iterdir()) == []


async def test_light_that_comes_for_the_choreography_before_goes_there(desk) -> None:  # noqa: F811
    """The owner picks another choreography while the worker still makes the light for the new one."""
    first, second = "2026-12-28T12:00:00+01:00", "2026-12-29T12:00:00+01:00"
    await desk.store.store(file(SONG, made=first))
    await desk.store.store(file(SONG, made=second))
    await desk.store.pick(KEY, desk.store.status()[0]["versions"][1]["id"])
    await desk.store.lights.take(KEY, light(second))
    now, other = desk.store.status()[0]["versions"]
    assert (now["made"], other["made"]) == (first, second)
    assert not desk.store.lights.has(KEY) and desk.store.lights.has(f"{KEY}:{other['id']}")
    await desk.store.pick(KEY, other["id"])
    assert desk.store.lights.has(KEY) and (await desk.store.lights.of(KEY)) is not None


async def test_a_song_that_gets_its_uri_later_keeps_its_light(desk) -> None:  # noqa: F811
    old = song_key({**SONG, "uris": []})
    await desk.store.store(file({**SONG, "uris": []}))
    await desk.store.lights.take(old, light())
    await desk.store.adopt(track(), SONG["uris"])
    assert (await desk.store.lights.of(KEY)) is not None and (await desk.store.lights.of(old)) is not None
    assert sorted(f.name for f in desk.dir.iterdir()) == [f"{KEY}.csch", f"{KEY}.cslt"]


async def test_a_lost_file_is_asked_for_again(hass: HomeAssistant, desk) -> None:  # noqa: F811
    await desk.store.store(file(SONG))
    await desk.store.lights.take(KEY, light())
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    assert (await again.lights.of(KEY)) is not None
    again.lights.forget(KEY)
    (desk.dir / f"{KEY}.cslt").unlink()
    assert await again.lights.of(KEY) is None and again.lights.missing()


async def test_each_mode_has_its_pictures(desk) -> None:  # noqa: F811
    await desk.store.store(file(SONG))
    usual = await desk.store.pictures(KEY)
    assert await desk.store.lights.pictures(KEY, "normal") is usual and await desk.store.lights.pictures(KEY, "party") is usual
    soft = await desk.store.lights.pictures(KEY, "calm")  # nobody has made any: Curtain Studio softens those that are there
    assert len(soft) == len(usual) and soft != usual
    await desk.store.lights.take(KEY, light(party=True))
    calm, party = await desk.store.lights.pictures(KEY, "calm"), await desk.store.lights.pictures(KEY, "party")
    assert len(calm) == len(party) == len(usual) and set(calm) == {40} and set(party) == {200}
