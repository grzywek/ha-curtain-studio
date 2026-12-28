"""Websocket API for Sync with the music (docs/adr/022): the owner taps the strong beats of the song that plays, or moves a slider.

A player has one delay for the songs of its queue and one for those of a live source such as Spotify Connect. Which one a
command means is `live`. The page gets it from `sync/state` and sends it back, so that a song that changes in between
cannot turn one into the other."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .calibrate import song_tap_delay, usual_gap
from .clicktrack import BEATS_PER_BAR, BPM
from .clock import MediaClock, Track
from .const import DOMAIN
from .showmodel import MAX_OFFSET_MS, ShowStore, normalize_listener
from .ws import _guard

ACTIVE = ("playing", "paused", "buffering")


def _delay_ms(store: ShowStore, player: str, live: bool) -> int:
    own = store.live_delay(player) if live else None
    return round((store.player_offset(player) if own is None else own) * 1000)


def _player(msg: dict[str, Any]) -> str:
    if not msg["media_player"].startswith("media_player."):
        raise ValueError(f"{msg['media_player']} is not a media player")
    return msg["media_player"]


def _bars(hass: HomeAssistant, player: str) -> tuple[list[float], str, bool]:
    auto = hass.data[DOMAIN].get("auto_shows")
    return auto.bars_to_tap(player) if auto is not None else ([], "Auto shows are not loaded.", False)


def _apply(hass: HomeAssistant, player: str, delay_ms: int, live: bool) -> None:
    for runner in hass.data[DOMAIN]["show_manager"].running_on(player):
        runner.set_player_offset(delay_ms / 1000.0, live=live)


async def _keep(hass: HomeAssistant, player: str, delay_ms: int, live: bool) -> None:
    await hass.data[DOMAIN]["shows"].save_settings({"players": {player: {"live_delay_ms" if live else "offset_ms": delay_ms}}})
    _apply(hass, player, delay_ms, live)


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/sync/state", vol.Required("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_sync_state(hass, connection, msg):
    """The song on a player, whether its strong beats are known, and the delay in use for it."""
    player = _player(msg)
    state = hass.states.get(player)
    track = Track.from_state(state) if state is not None and state.state in ACTIVE else None
    live = bool(track is not None and track.source)
    session = hass.data[DOMAIN]["show_manager"].clicks.get(player)
    clicks = session is not None and session.sounds()
    bars, why, looking = _bars(hass, player) if track is not None and not clicks else ([], "", False)
    return {
        "media_player": player,
        "song": track.describe() if track is not None and track.title and not clicks else None,
        "playing": state is not None and state.state == "playing",
        "live": live and not clicks,
        "clicks": clicks,
        "beats": bool(bars),
        "why": why,
        "looking": looking,
        "beat_ms": round(60000 / BPM) if clicks else round(usual_gap(bars) * 1000 / BEATS_PER_BAR) if len(bars) > 1 else None,
        "delay_ms": _delay_ms(hass.data[DOMAIN]["shows"], player, live and not clicks),
        "measured": live and not clicks and hass.data[DOMAIN]["shows"].delay_is_measured(player),
        "listener": hass.data[DOMAIN]["shows"].listeners().get(player),
        "listening": hass.data[DOMAIN]["live_beats"].status(player) if "live_beats" in hass.data[DOMAIN] else None,
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/sync/taps",
        vol.Required("media_player"): str,
        vol.Required("live"): bool,
        vol.Required("taps"): vol.All([vol.Coerce(float)], vol.Length(min=1, max=200)),
    }
)
@websocket_api.async_response
@_guard
async def ws_sync_taps(hass, connection, msg):
    """Set the delay from taps on the strong beats of the song that plays (show-clock seconds, calibrate.song_tap_delay)."""
    player, live = _player(msg), msg["live"]
    store, manager = hass.data[DOMAIN]["shows"], hass.data[DOMAIN]["show_manager"]
    track = Track.from_state(hass.states.get(player))
    if track is None or bool(track.source) != live:
        raise ValueError("A new song has started. Tap along with this one.")
    bars, why, looking = _bars(hass, player)
    if not bars:
        raise ValueError("The strong beats of this song are still being looked up." if looking else f"The strong beats of this song aren't known. {why}".strip())
    old = _delay_ms(store, player, live)
    runner = next((r for r in manager.running_on(player) if r.trigger != "calibration"), None)
    # The clock of the running show has smoothed out the player's reports, and the delay will be used with it.
    clock = runner.clock if runner is not None else MediaClock(hass, player, manager.time)
    if runner is None:
        clock.start()
    try:
        positions = [clock.position(t) for t in sorted(msg["taps"])]
    finally:
        if runner is None:
            clock.stop()
    result = song_tap_delay(positions, bars, old / 1000.0, MAX_OFFSET_MS / 1000.0)
    new = old
    if result.ok:
        new = round(result.delay_s * 1000)
        await _keep(hass, player, new, live)
    return {
        "ok": result.ok,
        "message": result.message,
        "more": result.more,
        "live": live,
        "delay_ms": new,
        "change_ms": new - old,
        "spread_ms": round(result.spread_s * 1000) if result.spread_s is not None else None,
        "per_bar": result.per_bar,
        "beat_ms": round(result.bar_s * 1000 / BEATS_PER_BAR) if result.bar_s else None,
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/sync/delay",
        vol.Required("media_player"): str,
        vol.Required("live"): bool,
        vol.Required("delay_ms"): vol.All(vol.Coerce(int), vol.Range(-MAX_OFFSET_MS, MAX_OFFSET_MS)),
        vol.Optional("save", default=True): bool,
    }
)
@websocket_api.async_response
@_guard
async def ws_sync_delay(hass, connection, msg):
    """Set the delay by hand. `save: false` only moves the running show, while the slider is being dragged."""
    player = _player(msg)
    if msg.get("save", True):
        await _keep(hass, player, msg["delay_ms"], msg["live"])
    else:
        _apply(hass, player, msg["delay_ms"], msg["live"])
    return {"media_player": player, "live": msg["live"], "delay_ms": msg["delay_ms"]}


@websocket_api.websocket_command(
    {
        vol.Required("type"): "curtain_studio/sync/listener",
        vol.Required("media_player"): str,
        vol.Required("address"): vol.All(str, vol.Length(max=200)),
        vol.Optional("speaker"): vol.Any(None, str),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_sync_listener(hass, connection, msg):
    """Set the listener of a player (docs/adr/023), after a try whether it answers. An empty address removes it."""
    player = _player(msg)
    listener = normalize_listener({"address": msg["address"], "speaker": msg.get("speaker")})
    if listener is not None:
        if listener["speaker"] == player:
            raise ValueError("Choose a silent speaker that is not the one you listen to.")
        await hass.data[DOMAIN]["live_beats"].try_out(listener["address"])
    await hass.data[DOMAIN]["shows"].save_settings({"players": {player: {"listener": listener}}})
    return {"media_player": player, "listener": listener}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/sync/report", vol.Required("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_sync_report(hass, connection, msg):
    """Everything on the page Sync (sync_watch.py): lights against the sound, what each part follows, the devices, the diary."""
    return hass.data[DOMAIN]["sync_watch"].report(_player(msg))


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/sync/mark", vol.Required("media_player"): str})
@websocket_api.async_response
@_guard
async def ws_sync_mark(hass, connection, msg):
    """The owner saw something go wrong just now: put what is known at this moment into the diary."""
    return {"text": hass.data[DOMAIN]["sync_watch"].mark(_player(msg))}


SYNC_WS = (ws_sync_state, ws_sync_taps, ws_sync_delay, ws_sync_listener, ws_sync_report, ws_sync_mark)
