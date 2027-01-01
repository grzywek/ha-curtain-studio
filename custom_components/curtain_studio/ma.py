"""Music Assistant: the playing track and its analysis, through Home Assistant's Music Assistant integration.

What Music Assistant 2.10 gives its API clients (read in its source at tag 2.10.16, and in
Home Assistant's integration from 2026.10 to 2026.12):

- Home Assistant's Music Assistant integration keeps its client in
  ``entry.runtime_data.mass`` (a ``MusicAssistantClient``). ``send_command(command, **args)``
  sends any API command and returns the raw JSON result.
- A Music Assistant media player reports the playing item's URI as ``media_content_id``
  (``<provider>://track/<item_id>``: ``library://track/12`` for a library track,
  ``spotify--x1y2://track/4uLU…`` for a provider's) and its queue id as ``active_queue``.
- ``player_queues/get`` returns the queue. Its ``current_item.streamdetails`` holds the
  provider-native ``item_id`` and ``provider`` of what plays.
- ``music/tracks/get`` returns the full track: ``duration`` (whole seconds),
  ``audio_metadata`` (``{bpm, musical_key}``, None until the track was analysed),
  ``metadata.lrc_lyrics`` (synced lyrics, when a lyrics provider found them) and
  ``provider_mappings`` (the provider-native ids).
- ``audio_analysis/wave_form`` returns 1800 RMS bins (0-1) over the track, or None. Analysis
  is stored under the provider-native id, so a ``library`` id gives None.
- ``metadata/get_track_lyrics`` looks lyrics up on demand and returns ``[lyrics, lrc_lyrics]``.
- ``providers`` (scope ``PROVIDERS_READ``, which Home Assistant's client already uses when it connects)
  lists the loaded providers. Smart Fades (``domain: "smart_fades"``, an ``audio_analysis`` provider) is
  optional in 2.10 (``"builtin": false``), and it is the only one that stores the energy curve and the
  beats. Without it no song is ever analysed.
- ``music/playlists/playlist_tracks`` returns a playlist's items (``controllers/music/media/playlists.py``). In 2.10
  it takes no ``limit`` or ``offset``, ignores them without a word and answers with everything. From 2.11 on it
  returns 500 items unless ``limit`` is 0. The answer comes from a cache that is hours old at times;
  ``force_refresh`` reads the playlist anew. If the playlist's provider is not loaded, the answer is an empty list.
- ``music/playlists/add_playlist_tracks`` (``db_playlist_id``, ``uris``) takes a library playlist only and answers
  before anything is added: it returns a background task, which ``tasks/get`` follows. The task fails if the playlist
  is not editable. It leaves out songs that are on the playlist already (by URI or by the provider's id) and looks for
  the song at the playlist's provider if it comes from another one. If it finds none, it adds nothing and still ends
  with ``success``, so only the playlist says whether the song is on it.

Music Assistant analyses a streamed track while it plays (its Smart Fades analysis), so the
analysis exists after the track's first play through Music Assistant. Beat positions are
stored but not exposed in 2.10; analysis.py fits the grid instead.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .analysis import AnalysisError, analyse_music_assistant, apply_exact_beats
from .clock import REAL_TIME, MediaClock, TimeSource, Track, plain, player_state, short_title
from .const import DOMAIN
from .milkdrop import RelayBeats, collect_beats

_LOGGER = logging.getLogger(__name__)

MA_DOMAIN = "music_assistant"
ATTR_ACTIVE_QUEUE = "active_queue"
ACTIVE_STATES = ("playing", "paused", "buffering")
MAX_ANALYSIS_TRIES = 6  # provider ids tried for the energy curve
MAX_URIS = 10
MAX_LYRIC_LINES = 2000
DURATION_STEP = 1.0  # Music Assistant gives durations in whole seconds
STATE_KEYS = (
    "media_content_id", "media_content_type", "media_title", "media_artist", "media_album_name",
    "media_duration", "media_position", "media_position_updated_at", ATTR_ACTIVE_QUEUE, "mass_player_type",
)

_URI = re.compile(r"^([A-Za-z0-9_.\-]+)://([a-z_]+)/(.+)$")
_LRC_LINE = re.compile(r"^\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\](.*)$")


class MusicAssistantMissing(ServiceValidationError):
    """What is missing to read the playing song from Music Assistant, said exactly.

    reason: unknown_player, nothing_playing, not_a_track, not_found, not_set_up, not_ma_player,
    refused, no_answer, no_smart_fades, not_analysed, no_tempo, unusable, not_editable.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass
