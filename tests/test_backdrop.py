"""Another app's colours on the curtain while it plays a song (backdrop.py, docs/adr/010).

Sessions run on a real CurtainEngine with a fake link and virtual time; the API runs in Home Assistant's own
HTTP server."""

from __future__ import annotations

import asyncio
import itertools
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.backdrop import (
    API,
    BACKDROP_VIEWS,
    BACKDROP_WS,
    LINGER_S,
    RETRY_S,
    SONG_SCHEMA,
    STALE_S,
    BackdropManager,
    UnknownSession,
)
from custom_components.curtain_studio.ble import CurtainLinkError
from custom_components.curtain_studio.const import DOMAIN, OFF
from custom_components.curtain_studio.ground import JUMPS_PER_S
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.runner import ShowManager
from custom_components.curtain_studio.showmodel import ShowStore

from .conftest import GARAGE, HOME
from .fakes import FakeLink, FakeTime
from .test_ground import ground, halves

BEATS = [round(0.5 * k, 3) for k in range(120)]  # 120 BPM for a minute


def song(session: str = "one", **more: Any) -> dict[str, Any]:
    return {
        "session": session,
        "app": "Wokal 0.15.0 (iPad)",
        "song": {"title": "Test Song", "artist": "Test Artist", "duration": 60.0},
        "ground": ground(halves),
        "beats": {"source": "beats", "times": BEATS, "strong": BEATS[::4]},
        "curtains": [HOME],
        **more,
    }


async def run_out(time: FakeTime, coro: Any) -> Any:
    """Await `coro` while virtual time moves on."""
    task = asyncio.ensure_future(coro)
    while not task.done():
        await asyncio.sleep(0.001)  # Home Assistant's storage writes in an executor
        await time.advance(0.05)
    return task.result()


@pytest.fixture
async def rig(hass: HomeAssistant, hass_storage):
    time = FakeTime()
    data = hass.data.setdefault(DOMAIN, {})
    engines, links = {}, {}
    for address, name in ((HOME, "Home"), (GARAGE, "Garage")):
        links[address] = FakeLink(time, address)
        engine = CurtainEngine(hass, links[address], name)
        engine.time, engine.profile = time, "fast"
        engines[address] = engine
    data["engines"] = engines
    store = ShowStore(hass)
    await store.record_brightness_test(HOME, works=True, flicker=False)
    shows = ShowManager(hass, store, time)
    manager = BackdropManager(hass, shows, time)
    await manager.async_load()
    data["shows"], data["show_manager"], data["backdrop"] = store, shows, manager

    async def opened(**more: Any) -> dict[str, Any]:
        return await run_out(time, manager.open(SONG_SCHEMA(song(**more))))

    async def at(position: float, playing: bool = True, session: str = "one") -> dict[str, Any]:
        return await run_out(time, manager.position({"session": session, "position": position, "playing": playing}))

    async def sing(seconds: float, start: float = 0.0) -> None:
        """Play on from `start`, with the app's report every 5 s."""
        t0 = time.now()
        while (gone := time.now() - t0) < seconds:
            await at(start + gone)
            await time.advance(min(5.0, seconds - (time.now() - t0)))

    rig = SimpleNamespace(time=time, engine=engines[HOME], link=links[HOME], garage=engines[GARAGE], garage_link=links[GARAGE],
                          shows=shows, manager=manager, open=opened, at=at, sing=sing)
    yield rig
    await run_out(time, manager.shutdown())
    await run_out(time, shows.shutdown())
    for engine in engines.values():
        await run_out(time, engine.stop())


def uploads(link: FakeLink, kind: str = "upload") -> list[dict[str, Any]]:
    return [u for u in link.uploads() if u["kind"] == kind]


# ----------------------------------------------------------------- sessions
async def test_the_colours_are_up_before_the_song_starts(rig) -> None:
    report = await rig.open()
    await rig.time.advance(3)
    assert report["state"] == "showing"
    assert len(uploads(rig.link)) > 2 and uploads(rig.link, "packet") == []  # they flow already
    assert rig.engine.status["origin"] == "show"  # the schedule keeps its hands off
    hues = {p for p in rig.engine.last_frame if p != OFF}
    assert hues & {*range(8), *range(172, 181)} and hues & {*range(112, 128)}  # red and blue
    assert not hues & {*range(20, 100)}  # and purple between them
    assert rig.garage_link.sent == []  # only the curtain he chose


