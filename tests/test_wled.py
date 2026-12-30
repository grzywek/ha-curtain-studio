"""The stream to a WLED controller, on virtual time against a fake one that behaves like version 16.1."""

from __future__ import annotations

import copy
from itertools import pairwise

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.lamps import FAILED, IDLE, NOT_REACHED, PLAYING, TAKEN
from custom_components.curtain_studio.wled import WledStream, web
from custom_components.curtain_studio.wled_protocol import END, advice, look, packets, takes_white, with_white

from .fakes import FakeTime
from .lamp_fakes import HOST, FakeWled


@pytest.fixture
def time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def wled(time: FakeTime) -> FakeWled:
    return FakeWled(time)


@pytest.fixture
async def stream(hass: HomeAssistant, time: FakeTime, wled: FakeWled):
    stream = WledStream(hass, HOST, time=time, connect=wled.connect, fetch=wled.fetch)
    yield stream
    await stream.stop()


def running(time: FakeTime, pixels: int = 100):
    """A picture that changes all the time: its first value is the hundredths of a second."""
    return lambda: bytes([int(time.now() * 100) % 256]) + bytes(pixels * 3 - 1)


# ------------------------------------------------------------------ packets
def test_a_long_strip_takes_several_packets_and_the_last_one_shows_them() -> None:
    rgb = bytes(range(250)) * 8
    sent = packets(rgb, 7, first=100)
    assert [len(p) for p in sent] == [1450, 570]
    assert sent[0][:10] == bytes([0x40, 7, 0x0B, 1]) + (300).to_bytes(4, "big") + (1440).to_bytes(2, "big")
    assert sent[1][:10] == bytes([0x41, 7, 0x0B, 1]) + (1740).to_bytes(4, "big") + (560).to_bytes(2, "big")
    assert sent[0][10:] + sent[1][10:] == rgb


def test_the_white_goes_with_the_colours() -> None:
    """White light comes from the white LEDs, and nothing is added. In a clear colour, they only give so much that WLED does not add white itself: on
    2026-12-30 the owner saw a yellow veil over the colours."""
    assert with_white(bytes((255, 200, 180, 90, 0, 40, 60, 60, 60))) == bytes((181, 126, 106, 74, 90, 0, 40, 0, 0, 0, 0, 60))
    assert with_white(bytes((200, 120, 80, 0, 0, 0))) == bytes((199, 119, 79, 1, 0, 0, 0, 0))
    # In a dim colour, one step of the white LEDs would cover it (the owner, 2026-12-30). What the three colours share is left out, or Dual would add it.
    assert with_white(bytes((9, 5, 2, 6, 6, 5))) == bytes((7, 3, 0, 0, 3, 3, 2, 3))
    sent = packets(bytes((9, 9, 9)) * 500, 3, first=10, white=True)
    assert [p[:10] for p in sent] == [
        bytes([0x40, 3, 0x1B, 1]) + (40).to_bytes(4, "big") + (1440).to_bytes(2, "big"),
        bytes([0x41, 3, 0x1B, 1]) + (1480).to_bytes(4, "big") + (560).to_bytes(2, "big"),
    ]
    assert sent[0][10:] + sent[1][10:] == bytes((0, 0, 0, 9)) * 500


@pytest.mark.parametrize(
    ("whole", "outputs", "takes"),
    [
        (255, [(32, 3)], True),
        (255, [(32, 0), (30, 3)], True),
        (3, [(32, 2)], True),  # one setting for all outputs wins
        (2, [(32, 3)], False),  # Accurate works the white out again, from colours that have none left
        (255, [(32, 2)], False),
        (255, [(32, 3), (22, 0)], False),  # a strip without white LEDs would lose it
        (255, [(22, 0)], False),
        (255, [], False),
    ],
)
def test_the_white_is_sent_only_where_it_arrives(whole: int, outputs: list[tuple[int, int]], takes: bool) -> None:
    assert takes_white({"hw": {"led": {"rgbwm": whole, "ins": [{"type": kind, "rgbwm": mode} for kind, mode in outputs]}}}) is takes


@pytest.mark.parametrize(("kind", "mode"), [(32, 0), (32, 2), (32, 3), (22, 0)])
async def test_a_pale_colour_shines_as_it_was_drawn(time: FakeTime, wled: FakeWled, stream: WledStream, kind: int, mode: int) -> None:
    """2026-12-29: the owner's strip is his kitchen light too. The setting that made pale colours right (Accurate) took the white slider away from Home
    Assistant, and with the one that keeps it (Dual) WLED adds the white on top of the colours, unless Curtain Studio sends it."""
    wled.config["hw"]["led"]["ins"][0].update(type=kind, rgbwm=mode)
    pale = bytes((200, 120, 80)) * 100
    stream.start(lambda: pale)
    await time.advance(1)
    assert wled.shown[-1][1] == pale


