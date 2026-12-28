"""A fake Music Assistant 2.10.16 server behind Home Assistant's Music Assistant integration.

Shaped after the Music Assistant source at tag 2.10.16 (server) and 1.1.205 (models),
until captures from the owner's server replace these shapes:

- ``music/tracks/get`` → ``Track.to_dict()``: ``duration`` in whole seconds,
  ``audio_metadata`` {bpm, musical_key} or None, ``metadata.lrc_lyrics``,
  ``provider_mappings`` with ``item_id``, ``provider_domain``, ``provider_instance``.
- ``player_queues/get`` → ``PlayerQueue.to_dict()`` with ``current_item.streamdetails``
  (``provider``, ``item_id``) and ``current_item.media_item`` (the track).
- ``players/get`` → ``PlayerState.to_dict()``, or None for a player it does not know.
- ``audio_analysis/wave_form`` → 1800 floats (0-1) or None. Analysis is stored under the
  streaming provider's domain; a ``library`` id resolves to no music provider and gives None
  (``AudioAnalysisController.get_audio_analysis``).
- ``metadata/get_track_lyrics`` → ``[lyrics, lrc_lyrics]``.
- ``music/playlists/playlist_tracks`` → every item, whatever ``limit`` and ``offset`` say: ``PlaylistController.tracks``
  has no such parameters in 2.10 and ``helpers/api.py`` drops arguments it does not know. It answers from a cache
  unless ``force_refresh`` is set, and with ``[]`` when the playlist's provider is not loaded.
- ``music/playlists/add_playlist_tracks`` → ``BackgroundTask.to_dict()`` at once. The songs are added later, by the
  task (``_handle_add_playlist_tracks``). ``tasks/get`` returns the task again.

The songs, artists and ids are made up.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .fakes import FakeTime

MA_PLAYER = "media_player.living_room_a26"
MA_PLAYER_ID = "up7f3c2a1b"
QUEUE_ID = MA_PLAYER_ID
SPOTIFY_INSTANCE = "spotify--Xk2vA9pQ"
SPOTIFY_ID = "6rqhFgbbKwnb9MLmUQDhG6"
LIBRARY_ID = "412"
LRC = "[00:12.50]First line of the song\n[00:15.00]Second line\n[01:02.25]A line in the chorus"


class MusicAssistantError(Exception):
    """Stands in for music_assistant_models.errors.MusicAssistantError."""


def audio_format() -> dict[str, Any]:
    return {"content_type": "ogg", "codec_type": "?", "sample_rate": 44100, "bit_depth": 16, "channels": 2, "output_format_str": "ogg", "bit_rate": 320}


def track(
    *,
    item_id: str = LIBRARY_ID,
    provider: str = "library",
    name: str = "Neon Harbour",
    artist: str = "The Fake Lanterns",
    duration: int = 200,
    bpm: float | None = 120.0,
    lrc: str | None = LRC,
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "provider": provider,
        "name": name,
        "version": "",
        "sort_name": name.lower(),
        "uri": f"{provider}://track/{item_id}",
        "external_ids": [["isrc", "QZFAK2600001"]],
        "is_playable": True,
        "media_type": "track",
        "provider_mappings": [
            {
                "item_id": SPOTIFY_ID,
                "provider_domain": "spotify",
                "provider_instance": SPOTIFY_INSTANCE,
                "available": True,
                "in_library": None,
                "is_unique": None,
                "audio_format": audio_format(),
                "url": f"https://open.spotify.com/track/{SPOTIFY_ID}",
                "details": None,
            }
        ],
        "metadata": {"description": None, "images": None, "genres": None, "mood": None, "lyrics": None, "lrc_lyrics": lrc,
                     "explicit": False, "popularity": 41, "last_refresh": None},
        "favorite": False,
        "position": None,
        "date_added": None,
        "duration": duration,
        "artists": [{"item_id": "77", "provider": "library", "name": artist, "version": "", "sort_name": artist.lower(),
                     "uri": "library://artist/77", "external_ids": [], "is_playable": True, "media_type": "artist", "available": True,
                     "image": None, "year": None, "translation_key": None}],
        "last_played": 0,
        "album": {"item_id": "31", "provider": "library", "name": "Fake Harbour Lights", "version": "", "sort_name": "fake harbour lights",
                  "uri": "library://album/31", "external_ids": [], "is_playable": True, "media_type": "album", "available": True,
                  "image": None, "year": 2024, "translation_key": None},
        "disc_number": 1,
        "track_number": 3,
        "audio_metadata": {"bpm": bpm, "musical_key": "A minor"} if bpm else None,
    }


def queue(current: dict[str, Any] | None, *, elapsed: float = 0.0) -> dict[str, Any]:
    item = None
    if current is not None:
        mapping = current["provider_mappings"][0]
        item = {
            "queue_id": QUEUE_ID,
            "queue_item_id": "f3a90c1d2e4b4f5a8b6c7d8e9f0a1b2c",
            "name": f"{current['artists'][0]['name']} - {current['name']}",
            "duration": current["duration"],
            "sort_index": 3,
            "streamdetails": {
                "provider": mapping["provider_instance"],
                "item_id": mapping["item_id"],
                "audio_format": audio_format(),
                "media_type": "track",
                "stream_type": "custom",
                "duration": current["duration"],
                "size": None,
                "stream_metadata": None,
                "audio_processing": None,
                "loudness": -8.4,
                "loudness_album": None,
                "prefer_album_loudness": False,
                "volume_normalization_mode": "fallback_dynamic",
                "volume_normalization_gain_correct": -5.6,
                "target_loudness": -14.0,
            },
            "media_item": current,
            "image": None,
            "index": 3,
            "available": True,
            "extra_attributes": {},
        }
    return {
        "queue_id": QUEUE_ID, "active": True, "display_name": "Living room A26", "available": True, "items": 12,
        "shuffle_enabled": False, "repeat_mode": "off", "crossfade_enabled": False, "autoplay_enabled": False,
        "current_index": 3, "elapsed_time": elapsed, "elapsed_time_last_updated": 1765483200.0, "playback_speed": 1.0,
        "state": "playing", "current_item": item, "next_item": None, "sources": [], "flow_mode": False, "resume_pos": 0,
        "is_dynamic": False, "extra_attributes": {}, "dont_stop_the_music_enabled": False, "radio_source": [],
    }


PLAYLIST_ID = "7"
PLAYLIST = f"library://playlist/{PLAYLIST_ID}"


def provider_track(item_id: str, name: str, artist: str = "The Fake Lanterns", duration: int = 200) -> dict[str, Any]:
    """A track as a provider gives it, for example on a playlist: its only mapping is its own id."""
    t = track(item_id=item_id, provider=SPOTIFY_INSTANCE, name=name, artist=artist, duration=duration)
    t["provider_mappings"][0]["item_id"] = item_id
    return t


class FakePlaylist:
    """A library playlist and what its provider has on it. `cached` is what Music Assistant read last."""

    def __init__(self, name: str, items: list[dict[str, Any]], *, editable: bool = True) -> None:
        self.name = name
        self.items = items
        self.cached = list(items)
        self.editable = editable

    def to_dict(self, item_id: str) -> dict[str, Any]:
        return {
            "item_id": item_id, "provider": "library", "name": self.name, "uri": f"library://playlist/{item_id}", "media_type": "playlist",
            "owner": "someone", "is_editable": self.editable, "is_dynamic": False, "supported_mediatypes": ["track"],
            "provider_mappings": [{"item_id": "5kFake", "provider_domain": "spotify", "provider_instance": SPOTIFY_INSTANCE, "available": True}],
        }


def ma_player(player_id: str, name: str, host: str | None, members: tuple[str, ...] = ()) -> dict[str, Any]:
    """PlayerState.to_dict(), shortened: a device's address is one of its identifiers (models 1.1.205, DeviceInfo)."""
    known = {"mac_address": "AA:BB:CC:00:00:01"} | ({"ip_address": host} if host else {})
    return {
        "player_id": player_id, "provider": "airplay", "type": "player", "name": name, "available": True, "playback_state": "playing",
        "device_info": {"model": "A26", "manufacturer": "Somebody", "software_version": None, "model_id": None, "manufacturer_id": None, "identifiers": known},
        "group_members": list(members),
    }