class PlayingTrack:
    """The track a Music Assistant player plays, with what Music Assistant knows about it."""

    player: str
    uri: str
    provider: str
    item_id: str
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float | None = None
    uris: list[str] = field(default_factory=list)
    bpm: float | None = None
    musical_key: str | None = None
    live: bool = False  # it comes from a live source, whose sound Music Assistant neither analyses nor passes on
    energy: list[float] | None = None
    energy_from: tuple[str, str] | None = None  # (item_id, provider) the curve came from
    tried: list[tuple[str, str]] = field(default_factory=list)
    lyrics: list[dict[str, Any]] = field(default_factory=list)
    lyrics_note: str | None = None
    smart_fades: str | None = None  # loaded, unavailable, missing or unknown; asked only when there is no curve
    smart_fades_note: str | None = None

    def describe(self) -> str:
        if self.title and self.artist:
            return f"{self.artist} – {self.title}"
        return self.title or self.uri

    def song(self) -> dict[str, Any]:
        """The show model's song block."""
        return {
            "title": self.title[:200],
            "artist": self.artist[:200],
            "album": self.album[:200],
            "duration": self.duration,
            "uris": self.uris[:MAX_URIS],
            "match": [],
        }

    def summary(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "title": self.title,
            "artist": self.artist,
            "duration": self.duration,
            "bpm": self.bpm,
            "musical_key": self.musical_key,
            "energy_points": len(self.energy) if self.energy else 0,
            "energy_from": "/".join(reversed(self.energy_from)) if self.energy_from else None,
            "lyric_lines": len(self.lyrics),
            "lyrics_note": self.lyrics_note,
            "smart_fades": self.smart_fades,
            "live": self.live,
        }


# ------------------------------------------------------------------ parsing
def parse_uri(uri: str) -> tuple[str, str, str] | None:
    """(provider, media type, item id) of a Music Assistant URI, or None."""
    match = _URI.match(str(uri or "").strip())
    return (match.group(1), match.group(2), match.group(3)) if match else None


def parse_lrc(text: str | None) -> list[dict[str, Any]]:
    """Synced lyric lines from LRC text (Music Assistant gives one timestamp per line)."""
    lines: list[dict[str, Any]] = []
    for raw in str(text or "").splitlines():
        match = _LRC_LINE.match(raw.strip())
        if not match:
            continue
        minutes, seconds, fraction, words = match.groups()
        t = int(minutes) * 60 + int(seconds) + (int(fraction) / 10 ** len(fraction) if fraction else 0.0)
        lines.append({"t": round(t, 3), "text": words.strip()[:300]})
        if len(lines) >= MAX_LYRIC_LINES:
            break
    return sorted(lines, key=lambda line: line["t"])


def _names(items: Any) -> str:
    if not isinstance(items, list):
        return ""
    return " / ".join(str(i.get("name")) for i in items if isinstance(i, dict) and i.get("name"))


# ------------------------------------------------------------------- client
def find_client(hass: HomeAssistant, player: str) -> Any:
    """The Music Assistant client that serves `player`, or MusicAssistantMissing saying why not."""
    loaded = [e for e in hass.config_entries.async_entries(MA_DOMAIN) if e.state is ConfigEntryState.LOADED]
    if not loaded:
        raise MusicAssistantMissing(
            "not_set_up",
            "Music Assistant is not set up in Home Assistant. To get song analysis, add the Music Assistant "
            "integration (Settings → Devices & services).",
        )
    entity = er.async_get(hass).async_get(player)
    if entity is None or entity.platform != MA_DOMAIN:
        raise MusicAssistantMissing(
            "not_ma_player",
            f"{player} is not a Music Assistant player. Choose the speaker's entity from the Music Assistant integration.",
        )
    entry = hass.config_entries.async_get_entry(entity.config_entry_id) if entity.config_entry_id else None
    if entry is None or entry.state is not ConfigEntryState.LOADED:
        raise MusicAssistantMissing("not_set_up", f"The Music Assistant entry for {player} is not loaded. Reload Music Assistant in Settings → Devices & services.")
    mass = getattr(getattr(entry, "runtime_data", None), "mass", None)
    if mass is None or not callable(getattr(mass, "send_command", None)):
        raise MusicAssistantMissing(
            "not_set_up",
            "Home Assistant's Music Assistant integration has no client to query (entry.runtime_data.mass). "
            "This Home Assistant version may have changed it, and Curtain Studio needs an update.",
        )
    return mass


async def _send(mass: Any, command: str, **args: Any) -> Any:
    try:
        return await mass.send_command(command, **args)
    except asyncio.CancelledError as err:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise
        # The client cancels the answers it waits for when it loses its connection. Nobody stopped this task.
        raise MusicAssistantMissing("no_answer", f"The connection to Music Assistant broke before it answered {command}.") from err
    except Exception as err:  # noqa: BLE001 - the client raises its own error types; each is reported
        raise MusicAssistantMissing("refused", f"Music Assistant did not respond to {command}: {err}") from err


# -------------------------------------------------------------------- fetch
def _track_uris(uri: str, track: dict[str, Any]) -> list[str]:
    """The playing URI, the track's own URI, then every provider mapping's, without repeats."""
    mappings = [m for m in track.get("provider_mappings") or [] if isinstance(m, dict)]
    uris = [uri, str(track.get("uri") or "")]
    uris += [f"{m['provider_instance']}://track/{m['item_id']}" for m in mappings if m.get("provider_instance") and m.get("item_id")]
    return [u for u in dict.fromkeys(uris) if u][:MAX_URIS]


