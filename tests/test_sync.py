"""Sync with the music by tapping along with the song that plays (docs/adr/022).

Order (owner, 2026-12-27): "can't I tap to the song's rhythm?", after 10 ms buttons and a click track that threw his taps away."""

from __future__ import annotations

import asyncio
import random

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.calibrate import MIN_TAPS, ClickSession, song_tap_delay
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.showmodel import ShowStore
from custom_components.curtain_studio.ws_sync import SYNC_WS, ws_sync_delay, ws_sync_state, ws_sync_taps

from .ma_fakes import MA_PLAYER, set_live_player, set_ma_player
from .test_autoshow import call_ws, curve, settle, song, stage, start_song  # noqa: F401 - stage is a fixture
from .test_runner import rig  # noqa: F401 - stage needs it

MAX_S = 5.0


def bars(length: float, count: int = 80, first: float = 0.7) -> list[float]:
    return [first + k * length for k in range(count)]


def tapped(on: list[float], delay: float, *, start: int = 10, count: int = 8, jitter: float = 0.03, seed: int = 4) -> list[float]:
    rng = random.Random(seed)
    return [t + delay + rng.gauss(0, jitter) for t in on[start : start + count]]


# ------------------------------------------------------------------ the maths
@pytest.mark.parametrize("length", [1.7, 2.0, 2.6])
@pytest.mark.parametrize("delay", [0.2, 0.9, 1.4])
def test_taps_on_the_strong_beats_give_the_delay(length: float, delay: float) -> None:
    result = song_tap_delay(tapped(bars(length), delay), bars(length), 0.0, MAX_S)
    assert result.ok, result.message
    assert result.delay_s == pytest.approx(delay, abs=0.04) and result.per_bar == 1 and result.bar_s == pytest.approx(length)


def test_six_taps_are_enough() -> None:
    assert MIN_TAPS == 6 and song_tap_delay(tapped(bars(2.0), 1.3, count=6), bars(2.0), 0.0, MAX_S).ok
    few = song_tap_delay(tapped(bars(2.0), 1.3, count=5), bars(2.0), 0.0, MAX_S)
    assert not few.ok and few.more and "5 of 6" in few.message


def test_of_the_delays_that_fit_the_one_nearest_to_the_present_one_is_taken() -> None:
    """The bars repeat every 2 s, so 0.6, 2.6 and 4.6 s all fit the same taps."""
    hits = tapped(bars(2.0), 2.6)
    assert song_tap_delay(hits, bars(2.0), 0.0, MAX_S).delay_s == pytest.approx(0.6, abs=0.04)
    assert song_tap_delay(hits, bars(2.0), 2.2, MAX_S).delay_s == pytest.approx(2.6, abs=0.04)
    assert song_tap_delay(hits, bars(2.0), 4.9, MAX_S).delay_s == pytest.approx(4.6, abs=0.04)


def test_taps_on_every_beat_count_too() -> None:
    beats = bars(0.5, count=300)
    result = song_tap_delay(tapped(beats, 1.3, start=40, count=16), beats[::4], 1.2, MAX_S)
    assert result.ok and result.per_bar == 4 and result.delay_s == pytest.approx(1.3, abs=0.03)


def test_a_speaker_without_a_delay_is_not_set_a_bar_late() -> None:
    """People tap slightly before the beat."""
    result = song_tap_delay([t - 0.02 for t in tapped(bars(2.0), 0.0, jitter=0.005)], bars(2.0), 0.0, MAX_S)
    assert result.ok and result.delay_s == 0.0


def test_taps_that_follow_nothing_set_nothing() -> None:
    rng = random.Random(2)
    hits = sorted(30 + rng.uniform(0, 24) for _ in range(12))
    result = song_tap_delay(hits, bars(2.0), 0.0, MAX_S)
    assert not result.ok and result.more and result.message.endswith("Keep tapping.")


def test_a_part_of_the_song_without_known_bars() -> None:
    known = [b for b in bars(2.0) if b < 20 or b > 90]
    result = song_tap_delay([t for t in tapped(bars(2.0), 1.0, start=20)], known, 0.0, MAX_S)
    assert not result.ok and not result.more and "aren't known" in result.message


def test_bars_that_drift_like_a_band_without_a_click() -> None:
    rng, on, t = random.Random(6), [], 1.0
    for _ in range(60):
        on.append(t)
        t += 2.0 + rng.gauss(0, 0.03)
    result = song_tap_delay(tapped(on, 1.6), on, 0.0, MAX_S)
    assert result.ok and result.delay_s == pytest.approx(1.6, abs=0.04)


