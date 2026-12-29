"""The page Sync (docs/adr/030).

Order (owner, 2026-12-28): "at times I had the impression that something drifted apart, and I didn't know where to start checking". So the page has
to say how far the lights are from the sound, what each part of the show follows, how well its devices are reached, and what to look at first."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.curtain_studio import network
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.network import BINS, Network, PingImpossible, Series, host_of, local_address, of_pings, signal_level, worst_of
from custom_components.curtain_studio.sync_watch import SyncWatch
from custom_components.curtain_studio.ws_sync import SYNC_WS

from .ma_fakes import MA_PLAYER, MA_PLAYER_ID, ma_player, set_ma_player, track
from .test_beat_light_shows import beats, found
from .test_choreography import file
from .test_choreography_plays import (  # noqa: F401 - rig, stage and wired are fixtures
    SCENE,
    rig,
    settle,
    song_of,
    stage,
    wired,
)
from .test_listening import ADDRESS, Listener, ears, spotify  # noqa: F401 - ears is a fixture
from .test_runner import run_out
from .wire_fakes import HOST

SPEAKER = "192.0.2.20"
SERVER = "192.0.2.10"  # Music Assistant's and the listener's computer


class Pings:
    """Every device answers after `takes`; those in `gone` do not."""

    def __init__(self) -> None:
        self.asked: list[list[str]] = []
        self.takes: dict[str, float] = {}
        self.gone: set[str] = set()
        self.impossible = ""

    async def __call__(self, hosts: list[str]) -> dict[str, float | None]:
        self.asked.append(hosts)
        if self.impossible:
            raise PingImpossible(self.impossible)
        return {h: None if h in self.gone else self.takes.get(h, 0.004) for h in hosts}


@pytest.fixture
async def watch(hass: HomeAssistant, ears):  # noqa: F811
    ears.pings = Pings()
    ears.watch = hass.data[DOMAIN]["sync_watch"] = SyncWatch(hass, ears.store, ears.manager, ears.live, ears.time, ears.pings)
    yield ears
    await ears.watch.shutdown()


async def own_choreography(hass: HomeAssistant, watch, first: float = 0.3, heard: float | None = None) -> Any:
    """A song from the queue plays its own choreography, whose first bar starts at `first`. It is heard at `heard`."""
    await watch.choreographies.store(file(song_of(track()), beats=beats(first)))
    set_ma_player(hass, watch.time, track())
    watch.started = watch.time.now()
    watch.listener.first = watch.started + (first if heard is None else heard)
    await settle(watch, "choreography")
    return await found(watch)


def part(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(p for p in report["parts"] if p["name"] == name)


def device(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(d for d in report["devices"] if d["name"] == name)


# ------------------------------------------------------------- lights and sound
@pytest.mark.parametrize(
    ("heard", "ms", "level", "line"),
    [
        (0.3, 0, "ok", "The lights are in step with the sound."),
        (0.22, 80, "warn", "The lights are 80 ms late."),
        (0.42, -120, "bad", "The lights are 120 ms early."),
    ],
)
async def test_it_measures_how_far_the_lights_are_from_the_beats_that_are_heard(
    hass: HomeAssistant, watch, heard: float, ms: int, level: str, line: str
) -> None:
    await own_choreography(hass, watch, 0.3, heard)
    await watch.time.advance(12)
    step = watch.watch.report(MA_PLAYER)["step"]
    assert abs(step["ms"] - ms) <= 3 and (step["state"], step["level"], step["line"]) == ("compared", level, line)
    assert step["steady"] and step["bars"] >= 5 and step["bar_starts"] == 1.0 and step["note"] == ""


async def test_the_owners_delay_counts(hass: HomeAssistant, watch) -> None:
    """A song that is heard 0.4 s after the player reports it needs a delay of 0.4 s."""
    await own_choreography(hass, watch, 0.3, 0.7)
    await watch.time.advance(10)
    assert abs(watch.watch.report(MA_PLAYER)["step"]["ms"]) in range(97, 104)  # the nearest beat is 0.1 s away: 120 BPM
    (runner,) = watch.manager.runners.values()
    runner.set_player_offset(0.4)
    assert watch.watch.report(MA_PLAYER)["step"]["ms"] is not None  # until a beat is heard again
    await watch.time.advance(1)
    assert watch.watch.report(MA_PLAYER)["step"]["state"] == "waiting"  # what was measured with the old delay no longer counts
    await watch.time.advance(9)
    report = watch.watch.report(MA_PLAYER)
    assert abs(report["step"]["ms"]) <= 3 and report["delay_s"] == 0.4
    assert "The delay was set to 0.40 s." in [e["text"] for e in report["events"]]


async def test_after_a_jump_the_sound_from_before_is_not_compared(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(10)
    watch.listener.first += 0.17  # the beats of the new place are somewhere else than before
    set_ma_player(hass, watch.time, track(), position=60)
    await watch.time.advance(0.6)
    assert watch.watch.report(MA_PLAYER)["step"]["state"] == "waiting"
    steps = watch.watch.steps[MA_PLAYER]
    await watch.time.advance(12)
    assert steps.bars and all(at >= watch.started + 10 for at, *_ in steps.bars)
    report = watch.watch.report(MA_PLAYER)
    assert [e["kind"] for e in report["events"]].count("jump") == 1
    said = part(report, "Living room A26")
    assert said["level"] == "warn" and "The position has jumped 1 time in this song" in said["facts"][-1]


async def test_a_listener_that_counts_twice_as_fast_is_not_compared(hass: HomeAssistant, watch) -> None:
    """Seen on 2026-12-28: for a while, the listener heard two beats in every one."""
    await watch.choreographies.store(file(song_of(track()), beats=beats(0.3, step=1.0, count=190)))
    set_ma_player(hass, watch.time, track())
    watch.listener.first = watch.time.now() + 0.4
    await settle(watch, "choreography")
    await found(watch)
    await watch.time.advance(20)
    step = watch.watch.report(MA_PLAYER)["step"]
    assert step["ms"] is None and "twice as fast" in step["line"]


async def test_a_song_that_only_the_listener_knows_is_timed_by_the_sound(hass: HomeAssistant, watch) -> None:
    await spotify(hass, watch)
    await watch.time.advance(6)
    report = watch.watch.report(MA_PLAYER)
    assert (report["step"]["state"], report["step"]["level"], report["step"]["ms"]) == ("sound", "ok", None)
    assert part(report, "Beats")["follows"] == "The listener"
    follows = part(report, "Living room A26")
    assert follows["follows"] == "The Spotify app's position" and follows["level"] == "ok" and "not this position" in follows["facts"][0]


async def test_without_a_listener_it_says_that_nobody_hears_the_music(hass: HomeAssistant, watch) -> None:
    await run_out(watch.time, watch.store.save_settings({"players": {MA_PLAYER: {"listener": None}}}))
    await own_choreography(hass, watch)
    await watch.time.advance(3)
    report = watch.watch.report(MA_PLAYER)
    assert report["step"]["state"] == "deaf" and report["step"]["ms"] is None and "Nothing is listening" in report["step"]["line"]
    assert "Listener" not in [p["name"] for p in report["parts"]]


async def test_nothing_plays(hass: HomeAssistant, watch) -> None:
    report = watch.watch.report(MA_PLAYER)
    assert report["song"] is None and report["parts"][0]["name"] == "Listener" and report["step"]["line"] == "Nothing is playing."
    assert {d["host"] for d in report["devices"]} >= {SERVER, HOST}  # the devices of the next show can be looked at already


# --------------------------------------------------------- what follows what
async def test_every_part_of_the_show_says_what_it_follows(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(12)
    parts = {p["name"]: p for p in watch.watch.report(MA_PLAYER)["parts"]}
    assert list(parts) == ["Living room A26", "Listener", "Beats", "Living room", "Beat light"]
    assert parts["Beats"]["follows"] == "The song's analysis" and parts["Listener"]["follows"] == "The sound itself"
    curtain = parts["Living room"]
    assert curtain["follows"] == "The song's position: its pictures were drawn in advance" and curtain["level"] == "ok"
    assert re.match(r"1[45] pictures a second, at most \d+ ms apart\.", curtain["facts"][0])
    assert parts["Beat light"]["level"] == "ok" and parts["Beat light"]["facts"] == []


async def test_it_says_when_the_board_shows_the_pictures_by_itself(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(12)
    curtain = part(watch.watch.report(MA_PLAYER), "Living room")
    assert "With its newest firmware, it would get them in advance" in curtain["facts"][1]
    watch.board.player.firmware, watch.engine.link.player.can = True, None
    await watch.time.advance(12)
    curtain = part(watch.watch.report(MA_PLAYER), "Living room")
    assert curtain["level"] == "ok" and re.fullmatch(r"The board has the next (19|20) s of the song and shows 15 pictures a second\.", curtain["facts"][1])
    assert not any("firmware" in fact or "left out" in fact for fact in curtain["facts"])
    watch.board.player.online = False
    await watch.time.advance(5)
    curtain = part(watch.watch.report(MA_PLAYER), "Living room")
    assert curtain["level"] == "warn" and "keeps showing the pictures it already has" in curtain["facts"][1]


# ---------------------------------------------------------- where to start
async def test_a_wrong_delay_is_named_and_the_page_can_open_the_taps(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch, 0.3, 0.42)
    await watch.time.advance(12)
    (first,) = watch.watch.report(MA_PLAYER)["advice"]
    assert first["do"] == "tap" and first["level"] == "bad" and first["text"].startswith("The lights are 120 ms early. The delay is only assumed")


@pytest.mark.parametrize(("beat", "line"), [(0.502, "get another 0.2 s ahead of"), (0.498, "fall another 0.2 s behind")])
async def test_a_choreography_from_a_recording_at_another_speed_is_named(hass: HomeAssistant, watch, beat: float, line: str) -> None:
    """The page asked the owner to correct the delay, although the lights got 0.2 s further from the song every minute (2026-12-29)."""
    watch.listener.beat = beat
    await own_choreography(hass, watch)
    await watch.time.advance(70)
    report = watch.watch.report(MA_PLAYER)
    assert report["step"]["line"] == f"The lights are drifting out of time: every minute they {line} the music." and report["step"]["level"] == "bad"
    (first,) = report["advice"]
    assert first["do"] is None and "a recording of the song that runs at a different speed" in first["text"] and "from start to end" in first["text"]


async def test_nothing_is_wrong_and_nothing_is_advised(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(15)
    assert watch.watch.report(MA_PLAYER)["advice"] == []


async def test_a_listener_that_stops_answering_comes_first(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(8)
    watch.listener.fails = TimeoutError()
    await watch.time.advance(6)
    report = watch.watch.report(MA_PLAYER)
    assert report["advice"][0]["do"] == "listener" and "doesn't answer" in report["advice"][0]["text"]
    assert part(report, "Listener")["level"] == "bad"
    watch.listener.fails = None
    await watch.time.advance(8)
    said = [e["text"] for e in watch.watch.report(MA_PLAYER)["events"] if e["kind"] == "listener"]
    assert said == ["The listener answers again.", "The listener doesn't answer: no reply in time"]


# ---------------------------------------------------------------- the devices
async def test_all_devices_between_the_song_and_the_lights_are_pinged(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(20)
    report = watch.watch.report(MA_PLAYER)
    assert [(d["name"], d["host"]) for d in report["devices"]] == [("Music Assistant", SERVER), ("Living room A26", SPEAKER), ("Living room", HOST)]
    assert all(d["ping"]["typical_ms"] == 4.0 and d["ping"]["lost"] == 0 and d["level"] == "ok" for d in report["devices"])
    assert set(watch.pings.asked[-1]) == {SERVER, SPEAKER, HOST}
    asked = len(watch.pings.asked)
    await watch.time.advance(10)
    assert 4 <= len(watch.pings.asked) - asked <= 6  # every two seconds


async def test_the_speakers_of_a_group_are_there_without_the_silent_one(hass: HomeAssistant, watch) -> None:
    silent = "media_player.silent"
    entry = hass.config_entries.async_entries("music_assistant")[0]
    er.async_get(hass).async_get_or_create("media_player", "music_assistant", "quiet", config_entry=entry, suggested_object_id="silent")
    await run_out(watch.time, watch.store.save_settings({"players": {MA_PLAYER: {"listener": {"address": ADDRESS, "speaker": silent}}}}))
    watch.mass.players[MA_PLAYER_ID] = ma_player(MA_PLAYER_ID, "Living room A26", SPEAKER, (MA_PLAYER_ID, "kitchen", "quiet"))
    watch.mass.players["kitchen"] = ma_player("kitchen", "Kitchen", None)
    watch.mass.players["quiet"] = ma_player("quiet", "Silent", "192.0.2.77")
    watch.watch.report(MA_PLAYER)
    await watch.time.advance(5)
    devices = watch.watch.report(MA_PLAYER)["devices"]
    assert [d["name"] for d in devices if d["role"] == "Speaker"] == ["Living room A26", "Kitchen"]
    assert next(d for d in devices if d["name"] == "Kitchen")["note"] == "Music Assistant doesn't know this device's address."


async def test_a_board_that_does_not_answer_is_the_first_thing_to_check(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(10)
    watch.pings.gone.add(HOST)
    await watch.time.advance(8)
    report = watch.watch.report(MA_PLAYER)
    assert report["advice"][0]["text"] == "Living room doesn't answer. Check that it has power and is connected to the network."
    assert device(report, "Living room")["level"] == "bad" and device(report, "Living room")["ping"]["chart"][-1] is False


async def test_a_weak_wifi_signal_explains_lost_pings(hass: HomeAssistant, watch) -> None:
    entity = er.async_get(hass).async_get_or_create("sensor", "esphome", "wifi", config_entry=watch.board.entry, device_id=watch.board.device.id)
    hass.states.async_set(entity.entity_id, "-83", {"device_class": "signal_strength", "unit_of_measurement": "dBm"})
    await own_choreography(hass, watch)
    watch.pings.takes[HOST] = 0.2
    await watch.time.advance(20)
    report = watch.watch.report(MA_PLAYER)
    board = device(report, "Living room")
    assert (board["dbm"], board["signal"], board["level"]) == (-83.0, "bad", "bad")
    assert report["advice"][0]["text"] == "The connection to Living room is unsteady: some answers take 200 ms. Its Wi-Fi signal is weak (-83 dBm)."


async def test_where_pings_are_not_allowed_the_page_says_so(hass: HomeAssistant, watch) -> None:
    watch.pings.impossible = "Home Assistant is not allowed to send pings on this computer."
    watch.watch.report(MA_PLAYER)
    await watch.time.advance(5)
    report = watch.watch.report(MA_PLAYER)
    assert report["ping_error"] == watch.pings.impossible and all(d["ping"] is None for d in report["devices"])


async def test_it_rests_when_nothing_plays_and_nobody_looks(hass: HomeAssistant, watch) -> None:
    watch.watch.report(MA_PLAYER)
    await watch.time.advance(30)
    asked = len(watch.pings.asked)
    assert asked > 3
    await watch.time.advance(60)
    assert len(watch.pings.asked) == asked and watch.watch._task.done()


# ------------------------------------------------------------------ the diary
async def test_the_diary_can_be_read_after_the_moment(hass: HomeAssistant, watch) -> None:
    await own_choreography(hass, watch)
    await watch.time.advance(8)
    set_ma_player(hass, watch.time, track(), state="paused", position=8)
    await watch.time.advance(3)
    set_ma_player(hass, watch.time, track(), position=8)
    await watch.time.advance(3)
    said = watch.watch.mark(MA_PLAYER)
    events = watch.watch.report(MA_PLAYER)["events"]
    assert events[0]["kind"] == "marked" and events[0]["text"] == said and "Living room A26: 4 ms." in said
    texts = [e["text"] for e in reversed(events)]
    assert texts.index("The music was paused.") < texts.index("The music is playing again.") and texts[0].startswith("Started: ")


async def test_a_slider_that_moves_leaves_one_line(hass: HomeAssistant, watch) -> None:
    runner = await own_choreography(hass, watch)
    for ms in range(10, 60, 10):
        runner.set_player_offset(ms / 1000)
        await watch.time.advance(0.2)
    (line,) = [e for e in watch.watch.report(MA_PLAYER)["events"] if e["kind"] == "delay"]
    assert line["text"] == "The delay was set to 0.05 s." and line["count"] == 5


async def test_the_page_gets_all_of_it_through_the_websocket(hass: HomeAssistant, watch, hass_ws_client) -> None:
    for handler in SYNC_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)
    await own_choreography(hass, watch)
    await watch.time.advance(12)
    await client.send_json_auto_id({"type": "curtain_studio/sync/report", "media_player": MA_PLAYER})
    reply = await client.receive_json()
    assert reply["success"], reply
    assert reply["result"]["step"]["state"] == "compared" and len(reply["result"]["parts"]) == 5 and reply["result"]["events"][0]["at"].startswith("2026-")
    await client.send_json_auto_id({"type": "curtain_studio/sync/mark", "media_player": MA_PLAYER})
    assert (await client.receive_json())["result"]["text"].startswith("The lights are in step")
    await client.send_json_auto_id({"type": "curtain_studio/sync/report", "media_player": "light.lamp"})
    assert not (await client.receive_json())["success"]


# -------------------------------------------------------------- the pings alone
def series(*values: float | None, every: float = 2.0) -> tuple[Series, float]:
    out = Series()
    for k, value in enumerate(values):
        out.add(k * every, value)
    return out, (len(values) - 1) * every


def test_what_the_pings_say_about_a_device() -> None:
    fine = of_pings(*series(*[0.003] * 50))
    assert (fine["level"], fine["typical_ms"], fine["worst_ms"], fine["lost"], fine["gone"]) == ("ok", 3.0, 3.0, 0, False)
    assert of_pings(*series(*[0.003] * 45, *[0.08] * 5))["level"] == "warn"
    assert of_pings(*series(*[0.003] * 45, *[0.2] * 5))["level"] == "bad"
    some = of_pings(*series(*[0.003] * 48, None, 0.003))
    assert (some["level"], some["lost_count"], some["count"]) == ("warn", 1, 50)
    away = of_pings(*series(*[0.003] * 50, None, None, None))
    assert away["gone"] and away["level"] == "bad" and away["now_ms"] is None
    assert of_pings(*series(0.003, None))["level"] is None  # too few to say anything
    assert of_pings(*series(None, None, None))["gone"]


def test_the_small_chart_has_the_worst_of_each_stretch() -> None:
    one, now = series(*[0.003] * 4, 0.05, *[0.003] * 5, None)
    chart = of_pings(one, now)["chart"]
    assert len(chart) == BINS and chart[:-3] == [None] * (BINS - 3) and chart[-1] is False and 50.0 in chart
    kept = Series(kept_s=10)
    for k in range(20):
        kept.add(k, 0.001)
    assert len(kept.values) == 11


def test_only_devices_at_home_are_pinged(monkeypatch) -> None:
    """A stream's server or a wrong setting may name an address on the internet."""
    assert local_address("10.1.2.3") == "10.1.2.3" and local_address("8.8.8.8") is None
    monkeypatch.setattr(network.socket, "getaddrinfo", lambda *_a, **_k: [(2, 1, 6, "", ("192.168.1.9", 0))])
    assert local_address("curtain.local") == "192.168.1.9"
    monkeypatch.setattr(network.socket, "getaddrinfo", lambda *_a, **_k: (_ for _ in ()).throw(OSError("unknown")))
    assert local_address("nobody.local") is None

    icmplib = pytest.importorskip("icmplib")
    pinged: list[str] = []

    def ping(address: str, **_kwargs: Any) -> Any:
        pinged.append(address)
        return SimpleNamespace(address=address, is_alive=address != "10.1.2.4", avg_rtt=5.0)

    monkeypatch.setattr(icmplib, "ping", ping)
    monkeypatch.setattr(network, "_privileged", None)
    assert network.ping(["10.1.2.3", "10.1.2.4", "8.8.8.8"]) == {"10.1.2.3": 0.005, "10.1.2.4": None}
    assert sorted(pinged) == ["10.1.2.3", "10.1.2.4", "127.0.0.1"]  # the last one only finds out whether pings are allowed


