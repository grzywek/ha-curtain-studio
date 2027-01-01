"""The New Year's film (docs/adr/049): what a picture may hold, and how it gets to both kinds of curtain."""

from __future__ import annotations

import asyncio
import datetime
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio import effects, new_year
from custom_components.curtain_studio.clock import REAL_TIME
from custom_components.curtain_studio.const import OFF
from custom_components.curtain_studio.effects import make_effect
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.prelude_rgb import FPS, FRAME_S, Board
from custom_components.curtain_studio.sources import preview_action, thumbnail

from .fakes import FakeLink
from .test_wired_player import rig  # noqa: F401 - rig is a fixture

ACTION = {"type": "effect", "effect": "new_year"}
YEAR = 2027


@pytest.fixture(scope="module")
def film() -> list[bytes]:
    return [new_year.picture(n / FPS, YEAR) for n in range(round(new_year.LENGTH * FPS))]


def test_it_ends_where_it_begins(film: list[bytes]) -> None:
    assert len(film) == 2700
    assert max(abs(a - b) for a, b in zip(film[0], film[-1], strict=True)) < 6
    assert new_year.picture(new_year.LENGTH + 30, YEAR) == film[30 * FPS]


def test_no_picture_is_so_bright_that_the_board_dims_it(film: list[bytes]) -> None:
    for first_left in (False, True):
        board = Board(feeds=1, first_left=first_left)
        assert max(board.load(list(picture)) for picture in film) <= board.limit


def test_an_led_is_dark_or_has_a_colour(film: list[bytes]) -> None:
    for picture in film[::5]:
        tops = [max(picture[at : at + 3]) for at in range(0, len(picture), 3)]
        assert all(top == 0 or top >= new_year.FAINTEST for top in tops)


def test_the_curtain_never_flashes_as_a_whole(film: list[bytes]) -> None:
    """People who pass by did not choose to look: no more than a quarter of it gets brighter or darker at once (WCAG 2.3.1)."""
    light = [[0.2126 * p[at] + 0.7152 * p[at + 1] + 0.0722 * p[at + 2] for at in range(0, len(p), 3)] for p in film]
    for before, after in zip(light, light[1:], strict=False):
        assert sum(b - a > 25.5 for a, b in zip(before, after, strict=True)) <= 100
        assert sum(a - b > 25.5 for a, b in zip(before, after, strict=True)) <= 100


@pytest.mark.parametrize("year", [2027, 2028, 2031, 2034, 2045, 2056, 2069])
def test_the_spark_writes_all_of_any_year_before_it_crumbles(year: int) -> None:
    own = new_year.written(year)
    wanted = {
        (1 + 10 * (n % 2) + x, 11 * (n // 2) + y)
        for n, digit in enumerate(str(year)) for y, row in enumerate(new_year.FIGURES[digit].split()) for x, mark in enumerate(row) if mark == "#"
    }
    assert own.lit.keys() == wanted
    assert all(new_year.WRITES <= when <= own.done for when in own.lit.values())
    assert own.done < new_year.CRUMBLES - 8  # time to read it
    picture = new_year.picture(own.done + 4, year)
    assert {(at // 3 % 20, at // 60) for at in range(0, len(picture), 3) if any(picture[at : at + 3])} == wanted


def test_the_wishes_have_passed_before_the_morning_comes() -> None:
    assert new_year.WORDS + (len(new_year.words()) + 20) / new_year.PACE <= new_year.DAWN


def test_letters_move_evenly_when_pictures_come_a_little_early_or_late() -> None:
    at = new_year.WORDS + 4.5
    for late in (-0.02, 0.02):
        assert [new_year.picture(at + n / FPS + late, YEAR) for n in range(8)] == [new_year.picture(at + n / FPS, YEAR) for n in range(8)]


def test_in_december_it_is_the_next_year(monkeypatch) -> None:
    for today, year in ((datetime.date(2026, 12, 2), 2027), (datetime.date(2027, 1, 2), 2027), (datetime.date(2027, 12, 31), 2028)):
        monkeypatch.setattr(effects.datetime, "date", type("Day", (datetime.date,), {"today": classmethod(lambda cls, today=today: today)}))
        assert make_effect("new_year").year == year


async def test_by_wire_it_plays_in_full_colour_and_in_time(hass: HomeAssistant, rig) -> None:  # noqa: F811
    source = rig.engine.source(ACTION)
    steps = []
    for _ in range(3):
        steps.append(await source.__anext__())
        await rig.time.advance(10.0)
    await source.aclose()
    assert [step.hold for step in steps] == [FRAME_S] * 3
    assert [bytes(step.frame) for step in steps] == [new_year.picture(t, make_effect("new_year").year) for t in (0, 10, 20)]


async def test_by_wire_the_curtain_gets_even_pictures_in_real_time(hass: HomeAssistant, rig) -> None:  # noqa: F811
    rig.engine.time = rig.link.time = rig.board.time = REAL_TIME
    await rig.engine.play(ACTION)
    await asyncio.sleep(1.5)
    await rig.engine.stop()
    assert 12 <= len(rig.board.packets) <= 24  # fifteen a second; a busy computer may miss some


async def test_on_bluetooth_it_is_an_outline_in_colour_bytes(hass: HomeAssistant, rig) -> None:  # noqa: F811
    source = CurtainEngine(hass, FakeLink(rig.time, "AA:AA:AA:AA:AA:01"), "Garage").source(ACTION)
    step = await source.__anext__()
    await source.aclose()
    assert len(step.frame) == 400 and step.hold == 0.5


@pytest.mark.parametrize("wired", [True, False])
async def test_a_preview_shows_the_year_and_not_the_dark_beginning(hass: HomeAssistant, rig, wired: bool) -> None:  # noqa: F811
    result: dict[str, Any] = await preview_action(hass, ACTION, 4, view=rig.engine.view, rgb=rig.engine.board() if wired else None)
    first = result["frames"][0]
    year = set(new_year.written(make_effect("new_year").year).lit)
    lit = {n for n in range(400) if (any(first[3 * n : 3 * n + 3]) if wired else first[n] != OFF)}
    assert len(first) == (1200 if wired else 400)
    assert lit == {y * 20 + x for x, y in year}
    assert {n for n, value in enumerate(thumbnail(hass, ACTION)) if value != OFF} == lit
