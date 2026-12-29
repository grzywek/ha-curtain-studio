"""Beats found while a song plays (docs/adr/023).

Order (owner, 2026-12-27): "if I play a playlist of songs only once, I'll never see the sync". A song from the Spotify app is never analysed, so
until then the scenes and the beat light had nothing to follow."""

from __future__ import annotations

import io
import wave
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.listening import EVERY_S, LiveBeats, Player
from custom_components.curtain_studio.prelude import Prelude
from custom_components.curtain_studio.recording import USUAL_DELAY_S
from custom_components.curtain_studio.prelude_rgb import PreludeRGB
from custom_components.curtain_studio.showmodel import ShowStore, normalize_listener, normalize_player_settings
from custom_components.curtain_studio.ws_sync import SYNC_WS, ws_sync_delay, ws_sync_listener, ws_sync_state

from .ma_fakes import MA_PLAYER, set_live_player, track
from .test_autoshow import call_ws
from .test_beat_light_shows import beats, found, lit_at, on_bars
from .test_choreography import file
from .test_choreography_plays import (  # noqa: F401 - rig, stage and wired are fixtures
    SCENE,
    rig,
    settle,
    song_of,
    stage,
    wired,
)
from .test_runner import run_out
from .wire_fakes import BOARD

ADDRESS = "http://192.0.2.10:8791"
SILENT = "media_player.silent"
BEAT = 0.5  # 120 BPM in fours


class Listener:
    """Hears a song whose first strong beat sounds at `first` (monotonic seconds). Its clock differs from Home Assistant's."""

    def __init__(self, time: Any, first: float, skew: float = 1_798_000_000.0) -> None:
        self.time, self.first, self.skew = time, first, skew
        self.state = "in time"
        self.beat = BEAT  # another one is another recording of the song
        self.fails: Exception | None = None
        self.asked = 0

    async def __call__(self, address: str) -> dict[str, Any]:
        assert address == ADDRESS
        self.asked += 1
        if self.fails:
            raise self.fails
        now = self.time.now()
        k = int((now - self.first) / self.beat) + 1
        told = [{"at": self.skew + self.first + i * self.beat, "bar": i % 4 == 0} for i in range(k, k + 8)]
        return {"now": self.skew + now, "state": self.state, "beats": told if self.state == "in time" else [], "lead_s": 1.7, "title": "x"}


@pytest.fixture
async def ears(hass: HomeAssistant, stage):  # noqa: F811
    """A song from the Spotify app plays, 0.77 s of it before its first strong beat is heard, and a listener hears it."""
    await stage.store.save_settings({
        "beat_light": True, "players": {MA_PLAYER: {"listener": {"address": ADDRESS}}},
        "auto": {MA_PLAYER: {"enabled": True, "fixtures": [BOARD], "fallback": SCENE, "draft": False}},
    })
    stage.listener = Listener(stage.time, stage.time.now() + 0.77)
    stage.live = LiveBeats(hass, stage.store, stage.manager, ask=stage.listener, time_source=stage.time)
    hass.data[DOMAIN]["live_beats"] = stage.live
    stage.live.start()
    yield stage
    await stage.live.shutdown()


async def spotify(hass: HomeAssistant, stage, position: float = 0.0) -> None:  # noqa: F811
    set_live_player(hass, stage.time, track(bpm=None), position=position)
    stage.started = stage.time.now()  # so lit_at counts from here
    await settle(stage, "fallback")
    await found(stage)


# ---------------------------------------------------------------- the curtain
@pytest.mark.parametrize("delay_ms", [0, 1400])
async def test_the_light_comes_when_the_strong_beat_is_heard_whatever_the_delay(hass: HomeAssistant, ears, delay_ms: int) -> None:
    """The listener times the beats by the sound itself. The delay is for songs whose beats are known in song time."""
    await ears.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": delay_ms}}})
    await spotify(hass, ears)
    assert on_bars(await lit_at(ears, 9), 0.77)
    (runner,) = ears.manager.runners.values()
    assert runner.beat_note is None and not runner.knows_beats


