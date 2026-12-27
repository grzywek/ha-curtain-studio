"""Websocket API for shows (the Shows tab of phase 4 builds on it), auto shows, Music Assistant
captures, calibration and the Brightness test.

A show is named by `show_id`: in Home Assistant's websocket API `id` is the message id, which the client
sets to its own counter (tests/test_websocket_api.py guards every command)."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .ble import CurtainLinkError
from .calibrate import ANSWERS, ClickSession, OffsetSearch, tap_delay
from .clicktrack import BEATS_PER_BAR, BPM, SECONDS, click_analysis, click_url, ensure_click_track
from .const import DOMAIN
from .draft import calibration_show, make_draft
from .ma import analyse_with_beats, capture, check_editable, fetch_playing, music_list
from .plan import compile_show
from .showmodel import MAX_OFFSET_MS, normalize_show
from .ws import _guard


def _store(hass: HomeAssistant):
    return hass.data[DOMAIN]["shows"]


def _manager(hass: HomeAssistant):
    return hass.data[DOMAIN]["show_manager"]


def _auto_status(hass: HomeAssistant) -> dict:
    auto = hass.data[DOMAIN].get("auto_shows")
    return auto.snapshot() if auto is not None else {}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows"})
@websocket_api.async_response
@_guard
async def ws_shows(hass, connection, msg):
    return {"shows": _store(hass).summary(), "running": _manager(hass).status(), "auto": _auto_status(hass)}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/get", vol.Required("show_id"): str})
@websocket_api.async_response
@_guard
async def ws_show_get(hass, connection, msg):
    return _store(hass).show(msg["show_id"])


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/save", vol.Required("show"): dict})
@websocket_api.async_response
@_guard
async def ws_show_save(hass, connection, msg):
    """Save a show; one with a plan is compiled first (plan.py). The song dossier joins in slice 4."""
    show = normalize_show(hass, msg["show"])
    report: list = []
    if show["plan"]:
        compiled = await compile_show(hass, _manager(hass), show)
        show, report = compiled["show"], compiled["report"]
    saved = await _store(hass).save_show(show)
    return {"show": saved, "issues": await _manager(hass).check(saved), "report": report}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/shows/compile", vol.Required("show"): dict, vol.Optional("dossier"): dict}
)
@websocket_api.async_response
@_guard
async def ws_show_compile(hass, connection, msg):
    """A show's plan compiled into lanes, against a song dossier when one is given; nothing is saved."""
    show = normalize_show(hass, msg["show"])
    compiled = await compile_show(hass, _manager(hass), show, msg.get("dossier"))
    return {"lanes": compiled["lanes"], "issues": compiled["issues"], "report": compiled["report"]}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/delete", vol.Required("show_id"): str})
@websocket_api.async_response
@_guard
async def ws_show_delete(hass, connection, msg):
    await _store(hass).delete_show(msg["show_id"])
    return {}


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/shows/check", vol.Exclusive("show_id", "what"): str, vol.Exclusive("show", "what"): dict}
)
@websocket_api.async_response
@_guard
async def ws_show_check(hass, connection, msg):
    """The budget checker's issues, for a stored show or a draft that is not saved yet."""
    if "show" in msg:
        show = normalize_show(hass, msg["show"])
    elif "show_id" in msg:
        show = _store(hass).show(msg["show_id"])
    else:
        raise ValueError("give show_id or show")
    return {"issues": await _manager(hass).check(show)}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/shows/play",
        vol.Required("show_id"): str,
        vol.Required("media_player"): str,
        vol.Optional("start", default="follow"): vol.In(["auto", "play", "follow"]),
    }
)
@websocket_api.async_response
@_guard
async def ws_show_play(hass, connection, msg):
    """play_show for the panel (the panel's service helper adds a curtain, which play_show does not take)."""
    try:
        return await _manager(hass).play(msg["show_id"], msg["media_player"], start=msg.get("start", "follow"))
    except ServiceValidationError:
        raise
    except HomeAssistantError as err:
        raise ValueError(str(err)) from err


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/shows/stop", vol.Optional("media_player"): str, vol.Optional("show_id"): str}
)
@websocket_api.async_response
@_guard
async def ws_show_stop(hass, connection, msg):
    """Stop the show on a player, or the show (running draft or saved) named by show_id; neither: every show."""
    return {"stopped": await _manager(hass).stop(player=msg.get("media_player"), show=msg.get("show_id"))}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/status"})
