"""The beat light (docs/adr/015): one white LED on the first beat of every bar, to compare light and sound."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.const import DOMAIN, OFF, WHITE
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.prelude_rgb import PreludeRGB
from custom_components.curtain_studio.runner import BEAT_LIGHT_S
from custom_components.curtain_studio.view import CurtainView, corner, to_curtain
from custom_components.curtain_studio.wire import BEAT_LIGHT, PICTURE_S, load, strands

from .conftest import HOME
from .fakes import PLAYER, SONG, FakeLink, FakeScenes, picture, set_player
from .test_fades import RED, distance, run_out
from .test_wired_player import rig as wired  # noqa: F401 - a fixture
from .wire_fakes import BOARD

SCENE = {"type": "prelude", "style": "vortex"}
BARS = [2.0 * k + 0.5 for k in range(29)]  # 120 BPM, and the first bar starts half a second into the song


@pytest.fixture
def rig(wired):  # noqa: F811 - the fixture by a shorter name
    return wired


async def play(hass: HomeAssistant, rig, *cues: tuple[float, dict], light: bool = True, fixture: str = BOARD, **analysis: Any) -> float:
    FakeScenes(hass)
    await rig.store.save_settings({"beat_light": light})
    lane = {"name": "Home", "fixtures": [fixture], "cues": [{"t": t, "look": look} for t, look in cues]}
    show = await rig.store.save_show(
        {"name": "Test show", "song": dict(SONG), "analysis": {"duration": 60, "bars": BARS, **analysis}, "lanes": [lane]}
    )
    set_player(hass, rig.time, position=0.0)
    start = rig.time.now()
    await run_out(rig.time, rig.manager.play(show["id"], PLAYER, start="follow"))
    rig.runner = next(iter(rig.manager.runners.values()))
    return start


def lit(rig, number: int, led: int = 0) -> bool:
    return rig.board.rows(number)[led * 3 : led * 3 + 3] == BEAT_LIGHT


def switches(rig, start: float, led: int = 0) -> tuple[list[float], list[float]]:
    """When the LED went on and off on the curtain, in song time: when the whole picture had arrived there."""
    on, off, was = [], [], False
    for k, at in enumerate(rig.board.times):
        now = lit(rig, k, led)
        if now != was:
            (on if now else off).append(at + rig.link.seconds(rig.board.rows(k)) - start)
        was = now
    return on, off


# ------------------------------------------------------------------ on the beat
@pytest.mark.parametrize("look", [picture(0), SCENE, {"type": "effect", "effect": "fire"}], ids=["still", "scene", "effect"])
async def test_it_lights_on_the_first_beat_of_every_bar(hass: HomeAssistant, rig, look: dict) -> None:
    start = await play(hass, rig, (0, look))
    await rig.time.run_until(start + 13)
    on, off = switches(rig, start)
    # A scene's pictures leave slot by slot, and the nearest one carries the light.
    assert on == pytest.approx([b for b in BARS if b < 13], abs=0.012 + (PICTURE_S / 2 if look is SCENE else 0))
    assert [b - a for a, b in zip(on, off, strict=True)] == pytest.approx([BEAT_LIGHT_S] * len(on), abs=0.012)
    assert BEAT_LIGHT_S == pytest.approx(2 * PICTURE_S)
    gaps = [b - a for a, b in zip(rig.board.times, rig.board.times[1:], strict=False)]
    assert min(gaps) >= PICTURE_S - 1e-9 and rig.runner.late == []
    if look is SCENE:
        later = [b - a for a, b in zip(rig.board.times, rig.board.times[1:], strict=False) if a > start + 0.5]
        assert max(later) <= PICTURE_S + 0.005
    # Between the beats the LED is dark, whatever the picture has there.
    assert all(rig.board.rows(k)[:3] in (bytes(3), BEAT_LIGHT) for k, at in enumerate(rig.board.times) if at > start + 0.1)


async def test_the_light_leaves_no_gap_in_a_moving_picture(hass: HomeAssistant, rig, monkeypatch) -> None:
    """2026-12-28: the curtain's pictures a second fell from 14 to 7 once in every bar. A bar rarely has a whole number of slots, and the picture before
    each first beat was left out so that the light came at exactly the beat."""
    bars = [round(0.3 + k * 1.7, 3) for k in range(20)]  # 25.5 slots
    monkeypatch.setattr("tests.test_beat_light.BARS", bars)
    start = await play(hass, rig, (0, SCENE))
    rig.runner.set_bars(bars)
    await rig.time.run_until(start + 20)
    gaps = [b - a for a, b in zip(rig.board.times, rig.board.times[1:], strict=False) if a > start + 1]
    assert max(gaps) <= PICTURE_S + 0.005 and min(gaps) >= PICTURE_S - 1e-9
    on, _off = switches(rig, start)
    wanted = [b for b in bars if 1 < b < 19.5]
    assert [t for t in on if 1 < t < 19.8] == pytest.approx(wanted, abs=PICTURE_S / 2 + 0.012)


async def test_it_uses_the_delays_of_the_speaker_and_the_curtain(hass: HomeAssistant, rig) -> None:
    await rig.store.save_settings({"players": {PLAYER: {"offset_ms": 200}}, "fixtures": {BOARD: {"offset_ms": 50}}})
    start = await play(hass, rig, (0, picture(0)))
    await rig.time.run_until(start + 7)
    on, _off = switches(rig, start)
    # As the cues: the sound comes 0.2 s after the player's position, and this curtain answers 0.05 s late.
    assert on == pytest.approx([b + 0.2 - 0.05 for b in BARS if b < 6.8], abs=0.012)


async def test_the_link_sends_nothing_of_its_own_just_before_the_beat(hass: HomeAssistant, rig) -> None:
    """It sends a still picture again once a second. Right before a beat, that would hold up the picture with the light."""
    await run_out(rig.time, rig.link.show(RED))
    beat = rig.board.times[0] + 1.03
    rig.link.keep_free(beat)
    await rig.time.run_until(beat)
    assert len(rig.board.packets) == 1
    rig.link.set_beat_light(0, True)
    await run_out(rig.time, rig.link.refresh())
    assert rig.board.times[1] == pytest.approx(beat, abs=0.003) and lit(rig, 1)


async def test_the_scene_goes_on_as_if_the_light_were_not_there(hass: HomeAssistant, rig) -> None:
    start = await play(hass, rig, (0, SCENE))
    await rig.time.run_until(start + 9)
    alone = PreludeRGB(SCENE, rig.engine.board())
    ahead = [k for k, at in enumerate(rig.board.times) if at > start + 1.5]
    for k in ahead:
        got = rig.board.rows(k)
        want = alone.frame(rig.board.times[k] + rig.link.seconds(rig.board.rows(k - 1)) - start)
        assert distance(got[60:], want[60:]) < 1.5 or lit(rig, k)
    # About as many pictures as without it: 15 a second, less a few that waited for the beat.
    assert len(ahead) >= 0.9 * 7.5 / PICTURE_S


async def test_cues_keep_their_moments(hass: HomeAssistant, rig) -> None:
    """A look that changes on the bar, just before and just after it."""
    cues = ((0, picture(0)), (4.5, picture(60)), (8.46, picture(120)), (10.54, picture(0)))
    start = await play(hass, rig, *cues)
    await rig.time.run_until(start + 14)
    assert rig.runner.late == []
    on, _off = switches(rig, start)
    assert on == pytest.approx([b for b in BARS if b < 14], abs=PICTURE_S)
    for t, color in ((4.5, 1), (8.46, 2), (10.54, 0)):
        led = 3 * 210 + color
        first = next(at for k, at in enumerate(rig.board.times) if at > start + t - 0.2 and rig.board.rows(k)[led])
        assert first - start == pytest.approx(t, abs=PICTURE_S + 0.03)


async def test_the_picture_stays_within_the_limit(hass: HomeAssistant, rig) -> None:
    """A light on top of a picture at the limit would make the board dim everything, which looks like a pulse."""
    full = bytes(3) + bytes((255, 85, 0)) + bytes((170, 0, 0)) * 398
    limit = 102_000 / rig.link.led_boost
    assert load(strands(full, "right"), 1) == limit and sum(BEAT_LIGHT) == 170
    await run_out(rig.time, rig.link.show(full))
    rig.link.set_beat_light(0, True)
    await run_out(rig.time, rig.link.refresh())
    assert rig.board.rows()[:3] != bytes(3) and limit * 0.98 < load(strands(rig.board.rows(), "right"), 1) <= limit


# ------------------------------------------------------------------ where
@pytest.mark.parametrize("mirror", [False, True])
def test_it_is_in_the_corner_the_audience_sees(mirror: bool) -> None:
    view = CurtainView(x=3, y=2, width=12, height=10, mirror=mirror)
    drawn = [WHITE, *[OFF] * 119]
    placed, _movement = to_curtain(drawn, "still", view, size=(12, 10))
    assert [i for i, v in enumerate(placed) if v == WHITE] == [corner(view)]


async def test_a_mirrored_curtain_has_it_on_the_other_side(hass: HomeAssistant, rig) -> None:
    rig.engine.view = CurtainView(mirror=True)
    start = await play(hass, rig, (0, picture(0)))
    await rig.time.run_until(start + 3)
    on, _off = switches(rig, start, led=19)
    assert len(on) == 2 and switches(rig, start, led=0)[0] == []


# ------------------------------------------------------------------ when it is not there
async def test_it_is_off_by_default_and_without_known_beats(hass: HomeAssistant, rig) -> None:
    assert rig.store.settings().get("beat_light", False) is False
    start = await play(hass, rig, (0, picture(0)), light=False)
    await rig.time.run_until(start + 5)
    assert {rig.board.rows(k) for k in range(len(rig.board.packets))} == {RED}
    start = await play(hass, rig, (0, picture(0)), bars=[])
    before = len(rig.board.packets)
    await rig.time.run_until(start + 5)
    assert all(rig.board.rows(k)[:3] == RED[:3] for k in range(before + 20, len(rig.board.packets)))


async def test_the_setting_takes_effect_at_once_and_the_show_goes_on(hass: HomeAssistant, rig) -> None:
    start = await play(hass, rig, (0, SCENE), light=False)
    await rig.time.run_until(start + 5)
    assert switches(rig, start)[0] == []
    await run_out(rig.time, rig.store.save_settings({"beat_light": True}))
    await rig.time.run_until(start + 9)
    on, _off = switches(rig, start)
    assert on == pytest.approx([6.5, 8.5], abs=0.012)
    # Off again while it is lit, on a picture that would not change by itself.
    assert list(rig.manager.runners.values()) == [rig.runner]
    await rig.time.run_until(start + 10.56)
    assert lit(rig, -1)
    await run_out(rig.time, rig.store.save_settings({"beat_light": False}))
    await rig.time.advance(PICTURE_S)
    assert not lit(rig, -1)
    await rig.time.run_until(start + 15)
    assert len(switches(rig, start)[0]) == 3


async def test_switching_it_off_gives_a_still_picture_its_led_back(hass: HomeAssistant, rig) -> None:
    start = await play(hass, rig, (0, picture(0)))
    await rig.time.run_until(start + 3)
    assert rig.board.rows()[:3] == bytes(3)
    await run_out(rig.time, rig.store.save_settings({"beat_light": False}))
    await rig.time.advance(PICTURE_S)
    assert rig.board.rows() == RED


async def test_after_a_jump_it_lights_on_the_beats_there(hass: HomeAssistant, rig) -> None:
    start = await play(hass, rig, (0, SCENE))
    await rig.time.run_until(start + 4.55)  # lit now
    assert lit(rig, -1)
    set_player(hass, rig.time, position=31.7)
    jumped = rig.time.now() - 31.7
    before = len(rig.board.times)
    await rig.time.advance(0.2)
    assert not lit(rig, -1)  # that bar is somewhere else
    await rig.time.run_until(jumped + 37)
    on = [at + rig.link.seconds(rig.board.rows(k)) - jumped for k, at in enumerate(rig.board.times)
          if k >= before and lit(rig, k) and not lit(rig, k - 1)]
    assert on == pytest.approx([32.5, 34.5, 36.5], abs=PICTURE_S / 2 + 0.012)
    # And back while it is lit, over beats it has lit for before.
    await rig.time.run_until(jumped + 38.55)
    assert lit(rig, -1)
    set_player(hass, rig.time, position=2.0)
    jumped = rig.time.now() - 2.0
    await rig.time.advance(0.2)
    assert not lit(rig, -1)
    before = len(rig.board.times)
    await rig.time.run_until(jumped + 5)
    on = [at + rig.link.seconds(rig.board.rows(k)) - jumped for k, at in enumerate(rig.board.times)
          if k >= before and lit(rig, k) and not lit(rig, k - 1)]
    assert on == pytest.approx([2.5, 4.5], abs=0.012)


async def test_a_pause_leaves_it_dark(hass: HomeAssistant, rig) -> None:
    start = await play(hass, rig, (0, picture(0)))
    await rig.time.run_until(start + 4.55)
    assert lit(rig, -1)
    set_player(hass, rig.time, "paused", position=4.55)
    await rig.time.advance(0.3)
    assert not lit(rig, -1)
    await rig.time.advance(10)
    assert not any(lit(rig, k) for k, at in enumerate(rig.board.times) if at > start + 5)


async def test_the_picture_has_its_led_back_after_the_show(hass: HomeAssistant, rig) -> None:
    start = await play(hass, rig, (0, picture(0)))
    await rig.time.run_until(start + 4.55)
    await run_out(rig.time, rig.manager.stop(player=PLAYER))
    await rig.time.advance(1.5)
    assert rig.board.rows() == RED


async def test_the_page_shows_the_same_dot(hass: HomeAssistant, rig) -> None:
    """The stage of the panel draws the engine's snapshot; the light is in it while it is lit on the curtain."""
    start = await play(hass, rig, (0, picture(0)))
    await rig.time.run_until(start + 4.55)
    assert rig.engine.snapshot()["frame"][0] == WHITE
    await rig.time.run_until(start + 4.8)
    assert rig.engine.snapshot()["frame"][0] == OFF
    assert rig.engine.snapshot()["frame"][1] == 0


