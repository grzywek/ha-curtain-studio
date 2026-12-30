"""The room's light from what the curtain shows, for songs without a lights file (live_light.py)."""

from __future__ import annotations

import colorsys
import math
import time as real
from collections.abc import Callable
from itertools import pairwise
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.bulbs import MESSAGES_PER_S
from custom_components.curtain_studio.lamps import PLAYING, TAKEN, check
from custom_components.curtain_studio.lights_file import read
from custom_components.curtain_studio.live_light import CALM_LEAST, LiveLight

from .fakes import FakeTime
from .lamp_fakes import HOST, lights_file
from .test_room_lamps import LIGHTS, Rig, blue, bulb, call, strip

RED, GREEN, BLUE, BLACK = (200, 0, 0), (0, 200, 0), (0, 0, 200), (0, 0, 0)
MOMENT = 1 / 30


def picture(*colours: tuple[int, int, int]) -> bytes:
    """Upright stripes, from left to right."""
    row = b"".join(bytes(colours[column * len(colours) // 20]) for column in range(20))
    return row * 20


def lamp(name: str = "shelf", cells: int = 1, way: tuple[float, float] = (0, 0), **more: Any) -> dict[str, Any]:
    return {"id": name, "wled": {"host": f"{name}.local", "pixels": 8}, "cells": cells, "way": list(way), **more}


class Stage:
    """A curtain whose picture the test chooses, and the light that comes from it."""

    def __init__(self, *lamps: dict[str, Any], shows: Callable[[float], bytes | None], beats: list[float] | None = None, bars: list[float] | None = None) -> None:
        self.time, self.shows = FakeTime(), shows
        self.beats, self.bars = beats or [], bars or []
        self.light = LiveLight(lambda: self.shows(self.t), check(list(lamps)), beats=lambda: (self.beats, self.bars), time=self.time)
        self.lamps = [each["id"] for each in lamps]
        self.offsets = {each["id"]: each.get("offset_ms", 0) / 1000 for each in lamps}

    @property
    def t(self) -> float:
        return self.time.now() - 1000

    def play(self, mode: str, seconds: float, *, jumps: dict[int, float] | None = None) -> list[dict[str, list[tuple[float, ...]]]]:
        """Every moment: each lamp's cells. `jumps`: how far the song is moved from a moment on."""
        out, moved = [], 0.0
        for n in range(round(seconds / MOMENT)):
            self.time._now = 1000 + n * MOMENT
            moved = (jumps or {}).get(n, moved)
            moment = {}
            for name in self.lamps:
                shares: list[float] = []
                self.light.modes[mode].shares(self.t + moved + self.offsets[name], shares, self.light.by_id[name])
                moment[name] = [tuple(shares[k : k + 3]) for k in range(0, len(shares), 3)]
            out.append(moment)
        return out


def first(moments: list[dict], name: str, cell: int, is_it: Callable[[tuple[float, ...]], bool]) -> float:
    """The second at which a cell is so for the first time."""
    return next(n for n, moment in enumerate(moments) if is_it(moment[name][cell])) * MOMENT


def is_blue(c: tuple[float, ...]) -> bool:
    return c[2] > 0.9 and c[0] < 0.1


# ------------------------------------------------------------------ normal
def test_the_picture_flows_out_of_the_curtain() -> None:
    stage = Stage(lamp(cells=2, way=(0, 12.8)), lamp("near"), shows=lambda t: picture(RED if t < 2 else BLUE))
    moments = stage.play("normal", 4)
    assert moments[30]["near"][0] == pytest.approx((1, 0, 0))
    assert first(moments, "near", 0, is_blue) == pytest.approx(2.0, abs=0.04)
    assert first(moments, "shelf", 0, is_blue) == pytest.approx(2.0 + 3.2 / 12.8, abs=0.04), "a quarter of the way there"
    assert first(moments, "shelf", 1, is_blue) == pytest.approx(2.0 + 9.6 / 12.8, abs=0.04)


def test_the_room_beyond_the_light_is_dark_at_first() -> None:
    moments = Stage(lamp(way=(12.8, 12.8)), shows=lambda t: picture(RED)).play("normal", 2)
    assert first(moments, "shelf", 0, lambda c: c[0] > 0) == pytest.approx(1.0, abs=0.04)


def test_with_beats_the_picture_flows_from_beat_to_beat() -> None:
    """6.4 m a beat. A lamp begins on a beat or between two, wherever it hangs, and its cells follow."""
    beats = [n * 0.6 for n in range(20)]
    stage = Stage(lamp(way=(6.4, 6.4)), lamp("odd", way=(7.3, 7.3)), lamp("next", way=(3.3, 3.3)), shows=lambda t: picture(RED if t < 3 else BLUE), beats=beats)
    moments = stage.play("normal", 5)
    assert first(moments, "shelf", 0, is_blue) == first(moments, "odd", 0, is_blue) == pytest.approx(3.6, abs=0.04)
    assert first(moments, "next", 0, is_blue) == pytest.approx(3.3, abs=0.04)


def test_a_lamp_continues_its_side_of_the_curtain() -> None:
    stage = Stage(lamp(cells=3, side=[0, 1]), shows=lambda t: picture(RED, GREEN, BLUE))
    left, middle, right = stage.play("normal", 0.1)[-1]["shelf"]
    assert left[0] == max(left) and middle[1] == max(middle) and right[2] == max(right)


def test_a_dim_picture_gives_dim_light_and_a_pale_one_gives_its_colour() -> None:
    stage = Stage(lamp(), shows=lambda t: picture(RED) if t < 1 else picture((50, 0, 0)) if t < 2 else picture((200, 150, 150)))
    moments = stage.play("normal", 3)
    assert moments[20]["shelf"][0][0] == pytest.approx(1)
    assert 0.05 < moments[50]["shelf"][0][0] < 0.2
    r, g, b = moments[80]["shelf"][0]
    assert r > 0.9 and g < 0.25 and b < 0.25, "on a wall, a pale red looks like grey"


def test_a_slow_lamp_gets_its_light_earlier() -> None:
    stage = Stage(lamp(way=(12.8, 12.8), offset_ms=200), shows=lambda t: picture(RED if t < 2 else BLUE))
    assert first(stage.play("normal", 4), "shelf", 0, is_blue) == pytest.approx(2.8, abs=0.04)


def test_a_picture_that_stood_still_does_not_pass_slowly_into_the_next_one() -> None:
    stage = Stage(lamp(way=(6.4, 6.4)), shows=lambda t: picture(RED if t < 5 else BLUE))
    moments = stage.play("normal", 7)
    mixed = [n for n, moment in enumerate(moments) if n > 30 and 0.02 < moment["shelf"][0][2] < 0.95]
    assert len(mixed) <= 4 and min(mixed) * MOMENT > 5.3


def test_only_the_last_seconds_are_kept() -> None:
    stage = Stage(lamp(), shows=lambda t: picture((1 + int(t * 30) % 200, 9, 9)))
    stage.play("normal", 20)
    assert 45 <= len(stage.light._at) <= 95 and len(stage.light._colours) == len(stage.light._at)
    far = Stage(lamp(way=(100, 100)), shows=lambda t: picture(RED if t < 2 else BLUE if int(t * 30) % 2 else GREEN))
    moments = far.play("normal", 11)
    assert first(moments, "shelf", 0, lambda c: c[0] > 0.9) == pytest.approx(100 / 12.8, abs=0.05), "as many as the longest way needs"


def test_a_curtain_without_a_picture_keeps_the_light_that_is_there() -> None:
    stage = Stage(lamp(), shows=lambda t: None if t < 1 or t > 2 else picture(RED))
    moments = stage.play("normal", 3)
    assert moments[10]["shelf"][0] == (0, 0, 0) and moments[80]["shelf"][0] == pytest.approx((1, 0, 0))


def test_a_picture_of_another_size_is_refused() -> None:
    with pytest.raises(ValueError, match="3 bytes"):
        Stage(lamp(), shows=lambda t: b"abc").play("normal", 0.1)


# ------------------------------------------------------------------ calm
def bright(c: tuple[float, ...]) -> float:
    """On the scale of the lights file."""
    return math.sqrt(max(c))


def test_calm_light_is_never_low_and_never_jumps() -> None:
    """Whatever the curtain does: here it flashes, goes dark, changes its colours at once, and somebody searches through the song."""

    def wild(t: float) -> bytes:
        if 6 <= t < 9:
            return picture(BLACK)
        return picture(RED, BLUE) if int(t * 8) % 2 else picture(GREEN) if t > 12 else picture(BLACK)

    stage = Stage(lamp(cells=20, way=(1, 8), side=[0, 1]), shows=wild, beats=[n * 0.5 for n in range(60)], bars=[n * 2.0 for n in range(15)])
    moments = [moment["shelf"] for moment in stage.play("calm", 20, jumps={100: 40.0, 250: 3.0})]
    lit = moments[100:]  # it began in the dark
    assert min(bright(cell) for cells in lit for cell in cells) >= CALM_LEAST - 1e-6
    assert max(bright(cell) for cells in lit for cell in cells) <= 0.8 + 1e-6
    assert max(abs(x - y) for a, b in pairwise(moments) for p, q in zip(a, b, strict=True) for x, y in zip(p, q, strict=True)) < 0.02


def test_calm_shows_two_colours_of_the_picture_that_drift() -> None:
    stage = Stage(lamp(cells=30, way=(0, 10)), shows=lambda t: picture(RED, RED, RED, BLUE))
    moments = [moment["shelf"] for moment in stage.play("calm", 15)]
    hues = {round(colorsys.rgb_to_hsv(*cell)[0] * 12) % 12 for cell in moments[-1]}
    assert 0 in hues and hues & {8, 9} and hues <= {0, 8, 9, 10, 11}, "red, a blue with some of the red next to it, and what lies between them"
    reds = [[n for n, cell in enumerate(cells) if cell[0] > cell[2]] for cells in (moments[0], moments[-1])]
    assert reds[0] != reds[1]


def test_calm_colours_follow_the_picture_slowly() -> None:
    stage = Stage(lamp(), shows=lambda t: picture(RED if t < 10 else GREEN))
    green = [moment["shelf"][0][1] / max(moment["shelf"][0]) for moment in stage.play("calm", 30)]
    assert green[10 * 30 + 30] < 0.1 and green[-1] == 1.0
    assert 3 < next(n for n, share in enumerate(green) if share > 0.5) * MOMENT - 10 < 8


def test_calm_light_that_begins_later_comes_slowly() -> None:
    stage = Stage(lamp(), shows=lambda t: picture(BLACK if t < 2 else RED))
    levels = [bright(moment["shelf"][0]) for moment in stage.play("calm", 8)]
    assert max(levels[:58]) == 0 and levels[-1] >= CALM_LEAST
    assert max(b - a for a, b in pairwise(levels)) < 0.02


# ------------------------------------------------------------------ party
BEATS = [n * 0.5 for n in range(60)]
BARS = BEATS[::4]


def rises(values: list[float], least: float = 0.1) -> list[float]:
    """When light rises by `least` or more after it has fallen by as much."""
    out, up, turn = [], False, values[0]
    for n, value in enumerate(values):
        if up:
            turn = max(turn, value)
            if value < turn - least:
                up, turn = False, value
        else:
            turn = min(turn, value)
            if value > turn + least + 1e-6:
                up, turn = True, value
                out.append(n * MOMENT)
    return out


def test_in_party_the_beat_is_brightness_in_the_whole_room_at_once() -> None:
    """2026-12-30: light that ran through the room on every beat made the owner sick."""
    stage = Stage(lamp("near", way=(0.5, 0.5)), lamp("far", way=(8, 8)), shows=lambda t: picture(RED), beats=BEATS, bars=BARS)
    moments = stage.play("party", 10)
    near, far = ([max(moment[name][0]) for moment in moments[90:]] for name in ("near", "far"))
    assert len(rises(near)) == len(rises(far)) == 13
    assert max(abs(a - b) for a, b in zip(near, far, strict=True)) < 0.05
    assert 0.3 < min(near) < 0.75 < max(near), "it falls, but never goes out"


def test_party_without_beats_has_more_contrast_than_normal() -> None:
    def waves(t: float) -> bytes:
        return picture((round(130 + 70 * math.sin(t * 3)), 0, 0))

    spans = {}
    for mode in ("normal", "party"):
        values = [max(moment["shelf"][0]) for moment in Stage(lamp(), shows=waves).play(mode, 10)[60:]]
        spans[mode] = max(values) / min(values)
    assert spans["party"] > 1.5 * spans["normal"]


@pytest.mark.parametrize("mode", ["normal", "party"])
@pytest.mark.parametrize("beats", [[], [n * 0.25 for n in range(80)]])
def test_no_cell_flashes_more_than_three_times_a_second(mode: str, beats: list[float]) -> None:
    """Though the curtain flickers eight times a second and the song has 240 beats a minute (WCAG 2.3.1, docs/adr/033)."""
    stage = Stage(lamp(cells=6, way=(0, 9)), shows=lambda t: picture(RED if int(t * 16) % 2 else BLACK), beats=beats, bars=beats[::4])
    moments = stage.play(mode, 15)
    for cell in range(6):
        at = rises([max(moment["shelf"][cell]) for moment in moments])
        assert len(at) > 15
        assert max(sum(a <= b < a + 1 - 1e-6 for b in at) for a in at) <= 3
        assert mode == "party" or min(b - a for a, b in pairwise(at)) >= 1 / 3 - 1e-6


@pytest.mark.parametrize("mode", ["normal", "party"])
def test_the_room_is_dark_while_the_picture_is_weak(mode: str) -> None:
    """docs/adr/034, for a song that nobody has heard before: only what was there so far says what bright means."""
    beats = [n * 0.5 for n in range(400)]
    strong = lambda t: t % 40 >= 28  # noqa: E731
    stage = Stage(lamp(cells=4, way=(0, 3)), shows=lambda t: picture(BLUE if strong(t) else (0, 0, 60)), beats=beats, bars=beats[::4])
    stage.light._dark = lambda _mode: 70  # noqa: SLF001
    moments = stage.play(mode, 160)
    seen = [max(max(cell) for cell in moment["shelf"]) for moment in moments]

    def most(start: float, end: float) -> float:
        return max(seen[round(start / MOMENT) : round(end / MOMENT)])

    for start in (80, 120):  # by now it knows the song
        assert most(start + 6, start + 26) < 0.15
        assert min(seen[round((start + 6) / MOMENT) : round((start + 26) / MOMENT)]) > 0.001, "the strip does not look dead (2026-12-30)"
        assert most(start + 32, start + 38) > 0.5
    opened = next(n * MOMENT for n in range(round(108 / MOMENT), len(seen)) if seen[n] > 0.1)
    assert opened % 2 < 0.4  # on the first beat of a bar


def test_a_live_room_is_not_dark_for_too_long() -> None:
    stage = Stage(lamp(), shows=lambda t: picture((0, 0, max(1, 200 - int(t)))))  # it only gets weaker
    stage.light._dark = lambda _mode: 100  # noqa: SLF001
    seen = [max(moment["shelf"][0]) for moment in stage.play("party", 150)]
    gaps, dark = [], 0
    for value in seen:
        dark = dark + 1 if value < 0.01 else 0
        gaps.append(dark * MOMENT)
    assert max(gaps) < 60


def test_calm_gets_white_when_the_owner_wants_it() -> None:
    stage = Stage(lamp(), shows=lambda t: picture(BLUE))
    stage.light._for_calm = lambda: (0.0, 0.0, 0.65)  # noqa: SLF001
    r, g, b = stage.play("calm", 1)[-1]["shelf"][0]
    assert r > 0.6 and g > 0.45 and b > 0.3


def test_beats_that_are_heard_only_so_far_carry_no_further() -> None:
    """The listener knows the next beats only (docs/adr/023). When it falls silent, the picture flows again."""
    stage = Stage(lamp(way=(9, 9)), shows=lambda t: picture(RED), beats=[n * 0.5 for n in range(9)], bars=[])
    values = [max(moment["shelf"][0]) for moment in stage.play("party", 10)]
    assert min(values[60:130]) < 0.75
    assert min(values[170:]) == pytest.approx(1)


def test_beats_may_come_during_the_song() -> None:
    stage = Stage(lamp(way=(9, 9)), shows=lambda t: picture(RED))
    assert min(max(moment["shelf"][0]) for moment in stage.play("party", 3)[40:]) == pytest.approx(1)
    stage.beats, stage.bars = BEATS, BARS
    assert min(max(moment["shelf"][0]) for moment in stage.play("party", 3)[40:]) < 0.75


# ------------------------------------------------------------------ settings and cost
def test_other_settings_take_effect_at_once() -> None:
    stage = Stage(lamp(), shows=lambda t: picture(RED, GREEN, BLUE))
    stage.play("normal", 1)
    stage.light.arrange(check([lamp(cells=2, side=[1, 1])]))
    out: list[float] = []
    stage.light.modes["normal"].shares(1.0, out, stage.light.by_id["shelf"])
    assert len(out) == 6 and out[2] == max(out)


@pytest.mark.parametrize("bad", [{"way": [0]}, {"way": [0, 101]}, {"side": [-0.1, 1]}, {"side": 0.5}, {"way": [0, "1"]}])
def test_places_that_make_no_sense_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="two numbers|a number"):
        check([{**lamp(), **bad}])
    kept, = check([{"id": "shelf", "light": "light.shelf"}])
    assert (kept["way"], kept["side"]) == ([0, 0], [0.5, 0.5])


def test_a_whole_room_takes_little_time() -> None:
    """It is made 30 times a second in Home Assistant's event loop, also on a small computer that is ten times slower than this one."""
    pictures = [bytes((n * 7 + k * 13) % 256 for k in range(1200)) for n in range(15)]
    stage = Stage(lamp(cells=60, way=(1, 4)), lamp("floor", cells=79, way=(4, 10)), shows=lambda t: pictures[int(t * 15) % 15], beats=BEATS, bars=BARS)
    begun = real.perf_counter()
    stage.play("party", 10)
    assert (real.perf_counter() - begun) / 300 < 0.0015


def test_with_darkness_turned_up_the_light_of_a_beat_is_gone_soon() -> None:
    stage = Stage(lamp(), shows=lambda t: picture(RED), beats=BEATS, bars=BARS)
    stage.light._dark = lambda mode: 100
    moments = [max(moment["shelf"][0]) for moment in stage.play("party", 12)]
    per_beat = round((BEATS[1] - BEATS[0]) / MOMENT)
    late = moments[4 * per_beat :]
    assert max(late) > 0.8 and sum(value < 0.05 for value in late) > 0.5 * len(late)


# ------------------------------------------------------------------ in the room
@pytest.fixture
async def rig(hass: HomeAssistant):
    rig = Rig(hass, delay=0.2)
    rig.beats, rig.bars, rig.shows = BEATS, BARS, lambda t: picture(RED)
    yield rig
    await rig.close()


async def begin(rig: Rig, lamps: list[dict[str, Any]], mode: str = "normal", **more: Any) -> float:
    """A song without a lights file plays from its start. Returns when its first second is heard."""
    await rig.start(lamps, blue, **more)
    begins = rig.time.now()
    live = LiveLight(lambda: rig.shows(rig.time.now() - begins), rig.room.lamps, beats=lambda: (rig.beats, rig.bars), time=rig.time,
                     dark=lambda _mode: getattr(rig, "dark", 0))
    await rig.room.play(rig.runner, live, mode)
    return rig.runner.play(0.0)


async def test_the_strip_shows_the_curtains_picture_and_the_lamp_glides_after_it(rig: Rig) -> None:
    rig.shows = lambda t: picture(RED if t < 5 else GREEN)
    rig.beats = rig.bars = []
    zero = await begin(rig, [strip(), bulb()])
    await rig.time.advance(12)
    assert rig.wled.at(zero + 4)[:3] == b"\xff\x00\x00" and rig.wled.at(zero + 8)[:3] == b"\x00\xff\x00"
    (_, _, start), (at, _, change) = rig.bulbs.of("light.sofa")
    assert start["xy_color"][0] > 0.6 and start["transition"] == 0.3
    assert change["xy_color"][1] > 0.5 and change["transition"] == 1.0 and 4.8 <= at - zero <= 6, "and nothing while the light stands still"


@pytest.mark.parametrize("mode", ["normal", "party"])
async def test_the_lamp_jumps_on_the_first_beat_of_each_bar(rig: Rig, mode: str) -> None:
    """When it is heard, 80 ms after the command."""
    rig.shows = lambda t: picture((round(120 + 80 * math.sin(t * 2.3)), 0, 0))
    zero = await begin(rig, [bulb(offset_ms=80)], mode)
    await rig.time.advance(18)
    jumps = [at + 0.08 - zero for at, _, data in rig.bulbs.of("light.sofa") if data["transition"] == 0]
    assert len(jumps) >= 8 and all(min(abs(at - bar) for bar in BARS) < 0.01 for at in jumps)
    glides = [data["transition"] for _, _, data in rig.bulbs.of("light.sofa") if data["transition"] != 0]
    assert len(glides) >= 8 and set(glides[1:]) == {1.0}
    at = [when for when, _, _ in rig.bulbs.of("light.sofa")]
    assert min(b - a for a, b in pairwise(at)) >= 0.25 - 1e-6


async def test_with_darkness_turned_up_a_lamp_only_flashes_on_the_bars(rig: Rig) -> None:
    """2026-12-30: "the lamps at the top should light up only briefly, quickly and strongly" (docs/adr/040)."""
    rig.dark = 100
    rig.shows = lambda t: picture((200, 0, 0))
    zero = await begin(rig, [bulb()], "party")
    await rig.time.advance(12)
    calls = [(at - zero, service, data) for at, service, data in rig.bulbs.of("light.sofa", zero + 1)]
    on, off = ([at for at, service, _ in calls if service == wanted] for wanted in ("turn_on", "turn_off"))
    assert len(on) >= 4 and all(min(abs(at - bar) for bar in BARS) < 0.01 for at in on)
    assert all(any(0.2 <= dark - at <= 0.3 for dark in off) for at in on[:-1]) and len(calls) <= 2 * len(on) + 1


async def test_a_calm_lamp_only_glides_slowly(rig: Rig) -> None:
    rig.shows = lambda t: picture((round(120 + 80 * math.sin(t * 2.3)), 0, 0), BLUE)
    await begin(rig, [bulb(way=[0, 0])], "calm")
    await rig.time.advance(18)
    calls = rig.bulbs.of("light.sofa")
    assert 6 <= len(calls) <= 8 and {data["transition"] for _, _, data in calls} == {2.5}
    assert min(b[0] - a[0] for a, b in pairwise(calls)) >= 2.5 - 1e-6


async def test_a_glide_does_not_take_the_place_of_a_bar(rig: Rig) -> None:
    """Glides follow each other after a second. Here one would be due 0.15 s before each bar, and the lamp could not jump on it."""
    rig.shows = lambda t: picture((round(120 + 80 * math.sin(t * 2.3)), 0, 0))
    rig.bars = [n * 1.4 for n in range(12)]
    zero = await begin(rig, [bulb()])
    await rig.time.advance(15)
    jumps = [at - zero for at, _, data in rig.bulbs.of("light.sofa") if data["transition"] == 0]
    assert jumps == pytest.approx(rig.bars[1 : 1 + len(jumps)], abs=0.01) and len(jumps) == 10


async def test_bars_that_come_faster_than_the_lamp_are_left_out(rig: Rig) -> None:
    rig.shows = lambda t: picture((round(120 + 80 * math.sin(t * 2.3)), 0, 0))
    rig.bars = BEATS
    await begin(rig, [bulb(budget=1)], "party")
    await rig.time.advance(15)
    at = [when for when, _, _ in rig.bulbs.of("light.sofa")]
    assert len(at) >= 8 and min(b - a for a, b in pairwise(at)) >= 1 - 1e-6


async def test_a_full_network_carries_no_jumps(rig: Rig) -> None:
    rig.shows = lambda t: picture((round(120 + 80 * math.sin(t * 2.3)), 0, 0))
    rig.bars = BEATS  # six jumps a second for three lamps
    await begin(rig, [bulb("sofa"), bulb("desk"), bulb("door")], "party", messages_per_s=3)
    await rig.time.advance(18)
    sent = [(at, 2 if "xy_color" in data or "color_temp_kelvin" in data else 1) for at, _, _, data, _ in rig.bulbs.calls][3:]
    for at, _ in sent:
        assert sum(cost for when, cost in sent if at - 1 + 1e-6 < when <= at) <= 3 < MESSAGES_PER_S
    assert len(sent) > 15


async def test_a_lamp_of_a_live_light_belongs_to_whoever_takes_it(rig: Rig) -> None:
    rig.shows = lambda t: picture((round(120 + 80 * math.sin(t * 2.3)), 0, 0))
    await begin(rig, [bulb(), bulb("desk")])
    await rig.time.advance(5)
    await call(rig, "turn_off", {"entity_id": "light.sofa"})
    await rig.time.advance(5)
    assert rig.states() == {"sofa": TAKEN, "desk": PLAYING}
    await rig.room.stop()
    assert rig.hass.states.get("light.sofa").state == "off" and rig.hass.states.get("light.desk").attributes["brightness"] == 90


async def test_a_lights_file_takes_the_place_of_the_live_light(rig: Rig) -> None:
    """Without the room's own light in between."""
    rig.beats = rig.bars = []
    await begin(rig, [strip(), bulb()])
    await rig.time.advance(5)
    came = rig.time.now()
    rig.room.set_file(read(lights_file(LIGHTS, blue)))
    await rig.time.advance(3)
    assert rig.wled.at(rig.time.now())[:3] == b"\x00\x00\xff" and rig.wled.open_ports == [4048]
    assert len(rig.bulbs.of("light.sofa", came)) == 1 and [each for each, _ in rig.scenes.calls] == ["create"]


async def test_a_lamp_that_stays_dark_is_switched_off_at_its_second_glide(rig: Rig) -> None:
    rig.shows = lambda t: picture(RED if t < 4 or t > 9 else BLACK)
    rig.beats = rig.bars = []
    zero = await begin(rig, [bulb()])
    await rig.time.advance(13)
    calls = [(service, data.get("brightness")) for _, service, data in rig.bulbs.of("light.sofa", zero + 1)]
    assert calls == [("turn_on", 1), ("turn_off", None), ("turn_on", 255)]
    assert rig.states() == {"sofa": PLAYING}


async def test_other_settings_move_the_lamp_in_the_live_light(rig: Rig) -> None:
    rig.shows = lambda t: picture(RED, GREEN, BLUE)
    rig.beats = rig.bars = []
    await begin(rig, [{**strip(), "side": [0, 0]}])
    await rig.time.advance(3)
    assert rig.wled.at(rig.time.now())[0] == max(rig.wled.at(rig.time.now())[:3])
    await rig.room.change_lamps(check([{**strip(), "side": [1, 1]}, {**bulb("desk"), "side": [1, 1]}]))
    await rig.time.advance(3)
    assert rig.wled.at(rig.time.now())[2] == max(rig.wled.at(rig.time.now())[:3])
    assert rig.bulbs.of("light.desk") and rig.wled.open_ports[0] == 4048 and HOST == rig.wled.host