@websocket_api.async_response
@_guard
async def ws_show_status(hass, connection, msg):
    """Running shows (with what the page's show card needs), what auto shows did, and the lights they use."""
    auto_lights = sorted({
        f for cfg in _store(hass).auto_settings().values() if cfg["enabled"] for f in cfg["fixtures"] if f.startswith("light.")
    })
    return {"running": _manager(hass).status(), "auto": _auto_status(hass), "auto_lights": auto_lights}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/shows/settings"})
@websocket_api.async_response
@_guard
async def ws_show_settings(hass, connection, msg):
    """Offsets, fixture and auto-show settings, plus the lights and players they can be set for."""
    return {**_store(hass).settings(), "auto": _store(hass).auto_settings(), "available": _manager(hass).candidates()}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/shows/settings/save",
        vol.Optional("players", default=dict): dict,
        vol.Optional("fixtures", default=dict): dict,
        vol.Optional("auto", default=dict): dict,
        vol.Optional("wokal_scene"): str,
        vol.Optional("scene_colours"): str,
        vol.Optional("beat_light"): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_show_settings_save(hass, connection, msg):
    keys = ("players", "fixtures", "auto", "wokal_scene", "scene_colours", "beat_light")
    await _store(hass).save_settings({k: msg[k] for k in keys if k in msg})
    return {**_store(hass).settings(), "auto": _store(hass).auto_settings()}