async def test_the_scene_moves_with_the_beats_that_are_heard(hass: HomeAssistant, ears, monkeypatch) -> None:
    told: list[tuple[list[float], list[float]]] = []
    hear = PreludeRGB.hear
    monkeypatch.setattr(PreludeRGB, "hear", lambda self, times, strong: (told.append((times, strong)), hear(self, times, strong))[1])
    await ears.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": 900}}})
    await spotify(hass, ears)
    await ears.time.advance(4)
    (runner,) = ears.manager.runners.values()
    times, strong = told[-1]
    heard = [runner.deadline(t, 0.0) - ears.started for t in times]
    assert len(heard) >= 6 and all(abs((t - 0.77 + 0.25) % 0.5 - 0.25) < 0.01 for t in heard)
    assert strong and set(strong) < set(times) and all(abs((runner.deadline(t, 0.0) - ears.started - 0.77 + 1) % 2 - 1) < 0.01 for t in strong)


async def test_a_new_report_of_the_position_does_not_move_the_beats(hass: HomeAssistant, ears) -> None:
    """Music Assistant gives a live source's position in whole seconds, so the song's clock jumps. The sound does not."""
    await spotify(hass, ears)
    await ears.time.advance(3)
    set_live_player(hass, ears.time, track(bpm=None), position=9)
    assert on_bars(await lit_at(ears, 7), 0.77)


async def test_no_beat_gets_its_light_twice(hass: HomeAssistant, ears) -> None:
    await spotify(hass, ears)
    lit: list[float] = []
    for step in range(12):  # the position is reported anew, up to 60 ms off
        hass.states.async_set(MA_PLAYER, "playing", {
            **hass.states.get(MA_PLAYER).attributes, "media_position": ears.time.now() - ears.started + (0.06 if step % 2 else 0.0),
            "media_position_updated_at": ears.time.utcnow(),
        })
        lit += await lit_at(ears, 0.7)
    assert len(lit) >= 4 and all(b - a > 1.8 for a, b in zip(lit, lit[1:], strict=False))


async def test_a_song_with_known_beats_keeps_its_own(hass: HomeAssistant, ears) -> None:
    await ears.choreographies.store(file(song_of(track()), beats=beats(0.3)))
    set_live_player(hass, ears.time, track(), position=0)
    ears.started = ears.time.now()
    await settle(ears, "choreography")
    runner = await found(ears)
    await ears.time.advance(2)
    assert runner.knows_beats and runner.heard is None and runner.downbeats[:3] == [0.3, 2.3, 4.3]


async def test_until_the_beat_is_found_the_page_says_so(hass: HomeAssistant, ears) -> None:
    ears.listener.state = "not sure of the beat"
    set_live_player(hass, ears.time, track(bpm=None), position=0)
    ears.started = ears.time.now()
    await settle(ears, "fallback")
    await ears.time.advance(2)
    (runner,) = ears.manager.runners.values()
    assert runner.beat_note == "The beat light will start when the listener finds the strong beat. The listener hears the music and is finding the beat." and not runner.downbeats
    ears.listener.state = "silence"  # the Spotify app at volume 0 sends silence (2026-12-27)
    await ears.time.advance(1)
    assert "If the volume in the Spotify app is at 0" in runner.beat_note
    ears.listener.state = "in time"
    await found(ears)
    assert on_bars(await lit_at(ears), 0.77)


async def test_a_listener_that_does_not_answer_leaves_the_scene_alone_and_comes_back(hass: HomeAssistant, ears) -> None:
    ears.listener.fails = TimeoutError()
    set_live_player(hass, ears.time, track(bpm=None), position=0)
    ears.started = ears.time.now()
    await settle(ears, "fallback")
    await ears.time.advance(3)
    (runner,) = ears.manager.runners.values()
    assert "The listener doesn't answer: no reply in time" in runner.beat_note and ears.engine.showing == "picture"
    assert ears.live.status(MA_PLAYER) == {"in_time": False, "line": "The listener doesn't answer: no reply in time", "lead_s": None, "join_error": None}
    ears.listener.fails = None
    await ears.time.advance(5)
    await found(ears)
    assert on_bars(await lit_at(ears), 0.77) and ears.live.status(MA_PLAYER)["in_time"]