class FakeMass:
    """MusicAssistantClient.send_command over the fake server's data."""

    def __init__(self) -> None:
        self.tracks: dict[tuple[str, str], dict[str, Any]] = {}
        self.waves: dict[tuple[str, str], list[float]] = {}  # (item_id, provider domain)
        self.lyrics: dict[str, str] = {}
        self.queues: dict[str, dict[str, Any]] = {}
        self.players: dict[str, dict[str, Any]] = {MA_PLAYER_ID: ma_player(MA_PLAYER_ID, "Living room A26", "192.0.2.20")}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: dict[str, Exception] = {}
        self.server_info = SimpleNamespace(to_dict=lambda: {
            "server_id": "fakeserver01", "server_version": "2.10.16", "schema_version": 65, "min_supported_schema_version": 28,
            "base_url": None, "homeassistant_addon": True, "onboard_done": True, "name": "Music Assistant", "status": "running",
            "internal_url": "http://192.0.2.10:8095",
        })
        self.player_queues = SimpleNamespace(get=lambda queue_id: None)
        self.smart_fades = "loaded"  # loaded, unavailable or missing
        self.playlists: dict[str, FakePlaylist] = {}
        self.spotify = True  # the provider is available
        self.tasks: dict[str, dict[str, Any]] = {}
        self.task_polls = 1  # how often tasks/get says "running" before the task is done
        self.not_at_provider: set[str] = set()  # uris that the playlist's provider does not have
        self.lose_answer = False  # the connection breaks after the server got the request to add

    def add(self, t: dict[str, Any], wave: list[float] | None) -> dict[str, Any]:
        self.tracks[(t["provider"], t["item_id"])] = t
        for m in t["provider_mappings"]:
            self.tracks[(m["provider_instance"], m["item_id"])] = t
            if wave is not None:
                self.waves[(m["item_id"], m["provider_domain"])] = wave
        return t

    def play(self, t: dict[str, Any], *, elapsed: float = 0.0) -> None:
        self.queues[QUEUE_ID] = queue(t, elapsed=elapsed)

    @staticmethod
    def _domain(provider: str) -> str | None:
        """get_provider(): a streaming provider's analysis is keyed by its domain; 'library' is no music provider."""
        if provider == "library":
            return None
        return provider.split("--", 1)[0]

    def _run_add(self, playlist: FakePlaylist, uris: list[str], task: dict[str, Any]) -> None:
        """_handle_add_playlist_tracks: what is there already or cannot be found is left out, and the task still succeeds."""
        if not playlist.editable:
            task.update(status="failed", last_error=f"Playlist {playlist.name} is not editable")
            return
        there = {t["uri"] for t in playlist.items} | {t["item_id"] for t in playlist.items}
        for uri in uris:
            provider, item_id = uri.split("://track/")
            mapping = self.tracks[(provider, item_id)]["provider_mappings"][0]
            if uri in there or mapping["item_id"] in there or uri in self.not_at_provider:
                continue
            t = self.tracks[(provider, item_id)]
            playlist.items.append(provider_track(mapping["item_id"], t["name"], t["artists"][0]["name"], t["duration"]))
        task.update(status="success")

    def _playlist_command(self, command: str, args: dict[str, Any]) -> Any:
        if command == "music/playlists/library_items":
            found = [p.to_dict(k) for k, p in self.playlists.items()]
            return found[args.get("offset", 0):][: args.get("limit", 500)]
        if command == "music/playlists/add_playlist_tracks":
            task_id = f"task{len(self.tasks)}"
            self.tasks[task_id] = {
                "id": task_id, "name": "Add items to playlist", "status": "pending", "last_error": None, "failure_count": 0, "failure_messages": [],
                "polls": self.task_polls, "work": (self.playlists[str(args["db_playlist_id"])], args["uris"]),
            }
            if self.lose_answer:
                self._run_add(*self.tasks[task_id].pop("work"), self.tasks[task_id])
                future = asyncio.get_running_loop().create_future()
                future.cancel()  # MusicAssistantClient.disconnect() cancels the answers it waits for
                return future
            return {k: v for k, v in self.tasks[task_id].items() if k not in ("polls", "work")}
        assert args["provider_instance_id_or_domain"] == "library"
        if args["item_id"] not in self.playlists:
            raise MusicAssistantError(f"playlist {args['item_id']} not found in library")
        playlist = self.playlists[args["item_id"]]
        if command == "music/playlists/get":
            return playlist.to_dict(args["item_id"])
        if not self.spotify:
            return []
        if args.get("force_refresh"):
            playlist.cached = list(playlist.items)
        return list(playlist.cached)

    async def send_command(self, command: str, require_schema: int | None = None, **args: Any) -> Any:
        self.calls.append((command, args))
        if command in self.fail:
            raise self.fail[command]
        if command.startswith("music/playlists/"):
            answer = self._playlist_command(command, args)
            return await answer if isinstance(answer, asyncio.Future) else answer
        if command == "tasks/get":
            task = self.tasks[args["task_id"]]
            task["polls"] -= 1
            if task["polls"] < 0 and "work" in task:
                self._run_add(*task.pop("work"), task)
            elif "work" in task:
                task["status"] = "running"
            return {k: v for k, v in task.items() if k not in ("polls", "work")}
        if command == "players/get":
            return self.players.get(args["player_id"])
        if command == "player_queues/get":
            return self.queues.get(args["queue_id"])
        if command == "music/tracks/get":
            key = (args["provider_instance_id_or_domain"], args["item_id"])
            if key not in self.tracks:
                raise MusicAssistantError(f"Track {key[1]} not found on provider {key[0]}")
            return self.tracks[key]
        if command == "music/search":
            # SearchResults.to_dict(): full tracks. The search finds words anywhere, so other songs of the artist come too.
            assert args["media_types"] == ["track"]
            words = set(args["search_query"].casefold().split())
            hits = [t for (provider, _id), t in self.tracks.items() if provider == t["provider"] and words & set(f"{t['name']} {t['artists'][0]['name']}".casefold().split())]
            return {"artists": [], "albums": [], "genres": [], "tracks": hits[: args["limit"]], "playlists": [], "radio": [], "audiobooks": [], "podcasts": []}
        if command == "audio_analysis/wave_form":
            domain = self._domain(args["provider_instance_id_or_domain"])
            return self.waves.get((args["item_id"], domain)) if domain else None
        if command == "providers":
            # ProviderInstance.to_dict() (models 1.1.205): Smart Fades is an optional audio_analysis provider.
            out = [{"type": "music", "domain": "spotify", "name": "Spotify", "instance_id": SPOTIFY_INSTANCE,
                    "supported_features": ["library_tracks", "lyrics", "playlist_tracks_edit"], "available": self.spotify, "is_streaming_provider": True,
                    "lookup_key": SPOTIFY_INSTANCE}]
            if self.smart_fades != "missing":
                out.append({"type": "audio_analysis", "domain": "smart_fades", "name": "Smart Fades", "instance_id": "smart_fades",
                            "supported_features": [], "available": self.smart_fades == "loaded", "is_streaming_provider": None,
                            "lookup_key": "smart_fades"})
            return out
        if command == "metadata/get_track_lyrics":
            lrc = self.lyrics.get(args["track"]["uri"])
            return [None, lrc]
        raise MusicAssistantError(f"Invalid command: {command}")

    def commands(self, name: str) -> list[dict[str, Any]]:
        return [args for command, args in self.calls if command == name]