# ------------------------------------------------------------- Music Assistant
@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/music/list",
        vol.Required("media_player"): str,
        vol.Optional("playlist", default=""): str,
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
        vol.Optional("remember", default=False): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_music_list(hass, connection, msg):
    store = _store(hass)
    player, playlist = msg["media_player"], msg["playlist"]
    if msg["remember"] and not connection.user.is_admin:
        raise ValueError("Only an administrator can change the show playlist")
    result = await music_list(hass, player, playlist, msg["offset"])
    if msg["remember"]:
        if playlist:
            await check_editable(hass, player, playlist)  # songs are added to it (docs/adr/018)
        await store.save_settings({"music_list": {"player": player, "uri": playlist} if playlist else {}})
        if (plays := hass.data[DOMAIN].get("plays")) is not None:
            await plays.playlist_changed()
    dossiers = hass.data[DOMAIN].get("dossiers")
    ready = {uri for entry in dossiers.index.values() for uri in entry.get("song", {}).get("uris", [])} if dossiers else set()
    for item in result["items"]:
        if playlist:
            item["analysed"] = bool(ready.intersection(item["uris"]))
    return result


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/music/capture",
        vol.Required("media_player"): str,
        vol.Optional("sample_s", default=0): vol.All(vol.Coerce(float), vol.Range(0, 60)),
        vol.Optional("redact_lyrics", default=True): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_music_capture(hass, connection, msg):
    """The raw Music Assistant responses for the playing track (for contract tests), and position samples."""
    return await capture(hass, msg["media_player"], sample_s=msg["sample_s"], redact_lyrics=msg["redact_lyrics"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/shows/draft",
        vol.Required("media_player"): str,
        vol.Optional("fixtures"): [str],
        vol.Optional("save", default=False): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_show_draft(hass, connection, msg):
    """A rule-based draft for the song playing on a media player; saved when asked."""
    playing = await fetch_playing(hass, msg["media_player"], lookup_lyrics=True)
    analysis, beats = await analyse_with_beats(hass, playing, time_source=_manager(hass).time)
    fixtures, missing = _manager(hass).resolve_fixtures(msg.get("fixtures"))
    if not fixtures:
        raise ValueError("None of the fixtures is available" + (f": {'; '.join(missing)}" if missing else ""))
    draft = await make_draft(hass, _manager(hass), playing.song(), analysis, fixtures)
    show = await _store(hass).save_show(draft["show"]) if msg["save"] else draft["show"]
    return {"show": show, "saved": msg["save"], "issues": draft["issues"], "notes": missing + draft["notes"],
            "track": playing.summary(), "beats": beats}


# ----------------------------------------------------------------- calibration
@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/calibration/start",
        vol.Required("media_player"): str,
        vol.Optional("fixtures"): [str],
    }
)
@websocket_api.async_response
@_guard
async def ws_calibration_start(hass, connection, msg):
    """Flash the fixtures on every fitted beat of the playing song, to set the speaker delay by ear."""
    player = msg["media_player"]
    playing = await fetch_playing(hass, player)
    analysis, beats = await analyse_with_beats(hass, playing, time_source=_manager(hass).time)
    fixtures, missing = _manager(hass).resolve_fixtures(msg.get("fixtures"))
    raw, notes = calibration_show(playing.song(), analysis, fixtures)
    if not raw["lanes"]:
        raise ValueError("No fixture can flash: " + "; ".join(missing + notes))
    show = normalize_show(hass, raw)
    try:
        result = await _manager(hass).start(show, player, start="follow", trigger="calibration")
    except ServiceValidationError:
        raise
    except HomeAssistantError as err:
        raise ValueError(str(err)) from err
    return {
        **result,
        "bpm": analysis["bpm"],
        "confidence": analysis["confidence"],
        "offset_ms": round(_store(hass).player_offset(player) * 1000),
        "notes": missing + notes,
        "track": playing.summary(),
        "beats": beats,
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/calibration/offset",
        vol.Required("media_player"): str,
        vol.Optional("live", default=False): bool,
        vol.Exclusive("step_ms", "how"): vol.All(vol.Coerce(int), vol.Range(-1000, 1000)),
        vol.Exclusive("offset_ms", "how"): vol.All(vol.Coerce(int), vol.Range(-MAX_OFFSET_MS, MAX_OFFSET_MS)),
    }
)
@websocket_api.async_response
@_guard
async def ws_calibration_offset(hass, connection, msg):
    """Move a player's speaker delay (10 ms steps from the panel); a running show on it follows at once.

    `live`: the delay that comes on top while the song comes from a live source such as Spotify Connect."""
    player = msg["media_player"]
    if not player.startswith("media_player."):
        raise ValueError(f"{player} is not a media player")
    store, live = _store(hass), msg.get("live", False)
    name = "live_offset_ms" if live else "offset_ms"
    current = round((store.live_offset if live else store.player_offset)(player) * 1000)
    if "offset_ms" in msg:
        new = msg["offset_ms"]
    elif "step_ms" in msg:
        new = current + msg["step_ms"]
    else:
        raise ValueError("give step_ms or offset_ms")
    new = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, new))
    await store.save_settings({"players": {player: {name: new}}})
    for runner in _manager(hass).running_on(player):
        runner.set_player_offset(new / 1000.0, live=live)
    return {"media_player": player, name: new}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/calibration/clock"})
@websocket_api.async_response
@_guard
async def ws_calibration_clock(hass, connection, msg):
    """The show clock now (monotonic seconds), so the page can put its taps on the same clock."""
    return {"now": _manager(hass).time.now()}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/calibration/taps",
        vol.Required("media_player"): str,
        vol.Required("taps"): vol.All([vol.Coerce(float)], vol.Length(max=200)),
    }
)
@websocket_api.async_response
@_guard
async def ws_calibration_taps(hass, connection, msg):
    """Set the speaker delay from taps on the click track (show-clock seconds): the first on the first click heard,
    then steady taps on every click (calibrate.tap_delay)."""
    player = msg["media_player"]
    session = _manager(hass).clicks.get(player)
    if session is None:
        raise ValueError("Press Play click track first, then tap on the clicks you hear.")
    if not msg["taps"]:
        raise ValueError("No taps came.")
    old = round(_store(hass).player_offset(player) * 1000)
    positions = [session.clock.position(t) for t in sorted(msg["taps"])]
    result = tap_delay(positions, session.beats, MAX_OFFSET_MS / 1000)
    out = {
        "ok": result.ok,
        "message": result.message,
        "used": result.used,
        "dropped": result.dropped,
        "spread_ms": round(result.spread_s * 1000) if result.spread_s is not None else None,
        "coarse_ms": round(result.coarse_s * 1000) if result.coarse_s is not None else None,
        "offset_ms": old,
        "beat_source": "click",
    }
    if result.ok:
        new = round(result.delay_s * 1000)
        await _store(hass).save_settings({"players": {player: {"offset_ms": new}}})
        for running in _manager(hass).running_on(player):
            running.set_player_offset(new / 1000.0)
        out.update(offset_ms=new, change_ms=new - old)
    return out


