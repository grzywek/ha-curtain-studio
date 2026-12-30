"""Universal choreographies on a song's first play (docs/adr/025).

Order (owner, 2026-12-27): "if I play a playlist of songs only once, I'll never see even the universal choreographies in sync"."""

from __future__ import annotations

import inspect
import struct
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.choreography import FPS, SCENE as KEEP_THE_SCENE
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.live_drawing import AGAIN_S, TRIES, WAITS_S, LiveDrawings, report
from custom_components.curtain_studio.prelude_rgb import PreludeRGB
from custom_components.curtain_studio.sources import LIVE_FADE_S
from custom_components.curtain_studio.ws_choreography import playing

from .ma_fakes import MA_PLAYER, set_live_player, track
from .test_choreography import file, picture_of
from .test_choreography_plays import rig, settle, song_of, stage, wired  # noqa: F401 - rig, stage and wired are fixtures
from .test_listening import ADDRESS, ears, spotify  # noqa: F401 - a fixture
from .test_runner import run_out

PIECES = [{"id": "tide", "name": "Tide", "version": "1", "designer": "", "idea": ""}, {"id": "ember", "name": "Ember", "version": "1", "designer": "", "idea": ""}]


class Painter:
    """Draws picture n for second n / 15 of the song, `early` seconds before it is seen, from `first` on."""

    def __init__(self, time: Any, first: float = 7.0, early: float = 0.25) -> None:
        self.time, self.first, self.early = time, first, early
        self.asked: list[dict[str, Any]] = []
        self.refuses = ""
        self.stops: float | None = None  # the second of the song at which the pictures end
        self.open = 0

    async def __call__(self, address: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        assert address == ADDRESS
        self.asked.append(body)
        if self.refuses:
            raise ValueError(self.refuses)
        self.open += 1
        try:
            skew = 1_798_000_000.0
            begin = max(self.first, self.time.now() + skew - body["zero"] + self.first)
            k = int(begin * FPS) + 1
            while self.stops is None or k / FPS < self.stops:
                due = body["zero"] + k / FPS
                await self.time.sleep(due - skew - self.early - self.time.now())
                record = struct.pack(">d", due) + picture_of(k)
                yield record[:500]
                yield record[500:]
                k += 1
        finally:
            self.open -= 1


@pytest.fixture
async def first(hass: HomeAssistant, ears):  # noqa: F811
    await ears.choreographies.universal_next(PIECES)
    ears.painter = Painter(ears.time)
    ears.live.drawings = ears.drawings = LiveDrawings(hass, ears.manager, ears.choreographies, ears.time, stream=ears.painter)
    listen = ears.live.ask

    async def answer(address: str) -> dict[str, Any]:
        return {**await listen(address), "draws": [{"id": "tide", "name": "Tide"}, {"id": "ember", "name": "Ember"}, {"id": "gone", "name": "Gone"}]}

    ears.live.ask = answer
    await ears.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": 0}}})  # so that times in the song are those of the test
    return ears


def second(stage) -> float | None:  # noqa: F811
    """Which second of the song the picture on the curtain was drawn for; None: it is the scene, or a mixture. The beat light keeps its corner."""
    data = stage.board.rows()
    n = data[-3] * 256 + data[-2]
    return n / FPS if data[600:] == picture_of(n)[600:] else None


@pytest.mark.parametrize("delay_ms", [0, 1400])
async def test_the_drawing_replaces_the_scene_and_fits_the_sound(hass: HomeAssistant, first, delay_ms: int) -> None:
    await first.store.save_settings({"players": {MA_PLAYER: {"live_delay_ms": delay_ms}}})
    await spotify(hass, first)
    (asked,) = first.painter.asked
    assert (asked["title"], asked["artist"], asked["duration"]) == (track()["name"], track()["artists"][0]["name"], float(track()["duration"]))
    assert asked["zero"] - 1_798_000_000.0 - first.started == pytest.approx(delay_ms / 1000, abs=0.02)
    await first.time.run_until(first.started + 6)
    assert second(first) is None and any(first.board.rows()[600:])  # an older choreography waits for the beat, and the scene is there
    await first.time.run_until(first.started + delay_ms / 1000 + 7 + LIVE_FADE_S + 1)
    for _ in range(5):
        await first.time.advance(1.3)
        shown = first.board.times[-1] - first.started + first.engine.ahead - delay_ms / 1000
        assert second(first) == pytest.approx(shown, abs=0.1)


async def test_a_drawing_that_begins_with_the_song_needs_no_scene_before_it(hass: HomeAssistant, first, monkeypatch) -> None:
    """The owner, 2026-12-27: the choreography has to start together with the song."""
    first.painter.first = 0.3
    hass.data.setdefault(DOMAIN, {})["live_beats"] = first.live
    set_live_player(hass, first.time, track(bpm=None), position=5)
    await first.time.advance(20)  # another song played before, so the listener is known
    begun, scenes, frame = first.time.now(), [], PreludeRGB.frame
    monkeypatch.setattr(PreludeRGB, "frame", lambda *args: scenes.append(args) or frame(*args))
    set_live_player(hass, first.time, track(bpm=None, name="The next one"), position=0)
    await first.time.advance(4)
    (now,) = first.manager.runners.values()
    assert first.painter.asked[-1]["title"] == "The next one" and now.live.asked < begun + 0.1  # at once, not with the listener's next answer
    assert scenes == []
    after = [first.board.rows(n) for n, at in enumerate(first.board.times) if at > begun + 1.6]
    assert len(after) > 20 and all(d[600:] == picture_of(d[-3] * 256 + d[-2])[600:] for d in after)


async def test_the_curtain_waits_dark_and_the_scene_comes_if_no_drawing_does(hass: HomeAssistant, first) -> None:
    first.painter.first = 60.0
    await spotify(hass, first)
    lit = lambda: sum(first.board.rows()[600:])  # noqa: E731
    await first.time.run_until(first.started + WAITS_S)
    assert lit() == 0
    await first.time.run_until(first.started + WAITS_S + LIVE_FADE_S + 1)
    assert lit() > 1000


@pytest.mark.parametrize(("setting", "share"), [("own", 0.0), ("cover_light", 0.33), ("cover_strong", 1.0)])
async def test_the_covers_colours_count_as_much_as_the_owner_wants(hass: HomeAssistant, first, setting: str, share: float) -> None:
    await first.store.save_settings({"scene_colours": setting})
    await spotify(hass, first)
    await first.time.advance(1)
    assert first.painter.asked[0]["cover"] == share


async def test_what_the_drawing_says_about_itself_reaches_the_show(hass: HomeAssistant, first) -> None:
    listen, said = first.live.ask, {}

    async def answer(address: str) -> dict[str, Any]:
        return {**await listen(address), "drawings": said}

    first.live.ask = answer
    await spotify(hass, first)
    await first.time.advance(1)
    said[first.painter.asked[0]["tag"]] = {"variant": "four strands", "does": "2 of 4 strands", "events": [[0.0, "Started."]], "heard": {"loud": 0.5}}
    said["another"] = {"variant": "not ours"}
    await first.time.advance(1)
    (now,) = first.manager.runners.values()
    assert now.live.report["variant"] == "four strands" and now.live.report["heard"] == {"loud": 0.5}


async def test_the_page_playing_shows_the_drawing_that_runs(hass: HomeAssistant, first) -> None:
    from custom_components.curtain_studio.ws_choreography import ws_playing

    listen, said = first.live.ask, {}

    async def answer(address: str) -> dict[str, Any]:
        return {**await listen(address), "drawings": said}

    first.live.ask = answer
    hass.data.setdefault(DOMAIN, {}).update(auto_shows=first.auto, show_manager=first.manager, live_beats=first.live, shows=first.store)

    async def page() -> dict[str, Any]:
        return await inspect.unwrap(ws_playing)(hass, None, {"media_player": MA_PLAYER})  # the clock is a fake one, so a real client would wait for ever

    await spotify(hass, first)
    now = await page()
    assert now["story"] is None and "is being drawn" in now["playing"]["reason"] and now["listener"]["in_time"]
    said[first.painter.asked[0]["tag"]] = {"variant": "four strands", "events": [[0.0, "Started."]], "heard": {"loud": 0.5}}
    await first.time.run_until(first.started + 9)
    now = await page()
    assert now["story"]["from"] == "live" and now["story"]["variant"] == "four strands" and now["at"] == pytest.approx(9, abs=0.3)
    assert now["playing"]["reason"].startswith("Picked automatically from the 2 default")


def test_only_what_has_the_right_form_gets_out_of_a_report() -> None:
    assert report("text") is None and report(None) is None
    odd = report({"variant": 7, "palette": ["#aabbcc", "red", 3], "events": [[1, "x" * 900], ["a", "b"], [2]], "heard": {"loud": "much", "bass": 7, "other": 1}, "tempo": float("nan"), "sets": []})
    assert odd["palette"] == ["#aabbcc"] and [len(w) for _, w in odd["events"]] == [300] and odd["heard"] == {"bass": 1.0} and odd["tempo"] is None


async def test_the_change_is_a_fade(hass: HomeAssistant, first) -> None:
    await spotify(hass, first)
    await first.time.run_until(first.started + 7 + LIVE_FADE_S / 2)
    assert second(first) is None and first.board.rows()[602::3].count(0) < 10  # some of the drawing's light is everywhere


async def test_when_the_pictures_end_the_curtain_waits_for_the_next_try(hass: HomeAssistant, first) -> None:
    """The owner on 2026-12-30: the default choreographies "should replace the fallback ones too"."""
    first.painter.stops = 12.0
    await spotify(hass, first)
    await first.time.run_until(first.started + 11.5)
    assert second(first) == pytest.approx(11.5, abs=0.2)
    await first.time.run_until(first.started + 12 + LIVE_FADE_S + 0.5)
    assert not any(first.board.rows()[600:]), "dark, and no scene"
    first.painter.stops, first.painter.first = None, 0.3
    await first.time.run_until(first.started + 12 + AGAIN_S + 4)
    assert len(first.painter.asked) == 2 and second(first) == pytest.approx(first.board.times[-1] - first.started + first.engine.ahead, abs=0.1)


async def test_the_scene_comes_when_three_tries_in_a_row_have_failed(hass: HomeAssistant, first) -> None:
    """So the curtain is not dark for a whole song when the listener's computer has a problem."""
    first.painter.stops = 12.0
    await spotify(hass, first)
    await first.time.run_until(first.started + 11.5)
    first.painter.refuses = "no sound of this song has come"
    await first.time.run_until(first.started + 12 + 2 * AGAIN_S - 0.5)
    assert len(first.painter.asked) == 2 and not any(first.board.rows()[600:])
    await first.time.run_until(first.started + 12 + 2 * AGAIN_S + LIVE_FADE_S + 3)
    assert len(first.painter.asked) == TRIES and any(first.board.rows()[600:]) and second(first) is None
    assert (await settle(first, "fallback")) and first.board.times[-1] > first.started + 18  # and it moves
    await first.time.advance(30)
    assert len(first.painter.asked) == TRIES


async def test_the_owners_choice_and_switches_count(hass: HomeAssistant, first) -> None:
    await spotify(hass, first)
    store, song = first.choreographies, song_of(track(bpm=None))
    automatic = first.painter.asked[0]["id"]
    other = "ember" if automatic == "tide" else "tide"
    key = "0123456789abcdef"
    await store.pick(key, other, song)
    await first.time.advance(1)
    assert first.painter.asked[-1]["id"] == other and first.painter.open == 1
    await store.pick(key, KEEP_THE_SCENE)
    await first.time.advance(1)
    assert first.painter.open == 0 and MA_PLAYER not in first.drawings.now
    await store.pick(key, None)
    await first.time.advance(1)
    assert first.painter.open == 1
    asked = len(first.painter.asked)
    await store.universal_switch("tide", False)
    await store.universal_switch("ember", False)
    await first.time.advance(1)
    assert first.painter.open == 0 and len(first.painter.asked) == asked


async def test_a_song_that_has_a_choreography_is_not_drawn(hass: HomeAssistant, first) -> None:
    await first.choreographies.store(file(song_of(track())))
    set_live_player(hass, first.time, track(), position=0)
    await settle(first, "choreography")
    await first.time.advance(5)
    assert first.painter.asked == []


async def test_a_choreography_that_arrives_takes_over(hass: HomeAssistant, first) -> None:
    await spotify(hass, first)
    await first.time.advance(1)
    await first.choreographies.store(file(song_of(track())))
    await settle(first, "choreography")
    await first.time.advance(2)
    assert first.painter.open == 0


async def test_after_a_jump_it_starts_again_there(hass: HomeAssistant, first) -> None:
    await spotify(hass, first)
    await first.time.advance(2)
    set_live_player(hass, first.time, track(bpm=None), position=60)
    jumped = first.time.now()
    await first.time.advance(1)
    assert len(first.painter.asked) == 2 and first.painter.open == 1
    assert first.painter.asked[1]["zero"] - 1_798_000_000.0 == pytest.approx(jumped - 60, abs=0.1)
    await first.time.advance(1)
    set_live_player(hass, first.time, track(bpm=None), position=61)  # Music Assistant gives whole seconds: this is the same place
    await first.time.advance(1)
    assert len(first.painter.asked) == 2


async def test_a_refusal_is_tried_a_few_times(hass: HomeAssistant, first) -> None:
    first.painter.refuses = "Tide stopped: no idea"
    await spotify(hass, first)
    await first.time.advance(AGAIN_S * (TRIES + 3))
    assert len(first.painter.asked) == TRIES and first.drawings.now[MA_PLAYER].note == "Tide stopped: no idea"


async def test_when_the_player_stops_the_drawing_does_too(hass: HomeAssistant, first) -> None:
    await spotify(hass, first)
    await first.time.advance(1)
    hass.states.async_set(MA_PLAYER, "idle", {})
    await first.time.advance(1)
    assert first.painter.open == 0 and first.drawings.now == {}


async def test_the_page_says_what_plays_and_what_can_be_chosen(hass: HomeAssistant, first) -> None:
    hass.data[DOMAIN].update(auto_shows=first.auto, show_manager=first.manager)
    await spotify(hass, first)
    now = playing(hass, MA_PLAYER)
    assert now["now"] is None and set(now["unavailable"]) == {"own"}  # none of the two needs an analysis
    await first.time.run_until(first.started + 9)
    now = playing(hass, MA_PLAYER)
    name = {"tide": "Tide", "ember": "Ember"}[first.painter.asked[0]["id"]]
    assert now["now"] == first.painter.asked[0]["id"] and now["line"] == f"Playing the universal choreography “{name}”, drawn while you listen."


async def test_without_a_listener_that_draws_everything_stays(hass: HomeAssistant, first) -> None:
    first.live.ask = first.listener
    await spotify(hass, first)
    await first.time.advance(3)
    assert first.painter.asked == []


async def test_the_request_over_http(hass: HomeAssistant, first, socket_enabled) -> None:
    async def pictures(request: web.Request) -> web.StreamResponse:
        body = await request.json()
        if body["id"] != "tide":
            return web.Response(status=404, text="there is no universal choreography")
        reply = web.StreamResponse()
        await reply.prepare(request)
        for k in range(3):
            await reply.write(struct.pack(">d", float(k)) + picture_of(k))
        return reply

    app = web.Application()
    app.router.add_post("/pictures", pictures)
    async with TestServer(app) as server:
        address = str(server.make_url("")).rstrip("/")
        drawings = LiveDrawings(hass, first.manager, first.choreographies)
        got = b"".join([part async for part in drawings.stream(address, {"id": "tide"})])
        assert len(got) == 3 * 1208 and got[8:1208] == picture_of(0)
        with pytest.raises(ValueError, match="there is no universal choreography"):
            [part async for part in drawings.stream(address, {"id": "x"})]


async def test_a_draft_takes_over_without_a_gap(hass: HomeAssistant, first) -> None:
    """Music Assistant's beats can arrive while the drawing plays: another show starts then, with the same scene."""
    await spotify(hass, first)
    await first.time.run_until(first.started + 10)
    (runner,) = first.manager.runners.values()
    begun = first.time.now()
    await run_out(first.time, first.manager.start({**runner.show, "origin": {"kind": "rules", "label": "", "notes": []}}, MA_PLAYER, start="follow", trigger="auto"))
    await first.time.advance(1.5)
    (after,) = first.manager.runners.values()
    assert after is not runner and first.painter.open == 1
    seen = [n for n, at in enumerate(first.board.times) if at > begun]
    assert len(seen) > 12
    for n in seen:
        data = first.board.rows(n)
        assert data[600:] == picture_of(data[-3] * 256 + data[-2])[600:]


async def test_a_saved_show_keeps_its_scene(hass: HomeAssistant, first) -> None:
    await spotify(hass, first)
    await first.time.run_until(first.started + 10)
    (runner,) = first.manager.runners.values()
    await run_out(first.time, first.manager.start({**runner.show, "origin": {"kind": "manual", "label": "", "notes": []}}, MA_PLAYER, start="follow", trigger="auto"))
    await first.time.advance(2)
    assert first.painter.open == 0 and second(first) is None