def _playlist_id(uri: str) -> str:
    parsed = parse_uri(uri)
    if not parsed or parsed[:2] != ("library", "playlist") or not parsed[2].isdigit():
        raise ValueError("Choose a Music Assistant library playlist")
    return parsed[2]


async def _playlist_items(mass: Any, uri: str, *, fresh: bool) -> list[dict[str, Any]]:
    """Everything on a playlist. Raises instead of giving a part of it."""
    result = await _send(mass, "music/playlists/playlist_tracks", item_id=_playlist_id(uri),
                         provider_instance_id_or_domain="library", force_refresh=fresh, limit=0)
    if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
        raise ValueError("Unexpected playlist response from Music Assistant")
    return result


def _playlist_song(item: dict[str, Any]) -> dict[str, Any]:
    uri = str(item.get("uri") or "")
    if not uri and item.get("provider") and item.get("item_id"):
        uri = f"{item['provider']}://track/{item['item_id']}"
    return {"title": item.get("name", ""), "artist": _names(item.get("artists")), "uris": _track_uris(uri, item), "duration": item.get("duration")}


async def music_list(hass: HomeAssistant, player: str, playlist: str = "", offset: int = 0) -> dict[str, Any]:
    """Page through the MA library's playlists or the tracks on one of them. Only request metadata."""
    mass = find_client(hass, player)
    size = 100
    if playlist:
        found = (await _playlist_items(mass, playlist, fresh=False))[offset:]
        items = [_playlist_song(item) for item in found[:size] if item.get("media_type", "track") == "track"]
        return {"items": items, "next": offset + size if len(found) > size else None}
    result = await _send(mass, "music/playlists/library_items", limit=size + 1, offset=offset)
    if not isinstance(result, list):
        raise ValueError("Unexpected playlist response from Music Assistant")
    items = []
    for item in result[:size]:
        key = str(item.get("item_id", "")) if isinstance(item, dict) else ""
        if key.isdigit():
            items.append({"title": item.get("name", ""), "uri": f"library://playlist/{key}", "editable": item.get("is_editable") is True})
    return {"items": items, "next": offset + size if len(result) > size else None}


EDIT_FEATURE = "playlist_tracks_edit"
TASK_DONE = ("success", "partial_success", "failed", "cancelled")
TASK_WAIT_S = 45.0  # how long an add may take before its result counts as unknown


async def _playlist_provider(mass: Any, playlist: dict[str, Any]) -> dict[str, Any]:
    """The loaded provider that a playlist lives on. Raises MusicAssistantMissing when it is not there."""
    mappings = {m.get("provider_instance") for m in playlist.get("provider_mappings") or [] if isinstance(m, dict)}
    providers = [p for p in await _send(mass, "providers") or [] if isinstance(p, dict) and p.get("instance_id") in mappings]
    found = next((p for p in providers if p.get("available")), None)
    if found is None:
        name = providers[0].get("name") if providers else "its music service"
        raise MusicAssistantMissing("refused", f"Can't read the playlist “{playlist.get('name', '')}”, because {name} is not available in Music Assistant.")
    return found


async def _playlist(mass: Any, uri: str) -> dict[str, Any]:
    found = await _send(mass, "music/playlists/get", item_id=_playlist_id(uri), provider_instance_id_or_domain="library")
    if not isinstance(found, dict):
        raise MusicAssistantMissing("refused", "Music Assistant does not have this playlist any more.")
    return found


async def check_editable(hass: HomeAssistant, player: str, uri: str) -> str:
    """The playlist's name when Music Assistant can add songs to it. Raises MusicAssistantMissing with the reason."""
    mass = find_client(hass, player)
    playlist = await _playlist(mass, uri)
    provider = await _playlist_provider(mass, playlist)
    name = str(playlist.get("name") or "")
    if playlist.get("is_editable") is not True or EDIT_FEATURE not in (provider.get("supported_features") or []):
        raise MusicAssistantMissing("not_editable", f"Music Assistant can't change the playlist “{name}”.")
    return name


async def playlist_songs(hass: HomeAssistant, player: str, uri: str) -> list[dict[str, Any]]:
    """Every song on a playlist, read anew. Raises when Music Assistant cannot give all of them."""
    mass = find_client(hass, player)
    items = await _playlist_items(mass, uri, fresh=True)
    if not items:
        # Without the playlist's provider Music Assistant answers with an empty list. That is not an empty playlist.
        await _playlist_provider(mass, await _playlist(mass, uri))
    return [_playlist_song(item) for item in items if item.get("media_type", "track") == "track"]