# --------------------------------------------------------------- click track sync
def _sound(hass, player: str) -> dict:
    """What the player reports about playing and volume, so the page can say why nothing is heard."""
    state = hass.states.get(player)
    attrs = state.attributes if state is not None else {}
    level = attrs.get("volume_level")
    return {
        "player_state": state.state if state is not None else "missing",
        "volume": round(level * 100) if isinstance(level, (int, float)) else None,
        "muted": bool(attrs.get("is_volume_muted")),
    }


async def _unmute(hass, player: str) -> bool:
    """Unmute a muted player, so the owner does not have to (owner, 2026-12-13). True when it was muted."""
    state = hass.states.get(player)
    if state is None or not state.attributes.get("is_volume_muted"):
        return False
    await hass.services.async_call("media_player", "volume_mute", {"entity_id": player, "is_volume_muted": False}, blocking=True)
    return True


def _click(hass, player: str) -> ClickSession:
    session = _manager(hass).clicks.get(player)
    if session is None:
        raise ValueError("Press Play click track first.")
    return session


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/calibration/click/start", vol.Required("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_click_start(hass, connection, msg):
    """Play the click track on a media player and follow its position (the screen flashes on the clicks)."""
    player = msg["media_player"]
    if hass.states.get(player) is None:
        raise ValueError(f"{player} does not exist")
    await ensure_click_track(hass)
    url = click_url(hass)
    manager = _manager(hass)
    for runner in manager.running_on(player):
        await runner.stop("the click track started")
    old = manager.clicks.pop(player, None)
    if old is not None:
        old.stop()
    unmuted, unmute_error = False, None
    try:
        unmuted = await _unmute(hass, player)
    except HomeAssistantError as err:  # the click track still plays; the page shows the reason next to "is muted"
        unmute_error = str(err) or type(err).__name__
    try:
        await hass.services.async_call(
            "media_player", "play_media",
            {"entity_id": player, "media_content_id": url, "media_content_type": "music"}, blocking=True,
        )
    except HomeAssistantError as err:
        raise ValueError(f"{player} did not play the click track: {err}") from err
    manager.clicks[player] = ClickSession(hass, player, manager.time)
    beats = manager.clicks[player].beats
    return {"url": url, "bpm": BPM, "beats_per_bar": BEATS_PER_BAR, "first_beat": beats[0], "beats": len(beats), "seconds": SECONDS,
            "unmuted": unmuted, "unmute_error": unmute_error, **_sound(hass, player)}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/calibration/click/volume",
        vol.Required("media_player"): str,
        vol.Required("volume"): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    }
)
@websocket_api.async_response
@_guard
async def ws_click_volume(hass, connection, msg):
    """The sync section's Volume slider: unmute the player and set its volume, in per cent."""
    player = msg["media_player"]
    if hass.states.get(player) is None:
        raise ValueError(f"{player} does not exist")
    try:
        unmuted = await _unmute(hass, player)
        await hass.services.async_call(
            "media_player", "volume_set", {"entity_id": player, "volume_level": msg["volume"] / 100}, blocking=True
        )
    except HomeAssistantError as err:
        raise ValueError(f"{player} did not change its volume: {err}") from err
    return {"volume": msg["volume"], "unmuted": unmuted}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/calibration/click/state", vol.Required("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_click_state(hass, connection, msg):
    """Where the click track is, on the show clock, for the page's flashes: position now, speaker delay, grid."""
    player = msg["media_player"]
    session = _click(hass, player)
    manager = _manager(hass)
    now = manager.time.now()
    runner = next((r for r in manager.running_on(player) if r.trigger == "calibration"), None)
    return {
        "now": now,
        "position": session.clock.position(now),
        "playing": session.clock.playing,
        "active": session.clock.active,
        "offset_ms": round(_store(hass).player_offset(player) * 1000),
        "bpm": BPM,
        "beats_per_bar": BEATS_PER_BAR,
        "first_beat": session.beats[0],
        "last_beat": session.beats[-1],
        "fixtures": [w.fixture.id for w in runner.workers] if runner else [],
        **_sound(hass, player),
    }