async def test_it_is_asked_only_while_the_music_plays(hass: HomeAssistant, ears) -> None:
    await ears.time.advance(5)
    assert ears.listener.asked == 0
    await spotify(hass, ears)
    await ears.time.advance(4)
    asked = ears.listener.asked
    assert asked >= 4 / EVERY_S
    set_live_player(hass, ears.time, track(bpm=None), state="paused", position=5)
    await ears.time.advance(5)
    assert ears.listener.asked <= asked + 1
    set_live_player(hass, ears.time, track(bpm=None), position=5)
    await ears.time.advance(2)
    assert ears.listener.asked > asked + 2


# ---------------------------------------------------------------- the answers
def answer(now: float, told: list[tuple[float, bool]], state: str = "in time") -> dict[str, Any]:
    return {"now": now, "state": state, "beats": [{"at": at, "bar": bar} for at, bar in told], "lead_s": 1.7}


def test_the_quickest_answer_tells_how_the_clocks_differ() -> None:
    one = Player(ADDRESS, None)
    one.take(answer(1000.01, [(1002.0, True)]), 10.0, 10.02)  # 990 s apart
    one.take(answer(1001.4, [(1002.0, True)]), 11.0, 11.8)  # a slow answer, and most of its time went one way
    assert one.beats == [(pytest.approx(12.0), True)]


def test_a_beat_that_is_about_to_come_is_not_moved_and_the_others_are() -> None:
    one = Player(ADDRESS, None)
    one.take(answer(100.0, [(100.6, True), (101.1, False), (101.6, False)]), 0.0, 0.0)
    one.take(answer(100.4, [(100.63, True), (101.13, False), (101.63, False), (102.13, False)]), 0.4, 0.4)
    assert one.beats == [(pytest.approx(t), bar) for t, bar in ((0.6, True), (1.13, False), (1.63, False), (2.13, False))]
    one.take(answer(100.9, [], "not sure of the beat"), 0.9, 0.9)
    assert [round(t, 2) for t, _bar in one.beats] == [0.6, 1.13]  # what was heard, and what the curtain is on its way to


@pytest.mark.parametrize("wrong", [{}, {"now": "x", "state": "in time", "beats": []}, {"now": 1, "state": "in time", "beats": [{}]}, {"now": 1, "state": "in time", "beats": 4}])
async def test_an_answer_that_makes_no_sense_is_an_error(hass: HomeAssistant, ears, wrong: dict[str, Any]) -> None:
    async def ask(address: str) -> dict[str, Any]:
        return wrong

    ears.live.ask = ask
    with pytest.raises(ValueError, match="No answer from the listener at"):
        await ears.live.try_out(ADDRESS)


async def test_it_is_asked_over_http(hass: HomeAssistant, ears, socket_enabled) -> None:
    replies: list[web.Response] = []

    async def state(request: web.Request) -> web.Response:
        return replies.pop(0)

    app = web.Application()
    app.router.add_get("/state", state)
    async with TestServer(app) as server:
        address = f"http://127.0.0.1:{server.port}"
        replies.append(web.json_response(answer(5.0, [(6.0, True)])))
        assert (await ears.live._ask(address))["beats"] == [{"at": 6.0, "bar": True}]
        for wrong, why in ((web.Response(status=404), "HTTP 404"), (web.Response(text="[]"), "not a JSON object"), (web.Response(text="x" * 200_000), "too long")):
            replies.append(wrong)
            with pytest.raises(ValueError, match=why):
                await ears.live._ask(address)


def wav(samples: bytes, rate: int = 1000, channels: int = 1) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as made:
        made.setnchannels(channels)
        made.setsampwidth(2)
        made.setframerate(rate)
        made.writeframes(samples)
    return out.getvalue()