async def test_the_curtain_never_blinks(rig) -> None:
    """On 2026-12-22 the whole curtain pulsed with Wokal's loud moments, and to the owner it looked broken.

    This curtain passed its Brightness test and the song has beats: its brightness still stays as he set it."""
    rig.engine.brightness = 40
    report = await rig.open()
    await rig.sing(30)
    assert uploads(rig.link, "packet") == []
    assert {u["brightness"] for u in rig.link.uploads()} == {40}
    assert report["pulses"] is False


@pytest.mark.parametrize(("profile", "least"), [("max", 7.0), ("fast", 1.3), ("safe", 0.5)])
async def test_the_colours_flow_as_fast_as_the_curtain_takes_them(rig, profile: str, least: float) -> None:
    rig.engine.profile = profile
    await rig.open(ground=ground(lambda x, y: (120, 3 * x, 0)))  # from red to gold, as soft as a blurred cover
    await rig.time.advance(5)
    t0 = rig.time.now()
    await rig.sing(40)
    pictures = [u for u in uploads(rig.link) if u["start"] >= t0]
    assert len(pictures) / (rig.time.now() - t0) >= least  # pictures a second
    assert sum(1 for u in pictures if u["messages"] > 1) <= len(pictures) / 20  # only the engine's repaints take longer
    assert rig.manager.session.runner.late_count == 0


async def test_a_loop_back_does_not_freeze_the_colours(rig) -> None:
    """He practises a passage in a loop: the next picture must not wait for the moment the song jumped away from."""
    await rig.open()
    await rig.sing(8, start=40)
    await rig.at(5)
    before = len(uploads(rig.link))
    await rig.time.advance(5)
    assert len(uploads(rig.link)) > before + 2


async def test_the_same_song_again_goes_on_without_a_cut(rig) -> None:
    """Another tempo builds the show again; the colours go on from where they are."""
    rig.engine.profile = "max"
    await rig.open()
    await rig.sing(10)
    before = list(rig.engine.last_frame)
    await rig.open(rate=0.9, position=10.0, playing=True)
    after = rig.engine.last_frame
    assert sum(1 for a, b in zip(before, after, strict=True) if (a == 254) != (b == 254)) < 40


def far_from(frame: list[int], other: list[int]) -> tuple[int, int]:
    """How many LEDs are lit in only one of two pictures, and how many of the others are far from the other's hue."""
    pairs = list(zip(frame, other, strict=True))
    return (
        sum((a == OFF) != (b == OFF) for a, b in pairs),
        sum(abs((a - b + 90) % 180 - 90) > 12 for a, b in pairs if OFF not in (a, b)),
    )


@pytest.mark.parametrize("playing", [True, False])
async def test_the_next_songs_colours_grow_out_of_the_last_ones(rig, monkeypatch, playing: bool) -> None:
    """The owner, 2026-12-22: the next song has to be a smooth change of colours, not a cut."""
    rig.engine.profile = "max"
    await rig.open()
    await rig.sing(10)
    before = list(rig.engine.last_frame)
    pictures, send = [before], rig.engine.send

    async def seen(frame: list[int], **kwargs: Any) -> None:
        pictures.append(list(frame))
        await send(frame, **kwargs)

    monkeypatch.setattr(rig.engine, "send", seen)
    green = {"ground": ground(lambda x, y: (0, 90, 10) if y < 9 else (0, 40, 5))}
    await rig.open(session="two", playing=playing, **green)
    await rig.time.advance(12)  # also while the song has not started
    assert len(pictures) > 40
    for a, b in itertools.pairwise(pictures):
        on_off, turned = far_from(a, b)
        assert on_off <= JUMPS_PER_S * 0.4 and turned == 0  # small steps, from the last song's picture on
    assert all(50 <= p <= 75 for p in rig.engine.last_frame if p != OFF)  # green has arrived


async def test_a_long_wait_for_the_song_does_not_freeze_its_colours(rig) -> None:
    rig.engine.profile = "max"
    await rig.open(playing=False)
    for _ in range(2):
        await rig.time.advance(20)
        await rig.at(0, playing=False)
    await rig.at(0)
    before = len(uploads(rig.link))
    await rig.time.advance(3)
    assert len(uploads(rig.link)) > before + 10