@websocket_api.websocket_command(
    {vol.Required("type"): "curtain_studio/calibration/click/fixture", vol.Required("media_player"): str, vol.Required("fixture"): str}
)
@websocket_api.async_response
@_guard
async def ws_click_fixture(hass, connection, msg):
    """Flash one fixture (a curtain or a light) on the high click of each bar, together with the screen."""
    player = msg["media_player"]
    session = _click(hass, player)
    manager = _manager(hass)
    fixtures, missing = manager.resolve_fixtures([msg["fixture"]])
    raw, notes = calibration_show({"title": "", "duration": float(SECONDS)}, click_analysis(), fixtures, bars_only=True)
    if not raw["lanes"]:
        raise ValueError("This device cannot flash: " + "; ".join(missing + notes))
    raw["name"] = "Calibration: click track"
    try:
        result = await manager.start(normalize_show(hass, raw), player, start="follow", trigger="calibration")
    except ServiceValidationError:
        raise
    except HomeAssistantError as err:
        raise ValueError(str(err)) from err
    offsets = {fx.id: _store(hass).fixture_settings(fx.id)["offset_ms"] for fx in fixtures}
    session.searches = {fx.id: OffsetSearch() for fx in fixtures}
    return {**result, "notes": notes, "offsets": offsets}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/calibration/click/answer",
        vol.Required("media_player"): str,
        vol.Required("fixture"): str,
        vol.Required("answer"): vol.In(ANSWERS),
    }
)
@websocket_api.async_response
@_guard
async def ws_click_answer(hass, connection, msg):
    """The owner saw which lit up first, the device or the screen: move the device's reaction time (OffsetSearch)."""
    session = _click(hass, msg["media_player"])
    key = _fixture_key(msg["fixture"])
    search = session.searches.get(key)
    if search is None:
        raise ValueError("Press Flash with the box first.")
    current = _store(hass).fixture_settings(key)["offset_ms"]
    new = search.answer(msg["answer"], current, MAX_OFFSET_MS)
    saved = await _set_fixture_offset(hass, key, new)
    return {"fixture": key, "offset_ms": saved, "step_ms": search.step_ms, "done": search.done, "answers": search.answers}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/calibration/click/stop", vol.Required("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_click_stop(hass, connection, msg):
    """Stop the flashes and the click track."""
    player = msg["media_player"]
    manager = _manager(hass)
    stopped = 0
    for runner in manager.running_on(player):
        if runner.trigger == "calibration":
            await runner.stop("stopped")
            stopped += 1
    session = manager.clicks.pop(player, None)
    if session is not None:
        session.stop()
        try:
            await hass.services.async_call("media_player", "media_stop", {"entity_id": player}, blocking=True)
        except HomeAssistantError as err:
            raise ValueError(f"The flashes stopped, but {player} did not stop playing: {err}") from err
    return {"stopped": stopped, "click_track": session is not None}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/calibration/fixture_offset",
        vol.Required("fixture"): str,
        vol.Exclusive("step_ms", "how"): vol.All(vol.Coerce(int), vol.Range(-1000, 1000)),
        vol.Exclusive("offset_ms", "how"): vol.All(vol.Coerce(int), vol.Range(-MAX_OFFSET_MS, MAX_OFFSET_MS)),
    }
)
@websocket_api.async_response
@_guard
async def ws_calibration_fixture_offset(hass, connection, msg):
    """Move a light's (or curtain's) reaction time in 10 ms steps; a running show on it follows at once."""
    key = _fixture_key(msg["fixture"])
    current = _store(hass).fixture_settings(key)["offset_ms"]
    if "offset_ms" in msg:
        new = msg["offset_ms"]
    elif "step_ms" in msg:
        new = current + msg["step_ms"]
    else:
        raise ValueError("give step_ms or offset_ms")
    return {"fixture": key, "offset_ms": await _set_fixture_offset(hass, key, new)}