async def test_a_song_is_taken_from_what_it_heard(hass: HomeAssistant, ears, socket_enabled) -> None:
    """Both sides keep their own clock, and the times go through the difference."""
    replies: list[web.Response] = []
    asked: list[dict[str, str]] = []

    async def sound(request: web.Request) -> web.Response:
        asked.append(dict(request.query))
        return replies.pop(0)

    app = web.Application()
    app.router.add_get("/sound", sound)
    async with TestServer(app) as server:
        one = ears.live.players[MA_PLAYER] = Player(f"http://127.0.0.1:{server.port}", None)
        with pytest.raises(ValueError, match="hasn't answered yet"):
            await ears.live.sound(MA_PLAYER, 100.0, 102.0)
        one.take({**answer(5100.0, []), "keeps_s": 0}, 100.0, 100.0)
        with pytest.raises(ValueError, match="doesn't save what it hears"):
            await ears.live.sound(MA_PLAYER, 100.0, 102.0)
        one.take({**answer(5100.0, []), "keeps_s": 1200.0}, 100.0, 100.0)
        replies.append(web.Response(body=wav(b"\1\0\2\0"), headers={"X-Heard-At": "5100.5"}))
        assert await ears.live.sound(MA_PLAYER, 100.0, 102.0) == (b"\1\0\2\0", 1000, pytest.approx(100.5))
        assert asked == [{"from": "5100.0000", "to": "5102.0000"}]
        for wrong, why in (
            (web.Response(status=404, text="0.3 s of the sound got lost"), "0.3 s of the sound got lost"),
            (web.Response(body=wav(b"\0" * 8, channels=2), headers={"X-Heard-At": "5100"}), "not 16-bit mono"),
            (web.Response(body=b"no sound at all", headers={"X-Heard-At": "5100"}), "couldn't provide the song"),
            (web.Response(body=wav(b"")), "doesn't say when"),
        ):
            replies.append(wrong)
            with pytest.raises(ValueError, match=why):
                await ears.live.sound(MA_PLAYER, 100.0, 102.0)


# ---------------------------------------------------------------- the silent speaker
async def test_the_silent_speaker_joins_the_group_when_the_music_starts(hass: HomeAssistant, ears) -> None:
    joined: list[dict[str, Any]] = []

    async def join(call: ServiceCall) -> None:
        joined.append(dict(call.data))

    hass.services.async_register("media_player", "join", join)
    await ears.store.save_settings({"players": {MA_PLAYER: {"listener": {"address": ADDRESS, "speaker": SILENT}}}})
    await spotify(hass, ears)
    assert joined == [{"entity_id": MA_PLAYER, "group_members": [SILENT]}]
    set_live_player(hass, ears.time, track(bpm=None), state="paused", position=5)
    await ears.time.advance(1)
    hass.states.async_set(MA_PLAYER, "playing", {**hass.states.get(MA_PLAYER).attributes, "group_members": [MA_PLAYER, SILENT]})
    await ears.time.advance(1)
    assert len(joined) == 1  # it is in the group already


async def test_a_speaker_that_cannot_join_is_reported_and_the_beats_still_come(hass: HomeAssistant, ears) -> None:
    async def join(call: ServiceCall) -> None:
        raise HomeAssistantError("not available")

    hass.services.async_register("media_player", "join", join)
    await ears.store.save_settings({"players": {MA_PLAYER: {"listener": {"address": ADDRESS, "speaker": SILENT}}}})
    await spotify(hass, ears)
    assert ears.live.status(MA_PLAYER)["join_error"] == f"{SILENT} could not join the group: not available"


# ---------------------------------------------------------------- the settings
def test_the_address_of_a_listener() -> None:
    assert normalize_listener({"address": " 192.0.2.10:8791/ "}) == {"address": ADDRESS, "speaker": None}
    assert normalize_listener({"address": ""}) is None and normalize_listener(None) is None
    for wrong in ("ftp://192.0.2.10", "http://", "http://user:word@192.0.2.10", "http://192.0.2.10/?a=1", "http://192.0.2.10:x", "http://" + "a" * 300):
        with pytest.raises(ValueError, match="like this"):
            normalize_listener({"address": wrong})
    with pytest.raises(ValueError, match="not a media player"):
        normalize_listener({"address": ADDRESS, "speaker": "light.lamp"})
    assert "listener" not in normalize_player_settings({"offset_ms": 200, "listener": None})