async def add_to_playlist(hass: HomeAssistant, player: str, uri: str, track_uri: str, time_source: TimeSource = REAL_TIME) -> str | None:
    """Ask Music Assistant to add a track, and wait for its background task. Returns why the task failed, or None.

    None does not mean that the song is on the playlist: read it again (see the module's notes). Raises
    MusicAssistantMissing when the request was refused or its answer or the task's end is not known."""
    mass = find_client(hass, player)
    task = await _send(mass, "music/playlists/add_playlist_tracks", db_playlist_id=_playlist_id(uri), uris=[track_uri])
    if not isinstance(task, dict) or not task.get("id"):
        return None  # a server from before the background tasks: it answered after adding
    until = time_source.now() + TASK_WAIT_S
    while task.get("status") not in TASK_DONE:
        if time_source.now() >= until:
            raise MusicAssistantMissing("no_answer", f"Music Assistant has not finished adding the song within {TASK_WAIT_S:.0f} s.")
        await time_source.sleep(1.0)
        task = await _send(mass, "tasks/get", task_id=task["id"])
        if not isinstance(task, dict):
            raise MusicAssistantMissing("no_answer", "Music Assistant did not say whether it added the song.")
    if task["status"] in ("failed", "cancelled"):
        return str(task.get("last_error") or f"The task was {task['status']}.")
    return "; ".join(str(m) for m in task.get("failure_messages") or []) or None


async def fetch_track(hass: HomeAssistant, player: str, uri: str) -> dict[str, Any]:
    """The song block (see fetch_song) of a track that `player`'s Music Assistant knows, whether or not it plays."""
    parsed = parse_uri(uri)
    if parsed is None or parsed[1] != "track":
        raise MusicAssistantMissing("not_a_track", f"{uri or 'This song'} is not a Music Assistant track.")
    track = await _send(find_client(hass, player), "music/tracks/get", item_id=parsed[2], provider_instance_id_or_domain=parsed[0])
    if not isinstance(track, dict):
        raise MusicAssistantMissing("refused", f"Music Assistant returned no track for {uri}.")
    return {**_playlist_song(track), "uris": _track_uris(uri, track)}


async def speakers(hass: HomeAssistant, player: str) -> list[dict[str, Any]]:
    """The speakers behind a player, itself first and then those grouped with it: name, entity id if Home Assistant has one, and address in the
    network. The address is None where Music Assistant does not know it."""
    mass, registry = find_client(hass, player), er.async_get(hass)
    entity = registry.async_get(player)
    own = {e.unique_id: e.entity_id for e in er.async_entries_for_config_entry(registry, entity.config_entry_id)} if entity.config_entry_id else {}
    out: list[dict[str, Any]] = []
    waiting = [entity.unique_id]
    while waiting and len(out) < MOST_SPEAKERS:
        one = await _send(mass, "players/get", player_id=waiting.pop(0))
        if not isinstance(one, dict):
            continue
        info = one.get("device_info") if isinstance(one.get("device_info"), dict) else {}
        known = info.get("identifiers") if isinstance(info.get("identifiers"), dict) else {}
        found = str(one.get("player_id") or "")
        out.append({"name": str(one.get("name") or found), "entity": own.get(found), "host": known.get("ip_address") or info.get("ip_address") or None})
        if len(out) == 1:
            members = one.get("group_members") or one.get("group_childs") or []
            waiting = [str(m) for m in members if m != found]
    return out


def server_address(hass: HomeAssistant, player: str) -> str | None:
    """Where the Music Assistant server of a player is, as Home Assistant's integration has it."""
    entity = er.async_get(hass).async_get(player)
    entry = hass.config_entries.async_get_entry(entity.config_entry_id) if entity is not None and entity.config_entry_id else None
    url = entry.data.get("url") if entry is not None and entry.domain == MA_DOMAIN else None
    return str(url) if url else None


SEARCH_LIMIT = 25
MOST_SPEAKERS = 8


def _list(hass: HomeAssistant) -> Any:
    """Curtain Studio's own list of songs (choreography.Choreographies), or None."""
    return hass.data.get(DOMAIN, {}).get("choreographies")


async def _find(mass: Any, wanted: Track, songs: Any = None, raw: dict[str, Any] | None = None) -> str:
    """The URI of the track that a live source plays. Music Assistant's API tells only its title, artist, album and length (docs/adr/021).

    `songs` is Curtain Studio's own list, which helps twice. When several tracks fit, the one that waits there for a play comes first
    (`Choreographies.awaited`). And a search can miss a song that is there: on 2026-12-30, it had only "Song / Its English Title" for one that the playlist
    and Spotify call "Song (from the film)", so nothing recorded it. Then the URI from the list holds. Raises MusicAssistantMissing when no track fits
    all of them: another recording would have other beats."""
    result = await _send(mass, "music/search", search_query=f"{wanted.artist} {short_title(wanted.title)}".strip(), media_types=["track"], limit=SEARCH_LIMIT)
    if raw is not None:
        raw["search"] = result
    found = []
    awaited = {uri.casefold() for uri in songs.awaited_uris(wanted)} if songs is not None else set()
    for item in (result.get("tracks") if isinstance(result, dict) else None) or []:
        if not isinstance(item, dict) or not item.get("duration") or not (uri := _playlist_song(item)["uris"]):
            continue
        name, version, album = str(item.get("name") or ""), str(item.get("version") or ""), item.get("album")
        if not wanted.called(name, _names(item.get("artists"))) or not wanted.lasts(item["duration"]):
            continue
        same_title = plain(f"{name}{version}") == plain(wanted.title)
        same_album = isinstance(album, dict) and plain(str(album.get("name") or "")) == plain(wanted.album)
        waits = not awaited.isdisjoint(u.casefold() for u in uri)
        found.append((same_title, same_album, waits, -abs(item["duration"] - (wanted.duration or 0)), uri[0]))
    if not found and songs is not None and (listed := songs.uris_of(wanted)):
        return listed[0]
    if not found:
        raise MusicAssistantMissing("not_found", f"Music Assistant couldn't find {wanted.describe()} with this length.")
    return max(found, key=lambda f: f[:4])[4]