def _fixture_key(fixture: str) -> str:
    fixture = fixture.strip()
    return fixture.upper() if fixture.count(":") == 5 else fixture  # curtains are stored under their upper-case address


async def _set_fixture_offset(hass, key: str, new: int) -> int:
    """Save a fixture's reaction time; a running show on it follows at once."""
    new = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, new))
    saved = await _store(hass).save_settings({"fixtures": {key: {"offset_ms": new}}})
    for runner in _manager(hass).runners.values():
        for worker in runner.workers:
            if worker.fixture.id == key:
                worker.fixture.settings["offset_ms"] = new
                worker.wake.set()
    return saved["fixtures"][key]["offset_ms"]


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/shows/light_test",
        vol.Required("entity_id"): str,
        vol.Optional("seconds", default=5.0): vol.All(vol.Coerce(float), vol.Range(1, 20)),
    }
)
@websocket_api.async_response
@_guard
async def ws_light_test(hass, connection, msg):
    """Flash a light at its accent rate (within its budget and flash cap), then put it back."""
    try:
        return await _manager(hass).flash_test(msg["entity_id"], msg["seconds"])
    except ServiceValidationError:
        raise
    except HomeAssistantError as err:
        raise ValueError(str(err)) from err


# ------------------------------------------------------------- brightness test
@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/brightness_test",
        vol.Optional("curtain"): str,
        vol.Optional("level"): vol.All(int, vol.Range(1, 100)),
    }
)
@websocket_api.async_response
@_guard
async def ws_brightness_test(hass, connection, msg):
    """Hardware check 3: one D0 packet with another brightness for the shown picture, no upload."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg.get("curtain"))
    level = msg.get("level")
    if level is None:
        current = engine.brightness
        level = 15 if current > 40 else 100
    try:
        result = await engine.probe_brightness(level)
    except CurtainLinkError as err:
        raise ValueError(f"The curtain did not take the packet: {err}") from err
    return {"curtain": engine.address, **result}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/brightness_test/answer",
        vol.Optional("curtain"): str,
        vol.Required("works"): bool,
        vol.Optional("flicker", default=False): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_brightness_answer(hass, connection, msg):
    """The owner's answer: did the curtain change brightness? Then the old brightness goes back."""
    from . import resolve_engine  # noqa: PLC0415

    engine = resolve_engine(hass, msg.get("curtain"))
    entry = await _store(hass).record_brightness_test(engine.address, works=msg["works"], flicker=msg["flicker"])
    try:
        await engine.end_brightness_probe()
    except CurtainLinkError as err:
        raise ValueError(f"Answer saved, but the old brightness did not go back: {err}") from err
    return {"curtain": engine.address, **entry}


SHOW_WS = (
    ws_shows,
    ws_show_get,
    ws_show_save,
    ws_show_compile,
    ws_show_delete,
    ws_show_check,
    ws_show_play,
    ws_show_stop,
    ws_show_status,
    ws_show_settings,
    ws_show_settings_save,
    ws_music_capture,
    ws_music_list,
    ws_show_draft,
    ws_calibration_start,
    ws_calibration_offset,
    ws_calibration_clock,
    ws_calibration_taps,
    ws_click_start,
    ws_click_volume,
    ws_click_state,
    ws_click_fixture,
    ws_click_answer,
    ws_click_stop,
    ws_calibration_fixture_offset,
    ws_light_test,
    ws_brightness_test,
    ws_brightness_answer,
)