def test_a_computer_that_allows_no_pings(monkeypatch) -> None:
    icmplib = pytest.importorskip("icmplib")

    def refuse(*_args: Any, privileged: bool, **_kwargs: Any) -> None:
        raise icmplib.SocketPermissionError(privileged)

    monkeypatch.setattr(icmplib, "ping", refuse)
    monkeypatch.setattr(network, "_privileged", None)
    with pytest.raises(PingImpossible, match="not allowed to send pings"):
        network.ping(["10.1.2.3"])


async def test_devices_that_nobody_asks_for_are_forgotten() -> None:
    pings = Pings()
    net = Network(pings)
    await net.look({"10.0.0.1"}, 0.0)
    await net.look({"10.0.0.2"}, network.KEPT_S + 1)
    assert set(net.hosts) == {"10.0.0.2"} and net.of("10.0.0.1", 0.0) is None and net.of(None, 0.0) is None


def test_small_helpers() -> None:
    assert host_of("http://10.0.0.5:8791") == "10.0.0.5" and host_of("10.0.0.5") == "10.0.0.5" and host_of("curtain.local:80") == "curtain.local"
    assert worst_of("ok", None, "warn") == "warn" and worst_of(None, None) is None
    assert [signal_level(v) for v in (None, -50, -72, -85)] == [None, "ok", "warn", "bad"]


async def test_it_names_the_speaker_whose_show_has_the_lights(hass: HomeAssistant, watch) -> None:
    """2026-12-28: the curtain played a show, and the page said that no show was running. Another speaker's show had taken the curtain."""
    runner = await own_choreography(hass, watch)
    other = "media_player.kitchen"
    set_ma_player(hass, watch.time, track(), player=other)
    await run_out(watch.time, watch.store.save_settings({"auto": {other: {"enabled": False, "fixtures": [runner.workers[0].fixture.id]}}}))
    line = watch.watch.report(other)["step"]["line"]
    assert line == "These lights follow another speaker now: Living room A26. Choose it above, or switch off its auto shows in the settings."
    assert watch.watch.report("media_player.nowhere")["step"]["line"] == "Nothing is playing."