async def _playing_uri(hass: HomeAssistant, mass: Any, player: str, state: State, raw: dict[str, Any] | None = None) -> str:
    """The URI of the track that a player plays, or MusicAssistantMissing if it plays something else."""
    playing = Track.from_state(state)
    if playing is not None and playing.source and playing.artist:
        return await _find(mass, playing, _list(hass), raw)
    uri = str(state.attributes.get("media_content_id") or "")
    parsed = parse_uri(uri)
    if parsed is None or parsed[1] != "track":
        raise MusicAssistantMissing("not_a_track", f"{player} is playing {uri or 'something without an id'}, which is not a Music Assistant track.")
    return uri


async def known_track(hass: HomeAssistant, player: str, track: Track) -> Track:
    """A live source's song as Music Assistant knows it, with its URI. Any other track stays as it is."""
    if not track.source:
        return track
    mass = find_client(hass, player)
    song = await fetch_track(hass, player, await _find(mass, track, _list(hass)))
    return Track(song["uris"][0], song["title"], song["artist"], track.album, song["duration"] or track.duration)


async def fetch_song(hass: HomeAssistant, player: str, *, lookup_lyrics: bool = False) -> dict[str, Any]:
    """The playing track's song block (dossier format) and its lyrics as Music Assistant stores them.

    ``{"song": {title, artist, album, duration, uris}, "lyrics": {"lrc", "plain", "language"}}``. The lyrics
    are the track's ``metadata.lrc_lyrics`` and ``metadata.lyrics``, unchanged, or None. If it has none,
    `lookup_lyrics` asks Music Assistant's lyrics providers. Music Assistant stores no language for lyrics, so ``language`` is None. Raises
    MusicAssistantMissing like fetch_playing()."""
    state = player_state(hass, player)
    if state is None:
        raise MusicAssistantMissing("unknown_player", f"{player} does not exist.")
    mass = find_client(hass, player)
    if state.state not in ACTIVE_STATES:
        raise MusicAssistantMissing("nothing_playing", f"{player} is not playing anything.")
    uri = await _playing_uri(hass, mass, player, state)
    provider, _media_type, item_id = parse_uri(uri)
    track = await _send(mass, "music/tracks/get", item_id=item_id, provider_instance_id_or_domain=provider)
    if not isinstance(track, dict):
        raise MusicAssistantMissing("refused", f"Music Assistant returned no track for {uri}.")
    album = track.get("album")
    duration = track.get("duration") or state.attributes.get("media_duration")
    metadata = track.get("metadata") or {}

    def text(value: Any) -> str | None:
        return value if isinstance(value, str) and value.strip() else None

    lrc, words = text(metadata.get("lrc_lyrics")), text(metadata.get("lyrics"))
    if lookup_lyrics and not lrc and not words:
        try:
            found = await _send(mass, "metadata/get_track_lyrics", track=track)
        except MusicAssistantMissing as err:
            _LOGGER.warning("Curtain Studio: no lyrics for %s: %s", uri, err)
        else:
            if isinstance(found, list | tuple) and len(found) == 2:
                words, lrc = text(found[0]), text(found[1])

    return {
        "song": {
            "title": str(track.get("name") or state.attributes.get("media_title") or "")[:200],
            "artist": (_names(track.get("artists")) or str(state.attributes.get("media_artist") or ""))[:200],
            "album": (str(album.get("name") or "") if isinstance(album, dict) else str(state.attributes.get("media_album_name") or ""))[:200],
            "duration": float(duration) if duration else None,
            "uris": _track_uris(uri, track),
        },
        "lyrics": {"lrc": lrc, "plain": words, "language": None},
    }