async def test_the_page_sets_and_removes_a_listener(hass: HomeAssistant, ears, hass_ws_client) -> None:
    from homeassistant.components import websocket_api
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "websocket_api", {})
    for handler in SYNC_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)

    async def ask(**fields: Any) -> dict[str, Any]:
        await client.send_json_auto_id({"media_player": MA_PLAYER, **fields})
        return await client.receive_json()

    set_it = {"type": "curtain_studio/sync/listener"}
    assert (await ask(**set_it, address=""))["result"] == {"media_player": MA_PLAYER, "listener": None}
    assert ears.store.listeners() == {} and ears.live.status(MA_PLAYER) is None
    reply = await ask(**set_it, address="192.0.2.10:8791", speaker=SILENT)
    assert reply["result"]["listener"] == {"address": ADDRESS, "speaker": SILENT}
    await ask(type="curtain_studio/sync/delay", live=True, delay_ms=1200)  # the other settings of the player stay
    shown = (await ask(type="curtain_studio/sync/state"))["result"]
    assert shown["listener"] == {"address": ADDRESS, "speaker": SILENT} and shown["listening"]["line"] == "Waiting for music." and shown["delay_ms"] == 0

    ears.listener.fails = TimeoutError()
    reply = await ask(**set_it, address=ADDRESS)
    assert not reply["success"] and reply["error"]["message"].startswith(f"No answer from the listener at {ADDRESS}: no reply in time")
    assert not (await ask(**set_it, address=ADDRESS, speaker=MA_PLAYER))["success"]
    assert ears.store.listeners()[MA_PLAYER]["speaker"] == SILENT  # what did not answer was not saved


async def test_the_listener_survives_a_restart(hass: HomeAssistant, ears) -> None:
    again = ShowStore(hass)
    await again.async_load()
    assert again.listeners() == {MA_PLAYER: {"address": ADDRESS, "speaker": None}}


# ---------------------------------------------------------------- the scenes
def test_a_scene_takes_new_beats_in_song_time() -> None:
    for scene in (Prelude({"type": "prelude", "style": "vortex", "rate": 2}), PreludeRGB({"type": "prelude", "style": "vortex", "rate": 2})):
        still = scene.frame(10.0)
        scene.hear([9.95, 10.45], [9.95])
        assert scene.frame(10.0) != still
        scene.hear([], [])
        assert scene.frame(10.0) == still


# --------------------------------------------------- when the sound says where the song is
async def test_the_song_is_shown_where_the_sound_says_it_is(hass: HomeAssistant, ears) -> None:
    """On 2026-12-27, songs that somebody had skipped to or paused were heard up to 1.5 s earlier or later than usual."""
    await spotify(hass, ears)
    (runner,) = ears.manager.runners.values()
    assert runner.player_offset == pytest.approx(USUAL_DELAY_S)  # nobody has measured or set one
    ears.manager.song_began(MA_PLAYER, runner.clock.zero + 3.4)
    assert runner.player_offset == pytest.approx(3.4)
    set_live_player(hass, ears.time, track(bpm=None), position=ears.time.now() - runner.clock.zero + 5)  # the report changes, the sound doesn't
    await hass.async_block_till_done()
    assert runner.lane_time(0.0) == pytest.approx(ears.time.now() - ears.started - 3.4, abs=0.01)


async def test_what_the_owner_set_is_kept_on_top_of_it(hass: HomeAssistant, ears) -> None:
    await ears.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": round(USUAL_DELAY_S * 1000) + 120}}})
    await spotify(hass, ears)
    (runner,) = ears.manager.runners.values()
    ears.manager.song_began(MA_PLAYER, runner.clock.zero + 1.0)
    assert runner.player_offset == pytest.approx(1.12)
    runner.set_player_offset(USUAL_DELAY_S - 0.2, live=True)
    assert runner.player_offset == pytest.approx(0.8)


async def test_a_pause_makes_it_unknown_again(hass: HomeAssistant, ears) -> None:
    await spotify(hass, ears)
    (runner,) = ears.manager.runners.values()
    ears.manager.song_began(MA_PLAYER, runner.clock.zero + 3.4)
    for state in ("paused", "playing"):
        hass.states.async_set(MA_PLAYER, state, hass.states.get(MA_PLAYER).attributes)
        await hass.async_block_till_done()
    assert runner.player_offset == pytest.approx(USUAL_DELAY_S)