async def test_a_pause_stops_the_colours_and_a_jump_goes_on_from_there(rig) -> None:
    await rig.open()
    await rig.sing(6)
    await rig.at(6, playing=False)
    await rig.time.advance(1)
    before = len(rig.link.sent)
    await rig.time.advance(20)
    assert len(rig.link.sent) == before
    await rig.at(40)
    runner = rig.manager.session.runner
    assert runner.state == "playing" and runner.clock.position() == pytest.approx(40, abs=0.1)
    await rig.time.advance(3)
    assert len(rig.link.sent) > before


async def test_the_song_ends_the_curtain_stays_and_a_replay_goes_on(rig) -> None:
    """The show does not end with the song: he may sing it again."""
    await rig.open()
    await rig.sing(4, start=58)
    await rig.at(60, playing=False)
    await rig.time.advance(10)
    assert (await rig.at(0))["state"] == "showing"


async def test_another_tempo_builds_the_show_again_where_the_song_is(rig) -> None:
    await rig.open()
    await rig.sing(10)
    await rig.open(rate=0.5, position=10.0, playing=True)
    assert len(rig.shows.runners) == 1
    clock = rig.manager.session.clock
    start = clock.position()
    await rig.time.advance(4)
    assert start == pytest.approx(20, abs=0.5) and clock.position() - start == pytest.approx(4)  # seconds on the wall


async def test_the_next_song_takes_over_and_silence_ends_the_session(rig) -> None:
    rig.engine.showing = "off"
    await rig.open()
    await rig.sing(5)
    await rig.manager.end({"session": "one"})
    await rig.time.advance(LINGER_S - 5)
    await rig.open(session="two")
    await rig.time.advance(10)
    assert [c for c in rig.link.commands if c[1] == "power"] == []  # it did not go dark between two songs
    with pytest.raises(UnknownSession):
        await rig.at(5, session="one")
    await rig.time.advance(STALE_S)
    assert rig.manager.session is None and rig.shows.runners == {}
    assert [c[2] for c in rig.link.commands if c[1] == "power"] == [(False,)]  # off again, as he left it


async def test_a_curtain_that_was_on_keeps_the_last_picture(rig) -> None:
    await rig.open()
    await rig.sing(5)
    await rig.manager.end({"session": "one"})
    await rig.time.advance(LINGER_S + 1)
    assert rig.manager.session is None and not rig.engine.running
    assert rig.link.commands == []


async def test_a_curtain_someone_took_stays_with_them_until_the_next_song(rig) -> None:
    rig.engine.showing = "off"
    await rig.open()
    await rig.sing(5)
    await run_out(rig.time, rig.engine.play({"type": "picture", "frame": [30] * 400}))
    await rig.time.advance(3)
    assert (await rig.at(8))["state"] == "taken"
    assert (await rig.open(rate=0.9))["state"] == "taken"  # another tempo is no new song
    await rig.time.advance(RETRY_S + 5)
    assert (await rig.at(20))["state"] == "taken"
    assert set(rig.engine.last_frame) == {30}
    assert (await rig.open(session="two"))["state"] == "showing"


async def test_closing_the_song_leaves_a_curtain_someone_took_alone(rig) -> None:
    rig.engine.showing = "off"
    await rig.open()
    await rig.sing(5)
    await run_out(rig.time, rig.engine.play({"type": "picture", "frame": [30] * 400}))
    await rig.time.advance(3)
    await rig.manager.end({"session": "one"})
    await rig.time.advance(LINGER_S + 3)
    assert rig.manager.session is None
    assert [c for c in rig.link.commands if c[1] == "power" and c[2] == (False,)] == []
    assert set(rig.engine.last_frame) == {30}


