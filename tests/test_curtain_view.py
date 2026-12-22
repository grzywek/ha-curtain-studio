"""A curtain's visible area and mirror reach every upload (docs/adr/009).

Owner, 2026-12-13: the home curtain hangs in a window; from the road only part of it shows and
pictures read mirrored. The engine places every frame for the curtain just before it uploads it."""

from __future__ import annotations

import logging

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.curtain_studio import protocol as proto
from custom_components.curtain_studio.const import DOMAIN, MOVEMENTS
from custom_components.curtain_studio.library import Library
from custom_components.curtain_studio.player import CurtainEngine
from custom_components.curtain_studio.render import render_static
from custom_components.curtain_studio.view import CurtainView, audience_view, to_curtain

from .conftest import HOME
from .fakes import FakeLink, FakeTime, frame_of
from .test_playlist import first_upload, show_packets
from .test_runner import run_out

OFF = 254
WINDOW = {"x": 3, "y": 5, "width": 15, "height": 15, "mirror": True}


@pytest.fixture
async def rig(hass: HomeAssistant, hass_storage):
    time = FakeTime()
    entry = MockConfigEntry(domain=DOMAIN, unique_id=HOME, data={"address": HOME}, title="Home curtain")
    entry.add_to_hass(hass)
    link = FakeLink(time, HOME)
    engine = CurtainEngine(hass, link, "Home curtain", entry.entry_id)
    engine.time = time
    engine.profile = "fast"
    library = Library(hass)
    data = hass.data.setdefault(DOMAIN, {})
    data["library"] = library
    data["engines"] = {HOME: engine}
    yield engine, link, time, library, entry
    await run_out(time, engine.stop())


async def settle(engine: CurtainEngine, time: FakeTime) -> None:
    while engine.running:
        await time.advance(0.25)