# --------------------------------------------------------- on a playing song
async def ask(hass: HomeAssistant, stage) -> dict:  # noqa: F811
    """The state once the beats have been looked up (the analysis runs in an executor)."""
    for _ in range(300):
        kind, state = await call_ws(hass, stage, ws_sync_state, media_player=MA_PLAYER)
        assert kind == "result", state
        if not state["looking"]:
            return state
        await asyncio.sleep(0.01)
    raise AssertionError("still looking")


async def tap_along(hass: HomeAssistant, stage, delay: float, live: bool, count: int = 8) -> dict:  # noqa: F811
    """The owner hears each strong beat `delay` later than the player says, and taps."""
    on, _why, _looking = stage.hass_auto.bars_to_tap(MA_PLAYER)
    runner = next(iter(stage.manager.runners.values()), None)
    now = stage.time.now()
    position = runner.clock.position(now) if runner else float(hass.states.get(MA_PLAYER).attributes["media_position"])
    ahead = [b for b in on if b + delay > position][:count]
    taps = [now + b + delay - position for b in ahead]
    await stage.time.advance(taps[-1] - now + 0.1)
    kind, result = await call_ws(hass, stage, ws_sync_taps, media_player=MA_PLAYER, live=live, taps=taps)
    assert kind == "result", result
    return result


async def test_tapping_along_sets_the_delay_of_the_song_that_plays(hass: HomeAssistant, stage) -> None:  # noqa: F811
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    stage.mass.add(song(), list(curve()))
    set_live_player(hass, stage.time, song(), position=20)
    await settle(hass, stage)
    runner = next(iter(stage.manager.runners.values()))
    state = await ask(hass, stage)
    assert (state["live"], state["beats"], state["delay_ms"], state["playing"]) == (True, True, 0, True) and song()["name"] in state["song"]

    result = await tap_along(hass, stage, 1.35, live=True)
    assert result["ok"], result
    assert result["delay_ms"] == pytest.approx(1350, abs=15) and result["beat_ms"] == pytest.approx(500, abs=5)
    assert runner.player_offset == pytest.approx(1.35, abs=0.015)  # the show that runs follows at once
    assert stage.store.settings()["players"][MA_PLAYER] == {"offset_ms": 0, "live_delay_ms": result["delay_ms"]}
    assert (await ask(hass, stage))["delay_ms"] == result["delay_ms"]


async def test_a_song_from_the_queue_sets_the_other_delay(hass: HomeAssistant, stage) -> None:  # noqa: F811
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    await stage.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": 1350}}})
    await start_song(hass, stage, song(), position=20)
    await settle(hass, stage)
    assert (await ask(hass, stage))["live"] is False
    result = await tap_along(hass, stage, 0.4, live=False)
    assert result["ok"] and stage.store.settings()["players"][MA_PLAYER] == {"offset_ms": result["delay_ms"], "live_delay_ms": 1350}
    assert result["delay_ms"] == pytest.approx(400, abs=15)


async def test_it_works_while_no_show_runs_and_the_beat_light_is_off(hass: HomeAssistant, stage) -> None:  # noqa: F811
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}})
    await start_song(hass, stage, song(), position=20)
    state = await ask(hass, stage)
    assert state["beats"] and not stage.manager.runners
    result = await tap_along(hass, stage, 0.6, live=False)
    assert result["ok"] and result["delay_ms"] == pytest.approx(600, abs=60)


async def test_a_song_whose_beats_nobody_knows_says_so(hass: HomeAssistant, stage) -> None:  # noqa: F811
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    stage.mass.add(song(bpm=None), None)
    set_live_player(hass, stage.time, song(bpm=None))
    await settle(hass, stage)
    state = await ask(hass, stage)
    assert not state["beats"] and state["why"]
    kind, message = await call_ws(hass, stage, ws_sync_taps, media_player=MA_PLAYER, live=True, taps=[1.0])
    assert kind == "error" and "aren't known" in message


async def test_a_song_that_changes_between_the_taps_sets_nothing(hass: HomeAssistant, stage) -> None:  # noqa: F811
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    set_ma_player(hass, stage.time, song())
    kind, message = await call_ws(hass, stage, ws_sync_taps, media_player=MA_PLAYER, live=True, taps=[1.0])
    assert kind == "error" and "A new song" in message


