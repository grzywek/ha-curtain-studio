"""Contract tests from a real capture on Music Assistant 2.10.16 (the owner's, 2026-12-12, sanitized with
tests/fixtures/sanitize_capture.py).

What it shows: a WiiM-based A26 whose queue runs in flow mode, a library track (library://track/…) with one
Spotify mapping, the queue item's streamdetails carrying the Spotify id, no analysis (wave_form null,
audio_metadata null) although the song had played before, and the MilkDrop relay refusing the token with
"Ingress authentication failed" (fixed in 2.6.1 by sending the token as a Bearer header)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.ma import MusicAssistantMissing, analysis_for, fetch_playing

from .ma_fakes import MusicAssistantError, add_music_assistant, unload_music_assistant

CAPTURE = json.loads((Path(__file__).parent / "fixtures" / "ma_2_10_16_flow_mode_capture.json").read_text(encoding="utf-8"))
PLAYER = CAPTURE["media_player"]
RESPONSES = CAPTURE["responses"]


class CapturedMass:
    """MusicAssistantClient.send_command answering with the captured responses, and nothing else."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.server_info = SimpleNamespace(to_dict=lambda: CAPTURE["music_assistant"])
        self.player_queues = SimpleNamespace(get=lambda _queue_id: None)

    async def send_command(self, command: str, require_schema: int | None = None, **args: Any) -> Any:
        self.calls.append((command, args))
        if command == "player_queues/get" and args["queue_id"] == RESPONSES["queue"]["queue_id"]:
            return RESPONSES["queue"]
        track = RESPONSES["track"]
        if command == "music/tracks/get" and (args["provider_instance_id_or_domain"], args["item_id"]) == (track["provider"], track["item_id"]):
            return track
        if command == "audio_analysis/wave_form":
            uri = f"{args['provider_instance_id_or_domain']}://track/{args['item_id']}"
            if uri in RESPONSES["wave_form"]:
                return RESPONSES["wave_form"][uri]
        if command == "metadata/get_track_lyrics":
            return RESPONSES["lyrics"]
        raise MusicAssistantError(f"not in the capture: {command} {args}")


@pytest.fixture
def captured(hass: HomeAssistant):
    mass = CapturedMass()
    entry = add_music_assistant(hass, mass, player=PLAYER, player_id=RESPONSES["queue"]["queue_id"])
    state = CAPTURE["state"]
    hass.states.async_set(PLAYER, state["state"], state["attributes"])
    yield mass
    unload_music_assistant(hass, entry)


async def test_the_captured_track_is_read_through_its_streamdetails(hass: HomeAssistant, captured: CapturedMass) -> None:
    playing = await fetch_playing(hass, PLAYER, lookup_lyrics=True)
    queue = RESPONSES["queue"]
    assert queue["flow_mode"] is True  # flow mode changes nothing about where the ids are
    details = queue["current_item"]["streamdetails"]
    assert playing.uri == CAPTURE["state"]["attributes"]["media_content_id"] and playing.provider == "library"
    assert playing.tried == [(details["item_id"], details["provider"])]
    assert [f"{p}://track/{i}" for i, p in playing.tried] == CAPTURE["tried"]
    assert playing.energy is None and playing.bpm is None
    summary = playing.summary()
    for key in ("uri", "title", "artist", "duration", "bpm", "musical_key", "energy_points", "energy_from", "lyric_lines", "lyrics_note"):
        assert summary[key] == CAPTURE["track"][key], key
    assert summary["smart_fades"] == "unknown"  # the capture predates asking for the providers


async def test_the_missing_analysis_is_reported_as_on_the_owners_server(hass: HomeAssistant, captured: CapturedMass) -> None:
    playing = await fetch_playing(hass, PLAYER)
    with pytest.raises(MusicAssistantMissing) as err:
        analysis_for(playing)
    assert err.value.reason == CAPTURE["analysis_error"]["reason"]
    assert str(err.value) == CAPTURE["analysis_error"]["message"]


def test_the_relay_refused_the_token_on_the_ingress_site() -> None:
    relay = CAPTURE["milkdrop"]
    assert relay["status"] == "auth" and relay["beats"] == 0
    assert relay["message"].endswith("Ingress authentication failed.")
