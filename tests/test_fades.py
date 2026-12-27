"""Soft changes (docs/adr/015): fades by wire, what must not fade, and what moves on between two songs."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.prelude import Prelude
from custom_components.curtain_studio.prelude_rgb import PreludeRGB
from custom_components.curtain_studio.protocol import PIXELS_PER_MESSAGE
from custom_components.curtain_studio.runner import BETWEEN_S, LOOK_FADE_S
from custom_components.curtain_studio.wire import PICTURE_S, REPEAT_S, blended, dimmed
from custom_components.curtain_studio.wired_player import START_FADE_S

from .conftest import HOME
from .fakes import PLAYER, SONG, FakeLink, FakeTime, frame_of, picture, set_player
from .test_wired_player import play_show, rig as wired  # noqa: F401 - a fixture
from .wire_fakes import BOARD

RED, GREEN, BLUE = (bytes(c) * 400 for c in ((170, 0, 0), (0, 170, 0), (0, 0, 170)))
SCENE = {"type": "prelude", "style": "vortex"}
OTHER = {"type": "prelude", "style": "resonance"}


@pytest.fixture
def rig(wired):  # noqa: F811 - the fixture by a shorter name
    return wired


def lane(*cues: tuple[float, dict]) -> dict:
    return {"name": "Home", "fixtures": [BOARD], "cues": [{"t": t, "look": look} for t, look in cues]}


async def run_out(time: FakeTime, coro: Any) -> Any:
    """Await `coro` in small steps of virtual time, so little of it passes after the end."""
    task = asyncio.ensure_future(coro)
    await time.settle()
    while not task.done():
        await time.advance(0.002)
    return task.result()


def distance(a: Sequence[int], b: Sequence[int]) -> float:
    """How far apart two pictures are, as a mean over all LEDs and colours."""
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / 1200


# ------------------------------------------------------------------ the link
def test_a_blend_mixes_light_and_is_exact_at_both_ends() -> None:
    assert blended(RED, GREEN, 0) == RED and blended(RED, GREEN, 1) == GREEN and blended(RED, GREEN, 7) == GREEN
    assert blended(RED, GREEN, 0.5)[:3] == bytes((85, 85, 0))
    assert blended(RED, GREEN, 0.25)[:3] == bytes((143, 26, 0))  # 5/32 of the way: slow at the ends
    assert blended(RED, RED, 0.3) == RED  # what is the same in both stays
    # Between two pictures at the limit there is no moment above it.
    assert all(sum(blended(RED, GREEN, k / 50)) <= sum(RED) for k in range(51))


async def test_a_still_picture_fades_in_from_what_the_curtain_shows(rig) -> None:
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2))
    begun = rig.board.times[1]
    assert rig.board.rows(1) == RED  # no step at its start
    await rig.time.run_until(begun + 5)
    during = [k for k, at in enumerate(rig.board.times) if begun <= at < begun + 1.2 - 1e-6]
    assert len(during) == 18  # 15 a second
    for k in during:
        assert rig.board.rows(k) == blended(RED, GREEN, (rig.board.times[k] - begun) / 1.2)
    after = [k for k, at in enumerate(rig.board.times) if at >= begun + 1.2 - 1e-6]
    assert all(rig.board.rows(k) == GREEN for k in after) and len(after) <= 5  # once a second again


async def test_a_fade_goes_on_through_the_pictures_that_follow(rig) -> None:
    """A scene that starts sends 15 pictures a second. Each is mixed with the last picture of the old look."""
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    begun = None
    for k in range(24):
        await run_out(rig.time, rig.link.show(GREEN if k % 2 else BLUE, fade=1.2 if k == 0 else None, next_in=PICTURE_S))
        begun = begun or rig.board.times[-1]
        share = (rig.board.times[-1] - begun) / 1.2
        assert rig.board.rows() == blended(RED, GREEN if k % 2 else BLUE, share)
    gaps = [b - a for a, b in zip(rig.board.times[1:], rig.board.times[2:], strict=False)]
    assert len(rig.board.packets) == 25 and min(gaps) >= PICTURE_S - 1e-9  # the link put none of its own in between


async def test_a_slow_effect_fades_smoothly_too(rig) -> None:
    """An effect steps four times a second. The link draws the fade in between."""
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2, next_in=0.25))
    begun = rig.board.times[1]
    await rig.time.run_until(begun + 0.25)
    asked = rig.time.now()
    await run_out(rig.time, rig.link.show(BLUE, next_in=0.25))
    # The picture of the effect left on time, and the ones before it were part of the fade.
    sent = [at - begun for at in rig.board.times[1:]]
    assert sent[:3] == pytest.approx([0, PICTURE_S, 2 * PICTURE_S], abs=0.01) and rig.board.times[-1] == pytest.approx(asked, abs=0.03)


async def test_a_cut_ends_a_fade(rig) -> None:
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2))
    await rig.time.advance(0.4)
    await run_out(rig.time, rig.link.show(BLUE, fade=0))
    assert rig.board.rows() == BLUE
    await rig.time.advance(1)
    assert rig.board.rows() == BLUE


async def test_nothing_fades_from_a_curtain_that_was_dark_or_unknown(hass: HomeAssistant, rig) -> None:
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2))
    assert rig.board.rows() == GREEN
    await run_out(rig.time, rig.link.set_power(False))
    await rig.time.advance(1)
    await run_out(rig.time, rig.link.show(RED, fade=1.2))
    assert rig.board.rows() == RED


async def test_another_brightness_during_a_fade_does_not_jump(rig) -> None:
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2))
    await rig.time.advance(0.6)
    before = len(rig.board.packets)
    await run_out(rig.time, rig.link.dim(20))
    await rig.time.advance(3)
    shown = [rig.board.rows(k)[:3] for k in range(before - 1, len(rig.board.packets))]
    steps = [max(abs(a - b) for a, b in zip(x, y, strict=True)) for x, y in zip(shown, shown[1:], strict=False)]
    assert max(steps) <= 20  # a cut would take the green from about 90 to 18 at once
    assert rig.board.rows() == dimmed(GREEN, 20)


async def test_a_fade_starts_from_the_fade_that_is_under_way(rig) -> None:
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2))
    await rig.time.advance(0.6)
    before = rig.board.rows()
    assert before not in (RED, GREEN)
    await run_out(rig.time, rig.link.show(BLUE, fade=1.2))
    assert rig.board.rows() == before


async def test_a_board_restart_ends_a_fade(rig) -> None:
    """The board starts dark. The picture comes back as it is, without half of an old one in it."""
    await run_out(rig.time, rig.link.show(RED))
    await rig.time.advance(0.5)
    await run_out(rig.time, rig.link.show(GREEN, fade=1.2))
    await rig.time.advance(0.3)
    rig.board.report("unavailable")
    await rig.time.advance(0.1)
    before = len(rig.board.packets)
    rig.board.report("off")
    await rig.time.advance(5)
    assert len(rig.board.packets) > before and all(rig.board.rows(k) == GREEN for k in range(before, len(rig.board.packets)))


# ------------------------------------------------------------------ what a person starts
@pytest.mark.parametrize(
    "action",
    [
        {"type": "effect", "effect": "fire"},
        {"type": "animation", "frames": [frame_of(60), frame_of(120)], "durations": [300, 300]},
        SCENE,
    ],
    ids=lambda a: a["type"],
)
async def test_what_moves_fades_in(hass: HomeAssistant, rig, action: dict) -> None:
    await rig.engine.play(picture(0))
    await rig.time.advance(2)
    assert rig.board.rows() == RED
    before = len(rig.board.packets)
    await rig.engine.play(action)
    await rig.time.advance(0.6)
    assert rig.board.rows(before) == RED
    halfway = rig.board.rows()
    assert halfway != RED and any(0 < v < 170 for v in halfway[::3])  # some of the red is still there
    begun = rig.board.times[before]
    await rig.time.run_until(begun + START_FADE_S + 1.5)
    await rig.engine.stop()


async def test_pictures_texts_and_off_take_effect_at_once(hass: HomeAssistant, rig) -> None:
    await rig.engine.play({"type": "effect", "effect": "fire"})
    await rig.time.advance(3)
    before = len(rig.board.packets)
    await rig.engine.play(picture(60))
    await rig.time.advance(0.2)
    assert rig.board.rows(before) == GREEN
    before = len(rig.board.packets)
    await rig.engine.play({"type": "text", "text": "HI", "mode": "static", "color": "#0000ff"})
    await rig.time.advance(0.3)
    assert GREEN[:3] not in {rig.board.rows(before)[i : i + 3] for i in range(0, 1200, 3)}
    await run_out(rig.time, rig.engine.turn_off())
    assert hass.states.get(rig.board.entity_id).state == "off"
    sent = len(rig.board.packets)
    await rig.time.advance(3)
    assert len(rig.board.packets) == sent


@pytest.mark.parametrize(
    ("action", "fade"),
    [
        ({"type": "text", "text": "A long line of text", "mode": "scroll", "loops": 0}, 0),
        ({"type": "clock"}, 0),
        (picture(60), 0),
        ({"type": "effect", "effect": "fire"}, START_FADE_S),
    ],
    ids=["scrolling text", "clock", "picture", "effect"],
)
async def test_only_what_is_made_to_move_asks_for_a_fade(hass: HomeAssistant, rig, action: dict, fade: float) -> None:
    source = rig.engine.source(action)
    assert (await source.__anext__()).fade == fade
    await source.aclose()


# ------------------------------------------------------------------ in a show
async def test_the_next_look_of_a_show_starts_to_fade_on_its_moment(hass: HomeAssistant, rig) -> None:
    """0.65 s, as the owner approved it on 2026-12-25, and the curtain gets the first changed picture on the cue."""
    start = await play_show(hass, rig, lane((0, picture(0)), (10, picture(60))))
    await rig.time.run_until(start + 9.99)
    assert rig.board.rows() == RED
    await rig.time.run_until(start + 12)
    green = [(at - start, rig.board.rows(k)[1]) for k, at in enumerate(rig.board.times) if at - start > 9.8]
    first = next(at for at, light in green if light)
    done = next(at for at, light in green if light == 170)
    assert 10 - 0.02 < first < 10 + PICTURE_S + 0.02
    assert done == pytest.approx(10 + LOOK_FADE_S, abs=PICTURE_S + 0.02) and LOOK_FADE_S == 0.65
    assert rig.runner.late == []


async def test_a_show_fades_in_over_the_longer_time(hass: HomeAssistant, rig) -> None:
    await rig.engine.play(picture(0))
    await rig.time.advance(2)
    before = len(rig.board.packets)
    start = await play_show(hass, rig, lane((0, picture(60))))
    await rig.time.run_until(start + 3)
    begun = rig.board.times[before]
    assert START_FADE_S == 1.2
    assert rig.board.showing(begun + 1.0) not in (RED, GREEN) and rig.board.showing(begun + 1.3) == GREEN


async def test_a_colour_in_a_show_fades_and_off_does_not(hass: HomeAssistant, rig) -> None:
    look = {"type": "color", "color": "#00ff00"}
    start = await play_show(hass, rig, lane((0, picture(0)), (5, look), (8, {"type": "off"})))
    await rig.time.run_until(start + 5.3)
    assert rig.board.rows() not in (RED, GREEN) and rig.board.rows()[0] and rig.board.rows()[1]
    await rig.time.run_until(start + 7.9)
    assert rig.board.rows()[0] == 0
    await rig.time.run_until(start + 8.2)
    assert hass.states.get(rig.board.entity_id).state == "off"


async def test_both_scenes_move_while_one_fades_into_the_other(hass: HomeAssistant, rig) -> None:
    """What the owner approved: the old scene goes on under the new one. A frozen last picture is only for a look that is gone."""
    start = await play_show(hass, rig, lane((0, SCENE), (10, OTHER)))
    await rig.time.run_until(start + 12)
    board = rig.engine.board()
    old, new = PreludeRGB(SCENE, board), PreludeRGB(OTHER, board)
    during = [k for k, at in enumerate(rig.board.times) if 10 - 0.01 < at + rig.engine.ahead - start < 10 + LOOK_FADE_S]
    assert len(during) == pytest.approx(LOOK_FADE_S / PICTURE_S, abs=1.5)
    begun = rig.board.times[during[0]]
    frozen = bytes(old.frame(begun + rig.engine.ahead - start))
    for k in during[2:-1]:
        t = rig.board.times[k] + rig.engine.ahead - start
        share = (rig.board.times[k] - begun) / LOOK_FADE_S
        want = blended(bytes(old.frame(t)), bytes(new.frame(t)), share)
        got = rig.board.rows(k)
        near, far = distance(got, want), distance(got, blended(frozen, bytes(new.frame(t)), share))
        assert near < 1 and near < far / 3, (k, near, far)
    gaps = [b - a for a, b in zip(rig.board.times, rig.board.times[1:], strict=False) if b > start + 1]
    assert max(gaps) < 1.7 * PICTURE_S  # no hole in the movement at the change


async def test_the_same_scene_goes_on_without_a_fade_when_its_beats_arrive(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, SCENE)))
    await rig.time.run_until(start + 6)
    before = len(rig.board.packets)
    show = await rig.store.save_show({"name": "Draft", "song": dict(SONG), "lanes": [lane((0, {**SCENE, "times": [30], "strong": [30]}))]})
    set_player(hass, rig.time, position=rig.time.now() - start)
    await run_out(rig.time, rig.manager.play(show["id"], PLAYER, start="follow"))
    await rig.time.advance(2)
    alone = PreludeRGB(SCENE, rig.engine.board())
    for k in range(before, len(rig.board.packets)):
        want = alone.frame(rig.board.times[k] + rig.engine.ahead - start)
        assert distance(rig.board.rows(k), want) < 1


async def test_a_calibration_show_does_not_fade(hass: HomeAssistant, rig) -> None:
    """Its owner compares the moment of a change with a click."""
    show = await rig.store.save_show({"name": "Clicks", "song": dict(SONG), "lanes": [lane((0, picture(0)), (4, picture(60)))]})
    set_player(hass, rig.time, position=0.0)
    start = rig.time.now()
    await rig.manager.start(show, PLAYER, start="follow", trigger="calibration")
    await rig.time.run_until(start + 6)
    seen = {rig.board.rows(k) for k, at in enumerate(rig.board.times) if at > start + 1}
    assert seen == {RED, GREEN}


# ------------------------------------------------------------------ between two songs
async def test_between_two_songs_the_scene_moves_on_for_ten_seconds(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, SCENE)))
    await rig.time.run_until(start + 5)
    set_player(hass, rig.time, position=0.0, title="Another Song", content_id="spotify://track/2")
    ended = rig.time.now()
    await rig.time.advance(2)
    assert not rig.manager.runners and rig.engine.running and rig.engine.status["origin"] == "show"
    alone = PreludeRGB(SCENE, rig.engine.board())
    want = alone.frame(rig.board.times[-1] + rig.engine.ahead - start)
    assert distance(rig.board.rows(), want) < 1  # from where it was
    await rig.time.run_until(ended + BETWEEN_S - 0.5)
    moving = {rig.board.rows(k) for k, at in enumerate(rig.board.times) if at > ended + 7}
    assert len(moving) > 20
    await rig.time.run_until(ended + BETWEEN_S + 1)
    assert not rig.engine.running and BETWEEN_S == 10
    last = rig.board.rows()
    sent = len(rig.board.packets)
    await rig.time.advance(3 * REPEAT_S)
    assert all(rig.board.rows(k) == last for k in range(sent, len(rig.board.packets)))


async def test_the_next_song_fades_in_from_the_moving_scene(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, SCENE)))
    await rig.time.run_until(start + 5)
    song = {**SONG, "title": "Another Song", "uris": ["spotify://track/2"]}
    set_player(hass, rig.time, position=0.0, title="Another Song", content_id="spotify://track/2")
    await rig.time.advance(1.5)
    show = await rig.store.save_show({"name": "Next", "song": song, "lanes": [lane((0, picture(60)))]})
    last, sent = rig.board.rows(), len(rig.board.packets)
    await run_out(rig.time, rig.manager.play(show["id"], PLAYER, start="follow"))
    await rig.time.advance(0.05)
    first = rig.board.rows(sent)
    assert distance(first, last) < 3 and first != GREEN
    await rig.time.advance(START_FADE_S + 0.2)
    assert rig.board.rows() == GREEN


async def test_a_show_that_is_stopped_by_hand_does_not_move_on(hass: HomeAssistant, rig) -> None:
    start = await play_show(hass, rig, lane((0, SCENE)))
    await rig.time.run_until(start + 5)
    await run_out(rig.time, rig.manager.stop(player=PLAYER))
    assert not rig.engine.running


# ------------------------------------------------------------------ on Bluetooth
async def test_on_bluetooth_a_new_scene_takes_over_led_by_led(hass: HomeAssistant, rig) -> None:
    link = FakeLink(rig.time, HOME)
    engine = CurtainEngine(hass, link, "Home")
    engine.time, engine.profile = rig.time, "max"
    hass.data[DOMAIN]["engines"][HOME] = engine
    start = await play_show(hass, rig, {"name": "Home", "fixtures": [HOME], "cues": [{"t": 0, "look": SCENE}, {"t": 10, "look": OTHER}]})
    frames = []
    await rig.time.run_until(start + 9.9)
    engine._listeners.add(lambda: frames.append((rig.time.now() - start, list(engine.last_frame))))
    await rig.time.run_until(start + 13)
    pictures = [(at, f) for (at, f), (_at, g) in zip(frames[1:], frames, strict=False) if f != g]
    steps = [sum(a != b for a, b in zip(x[1], y[1], strict=True)) for x, y in zip(pictures, pictures[1:], strict=False)]
    assert max(steps) <= PIXELS_PER_MESSAGE
    old, new = Prelude(SCENE), Prelude(OTHER)

    def like(scene: Prelude, at: float, frame: list[int]) -> float:
        return sum(a == b for a, b in zip(scene.frame(at), frame, strict=True)) / 400

    early = next(p for p in pictures if p[0] > 10.3)
    late = next(p for p in pictures if p[0] > 12.3)
    assert like(old, 10, early[1]) > like(new, early[0], early[1])  # most of them have not had their turn
    assert rig.runner.late == [] and early[0] < 10.6  # and the first ones had theirs right after the cue
    assert like(new, late[0], late[1]) > 0.75  # it moves faster than 79 LEDs a message can follow
    await run_out(rig.time, engine.stop())