async def test_after_a_bluetooth_failure_it_tries_again(rig) -> None:
    await rig.open()
    await rig.sing(3)
    send, real_sleep = rig.link.send, asyncio.sleep

    async def broken(_message: bytes) -> None:
        raise CurtainLinkError("out of reach")

    rig.link.send = broken

    async def quick(seconds: float, *args: Any) -> None:
        await real_sleep(0 if seconds >= 1 else seconds, *args)  # the engine's pauses between its attempts

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("custom_components.curtain_studio.player.asyncio.sleep", quick)
        await rig.time.advance(5)
        report = await rig.at(8)
    assert report["state"] == "failed" and "out of reach" in report["detail"]
    rig.link.send = send
    await rig.time.advance(RETRY_S)
    assert (await rig.at(18))["state"] == "showing"


async def test_a_curtain_that_is_gone_is_named(rig) -> None:
    report = await rig.open(curtains=["CC:CC:CC:CC:CC:03"])
    assert report["state"] == "no_curtain" and "CC:CC:CC:CC:CC:03" in report["detail"]


async def test_leaving_a_curtain_out_of_the_next_song_puts_it_back(rig) -> None:
    rig.garage.showing = "off"
    await rig.open(curtains=[HOME, GARAGE])
    await rig.time.advance(3)
    await rig.open(session="two", curtains=[HOME])
    await rig.time.advance(3)
    assert [c[2] for c in rig.garage_link.commands if c[1] == "power"] == [(False,)]
    assert rig.engine.running and not rig.garage.running


# ---------------------------------------------------------------------- API
async def test_a_curtain_chosen_during_a_song_goes_dark_after_it(rig) -> None:
    rig.garage.showing = "off"
    await rig.open()
    await rig.sing(6)
    await rig.open(curtains=[HOME, GARAGE], position=6.0, playing=True)
    await rig.sing(6, start=6.0)
    assert rig.garage.showing != "off"
    await rig.manager.end({"session": "one"})
    await rig.time.advance(LINGER_S + 3)
    assert [c[2] for c in rig.garage_link.commands if c[1] == "power"] == [(False,)]
    assert [c for c in rig.link.commands if c[1] == "power"] == []  # that one was on


async def test_what_someone_put_on_the_curtain_is_the_state_the_next_song_finds(rig) -> None:
    rig.engine.showing = "off"
    await rig.open()
    await rig.sing(6)
    await run_out(rig.time, rig.engine.play({"type": "picture", "frame": [30] * 400}))
    await rig.time.advance(2)
    await rig.open(session="two")
    await rig.time.advance(3)
    await rig.manager.end({"session": "two"})
    await rig.time.advance(LINGER_S + 3)
    assert [c for c in rig.link.commands if c[1] == "power" and c[2] == (False,)] == []


async def test_choosing_another_curtain_works_after_someone_took_the_first(rig) -> None:
    await rig.open()
    await rig.sing(6)
    await run_out(rig.time, rig.engine.play({"type": "picture", "frame": [30] * 400}))
    await rig.time.advance(2)
    assert (await rig.at(8.0))["state"] == "taken"
    assert (await rig.open(curtains=[GARAGE], position=9.0, playing=True))["state"] == "showing"
    await rig.time.advance(3)
    assert uploads(rig.garage_link) != []


@pytest.fixture
async def api(hass: HomeAssistant, rig, hass_client_no_auth):
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    for view in BACKDROP_VIEWS:
        hass.http.register_view(view())
    client = await hass_client_no_auth()
    return SimpleNamespace(client=client, headers={"Authorization": f"Bearer {rig.manager.token}"})


async def test_only_the_key_opens_the_api(rig, api) -> None:
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": rig.manager.token}):
        assert (await api.client.get(API, headers=headers)).status == 401
        for method, path in (("put", "song"), ("post", "position"), ("post", "end")):
            assert (await getattr(api.client, method)(f"{API}/{path}", json={}, headers=headers)).status == 401
    old = dict(api.headers)
    await rig.manager.renew_token()
    assert (await api.client.get(API, headers=old)).status == 401


async def test_the_api_lists_the_curtains(hass: HomeAssistant, api) -> None:
    answer = await (await api.client.get(API, headers=api.headers)).json()
    assert answer["home"] == hass.config.location_name
    assert answer["curtains"] == [
        {"id": HOME, "name": "Home", "available": True, "pulses": False},
        {"id": GARAGE, "name": "Garage", "available": True, "pulses": False},
    ]