# ------------------------------------------------------------------ the pace
async def test_pictures_leave_in_even_slots(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stream.start(running(time))
    await time.advance(10)
    at = [when for when, _ in wled.shown]
    assert len(at) == pytest.approx(300, abs=2)
    assert max(b - a for a, b in pairwise(at)) == pytest.approx(1 / 30, abs=1e-6)


async def test_a_late_wake_up_does_not_slow_the_stream_down(hass: HomeAssistant, wled: FakeWled, time: FakeTime) -> None:
    """Every wait ends some milliseconds late in Home Assistant. Counted from the last picture, only 27 a second would leave."""

    class Late(FakeTime):
        async def sleep(self, seconds: float) -> None:
            await super().sleep(seconds + 0.004)

    late = Late()
    late_wled = FakeWled(late)
    stream = WledStream(hass, HOST, time=late, connect=late_wled.connect, fetch=late_wled.fetch)
    stream.start(running(late))
    await late.advance(10)
    assert len(late_wled.shown) >= 298
    await stream.stop()


async def test_after_a_pause_of_the_computer_the_pictures_do_not_rush(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stops = iter([0.0] * 30 + [0.5])

    async def sleep(seconds: float, ask=time.sleep) -> None:
        await ask(seconds + next(stops, 0.0))

    time.sleep = sleep
    stream.start(running(time))
    await time.advance(3)
    assert min(b - a for (a, _), (b, _) in pairwise(wled.shown)) > 0.03


async def test_a_picture_that_stays_is_sent_now_and_then(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    """Often enough that WLED does not end the stream, and twice at first in case one gets lost."""
    stream.start(lambda: bytes([9]) * 300)
    await time.advance(10)
    at = [when for when, _ in wled.shown]
    assert at[1] - at[0] == pytest.approx(1 / 30)
    assert 20 <= len(at) <= 24
    assert wled.live


# ------------------------------------------------------------------ the end
async def test_the_strip_has_its_own_light_back_as_soon_as_the_stream_ends(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stream.start(running(time))
    await time.advance(1)
    assert wled.live
    await stream.stop()
    assert not wled.live and stream.state == IDLE
    assert [data for _, port, data in wled.packets if port == 21324] == [END, END]
    sent = len(wled.packets)
    await time.advance(5)
    assert len(wled.packets) == sent


async def test_the_end_goes_to_the_port_that_the_controller_names(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    async def fetch(path: str, ask=wled.fetch) -> dict:
        return {**await ask(path), **({"udpport": 21999} if path == "/json/info" else {})}

    stream._fetch = fetch
    stream.start(running(time))
    await time.advance(1)
    wled.online = False  # the fake knows only its usual port
    await stream.stop()
    assert wled.open_ports == [4048, 21999]


async def test_wled_goes_back_by_itself_when_home_assistant_is_gone(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stream.start(running(time))
    await time.advance(1)
    for task in stream._tasks:
        task.cancel()
    await time.advance(2)
    assert wled.live
    await time.advance(1)
    assert not wled.live


async def test_a_stream_that_never_got_going_sends_no_end(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    await stream.stop()
    assert wled.packets == [] and wled.open_ports == []


# ------------------------------------------------------------------ somebody else
@pytest.mark.parametrize(
    "change",
    [
        {"on": False},
        {"bri": 10},
        {"override": 1},
        {"segments": [{"id": 0, "on": True, "bri": 255, "fx": 9, "pal": 0, "col": [[255, 160, 0]], "cct": 127}]},
        {"segments": [{"id": 0, "on": True, "bri": 255, "fx": 0, "pal": 0, "col": [[0, 160, 0]], "cct": 127}]},
    ],
)
async def test_a_strip_that_somebody_uses_is_left_alone(time: FakeTime, wled: FakeWled, stream: WledStream, change: dict) -> None:
    stream.start(running(time))
    await time.advance(3)
    assert stream.state == PLAYING and wled.live
    for key, value in change.items():
        setattr(wled, key, value)
    await time.advance(1.1)
    assert stream.state == TAKEN and not wled.live
    sent = len(wled.packets)
    stream.start(running(time))
    await time.advance(3)
    assert len(wled.packets) == sent, "not before the next song, which has a stream of its own"


async def test_what_wled_changes_by_itself_takes_nothing_away(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stream.start(running(time))
    await time.advance(3)
    wled.segments[0]["frz"] = True
    await time.advance(3)
    assert stream.state == PLAYING


async def test_a_playlist_on_the_controller_goes_on_below_the_stream(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    wled.playlist = 3
    stream.start(running(time))
    await time.advance(3)
    wled.segments[0]["fx"], wled.bri = 44, 60
    await time.advance(3)
    assert stream.state == PLAYING
    wled.on = False
    await time.advance(1.1)
    assert stream.state == TAKEN


# ------------------------------------------------------------------ not there
async def test_an_address_that_does_not_exist_is_said_and_tried_again(hass: HomeAssistant, time: FakeTime, wled: FakeWled) -> None:
    told = []
    stream = WledStream(hass, "nowhere.local", time=time, connect=wled.connect, fetch=wled.fetch, changed=lambda: told.append(stream.state))
    wled.answers = False
    stream.start(running(time))
    await time.advance(1)
    assert stream.state == NOT_REACHED and "Cannot reach" in stream.problem
    stream.host = HOST
    wled.answers = True
    await time.advance(6)
    assert stream.state == PLAYING and wled.live and told[-1] == PLAYING
    await stream.stop()


async def test_a_controller_without_power_comes_back_into_the_song(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    """After its restart it has its start settings. Nobody chose them now, so the strip still belongs to the song."""
    stream.start(running(time))
    await time.advance(3)
    wled.online = False
    await time.advance(4)
    assert stream.state == NOT_REACHED and "does not answer" in stream.problem
    wled.online, wled.booted_at, wled.bri, wled.live_until = True, time.now(), 40, -1.0
    await time.advance(2)
    assert stream.state == PLAYING and wled.live


async def test_a_change_during_a_gap_in_the_network_still_counts(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stream.start(running(time))
    await time.advance(3)
    wled.answers = False
    await time.advance(2)
    wled.answers, wled.on = True, False
    await time.advance(1.1)
    assert stream.state == TAKEN


async def test_one_lost_answer_is_no_trouble(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    stream.start(running(time))
    await time.advance(3)
    wled.answers = False
    await time.advance(1)
    wled.answers = True
    await time.advance(1)
    assert stream.state == PLAYING and stream.problem == ""


async def test_a_computer_that_is_no_wled_is_named_once(time: FakeTime, wled: FakeWled, stream: WledStream, caplog) -> None:
    refuse = []

    async def connect(host: str, port: int, refused):
        refuse.append(refused)
        return await wled.connect(host, port, refused)

    stream._connect = connect
    stream.start(running(time))
    await time.advance(0.5)
    for _ in range(10):
        refuse[0](ConnectionRefusedError())
        await time.advance(0.5)
    assert stream.state == NOT_REACHED and "WLED controller" in stream.problem
    assert sum("DDP" in record.message for record in caplog.records) == 1


async def test_a_slow_web_server_does_not_hold_up_the_pictures(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    async def slow(path: str, ask=wled.fetch) -> dict:
        await time.sleep(1.5)
        return await ask(path)

    stream._fetch = slow
    stream.start(running(time))
    await time.advance(6)
    assert max(b - a for (a, _), (b, _) in pairwise(wled.shown)) < 0.034


async def test_a_mistake_in_a_picture_gives_the_strip_back(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    pictures = iter([bytes(300), bytes([1]) * 300])
    stream.start(lambda: next(pictures))
    await time.advance(1)
    assert stream.state == FAILED and stream.problem and not wled.live


async def test_a_network_that_takes_nothing_gets_no_queue(time: FakeTime, wled: FakeWled, stream: WledStream) -> None:
    async def connect(host: str, port: int, refused):
        socket = await wled.connect(host, port, refused)
        socket.get_write_buffer_size = lambda: 1400 if 2 < time.now() - 1000 < 4 else 0
        return socket

    stream._connect = connect
    stream.start(running(time))
    await time.advance(6)
    at = [when - 1000 for when, _ in wled.shown]
    assert not [t for t in at if 2 < t < 4] and len([t for t in at if t >= 4]) >= 58


# ------------------------------------------------------------------ over HTTP, and its settings
async def test_the_state_is_read_from_the_controllers_web_server(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(f"http://{HOST}:81/json/state", json={"on": True, "bri": 3})
    aioclient_mock.get(f"http://{HOST}:81/json/info", json=[1])
    fetch = web(hass, HOST, 81)
    assert await fetch("/json/state") == {"on": True, "bri": 3}
    with pytest.raises(ValueError):
        await fetch("/json/info")


def test_a_controller_that_is_set_up_well_needs_no_advice(wled: FakeWled) -> None:
    assert advice({"leds": {"count": 100}}, wled.config, 100) == []


@pytest.mark.parametrize(
    ("place", "value", "says"),
    [
        (("if", "live", "en"), False, "Receive UDP realtime"),
        (("if", "live", "mso"), True, "main segment"),
        (("if", "live", "maxbri"), False, "Force max brightness"),
        (("if", "live", "no-gc"), False, "gamma"),
        (("if", "live", "offset"), 3, "3 LEDs"),
        (("if", "live", "dmx"), {"addr": 4}, "DMX start address"),
        (("if", "live", "timeout"), 5, "Timeout"),
        (("hw", "led", "maxpwr"), 0, "limiter"),
        (("hw", "led", "ins"), [{"type": 32, "rgbwm": 0, "maxpwr": 0}, {"type": 22, "rgbwm": 0, "maxpwr": 0}], "Dual"),
    ],
)
def test_a_wrong_setting_is_named(wled: FakeWled, place: tuple[str, ...], value: object, says: str) -> None:
    config = copy.deepcopy(wled.config)
    part = config
    for key in place[:-1]:
        part = part[key]
    part[place[-1]] = value
    found = advice({"leds": {"count": 100}}, config, 100)
    assert len(found) == 1 and says in found[0]


def test_too_few_pixels_are_named() -> None:
    assert any("100 LEDs in total, but the lamps need 160" in line for line in advice({"leds": {"count": 100}}, {}, 160))


def test_an_answer_without_the_usual_fields_is_no_mistake() -> None:
    assert look({}) == (None, -1, None, ())
    assert look({"pl": "?", "seg": None}) == (None, -1, None, ())