def unload_music_assistant(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Mark the fake entry unloaded, so Home Assistant's teardown does not import the real integration."""
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


def add_music_assistant(hass: HomeAssistant, mass: Any, *, player: str = MA_PLAYER, player_id: str = MA_PLAYER_ID) -> MockConfigEntry:
    """A loaded Music Assistant config entry whose runtime_data.mass is `mass`, and its player entity.

    Call unload_music_assistant() after the test."""
    entry = MockConfigEntry(domain="music_assistant", title="Music Assistant", data={"url": "http://192.0.2.10:8095"}, state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(mass=mass, listen_task=None)
    er.async_get(hass).async_get_or_create(
        "media_player", "music_assistant", player_id, config_entry=entry, suggested_object_id=player.split(".", 1)[1]
    )
    return entry


def set_ma_player(
    hass: HomeAssistant,
    time: FakeTime,
    t: dict[str, Any] | None,
    *,
    state: str = "playing",
    position: float | None = 0.0,
    player: str = MA_PLAYER,
) -> None:
    """The Music Assistant media player as Home Assistant shows it: media_content_id is the item's URI."""
    attrs: dict[str, Any] = {"friendly_name": "Living room A26", "mass_player_type": "player", "active_queue": QUEUE_ID}
    if t is not None:
        attrs.update(
            media_content_id=t["uri"],
            media_content_type="music",
            media_title=t["name"],
            media_artist=t["artists"][0]["name"],
            media_album_name=t["album"]["name"],
            media_duration=t["duration"],
        )
    if position is not None and t is not None:
        attrs["media_position"] = int(position)
        attrs["media_position_updated_at"] = time.utcnow()
    hass.states.async_set(player, state, attrs)


LIVE_SOURCE = "spotify_connect://audio_source/wiim_uuid:00000000-0000-4000-8000-4bc905b3ecb1"


def set_live_player(
    hass: HomeAssistant, time: FakeTime, t: dict[str, Any] | None, *, state: str = "playing", position: float = 0.0, title: str = "", player: str = MA_PLAYER
) -> None:
    """The same player while a song comes from the Spotify app, as captured on Music Assistant 2.11.2: one address for every song and no
    queue. Without a track, the source has only given its own name so far. `title`: Spotify's title, where Music Assistant's is another."""
    attrs: dict[str, Any] = {
        "friendly_name": "Living room A26", "mass_player_type": "player", "active_queue": None, "app_id": LIVE_SOURCE,
        "media_content_id": LIVE_SOURCE, "media_content_type": "music", "media_title": "Spotify Connect",
    }
    if t is not None:
        attrs.update(
            media_title=title or t["name"], media_artist=t["artists"][0]["name"], media_album_name=t["album"]["name"], media_duration=t["duration"],
            media_position=int(position), media_position_updated_at=time.utcnow(),
        )
    hass.states.async_set(player, state, attrs)