def lit(frame: list[int]) -> set[tuple[int, int]]:
    return {(i % 20, i // 20) for i, c in enumerate(frame) if c != OFF}


def corner_picture() -> list[int]:
    frame = [OFF] * 400
    frame[0] = 30  # top-left
    frame[399] = 120  # bottom-right
    return frame


async def test_a_picture_reaches_the_leds_placed_in_the_area_and_mirrored(hass: HomeAssistant, rig) -> None:
    engine, link, time, _library, _entry = rig
    await engine.set_view(WINDOW)
    await engine.play({"type": "picture", "frame": frame_of(30)})
    await settle(engine, time)
    view = CurtainView.from_dict(WINDOW)
    assert engine.last_frame == to_curtain(frame_of(30), "still", view)[0]
    # From the road: the whole visible area lit, nothing outside it.
    assert lit(audience_view(engine.last_frame, view)) == {(x, y) for x in range(3, 18) for y in range(5, 20)}


async def test_scrolling_text_runs_the_right_way_on_a_mirrored_curtain(hass: HomeAssistant, rig) -> None:
    """The curtain's own Loop left scrolls the LEDs leftwards; seen through the window that is rightwards,
    so the text would scroll backwards. A mirrored curtain gets Loop right."""
    engine, link, time, _library, _entry = rig
    await engine.set_view({"mirror": True})
    await engine.play({"type": "text", "text": "HI", "mode": "native", "movement": "loop_left", "speed": 40})
    await first_upload(link, time)
    assert show_packets(link)[-1][0] == MOVEMENTS["loop_right"]
    assert engine.snapshot()["motion"] == {"movement": "loop_right", "speed": 40}


async def test_text_is_drawn_at_the_size_of_the_visible_area(hass: HomeAssistant, rig) -> None:
    """Shrinking a 20×20 picture of text to 10×10 would make it unreadable; text is drawn for the area."""
    engine, link, time, _library, _entry = rig
    await engine.set_view({"x": 5, "y": 5, "width": 10, "height": 10})
    await engine.play({"type": "text", "text": "A", "mode": "static"})
    await settle(engine, time)
    drawn = render_static("A", width=10, height=10)[0]
    expected, _ = to_curtain(drawn, "still", engine.view, size=(10, 10))
    assert engine.last_frame == expected
    assert lit(engine.last_frame) and lit(engine.last_frame) <= {(x, y) for x in range(5, 15) for y in range(5, 15)}


async def test_a_new_brightness_resends_the_picture_as_it_is_on_the_leds(hass: HomeAssistant, rig) -> None:
    """set_brightness sends the LEDs' own picture again: placing it a second time would mirror it back."""
    engine, link, time, _library, _entry = rig
    await engine.set_view({"mirror": True})
    await engine.play({"type": "picture", "frame": corner_picture()})
    await settle(engine, time)
    on_leds = list(engine.last_frame)
    assert lit(on_leds) == {(19, 0), (0, 19)}
    await run_out(time, engine.set_brightness(40))
    assert engine.last_frame == on_leds


async def test_the_speed_test_uses_the_whole_matrix(hass: HomeAssistant, rig) -> None:
    """Its white border checks every LED keeps its light; a visible area would cut the border off."""
    engine, link, time, _library, _entry = rig
    await engine.set_view({"x": 5, "y": 5, "width": 10, "height": 10, "mirror": True})
    await run_out(time, engine.speed_test(profile="fast", frames=1))
    assert all(engine.last_frame[i] == 255 for i in range(20))


async def test_the_colour_test_shows_every_unknown_value_once(hass: HomeAssistant, rig) -> None:
    """The LEDs get the values as they are, and the well-known colours in the top row tell which way round a photo is."""
    engine, link, time, _library, _entry = rig
    await engine.set_view({"x": 5, "y": 5, "width": 10, "height": 10, "mirror": True})
    await run_out(time, engine.color_test())
    sent = {}
    for _at, message in link.sent:
        if message[1] == proto.CMD_PIXELS:
            triplets = message[4:-1]
            sent |= {int.from_bytes(triplets[i : i + 2], "big"): triplets[i + 2] for i in range(0, len(triplets), 3)}
    rows = [[sent[x * 20 + y] for x in range(20)] for y in range(20)]  # the wire counts down the columns
    assert rows[0] == rows[1] == [v for v in (0, 15, 30, 60, 90, 120, 145, 160, 180, 255) for _ in range(2)]
    assert set(rows[2]) == set(rows[19]) == {OFF}
    below = [v for y in range(3, 19, 2) for v in rows[y][::2]]
    assert below == [*range(181, 254), *[OFF] * 6, 255]
    assert all(rows[y] == rows[y + 1] and rows[y][::2] == rows[y][1::2] for y in range(3, 19, 2))
    assert engine.status["state"] == "idle" and engine.status["error"] is None

    before = len(link.sent)
    await engine.play({"type": "picture", "frame": frame_of(30)})
    await settle(engine, time)
    assert set(engine.last_frame) == {30, OFF} and len(link.sent) > before  # the next picture replaces all of it


async def test_a_playlist_steps_size_and_position_win_over_the_curtains(hass: HomeAssistant, rig) -> None:
    engine, link, time, library, _entry = rig
    item = await library.save_item("Red", {"type": "picture", "frame": frame_of(0)})
    await engine.play_playlist(
        {"name": "Corner", "steps": [{"item": item["id"], "seconds": 10, "place": {"size": 5, "x": 0, "y": 0}}], "loop": False}
    )
    await first_upload(link, time)
    assert lit(engine.last_frame) == {(x, y) for x in range(5) for y in range(5)}


async def test_an_items_own_placement_applies_when_it_plays(hass: HomeAssistant, rig) -> None:
    """A drawing keeps where it was drawn: the Draw tab saves it with size "original" at 0, 0."""
    engine, link, time, library, _entry = rig
    await engine.set_view({"x": 3, "y": 5, "width": 15, "height": 15})
    drawing = {"type": "picture", "frame": corner_picture(), "place": {"size": "original", "x": 0, "y": 0}}
    item = await library.save_item("Drawn in the window", drawing)
    await engine.play({"type": "item", "id": item["id"]})
    await settle(engine, time)
    # The corner pixels lie outside the area; as drawn, nothing is shrunk into it.
    assert lit(engine.last_frame) == set()

    inside = [OFF] * 400
    inside[10 * 20 + 10] = 30
    await engine.play({"type": "picture", "frame": inside, "place": {"size": "original", "x": 0, "y": 0}})
    await settle(engine, time)
    assert lit(engine.last_frame) == {(10, 10)}


async def test_the_view_is_saved_with_the_curtain_and_read_after_a_restart(hass: HomeAssistant, rig) -> None:
    engine, link, time, _library, entry = rig
    await engine.set_view(WINDOW)
    assert entry.options["view"] == CurtainView.from_dict(WINDOW).as_dict()
    again = CurtainEngine(hass, FakeLink(time, HOME), "Home curtain", entry.entry_id)
    assert again.view == CurtainView.from_dict(WINDOW)
    assert again.snapshot()["view"] == CurtainView.from_dict(WINDOW).as_dict()


async def test_a_wrong_view_is_refused_and_nothing_changes(hass: HomeAssistant, rig) -> None:
    engine, link, time, _library, entry = rig
    with pytest.raises(ValueError):
        await engine.set_view({"x": 10, "width": 15})
    assert engine.view == CurtainView()
    assert "view" not in entry.options


async def test_a_saved_view_that_no_longer_reads_keeps_the_whole_curtain_and_says_so(
    hass: HomeAssistant, rig, caplog: pytest.LogCaptureFixture
) -> None:
    engine, link, time, _library, entry = rig
    hass.config_entries.async_update_entry(entry, options={"view": {"x": 99}})
    with caplog.at_level(logging.WARNING):
        again = CurtainEngine(hass, FakeLink(time, HOME), "Home curtain", entry.entry_id)
    assert again.view == CurtainView()
    assert "visible area" in caplog.text
    # The stored value is left for the owner to fix; it is not overwritten.
    assert entry.options["view"] == {"x": 99}


async def test_saving_the_view_moves_the_picture_on_show_at_once(hass: HomeAssistant, rig) -> None:
    engine, link, time, _library, _entry = rig
    await engine.play({"type": "picture", "frame": corner_picture()})
    await settle(engine, time)
    assert lit(engine.last_frame) == {(0, 0), (19, 19)}
    await run_out(time, engine.set_view({"mirror": True}))
    assert lit(engine.last_frame) == {(19, 0), (0, 19)}


async def test_a_new_brightness_keeps_the_speed_of_a_moving_picture(hass: HomeAssistant, rig) -> None:
    """Found while adding the view: the re-send after a brightness change went out at speed 50, whatever
    speed the picture moved at."""
    engine, link, time, _library, _entry = rig
    await engine.play({"type": "picture", "frame": frame_of(30), "movement": "loop_left", "speed": 90})
    await first_upload(link, time)
    await settle(engine, time)
    await run_out(time, engine.set_brightness(40))
    assert show_packets(link)[-1] == [MOVEMENTS["loop_left"], 40, 90, 1]