async def fetch_playing(
    hass: HomeAssistant, player: str, *, lookup_lyrics: bool = False, raw: dict[str, Any] | None = None
) -> PlayingTrack:
    """What `player` plays and what Music Assistant knows about it (BPM, energy curve, lyrics).

    Missing analysis is not an error here: `energy` or `bpm` stay None and analysis_for()
    says what is missing. `lookup_lyrics` asks Music Assistant to search lyrics providers
    when the track has none (slower; off for auto shows). Every raw response goes into
    `raw` when given (for captures)."""
    raw = raw if raw is not None else {}
    state = player_state(hass, player)
    if state is None:
        raise MusicAssistantMissing("unknown_player", f"{player} does not exist.")
    mass = find_client(hass, player)  # the most basic reason first: no Music Assistant, or not its player
    if state.state not in ACTIVE_STATES:
        raise MusicAssistantMissing("nothing_playing", f"{player} is not playing anything.")
    uri = await _playing_uri(hass, mass, player, state, raw)
    provider, _media_type, item_id = parse_uri(uri)

    streamdetails: dict[str, Any] | None = None
    queue_id = state.attributes.get(ATTR_ACTIVE_QUEUE)
    if queue_id:
        queue = await _send(mass, "player_queues/get", queue_id=queue_id)
        raw["queue"] = queue
        current = (queue or {}).get("current_item") or {}
        media = current.get("media_item") or {}
        if media.get("uri") == uri:
            streamdetails = current.get("streamdetails")
    track = await _send(mass, "music/tracks/get", item_id=item_id, provider_instance_id_or_domain=provider)
    raw["track"] = track
    if not isinstance(track, dict):
        raise MusicAssistantMissing("refused", f"Music Assistant returned no track for {uri}.")

    album = track.get("album")
    duration = track.get("duration") or state.attributes.get("media_duration")
    playing = PlayingTrack(
        player=player,
        uri=uri,
        provider=provider,
        item_id=item_id,
        title=str(track.get("name") or state.attributes.get("media_title") or ""),
        artist=_names(track.get("artists")) or str(state.attributes.get("media_artist") or ""),
        album=str(album.get("name") or "") if isinstance(album, dict) else str(state.attributes.get("media_album_name") or ""),
        duration=float(duration) if duration else None,
        live=bool(Track.from_state(state).source),
    )
    mappings = [m for m in track.get("provider_mappings") or [] if isinstance(m, dict)]
    playing.uris = _track_uris(uri, track)

    # The energy curve is stored under the provider-native id: what plays first, then the mappings.
    candidates: list[tuple[str, str]] = []
    if streamdetails and streamdetails.get("item_id") and streamdetails.get("provider"):
        candidates.append((str(streamdetails["item_id"]), str(streamdetails["provider"])))
    for m in sorted(mappings, key=lambda m: not m.get("available", True)):
        if m.get("item_id") and m.get("provider_instance"):
            candidates.append((str(m["item_id"]), str(m["provider_instance"])))
    if provider != "library":
        candidates.append((item_id, provider))
    raw["wave_form"] = {}
    for ids in list(dict.fromkeys(candidates))[:MAX_ANALYSIS_TRIES]:
        playing.tried.append(ids)
        curve = await _send(mass, "audio_analysis/wave_form", item_id=ids[0], provider_instance_id_or_domain=ids[1])
        raw["wave_form"][f"{ids[1]}://track/{ids[0]}"] = curve
        if curve:
            playing.energy = [float(v) for v in curve]
            playing.energy_from = ids
            break

    if playing.energy is None:
        playing.smart_fades, playing.smart_fades_note = await smart_fades_state(mass, raw)

    audio = track.get("audio_metadata") or {}
    playing.bpm = float(audio["bpm"]) if audio.get("bpm") else None
    playing.musical_key = audio.get("musical_key")

    metadata = track.get("metadata") or {}
    lrc = metadata.get("lrc_lyrics")
    if not lrc and lookup_lyrics:
        try:
            found = await _send(mass, "metadata/get_track_lyrics", track=track)
        except MusicAssistantMissing as err:
            playing.lyrics_note = f"Lyrics lookup failed: {err}"
            _LOGGER.warning("Curtain Studio: %s", playing.lyrics_note)
        else:
            raw["lyrics"] = found
            if isinstance(found, list | tuple) and len(found) == 2:
                lrc = found[1]
    playing.lyrics = parse_lrc(lrc)
    if not playing.lyrics and playing.lyrics_note is None:
        playing.lyrics_note = "Music Assistant has no synced lyrics for this song."
    return playing


SMART_FADES = "smart_fades"


async def smart_fades_state(mass: Any, raw: dict[str, Any] | None = None) -> tuple[str, str | None]:
    """Whether Music Assistant's Smart Fades analysis is there: loaded, unavailable, missing or unknown (and why)."""
    try:
        providers = await _send(mass, "providers")
    except MusicAssistantMissing as err:
        return "unknown", str(err)
    if raw is not None:
        raw["providers"] = providers
    found = [p for p in providers or [] if isinstance(p, dict) and p.get("domain") == SMART_FADES]
    if not found:
        return "missing", None
    return ("loaded" if any(p.get("available") for p in found) else "unavailable"), None