async def test_dragging_the_slider_moves_the_show_and_saves_only_at_the_end(hass: HomeAssistant, stage) -> None:  # noqa: F811
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    stage.mass.add(song(), list(curve()))
    set_live_player(hass, stage.time, song(), position=20)
    await settle(hass, stage)
    runner = next(iter(stage.manager.runners.values()))
    await call_ws(hass, stage, ws_sync_delay, media_player=MA_PLAYER, live=True, delay_ms=900, save=False)
    assert runner.player_offset == pytest.approx(0.9) and stage.store.live_delay(MA_PLAYER) is None
    await call_ws(hass, stage, ws_sync_delay, media_player=MA_PLAYER, live=True, delay_ms=950)
    assert runner.player_offset == pytest.approx(0.95) and stage.store.live_delay(MA_PLAYER) == pytest.approx(0.95)


# ------------------------------------------------------------ what was stored
@pytest.mark.parametrize(
    ("stored", "now"),
    [
        ({"offset_ms": 510, "live_offset_ms": 1200}, {"offset_ms": 510, "live_delay_ms": 1710}),  # 2.20.0 added the two up
        ({"offset_ms": 510, "live_offset_ms": 0}, {"offset_ms": 510, "live_delay_ms": None}),
        ({"offset_ms": 510}, {"offset_ms": 510}),  # before 2.20.0
    ],
)
async def test_delays_set_with_an_older_version_stay_right(hass: HomeAssistant, hass_storage, stored: dict, now: dict) -> None:
    hass_storage[f"{DOMAIN}.shows"] = {"version": 1, "key": f"{DOMAIN}.shows", "data": {"shows": [], "settings": {"players": {MA_PLAYER: stored}}}}
    store = ShowStore(hass)
    await store.async_load()
    assert store.settings()["players"][MA_PLAYER] == now
    assert store.player_offset(MA_PLAYER) == pytest.approx(0.51)
    await store.save_settings({"players": {MA_PLAYER: {"offset_ms": 520}}})
    assert store.settings()["players"][MA_PLAYER] == {"offset_ms": 520, "live_delay_ms": now.get("live_delay_ms")}


async def test_the_panel_can_send_these_commands(hass: HomeAssistant, stage, hass_ws_client) -> None:  # noqa: F811
    from homeassistant.components import websocket_api

    for handler in SYNC_WS:
        websocket_api.async_register_command(hass, handler)
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "curtain_studio/sync/delay", "media_player": MA_PLAYER, "live": True, "delay_ms": 1400})
    assert (await client.receive_json())["result"] == {"media_player": MA_PLAYER, "live": True, "delay_ms": 1400}
    await client.send_json_auto_id({"type": "curtain_studio/sync/state", "media_player": MA_PLAYER})
    reply = await client.receive_json()
    assert reply["success"] and reply["result"]["song"] is None and reply["result"]["clicks"] is False
    await client.send_json_auto_id({"type": "curtain_studio/sync/delay", "media_player": MA_PLAYER, "live": True, "delay_ms": 9000})
    assert not (await client.receive_json())["success"]


async def test_the_click_track_gives_way_to_a_song_that_starts_after_it(hass: HomeAssistant, stage) -> None:  # noqa: F811
    """The session stays until Stop is pressed. A song started meanwhile must not be taken for the clicks."""
    hass.data[DOMAIN]["auto_shows"] = stage.hass_auto
    await stage.store.save_settings({"auto": {MA_PLAYER: {"enabled": False}}, "players": {MA_PLAYER: {"offset_ms": 300, "live_delay_ms": 1350}}})
    stage.manager.clicks[MA_PLAYER] = ClickSession(hass, MA_PLAYER, stage.time)
    state = await ask(hass, stage)
    assert (state["clicks"], state["song"], state["delay_ms"], state["beat_ms"]) == (True, None, 300, 500)  # it is about to start
    set_ma_player(hass, stage.time, song(name="click-120bpm-180s-lead3s", duration=180))
    await stage.time.advance(20)
    assert (await ask(hass, stage))["clicks"] is True
    stage.mass.add(song(), list(curve()))
    set_live_player(hass, stage.time, song())
    await stage.time.advance(1)
    state = await ask(hass, stage)
    assert (state["clicks"], state["live"], state["delay_ms"]) == (False, True, 1350) and state["song"]
    stage.manager.clicks.pop(MA_PLAYER).stop()
