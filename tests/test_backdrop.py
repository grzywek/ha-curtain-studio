"""Another app's colours on the curtain while it plays a song (backdrop.py, docs/adr/010).

Sessions run on a real CurtainEngine with a fake link and virtual time; the API runs in Home Assistant's own
HTTP server."""

from __future__ import annotations

import asyncio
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
    PULSE_GAP_S,
    RETRY_S,
    SONG_SCHEMA,
    STALE_S,
    BackdropManager,
    UnknownSession,
    pulses,
    step_times,
)
from custom_components.curtain_studio.ble import CurtainLinkError
from custom_components.curtain_studio.const import DOMAIN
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
        await asyncio.sleep(0.001)  # the drift is drawn in an executor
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


# ------------------------------------------------------------------- pulses
def test_fast_beats_pulse_every_second_one_from_the_bar() -> None:
    times, strong = pulses({"source": "beats", "times": BEATS, "strong": BEATS[1::4]})
    assert times == BEATS[1::2]  # every second beat, on the side the strong ones are on
    assert strong == BEATS[1::4]


def test_slow_beats_all_pulse_and_a_faster_tempo_thins_them() -> None:
    slow = {"source": "beats", "times": [float(k) for k in range(20)], "strong": []}
    times, strong = pulses(slow)
    assert times == slow["times"] and strong == times  # nobody said which are strong: they are all alike
    faster, _ = pulses(slow, rate=2.0)
    assert faster == [float(k) for k in range(10)]  # 0.5 s apart on the wall: every second one


def test_onsets_keep_their_distance_and_the_strong_ones_come_first() -> None:
    times, strong = pulses({"source": "onsets", "times": [0.0, 0.3, 0.5, 1.4, 1.6], "strong": [0.5]})
    assert times == [0.5, 1.4] and strong == [0.5]
    assert all(b - a >= PULSE_GAP_S for a, b in zip(times, times[1:], strict=False))


def test_pictures_change_on_a_pulse_when_there_is_one() -> None:
    assert step_times(13.0, 4.0, [3.6, 7.9]) == [0.0, 3.6, 7.9, 11.9]
    assert step_times(9.0, 4.0, []) == [0.0, 4.0, 8.0]


# ----------------------------------------------------------------- sessions
async def test_the_colours_are_up_before_the_song_starts(rig) -> None:
    report = await rig.open()
    await rig.time.advance(3)
    assert report["state"] == "showing"
    assert len(uploads(rig.link)) == 1 and uploads(rig.link, "packet") == []  # still, until he sings
    assert rig.engine.status["origin"] == "show"  # the schedule keeps its hands off
    assert {p for p in rig.engine.last_frame if p != 254} >= {0, 120}
    assert rig.garage_link.sent == []  # only the curtain he chose


async def test_the_picture_drifts_and_pulses_with_the_beats(rig) -> None:
    await rig.open()
    await rig.time.advance(3)
    t0 = rig.time.now()
    await rig.sing(20)
    pictures = [u for u in uploads(rig.link) if u["start"] >= t0]
    assert len(pictures) >= 4 and all(u["messages"] == 1 for u in pictures)  # the shortest upload there is
    peaks = [p for p in uploads(rig.link, "packet") if p["start"] >= t0 and p["brightness"] > 62]
    assert len(peaks) >= 10
    for p in peaks:  # each on a beat, never between two
        since = (p["start"] - t0) % 1.0
        assert min(since, 1.0 - since) < 0.1
    assert {u["brightness"] for u in pictures} == {62}  # a picture lands at rest, so its upload stays a small one
    assert max(p["brightness"] for p in peaks) == 100


async def test_pulses_stay_under_the_flash_cap_at_every_tempo(rig) -> None:
    await rig.open(rate=1.5, beats={"source": "beats", "times": [round(0.35 * k, 3) for k in range(170)], "strong": []})
    await rig.at(0)
    t0 = rig.time.now()
    await rig.time.advance(20)
    peaks = [p["start"] for p in uploads(rig.link, "packet") if p["start"] >= t0 and p["brightness"] > 62]
    assert peaks and all(b - a >= 1 / 3 for a, b in zip(peaks, peaks[1:], strict=False))


async def test_the_owners_brightness_is_the_top_of_a_pulse(rig) -> None:
    rig.engine.brightness = 40
    await rig.open()
    await rig.sing(8)
    assert max(u["brightness"] for u in rig.link.uploads()) == 40


async def test_without_the_brightness_test_the_picture_only_drifts(rig) -> None:
    report = await rig.open(curtains=[GARAGE])
    await rig.sing(12)
    assert report["pulses"] is False
    assert uploads(rig.garage_link, "packet") == []
    assert {u["brightness"] for u in uploads(rig.garage_link)} == {100}
    assert len(uploads(rig.garage_link)) >= 3


async def test_a_pause_stops_the_pulse_and_a_jump_goes_on_from_there(rig) -> None:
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
        {"id": HOME, "name": "Home", "available": True, "pulses": True},
        {"id": GARAGE, "name": "Garage", "available": True, "pulses": False},
    ]


async def test_a_song_through_the_api(rig, api) -> None:
    async def call(method: str, path: str, body: Any) -> tuple[int, Any]:
        response = await run_out(rig.time, getattr(api.client, method)(f"{API}/{path}", json=body, headers=api.headers))
        return response.status, await response.json()

    unknown = await call("post", "position", {"session": "one", "position": 0, "playing": True})
    assert unknown[0] == 409
    status, report = await call("put", "song", song())
    assert (status, report["state"], report["pulses"]) == (200, "showing", True)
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