def analysis_for(playing: PlayingTrack) -> dict[str, Any]:
    """The show model's analysis block, or MusicAssistantMissing saying what is missing.

    Pure and CPU-bound (about a second on a slow host): run it in an executor."""
    what = playing.describe()
    if playing.energy is None and playing.smart_fades == "missing":
        raise MusicAssistantMissing("no_smart_fades", "Smart Fades analysis is not installed in Music Assistant, so no songs are analysed.")
    if playing.energy is None and playing.smart_fades == "unavailable":
        raise MusicAssistantMissing(
            "no_smart_fades", "Smart Fades analysis is installed in Music Assistant but not running, so no songs are analysed."
        )
    if playing.energy is None:
        raise MusicAssistantMissing(
            "not_analysed",
            f"Music Assistant has not analysed {what} yet. It analyses a streamed song the first time it plays "
            "through Music Assistant (Smart Fades analysis). The song gets a show from its next play.",
        )
    if not playing.bpm:
        raise MusicAssistantMissing("no_tempo", f"Music Assistant has an energy curve for {what} but no tempo (BPM), so there is no beat grid.")
    if not playing.duration:
        raise MusicAssistantMissing("unusable", f"Music Assistant has no duration for {what}, so its energy curve has no time scale.")
    try:
        analysis = analyse_music_assistant(playing.bpm, playing.energy, playing.duration, duration_step=DURATION_STEP)
    except AnalysisError as err:
        raise MusicAssistantMissing("unusable", f"Music Assistant's analysis of {what} is not usable: {err}.") from err
    analysis["lyrics"] = list(playing.lyrics)
    return analysis


async def analyse_playing(hass: HomeAssistant, playing: PlayingTrack) -> dict[str, Any]:
    return await hass.async_add_executor_job(analysis_for, playing)


LIVE_NO_RELAY = "Music Assistant doesn't send exact beats for Spotify Connect songs."
FITTED_NOTE = "Using beats estimated from the tempo and energy curve."


def relay_song_beats(hass: HomeAssistant, player: str, found: RelayBeats, time_source: TimeSource) -> list[tuple[float, bool]]:
    """The relay's beats as song positions, through a media clock started on the player now."""
    clock = MediaClock(hass, player, time_source)
    clock.start()
    try:
        return [(clock.position(t), downbeat) for t, downbeat in found.beats]
    finally:
        clock.stop()


async def analyse_with_beats(
    hass: HomeAssistant,
    playing: PlayingTrack,
    *,
    time_source: TimeSource = REAL_TIME,
    relay: Callable[..., Awaitable[RelayBeats]] = collect_beats,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The analysis, with Music Assistant's exact beats from the MilkDrop Visualizer relay when it has them.

    Order of beat sources (stored as `beat_source`): the relay's beats, else the grid fitted to the
    BPM and the energy curve. Returns the analysis and what the relay said, for the panel.

    The relay gives the moment each beat is audible, in Curtain Studio's monotonic time. A media
    clock started on the player now turns those moments into song positions. The runner's clock
    starts on the same player state right after, so a show flashes at the relay's moments (plus
    the speaker delay), whatever the whole-second position the player reports is off by."""
    analysis = await analyse_playing(hass, playing)
    # The relay's beats are those of the queue's song. It has none for a live source (Music Assistant 2.11.2).
    found = RelayBeats("no_beats", LIVE_NO_RELAY) if playing.live else await relay(hass, playing.player, time_source=time_source)
    info: dict[str, Any] = {**found.summary(), "source": "fitted"}
    if found.status != "beats":
        info["message"] = f"{found.message} {FITTED_NOTE}"
        return analysis, info
    song = relay_song_beats(hass, playing.player, found, time_source)
    try:
        analysis = apply_exact_beats(analysis, playing.energy or [], song)
    except AnalysisError as err:
        info["message"] = f"The beats from the MilkDrop Visualizer relay cannot be used: {err}. {FITTED_NOTE}"
        return analysis, info
    info.update(source="milkdrop", message=f"{analysis['beats_exact']} exact beats received from Music Assistant's MilkDrop Visualizer relay.")
    return analysis, info


# ------------------------------------------------------------------ capture
def _redact_lrc(text: Any) -> Any:
    """Keep the timestamps of LRC lyrics, replace the words (lyrics are copyrighted)."""
    if not isinstance(text, str):
        return text
    out = []
    for n, line in enumerate(text.splitlines(), start=1):
        match = re.match(r"^((?:\[[^\]]*\])+)", line)
        out.append(f"{match.group(1) if match else ''}line {n}")
    return "\n".join(out)


def _redact(responses: dict[str, Any]) -> None:
    for holder in (responses.get("track") or {}, ((responses.get("queue") or {}).get("current_item") or {}).get("media_item") or {}):
        metadata = holder.get("metadata") if isinstance(holder, dict) else None
        if isinstance(metadata, dict):
            for key in ("lyrics", "lrc_lyrics"):
                if metadata.get(key):
                    metadata[key] = _redact_lrc(metadata[key])
    if isinstance(responses.get("lyrics"), list):
        responses["lyrics"] = [_redact_lrc(x) for x in responses["lyrics"]]


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_json_safe(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "to_dict"):
        return _json_safe(value.to_dict())
    return str(value)


def _state_snapshot(hass: HomeAssistant, player: str) -> dict[str, Any] | None:
    state = hass.states.get(player)
    if state is None:
        return None
    return {"state": state.state, "attributes": _json_safe({k: state.attributes.get(k) for k in STATE_KEYS})}


def _queue_time(mass: Any, queue_id: str | None) -> dict[str, Any] | None:
    """The client's copy of the queue's elapsed time (a float; the player reports whole seconds)."""
    queues = getattr(mass, "player_queues", None)
    queue = queues.get(queue_id) if queues is not None and queue_id and callable(getattr(queues, "get", None)) else None
    if queue is None:
        return None
    return {"elapsed_time": getattr(queue, "elapsed_time", None), "elapsed_time_last_updated": getattr(queue, "elapsed_time_last_updated", None)}


async def sample_positions(
    hass: HomeAssistant, player: str, seconds: float, *, time_source: TimeSource = REAL_TIME
) -> dict[str, Any]:
    """Every state update of `player` for `seconds`, with the client's queue time beside it.

    Measures how often the player reports its position and how far the whole-second
    `media_position` is from Music Assistant's own (float) elapsed time."""
    try:
        mass: Any = find_client(hass, player)
    except MusicAssistantMissing:
        mass = None
    queue_id = (hass.states.get(player).attributes.get(ATTR_ACTIVE_QUEUE) if hass.states.get(player) else None)
    start = time_source.now()
    samples: list[dict[str, Any]] = []

    def record(kind: str) -> None:
        state = hass.states.get(player)
        now_utc = time_source.utcnow()
        sample: dict[str, Any] = {"kind": kind, "t": round(time_source.now() - start, 3), "utc": now_utc.isoformat()}
        if state is not None:
            a = state.attributes
            sample.update(state=state.state, media_position=a.get("media_position"), media_position_updated_at=_json_safe(a.get("media_position_updated_at")))
            updated = a.get("media_position_updated_at")
            if isinstance(updated, str):
                updated = dt_util.parse_datetime(updated)
            if a.get("media_position") is not None and updated is not None and state.state == "playing":
                sample["position_now"] = round(float(a["media_position"]) + (now_utc - updated).total_seconds(), 3)
        queue = _queue_time(mass, queue_id) if mass is not None else None
        if queue is not None:
            sample["queue"] = _json_safe(queue)
            if isinstance(queue.get("elapsed_time"), int | float) and isinstance(queue.get("elapsed_time_last_updated"), int | float):
                sample["queue_position_now"] = round(queue["elapsed_time"] + now_utc.timestamp() - queue["elapsed_time_last_updated"], 3)
        samples.append(sample)

    @callback
    def changed(_event: Event[EventStateChangedData]) -> None:
        record("state")

    unsub = async_track_state_change_event(hass, [player], changed)
    try:
        while time_source.now() - start < seconds:
            record("tick")
            await time_source.sleep(min(1.0, seconds - (time_source.now() - start)))
    finally:
        unsub()
    diffs = [s["position_now"] - s["queue_position_now"] for s in samples if "position_now" in s and "queue_position_now" in s]
    return {
        "seconds": seconds,
        "state_updates": sum(1 for s in samples if s["kind"] == "state"),
        "position_vs_queue_s": {"max": round(max(diffs), 3), "min": round(min(diffs), 3)} if diffs else None,
        "samples": samples,
    }