# ------------------------------------------------------------------ on Bluetooth
@pytest.fixture
async def home(hass: HomeAssistant, rig):
    link = FakeLink(rig.time, HOME)
    engine = CurtainEngine(hass, link, "Home")
    engine.time, engine.profile = rig.time, "max"
    hass.data[DOMAIN]["engines"][HOME] = engine
    yield engine
    await run_out(rig.time, engine.stop())


async def test_on_bluetooth_only_that_led_changes_in_a_still_picture(hass: HomeAssistant, rig, home) -> None:
    seen: list[tuple[float, list[int]]] = []
    home._listeners.add(lambda: seen.append((rig.time.now() - start, list(home.last_frame))))
    start = 0.0
    start = await play(hass, rig, (0, picture(0)), fixture=HOME)
    await rig.time.run_until(start + 7)
    on = [at for (at, f), (_at, g) in zip(seen[1:], seen, strict=False) if f[0] == WHITE != g[0]]
    assert on == pytest.approx([2.5, 4.5, 6.5], abs=0.1) or on == pytest.approx([0.5, 2.5, 4.5, 6.5], abs=0.1)
    assert all(f[1:] == [0] * 399 for at, f in seen if 1.5 < at < 100)
    uploads = [u for u in home.link.uploads() if u["start"] > start + 1.5]
    assert uploads and all(u["messages"] == 1 for u in uploads)
    # Without the light the picture has its own LED again.
    await run_out(rig.time, rig.store.save_settings({"beat_light": False}))
    await rig.time.advance(1)
    assert home.last_frame == [0] * 400


async def test_on_bluetooth_a_moving_scene_comes_before_the_light(hass: HomeAssistant, rig, home) -> None:
    """On and off do not fit between two of its pictures, so the light stays dark and the scene moves on."""
    start = await play(hass, rig, (0, SCENE), fixture=HOME)
    seen: list[int] = []
    home._listeners.add(lambda: seen.append(home.last_frame[0]))
    await rig.time.run_until(start + 6)
    assert len(seen) > 15 and set(seen) == {OFF}