async def test_a_song_through_the_api(rig, api) -> None:
    async def call(method: str, path: str, body: Any) -> tuple[int, Any]:
        response = await run_out(rig.time, getattr(api.client, method)(f"{API}/{path}", json=body, headers=api.headers))
        return response.status, await response.json()

    unknown = await call("post", "position", {"session": "one", "position": 0, "playing": True})
    assert unknown[0] == 409
    status, report = await call("put", "song", song())
    assert (status, report["state"], report["pulses"]) == (200, "showing", False)
    status, report = await call("post", "position", {"session": "one", "position": 1.5, "playing": True})
    assert (status, report["state"]) == (200, "showing")
    assert (await call("post", "end", {"session": "one"}))[0] == 200


@pytest.mark.parametrize(
    "change",
    [
        {"session": ""},
        {"song": {"title": "x", "duration": 0}},
        {"song": {"title": "x"}},
        {"ground": {"width": 2, "height": 2, "rgb": "AAAA"}},
        {"beats": {"source": "guess", "times": []}},
        {"beats": {"source": "beats", "times": [-1]}},
        {"rate": 0},
        {"position": True},
        {"unknown": 1},
    ],
)
async def test_a_song_that_does_not_fit_is_refused(rig, api, change: dict[str, Any]) -> None:
    response = await api.client.put(f"{API}/song", json=song(**change), headers=api.headers)
    assert response.status == 400 and (await response.json())["message"]
    assert rig.manager.session is None


async def test_not_a_number_is_refused(rig, api) -> None:
    body = '{"session": "one", "position": NaN, "playing": true}'
    assert (await api.client.post(f"{API}/position", data=body, headers=api.headers)).status == 400


async def test_the_panel_reads_the_key_and_the_state(hass: HomeAssistant, rig, hass_ws_client) -> None:
    from homeassistant.components import websocket_api

    assert await async_setup_component(hass, "websocket_api", {})
    for cmd in BACKDROP_WS:
        websocket_api.async_register_command(hass, cmd)
    client = await hass_ws_client(hass)

    async def ws(kind: str) -> dict[str, Any]:
        await client.send_json_auto_id({"type": f"curtain_studio/backdrop/{kind}"})
        answer = await client.receive_json()
        assert answer["success"], answer
        return answer["result"]

    assert await ws("token") == {"token": rig.manager.token, "api": API}
    assert (await ws("status"))["session"] is None
    await rig.open()
    status = await ws("status")
    assert status["app"]["name"] == "Wokal 0.15.0 (iPad)" and status["session"]["title"] == "Test Song"
    old = rig.manager.token
    assert (await ws("renew_token"))["token"] == rig.manager.token != old


async def test_the_key_survives_a_restart(hass: HomeAssistant, rig) -> None:
    again = BackdropManager(hass, rig.shows, rig.time)
    await again.async_load()
    assert again.token == rig.manager.token and len(again.token) >= 43


async def test_wokal_opening_with_late_onsets_keeps_its_scene_and_uses_song_time(rig) -> None:
    await rig.shows.store.save_settings({"wokal_scene": "auto"})
    await rig.open(playing=True, beats=None, rate=0.8)
    await rig.time.advance(2)
    before = rig.manager.session.runner.show["lanes"][0]["cues"][0]["look"]
    assert before["type"] == "prelude" and before["times"] == []
    assert uploads(rig.link)
    await rig.open(playing=True, position=1.6, rate=0.8, beats={"source": "onsets", "times": [2.4], "strong": [2.4]})
    after = rig.manager.session.runner.show["lanes"][0]["cues"][0]["look"]
    assert after == {**before, "rate": 0.8, "times": [2.4], "strong": [2.4]}
    await rig.time.advance(3)
    assert len(uploads(rig.link)) >= 3 and not uploads(rig.link, "packet")


async def test_music_tab_remembers_song_metadata_across_sessions_and_key_rotation(hass: HomeAssistant, rig) -> None:
    await rig.open()
    await rig.open(session="repeat", rate=0.8)
    await rig.open(session="live", song={**song()["song"], "duration": 75})
    expected = [{**song()["song"], "duration": 75}, song()["song"]]
    assert rig.manager.status()["recent"] == expected
    await rig.manager.renew_token()
    again = BackdropManager(hass, rig.shows, rig.time)
    await again.async_load()
    assert again.status()["recent"] == expected