async def capture(
    hass: HomeAssistant,
    player: str,
    *,
    sample_s: float = 0.0,
    redact_lyrics: bool = True,
    time_source: TimeSource = REAL_TIME,
) -> dict[str, Any]:
    """The raw Music Assistant responses for the playing track, for contract tests.

    Lyric words are replaced by "line N" unless `redact_lyrics` is False (lyrics are
    copyrighted); timestamps stay. A failure is kept in "error", next to whatever
    responses came before it."""
    from . import VERSION  # noqa: PLC0415

    responses: dict[str, Any] = {}
    out: dict[str, Any] = {
        "captured_at": dt_util.utcnow().isoformat(),
        "curtain_studio": VERSION,
        "home_assistant": HA_VERSION,
        "media_player": player,
        "state": _state_snapshot(hass, player),
        "responses": responses,
    }
    try:
        mass = find_client(hass, player)
        info = getattr(mass, "server_info", None)
        out["music_assistant"] = _json_safe(info) if info is not None else None
    except MusicAssistantMissing:
        out["music_assistant"] = None
    try:
        playing = await fetch_playing(hass, player, lookup_lyrics=True, raw=responses)
        out["track"] = playing.summary()
        out["tried"] = [f"{p}://track/{i}" for i, p in playing.tried]
        try:
            analysis = await analyse_playing(hass, playing)
            out["analysis"] = {k: analysis[k] for k in ("bpm", "bpm_reported", "phase", "first_downbeat", "confidence", "duration", "duration_reported")}
            out["analysis"]["sections"] = analysis["sections"]
        except MusicAssistantMissing as err:
            out["analysis_error"] = {"reason": err.reason, "message": str(err)}
    except MusicAssistantMissing as err:
        out["error"] = {"reason": err.reason, "message": str(err)}
    frames: list[dict[str, Any]] = []
    relay = await collect_beats(hass, player, time_source=time_source, record=frames)
    out["milkdrop"] = {**relay.summary(), "colors": relay.colors, "frames": frames}
    if sample_s > 0:
        out["positions"] = await sample_positions(hass, player, sample_s, time_source=time_source)
    out["responses"] = _json_safe(copy.deepcopy(responses))
    if redact_lyrics:
        _redact(out["responses"])
    out["lyrics_redacted"] = redact_lyrics
    return out
