"""The light test (docs/adr/041): every lamp has its turn, then all play in time with the music, until somebody stops it.

The owner on 2026-12-30: "that will answer whether the Hue lamps work and whether everything comes together in the beat"."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio import light_test_light as light, light_test_score as song, light_test_sound as sound
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.light_test import KEY, OFF, PLAYING, LightTest
from custom_components.curtain_studio.lighting import Lighting
from custom_components.curtain_studio.place import Place
from custom_components.curtain_studio.light_test_score import BEAT_S, LOOP_S
from custom_components.curtain_studio.wire import PICTURE_S

from .fakes import FakeScenes
from .lamp_fakes import HOST, FakeBulbs, FakeWled
from .ma_fakes import MA_PLAYER
from .test_choreography_plays import SCENE, rig, stage, wired  # noqa: F401 - fixtures
from .test_wired_player import BOARD

STRIP = {"id": "shelf", "name": "Shelf", "wled": {"host": HOST, "pixels": 10}, "cells": 10, "strength": 0.1}
SPOTS = [{"id": f"spot-{n}", "name": f"Spot {n}", "light": f"light.spot_{n}", "strength": 0.1} for n in (1, 2)]
LAMPS = [STRIP, *SPOTS]
LATE = 2.3  # seconds from the player's report until the speaker plays it


class Ears:
    """A listener that knows where in the piece the sound is."""

    def __init__(self, time) -> None:
        self.time, self.zero, self.there, self.asked = time, None, True, 0

    def has(self, player: str) -> bool:
        return self.there

    finds_places = has

    async def place(self, player: str, bands: bytes, since: float, until: float, near: float) -> Place | None:
        assert bands.startswith(b"\x93NUMPY") and 0 <= near < LOOP_S and until - since >= 2.99
        self.asked += 1
        loop = int((since - self.zero) // LOOP_S)
        return Place(self.zero + loop * LOOP_S, 0.97, 0.3)


@pytest.fixture
async def room(hass: HomeAssistant, stage):  # noqa: F811
    """The living room: a curtain by wire, a strip, two lamps and a speaker."""
    stage.wled, stage.bulbs, stage.scenes = FakeWled(stage.time, 10), FakeBulbs(hass, stage.time), FakeScenes(hass)
    for spot in SPOTS:
        stage.bulbs.add(spot["light"], ["color_temp", "xy"])
    stage.lighting = Lighting(hass, stage.choreographies, stage.time, connect=stage.wled.connect, fetch=lambda host, port: stage.wled.fetch)
    await stage.lighting.async_load()
    stage.manager.lighting = stage.lighting
    await stage.lighting.save_lamps(LAMPS)
    await stage.lighting.set_mode("party", accept_warning=True)
    await stage.lighting.set_mode("calm")
    stage.ears, stage.calls = Ears(stage.time), []
    stage.test = LightTest(hass, stage.store, stage.manager, stage.lighting, stage.choreographies, stage.ears, stage.auto)
    hass.states.async_set(MA_PLAYER, "idle", {"friendly_name": "Speaker", "mass_player_type": "player"})

    async def play(call) -> None:
        stage.calls.append(call.data["media_content_id"])
        stage.ears.zero = stage.time.now() + LATE
        shows(hass, stage)

    async def stop(call) -> None:
        stage.calls.append("stop")
        hass.states.async_set(MA_PLAYER, "idle", {"friendly_name": "Speaker", "mass_player_type": "player"})

    hass.services.async_register("media_player", "play_media", play)
    hass.services.async_register("media_player", "media_stop", stop)
    hass.config.internal_url = "http://192.0.2.5:8123"
    yield stage
    await stage.test.shutdown()
    await stage.lighting.shutdown()


def shows(hass: HomeAssistant, stage, title: str = sound.NAME, position: float = 0.0, state: str = "playing") -> None:  # noqa: F811
    hass.states.async_set(MA_PLAYER, state, {
        "friendly_name": "Speaker", "mass_player_type": "player", "media_content_id": f"builtin://track/{title}", "media_title": title,
        "media_duration": LOOP_S * sound.LOOPS, "media_position": position, "media_position_updated_at": stage.time.utcnow(),
    })


async def until(stage, state: str) -> None:  # noqa: F811
    for _ in range(200):
        if stage.test.state == state:
            return
        await stage.time.advance(0.25)
    raise AssertionError(stage.test.status())


def heard(stage, second: float) -> float:  # noqa: F811
    """When second `second` of the piece is heard."""
    return stage.ears.zero + second


# ------------------------------------------------------------------ the piece
def test_the_piece_is_about_a_minute_long_and_fits_the_pictures() -> None:
    assert LOOP_S == pytest.approx(70.4) and song.BEAT_S * 15 == pytest.approx(8)
    assert all(LOOP_S * rate == pytest.approx(round(LOOP_S * rate)) for rate in (light.FPS, light.RATE))
    notes = song.notes()
    assert all(0 <= note.at < song.BARS * 4 and 28 <= note.pitch <= 96 and 0 < note.force <= 1 for note in notes)
    assert min(hit.at for hit in (*song.kicks(), *song.claps(), *song.hats())) >= song.bar(song.INTRO)


def test_the_sound_was_made_from_this_score() -> None:
    """A new score needs a new sound: tools/light_test/render.py. It also checks that the file is the piece, at the right time."""
    assert sound.SCORE_PATH.read_text().strip() == song.fingerprint()


def test_the_loop_is_a_whole_number_of_frames_that_need_none_before_them() -> None:
    """So it can follow itself without a gap."""
    loop, at, count = sound.load(), 0, 0
    while at < len(loop):
        assert loop[at : at + 2] == b"\xff\xfb" and loop[at + 2] & 0xFC == 0xD0, "MPEG 1 layer 3 without checksum, 256 kbit/s, 44.1 kHz"
        assert loop[at + 4] == 0 and loop[at + 5] < 0x80, "this frame needs data of the one before"
        at += 144 * 256_000 // 44_100 + (loop[at + 2] >> 1 & 1)
        count += 1
    assert at == len(loop) and count * 1152 / 44_100 == pytest.approx(LOOP_S)


def test_the_file_repeats_the_loop_and_can_be_read_from_anywhere() -> None:
    loop = bytes(range(200)) * 700
    whole = b"".join(sound.pieces(loop, 0, len(loop) * sound.LOOPS))
    assert whole == loop * sound.LOOPS
    assert all(b"".join(sound.pieces(loop, a, b)) == whole[a:b] for a, b in ((0, 10), (30, 100), (len(loop) - 5, len(loop) + 300), (200_000, 420_000)))


async def test_music_assistant_can_fetch_it(hass: HomeAssistant, hass_client_no_auth) -> None:
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    await async_setup_component(hass, "http", {})
    hass.http.register_view(sound.LightTestView())
    client = await hass_client_no_auth()
    size = len(sound.load()) * sound.LOOPS
    answer = await client.get(sound.URL, headers={"Range": "bytes=0-99"})
    assert answer.status == 206 and answer.headers["Content-Range"] == f"bytes 0-99/{size}" and (await answer.read())[:2] == b"\xff\xfb"
    answer = await client.get(sound.URL, headers={"Range": f"bytes={size}-"})
    assert answer.status == 416


# ------------------------------------------------------------------ the light
TURNS_AT = song.bar(song.INTRO)  # the beat with which the first turn begins


def test_everything_is_dark_before_the_first_turn() -> None:
    file = light.lights(LAMPS, 1)
    party = file.modes["party"]
    last = round(TURNS_AT * BEAT_S * light.RATE)
    assert last / light.RATE > 6 and not any(max(party.moment(n, file.by_id[lamp["id"]])) for n in range(last) for lamp in LAMPS)
    assert not light.pictures(LAMPS)[: round(TURNS_AT * BEAT_S * light.FPS) * 1200].strip(b"\0")
    assert light.says(LAMPS, 0) == light.says(LAMPS, 6.3) == "All lights off" and light.says(LAMPS, 6.5) == "Curtain"


def test_each_lamp_has_its_turn_alone_and_shows_all_it_can() -> None:
    file = light.lights(LAMPS, 1)
    party = file.modes["party"]
    curtain = light.pictures(LAMPS)
    names = [turn.name for turn in light.turns(LAMPS)]
    assert names == ["Curtain", "Shelf", "Spot 1", "Spot 2", "All lights", "All lights", "All lights"]
    for number, lamp in enumerate(LAMPS, 1):
        first, last = (round((TURNS_AT + 8 * n) * BEAT_S * light.RATE) for n in (number, number + 1))
        for other in LAMPS:
            lit = max(max(party.moment(n, file.by_id[other["id"]])) for n in range(first, last))
            assert (lit > 200) == (other is lamp), (lamp["id"], other["id"])
        seen = [tuple(party.moment(n, file.by_id[lamp["id"]])[:3]) for n in range(first, last)]
        assert {(255, 0, 0), (0, 255, 0), (0, 0, 255)} <= set(seen)
        flashes = [n for n, (a, b) in enumerate(zip(seen, seen[1:], strict=False)) if max(b) > 200 and max(a) < 20]
        assert len(flashes) == 7, "three colours after the first one, and four flashes"
        assert not any(curtain[n * 1200 : (n + 1) * 1200].strip(b"\0") for n in range(round(first / 2), round(last / 2)))
    assert max(sum(curtain[n * 1200 : (n + 1) * 1200]) for n in range(len(curtain) // 1200)) <= 68_000, "what the curtain can give"


def test_the_drum_and_the_lamps_begin_at_the_same_moment() -> None:
    file = light.lights(LAMPS, 1)
    party, spots = file.modes["party"], [file.by_id[spot["id"]] for spot in SPOTS]
    for hit in song.kicks():
        n = round(hit.at * BEAT_S * light.RATE)
        assert any(max(party.moment(n, spot)) > 200 for spot in spots) and all(max(party.moment(n - 1, spot)) == 0 for spot in spots)


def test_more_lamps_than_turns_share_the_last_ones() -> None:
    many = [{"id": f"l{n}", "name": f"L{n}", "light": f"light.l{n}"} for n in range(9)]
    turns = light.turns(many)
    assert len(turns) == song.LAMPS and frozenset().union(*(turn.who for turn in turns)) == {light.CURTAIN, *(lamp["id"] for lamp in many)}
    assert light.says(many, 7) == "Curtain" and light.says(many, 40) == "All lights, with the music"


# ------------------------------------------------------------------ the test
async def test_everything_goes_off_before_the_first_sound(hass: HomeAssistant, room) -> None:
    """The owner on 2026-12-30: "it does not switch off all lights and the curtain first" and "it should switch everything off before the first sounds". The
    lights had waited for the listener, and the curtain missed its turn in the first round."""
    for spot in SPOTS:
        assert hass.states.get(spot["light"]).state == "on"
    await room.test.start()
    await room.time.run_until(heard(room, -0.5))
    assert room.test.state == PLAYING and room.test.status()["now"] == "All lights off"
    assert "Listening" in room.test.status()["timing"]
    assert [room.bulbs.of(spot["light"])[-1][1] for spot in SPOTS] == ["turn_off", "turn_off"]
    assert room.wled.live and not any(room.wled.at(room.time.now()))
    assert not any(room.board.rows(len(room.board.times) - 1))
    await room.time.run_until(heard(room, TURNS_AT * BEAT_S - 0.1))
    assert room.test.status()["timing"] == "The lights follow the sound itself.", "the place is known before the first turn"
    dark = len(room.board.times)
    await room.time.run_until(heard(room, (TURNS_AT + 4) * BEAT_S))
    lit = [room.board.times[n] for n in range(dark, len(room.board.times)) if any(room.board.rows(n))]
    assert lit and lit[0] == pytest.approx(heard(room, TURNS_AT * BEAT_S), abs=0.15), "the curtain has the first turn"


async def test_every_light_comes_when_its_note_is_heard(hass: HomeAssistant, room) -> None:
    """The player says that the piece plays 2.3 s before anybody hears it. The listener knows better."""
    await room.test.start()
    assert room.calls == ["http://192.0.2.5:8123/curtain-studio-light-test.mp3"]
    await until(room, PLAYING)
    assert room.time.now() < heard(room, 0), "the lights do not wait for the listener"
    await room.time.run_until(heard(room, 50))
    assert room.test.status()["timing"] == "The lights follow the sound itself."
    assert room.test.status()["now"] == "All lights, with the music"
    # the strip: its turn is the second one
    lit = [at for at, pixels in room.wled.shown if max(pixels) > 100]
    assert lit[0] == pytest.approx(heard(room, (TURNS_AT + 8) * BEAT_S), abs=0.05)
    # a lamp in Home Assistant: on with the drum, off soon after
    kicks = [heard(room, hit.at * BEAT_S) for hit in song.kicks()]
    on = [at for spot in SPOTS for at, service, data in room.bulbs.of(spot["light"], heard(room, song.bar(song.A) * BEAT_S - 0.1)) if service == "turn_on"]
    assert len(on) >= 8 and all(min(abs(at - kick) for kick in kicks) < 0.03 for at in on)
    # and the curtain: the first picture of the white line under the keys
    rows = [(at, room.board.rows(k)) for k, at in enumerate(room.board.times)]
    hits = [at + PICTURE_S for (a, before), (at, now) in zip(rows, rows[1:], strict=False) if min(now[-60:]) > 20 and min(before[-60:]) == 0 and at > heard(room, song.bar(song.A) * BEAT_S)]
    assert len(hits) > 5 and all(min(abs(at - kick) for kick in kicks) < 0.09 for at in hits)


async def test_it_looks_the_same_in_every_mode_and_leaves_no_trace(hass: HomeAssistant, room) -> None:
    await room.lighting.set_levels("calm", brightness=5)
    await room.test.start()
    await until(room, PLAYING)
    await room.time.run_until(heard(room, 14))
    assert max(max(pixels) for _at, pixels in room.wled.shown) == 255
    await room.lighting.set_mode("normal")
    await room.time.run_until(heard(room, 15))
    assert room.lighting.mode == "normal" and room.test.state == PLAYING
    await room.test.stop()
    assert room.calls[-1] == "stop" and room.test.state == OFF and KEY not in room.choreographies.builtin and room.manager.testing is None
    await room.time.advance(3)
    assert not room.manager.running_on(MA_PLAYER) and room.lighting.runner is None
    assert room.test.status()["now"] == "" and room.test.problem == ""


async def test_it_goes_on_until_it_is_stopped(hass: HomeAssistant, room) -> None:
    """The file is over after ten rounds. Then it begins again."""
    await room.test.start()
    await until(room, PLAYING)
    await room.time.run_until(heard(room, 5))
    shows(hass, room, position=1.5 * LOOP_S)  # in the second round, the same light comes again
    room.ears.zero = room.time.now() - 1.5 * LOOP_S + LATE
    await room.time.advance(5)
    assert room.test.state == PLAYING and room.test.status()["now"] == "All lights, with the music"
    shows(hass, room, position=LOOP_S * sound.LOOPS - 2)
    room.ears.zero = room.time.now() - (LOOP_S * sound.LOOPS - 2) + LATE
    await room.time.advance(5)
    hass.states.async_set(MA_PLAYER, "idle", {"friendly_name": "Speaker", "mass_player_type": "player"})
    await room.time.advance(2)
    assert len(room.calls) == 2 and room.test.state != OFF
    await until(room, PLAYING)


async def test_songs_get_no_lights_meanwhile_and_get_them_back(hass: HomeAssistant, room, caplog: pytest.LogCaptureFixture) -> None:
    await room.test.start()
    await until(room, PLAYING)
    await room.time.advance(10)
    (runner,) = room.manager.runners.values()
    assert runner.trigger == "light_test"
    shows(hass, room, title="Neon Harbour")  # somebody starts a song
    await room.time.advance(3)
    assert room.test.state == OFF and "stop" not in room.calls, "the song plays on"
    assert all(each.trigger != "light_test" for each in room.manager.runners.values()) and room.manager.testing is None
    await room.time.advance(3)
    assert "job failed" not in caplog.text, "the curtain does not go on with the test, whose pictures are gone"


async def test_without_a_listener_the_delay_of_the_speaker_counts(hass: HomeAssistant, room) -> None:
    room.ears.there = False
    await room.store.save_settings({"players": {MA_PLAYER: {"offset_ms": round(LATE * 1000)}}})
    await room.test.start()
    await until(room, PLAYING)
    assert room.time.now() < heard(room, 1)
    assert room.test.status()["timing"] == f"The lights use the delay set for this speaker: {LATE:.2f} s."
    await room.time.run_until(heard(room, 13))
    lit = [at for at, pixels in room.wled.shown if max(pixels) > 100]
    assert lit[0] == pytest.approx(heard(room, (TURNS_AT + 8) * BEAT_S), abs=0.08)


async def test_a_listener_that_hears_nothing_does_not_hold_it_up(hass: HomeAssistant, room, monkeypatch) -> None:
    async def nothing(*_args) -> None:
        return None

    monkeypatch.setattr(room.ears, "place", nothing)
    await room.test.start()
    await until(room, PLAYING)
    assert room.time.now() < room.ears.zero
    await room.time.advance(15)
    assert room.test.status()["timing"].startswith("The lights use the delay set for this speaker")


async def test_it_says_what_is_missing(hass: HomeAssistant, room, monkeypatch) -> None:
    room.lighting.party_accepted = False
    with pytest.raises(ValueError, match="confirm its warning"):
        await room.test.start()
    room.lighting.party_accepted = True
    hass.states.async_set(MA_PLAYER, "unavailable")
    with pytest.raises(ValueError, match="Auto shows"):
        await room.test.start()
    assert room.test.status()["ready"] is False and room.calls == []


async def test_a_speaker_that_does_not_play_ends_the_test(hass: HomeAssistant, room) -> None:
    async def silent(call) -> None:
        room.calls.append("tried")

    hass.services.async_register("media_player", "play_media", silent)
    await room.test.start()
    await room.time.advance(40)
    assert room.test.state == OFF and room.test.problem.startswith("The light test stopped: The speaker didn't start playing the music.")
