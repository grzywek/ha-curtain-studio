"""Choreographies: finished pictures that follow a song (docs/adr/016 and 017, docs/choreography-format.md).

The owner asks for one in the panel. The worker takes the request (`worker_api.py`), designs the choreography on its own computer and
sends the finished pictures. Here they are checked, kept in ``curtain_studio/choreographies/`` in the configuration folder, and played by
the action type ``choreography`` (`sources.py`). Auto shows put it where the song's scene would be (`autoshow.py`).

A request is tried once: a design uses up the owner's paid limit, so only he can ask again. The choreography he has stays until a new one
arrives. Requests that Curtain Studio made for his playlist (docs/adr/018) are marked, and the worker gets only a few of them a day.

Universal choreographies go with any song (docs/adr/017). The worker has their programs, says which there are, and draws each one for the
songs that `universal_next` names. The owner switches them on and off. Drawings can be made again at no cost, so only the KEPT_SONGS songs that
played last keep theirs.

A choreography's id is the song's key for its own one, and ``<song's key>:<universal id>`` for a drawing of a universal one. `find` decides
which one plays for a track.

A song keeps all choreographies that were designed for it (docs/adr/048). One is its own, under the song's key. The others wait beside it under
``<song's key>:own-<when it came>``, can be previewed like any other, and take its place when the owner picks them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import shutil
import statistics
import zlib
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .clock import REAL_TIME, TimeSource, Track, plain
from .const import DOMAIN, PIXELS
from .dossier import DossierStore, dossier_key
from .place import Measured

_LOGGER = logging.getLogger(__name__)

MAGIC, VERSION = b"CSCH", 1
FPS = 15
PICTURE_BYTES = PIXELS * 3
MAX_SONG_S = 900
MAX_HEADER_BYTES = 200_000
MAX_BEATS = 10_000
MAX_FILE_BYTES = 12_000_000
MAX_IDEA = 4000
MAX_NOTE = 300
MAX_REASON = 300

STORE_KEY = f"{DOMAIN}.choreographies"
STORE_VERSION = 1
SIGNAL_CHOREOGRAPHY = f"{DOMAIN}_choreography"  # what can play has changed; carries the song's key (None: any song) and one of these:
NEW = "new"  # the song got its own choreography, or the owner switched it on
GONE = "gone"  # one cannot play any more: switched off, deleted or forgotten
PICKED = "picked"  # the owner chose what plays with the song
DRAWN = "drawn"  # a universal one was drawn or switched on; it takes the place of a scene only
LIT = "lit"  # the light of the room came for one (lights_store.py); the pictures stay
SIGNAL_REMOVED = f"{DOMAIN}_choreography_removed"  # the owner took a song's request or choreography away; carries the song (plays.py)
LEASE_S = 3 * 3600
LIGHTS = ".cslt"  # the ending of the file with a choreography's light for the room; it lies beside the .csch file
KEPT = 2  # choreographies whose pictures stay in memory: this one and the one before
KEPT_SONGS = 40  # songs that keep their drawings of the universal choreographies: those that played last; backups contain them, 4 MB a song
MAX_PIECES = 20

PLAYLIST = "playlist"  # who asked: Curtain Studio, for a song on the owner's playlist (plays.py). His own requests have no mark
EARLIER = "own-"  # the id of a song's other choreographies begins with this; no universal one may be called so
OWN, SCENE = "own", "scene"  # what the owner can choose for a song besides a universal choreography; None is Automatic


class ChoreographyError(ValueError):
    """Why a file is no choreography, or why there is none to play."""


# ------------------------------------------------------------------ the file
def _universal_id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9-]{1,20}", value):
        raise vol.Invalid("the id has 1 to 20 characters from a-z, 0-9 and -")
    if value in (OWN, SCENE):
        raise vol.Invalid(f"the id {value} has another meaning in Curtain Studio")
    return value


_UNIVERSAL = {
    vol.Required("id"): _universal_id,
    vol.Required("name"): vol.All(str, vol.Length(min=1, max=60)),
    vol.Required("version"): vol.All(str, vol.Length(min=1, max=40)),
}


MAX_EVENTS = 200


def diary(value: Any) -> dict[str, Any]:
    """What a universal choreography heard and did because of it, from the worker or the listener, for the page Playing (docs/adr/026)."""
    if not isinstance(value, dict):
        raise vol.Invalid("a diary is an object")
    events = value.get("events") if isinstance(value.get("events"), list) else []
    palette = value.get("palette") if isinstance(value.get("palette"), list) else []
    return {
        "variant": str(value.get("variant") or "")[:200], "from_cover": value.get("from_cover") is True,
        "palette": [c for c in palette[:12] if isinstance(c, str) and re.fullmatch(r"#[0-9a-f]{6}", c)],
        "events": [
            [round(float(e[0]), 1), str(e[1])[:300]] for e in events[:MAX_EVENTS]
            if isinstance(e, list) and len(e) == 2 and type(e[0]) in (int, float) and 0 <= e[0] <= 2 * MAX_SONG_S
        ],
    }


def _beats(value: Any) -> dict[str, list[Any]]:
    """The song's beats in seconds, and which of them start a bar."""
    if not isinstance(value, dict) or not isinstance(times := value.get("times"), list) or not isinstance(bars := value.get("bars"), list):
        raise vol.Invalid('beats has "times" and "bars"')
    if len(times) > MAX_BEATS or any(type(t) not in (int, float) or not 0 <= t <= 2 * MAX_SONG_S for t in times):
        raise vol.Invalid(f"beats has at most {MAX_BEATS} times, in seconds of the song")
    if any(type(b) is not int or not 0 <= b < len(times) for b in bars):
        raise vol.Invalid("a bar is the index of its first beat")
    if any(b <= a for rising in (times, bars) for a, b in zip(rising, rising[1:], strict=False)):
        raise vol.Invalid("the beats and bars must run in order")
    return {"times": times, "bars": bars}


PIECES = vol.Schema(
    vol.All(
        [vol.Schema({**_UNIVERSAL, vol.Required("designer"): vol.All(str, vol.Length(max=100)), vol.Required("idea"): vol.All(str, vol.Length(max=MAX_IDEA))},
                    extra=vol.REMOVE_EXTRA)],
        vol.Length(max=MAX_PIECES),
    )
)
HEADER = vol.Schema(
    {
        vol.Required("song"): vol.Schema(
            {
                vol.Required("title"): vol.All(str, vol.Length(min=1, max=300)),
                vol.Required("artist"): vol.All(str, vol.Length(max=300)),
                vol.Required("duration"): vol.All(vol.Any(int, float), vol.Range(min=1, max=MAX_SONG_S)),
                vol.Required("uris"): vol.All([vol.All(str, vol.Length(min=1, max=500))], vol.Length(max=20)),
            },
            extra=vol.REMOVE_EXTRA,
        ),
        vol.Required("pictures"): vol.All(int, vol.Range(min=1)),
        vol.Required("strongest"): vol.All(vol.Any(int, float), vol.Range(min=0)),
        vol.Required("made"): vol.All(str, vol.Length(max=40)),
        vol.Required("by"): vol.All(str, vol.Length(max=200)),
        vol.Required("designer"): vol.All(str, vol.Length(max=100)),
        vol.Required("idea"): vol.All(str, vol.Length(max=MAX_IDEA)),
        vol.Optional("universal"): vol.Schema(
            {**_UNIVERSAL, vol.Optional("cover"): vol.All(vol.Any(int, float), vol.Range(min=0, max=1)), vol.Optional("diary"): diary}, extra=vol.REMOVE_EXTRA),
        vol.Optional("beats"): _beats,
    },
    extra=vol.REMOVE_EXTRA,
)


def read_file(data: bytes) -> tuple[dict[str, Any], bytes]:
    """The header and the pictures of a choreography file. Raises ChoreographyError. Slow enough for an executor."""
    if data[:4] != MAGIC:
        raise ChoreographyError("This is not a choreography file.")
    if data[4:5] != bytes((VERSION,)):
        raise ChoreographyError(f"The file has version {data[4] if len(data) > 4 else 'none'}. This Curtain Studio reads version {VERSION}.")
    length = int.from_bytes(data[5:9], "big")
    if not 2 <= length <= MAX_HEADER_BYTES or len(data) < 9 + length:
        raise ChoreographyError("The file's header is cut off or too long.")
    try:
        header = HEADER(json.loads(data[9 : 9 + length].decode()))
    except vol.Invalid as err:
        raise ChoreographyError(f"The file's header is wrong: {err}") from err
    except ValueError as err:
        raise ChoreographyError(f"The file's header is not JSON: {err}") from err
    if dt_util.parse_datetime(header["made"]) is None:
        raise ChoreographyError("The file's header is wrong: made is not a time")
    count = header["pictures"]
    if abs(count - math.ceil(header["song"]["duration"] * FPS)) > 1:
        raise ChoreographyError(f"The file has {count} pictures, which does not fit a song of {header['song']['duration']:g} s.")
    unpack = zlib.decompressobj()
    try:
        pictures = unpack.decompress(data[9 + length :], count * PICTURE_BYTES + 1)  # no more than it promises, however much is packed in it
    except zlib.error as err:
        raise ChoreographyError(f"The pictures cannot be unpacked: {err}") from err
    if len(pictures) != count * PICTURE_BYTES or not unpack.eof:
        raise ChoreographyError(f"The file promises {count} pictures and holds another number.")
    return header, pictures


def beats_of(header: dict[str, Any]) -> dict[str, list[Any]]:
    """The song's beats in seconds (``times``) and which of them start a bar (``bars``). Empty lists: the file does not say."""
    return header.get("beats") or {"times": [], "bars": []}


def bar_times(header: dict[str, Any]) -> list[float]:
    """When the song's bars start, if the file says so."""
    beats = beats_of(header)
    return [float(beats["times"][n]) for n in beats["bars"]]


def picture_at(pictures: bytes, position: float) -> list[int]:
    """The picture nearest to a second of the song; the first one before it starts and the last one after it."""
    n = min(max(0, int(position * FPS + 0.5)), len(pictures) // PICTURE_BYTES - 1)
    return list(pictures[n * PICTURE_BYTES : (n + 1) * PICTURE_BYTES])


# ------------------------------------------------------------------ which song
def song_key(song: dict[str, Any]) -> str:
    """The name of a song in the store: that of its analysis, or one made of title, artist and length for a song without a URI."""
    if (key := dossier_key(song.get("uris") or [])) is not None:
        return key
    text = f"{plain(song['title'])}|{plain(song['artist'])}|{round(song['duration'])}"
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def on_this_day(times: Iterable[str], now: datetime) -> int:
    """How many of these moments are on the local calendar day of `now`."""
    today = dt_util.as_local(now).date()
    return sum(1 for t in times if (at := dt_util.parse_datetime(t)) is not None and dt_util.as_local(at).date() == today)


def same_recording(song: dict[str, Any], track: Track) -> bool:
    """Whether a player's track is the recording a choreography was made for, going by its title, artist and length."""
    return track.called(song["title"], song["artist"]) and track.lasts(song.get("duration"))


def _favourite(key: str, universal: Iterable[str]) -> str:
    """The universal choreography that goes with a song. Every pair of the two has a number, and the highest one wins. So a song keeps its
    choreography when others come and go."""
    return max(universal, key=lambda u: hashlib.sha1(f"{key}:{u}".encode()).digest())


class Choice(NamedTuple):
    """What plays with a song."""

    id: str | None = None  # the choreography, or None for the scene
    pick: str | None = None  # what the owner chose: None (Automatic), OWN, SCENE or a universal choreography's id
    why: str = ""  # why his choice cannot play, so that this is Automatic's

    @property
    def plays(self) -> str:
        """The same in the words of a pick."""
        if self.id is None:
            return SCENE
        return self.id.partition(":")[2] or OWN


def what(choreography: str) -> str:
    """OWN, or the id of the universal choreography that this is a drawing of."""
    return Choice(choreography).plays


class BuiltIn(NamedTuple):
    """A choreography that Curtain Studio makes itself and that belongs to no song: the light test (light_test.py)."""

    pictures: bytes
    beats: dict[str, list[Any]]
    lights: Any  # lights_file.LightsFile, or None
    made: str


# ------------------------------------------------------------------ the store
class Choreographies:
    """The choreographies that are here, and the owner's requests for new ones.

    An entry per song: ``song``, ``on`` (the owner can switch the song's own choreography off), ``made`` (its file's facts, or None),
    ``earlier`` (the facts of the other choreographies that were designed for it, by id),
    ``request`` (None, or its ``state``: waiting, working or failed, and ``by``: PLAYLIST or None for the owner; ``handed`` when it counts in that list, and ``stand_in`` when the stand-in has it), ``universal`` (the facts of its drawings, by universal id), ``pick``
    (what the owner chose, see Choice) and ``picked`` (when).

    For all songs: ``universal`` (the choreographies that the worker has, and whether they are ``on``), ``played`` (when a song last
    played), ``failed`` (drawings the worker could not make, by id), ``moved`` (the keys of songs that got their URIs later) and ``handed``
    (when the worker got a request with the mark PLAYLIST, for the daily limit)."""

    def __init__(self, hass: HomeAssistant, dossiers: DossierStore, time_source: TimeSource = REAL_TIME, *, directory: str | None = None) -> None:
        self.hass = hass
        self.dossiers = dossiers
        self.time = time_source
        from .lights_store import Lights  # noqa: PLC0415 - it reads what this module defines

        self.lights = Lights(self)  # the light of the room beside each choreography, and the pictures of the lighting modes
        self.dir = Path(directory or hass.config.path(DOMAIN, "choreographies"))
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self.songs: dict[str, dict[str, Any]] = {}
        self.universal: dict[str, dict[str, Any]] = {}
        self.played: dict[str, str] = {}
        self.failed: dict[str, dict[str, str]] = {}
        self.moved: dict[str, str] = {}
        self.handed: list[str] = []
        self.playlist_limit: Callable[[], int] = lambda: 0  # plays.py: how many designs a day its requests get; 0 holds them all back
        self._asked_share: set[str] = set()  # drawings that the worker was asked for with a share of the cover's colours
        self.cover_share: Callable[[], float] | None = None  # how much of a universal choreography's colours comes from the cover; None: the worker decides
        # By id: the pictures, when the song's bars start, and the diary of a universal choreography (`diary`), if its file has one.
        self._pictures: OrderedDict[str, tuple[bytes, list[float], dict[str, Any] | None]] = OrderedDict()
        self._broken: dict[str, str] = {}  # songs whose own choreography could not be read, until they play again: why
        self._unfit: set[str] = set()  # analysed songs that no file can be made for
        self._files = asyncio.Lock()
        self.recordings: Any = None  # worker_api.WorkerQueue: what became of a song's recording
        self.records_live: Callable[[], bool] = lambda: False  # whether a player has a listener, which records songs from the Spotify app
        self.builtin: dict[str, BuiltIn] = {}  # by id. They are in no list and on no disk
        self.captures: Any = None  # capture.CaptureManager: which song is recorded now, and why a recording failed

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        if isinstance(stored.get("songs"), dict):
            self.songs = {
                k: {
                    "song": v["song"], "on": v.get("on", True) is not False, "made": v.get("made"), "request": v.get("request"),
                    "universal": _dicts(v.get("universal")), "earlier": _dicts(v.get("earlier")), "pick": v.get("pick"), "picked": v.get("picked"),
                }
                for k, v in stored["songs"].items()
                if isinstance(v, dict) and isinstance(v.get("song"), dict)
            }
        self.universal = _dicts(stored.get("universal"))
        self.failed = _dicts(stored.get("failed"))
        self.played = dict(stored.get("played") or {})
        self.moved = dict(stored.get("moved") or {})
        self.handed = list(stored.get("handed") or [])

    async def _save(self) -> None:
        await self._store.async_save(
            {
                "songs": self.songs, "universal": self.universal, "played": self.played, "failed": self.failed, "moved": self.moved,
                "handed": self.handed,
            }
        )

    def _path(self, choreography: str) -> Path:
        """A choreography's file. Its id has parts that come from outside, so they are checked before they become a name."""
        key, _, universal = choreography.partition(":")
        if not re.fullmatch(r"[0-9a-f]{16}", key) or (choreography != key and not re.fullmatch(r"[a-z0-9-]{1,20}", universal)):
            raise ChoreographyError("This is not the id of a choreography.")
        return self.dir / (f"{key}.{universal}.csch" if universal else f"{key}.csch")

    def _paths(self, choreography: str) -> list[Path]:
        """Its file and the one with its light for the room."""
        path = self._path(choreography)
        return [path, path.with_suffix(LIGHTS)]

    def _home(self, choreography: str) -> str:
        """An id with the key that its song has now."""
        key, colon, universal = choreography.partition(":")
        return self.moved.get(key, key) + colon + universal

    def _tell(self, key: str | None, change: str) -> None:
        async_dispatcher_send(self.hass, SIGNAL_CHOREOGRAPHY, key, change)

    def _entry(self, key: str) -> dict[str, Any]:
        if key not in self.songs:
            raise ValueError("Curtain Studio does not know this song.")
        return self.songs[key]

    # ---------------------------------------------------------------- playing
    def _facts(self, choreography: str) -> dict[str, Any] | None:
        if (own := self.builtin.get(choreography)) is not None:
            return {"made": own.made, "stored": own.made, "lights": {"choreography": own.made} if own.lights is not None else None}
        key, _, universal = self._home(choreography).partition(":")
        entry = self.songs.get(key)
        if entry is None:
            return None
        if universal.startswith(EARLIER):
            return entry["earlier"].get(universal)
        return entry["universal"].get(universal) if universal else entry["made"]

    def has(self, choreography: str) -> bool:
        return bool(self._facts(choreography))

    def edition(self, choreography: str) -> str:
        """A text that is another one for every file: a song's own choreography keeps its id when it is designed again."""
        return f"{choreography}@{(self._facts(choreography) or {}).get('stored', '')}"

    def strongest(self, choreography: str) -> float:
        """The second of the song at which a short preview starts."""
        return (self._facts(choreography) or {}).get("strongest", 0.0)

    def name(self, choreography: str) -> str:
        """A universal choreography's name, for a drawing of it; else an empty text."""
        return (self.universal.get(self._home(choreography).partition(":")[2]) or {}).get("name", "")

    def can_play(self, choreography: str) -> bool:
        key = self._home(choreography).partition(":")[0]
        return not self._obstacle([key], what(choreography))

    def _known(self) -> Iterable[tuple[str, dict[str, Any]]]:
        for key, entry in self.songs.items():
            yield key, entry["song"]
        for key, analysed in self.dossiers.index.items():
            if key not in self.songs:
                yield key, analysed["song"]

    def _matches(self, track: Track) -> tuple[list[str], list[str]]:
        """The keys of the songs that a track is: by its URI, and by title, artist and length."""
        by_uri, same = [], []
        for key, song in self._known():
            if track.has_uri(song.get("uris") or []):
                by_uri.append(key)
            elif same_recording(song, track):
                same.append((abs(song["duration"] - track.duration), key))
        return by_uri, [key for _off, key in sorted(same, key=lambda one: one[0])]

    def same_songs(self, one: Track, other: Track) -> bool:
        """Whether two tracks are the same songs of the list."""
        return self._matches(one) == self._matches(other)

    def is_song(self, key: str, track: Track) -> bool:
        return any(key in keys for keys in self._matches(track))

    def changes(self, track: Track, shown: str | None, key: str | None, change: str, by_wire: bool = True) -> bool:
        """Whether what SIGNAL_CHOREOGRAPHY tells changes what plays with a track now. `shown`: the choreography that plays, or None."""
        if change == GONE:
            return shown is not None and not self.can_play(shown)
        if change == LIT:
            return False
        wanted = self.find(track).id
        if change == NEW:
            return wanted == key  # also when it plays already: this is another version of it
        if not by_wire:
            return False
        if change == DRAWN:
            return shown is None and wanted is not None
        return self.is_song(key, track) and wanted != shown

    def _obstacle(self, keys: list[str], pick: str) -> str:
        """Why a choice cannot play for a song, or an empty text if it can."""
        if pick == SCENE:
            return ""
        entries = [self.songs[k] for k in keys if k in self.songs]
        if pick == OWN:
            made = [(k, self.songs[k]) for k in keys if k in self.songs and self.songs[k]["made"]]
            if not made:
                return "This song has no choreography of its own."
            on = [k for k, e in made if e["on"]]
            if not on:
                return "It is switched off."
            return "" if any(k not in self._broken for k in on) else self._broken[on[0]]
        if pick not in self.universal:
            return "The worker no longer has it."
        if not self.universal[pick]["on"]:
            return "It is switched off."
        if any(pick in e["universal"] for e in entries):
            return ""
        analysed = [k for k in keys if self.dossiers.has(k)]
        if not analysed:
            return f"This song isn't analysed yet. Play it from start to end{self._where}."
        failed = self.failed.get(f"{analysed[0]}:{pick}")
        if failed and failed["version"] == self.universal[pick]["version"]:
            return f"The worker couldn't draw it: {failed['reason']}"
        return "The worker hasn't drawn it for this song yet. It does so when your computer is on."

    def find(self, track: Track | None) -> Choice:
        """What plays with a track: the owner's choice for the song, else Automatic's (docs/adr/017)."""
        return Choice() if track is None else self._choose(*self._matches(track))

    def choice(self, key: str) -> Choice:
        """The same for a song in the list."""
        return self._choose([key], [])

    def _choose(self, by_uri: list[str], same: list[str]) -> Choice:
        keys = by_uri + same
        chosen = max((e for k in keys if (e := self.songs.get(k)) and e["picked"]), key=lambda e: _seconds(e["picked"]), default=None)
        pick = chosen["pick"] if chosen else None
        if pick == SCENE:
            return Choice(None, pick)
        # The song's own: by its URI, else the newest one for the same recording.
        ready = [[k for k in group if (e := self.songs.get(k)) and e["made"] and e["on"] and k not in self._broken] for group in (by_uri, same)]
        own = max(ready[0] or ready[1], key=lambda k: self.songs[k]["made"].get("chosen") or self.songs[k]["made"]["stored"], default=None)
        drawn: dict[str, str] = {}
        for key in keys:
            for uid in self.songs[key]["universal"] if key in self.songs else ():
                if (self.universal.get(uid) or {}).get("on"):
                    drawn.setdefault(uid, f"{key}:{uid}")
        why = self._obstacle(keys, pick) if pick is not None else ""
        if pick is not None and not why:
            return Choice(own if pick == OWN else drawn[pick], pick)
        if own is not None:
            return Choice(own, pick, why)
        if not drawn:
            return Choice(None, pick, why)
        return Choice(drawn[_favourite(keys[0], drawn)], pick, why)

    def live_choice(self, track: Track, able: Iterable[str]) -> str | None:
        """Which universal choreography is drawn while a song plays that has none yet (live_drawing.py), out of those that can be. None: the scene
        stays, or a choreography is there."""
        choice, able = self.find(track), [u for u in able if (self.universal.get(u) or {}).get("on")]
        if choice.id is not None or choice.pick == SCENE or not able:
            return None
        if choice.pick in able:
            return choice.pick
        key = next(iter(sum(self._matches(track), [])), None) or song_key(
            {"title": track.title, "artist": track.artist, "duration": track.duration or 0, "uris": [track.content_id] if track.content_id else []}
        )
        return _favourite(key, able)

    async def pick(self, key: str, pick: str | None, song: dict[str, Any] | None = None) -> None:
        """The owner chooses what plays with a song. `song` describes one that is not in the list yet."""
        if pick is not None and pick.startswith(EARLIER):
            await self._bring_back(key, pick)
            pick = OWN
        if pick not in (None, OWN, SCENE) and pick not in self.universal:
            raise ValueError("Curtain Studio does not know this choreography.")
        if key not in self.songs:
            if song is None:
                song = ((await self.dossiers.async_get(key)) or {}).get("song")
            if song is None:
                raise ValueError("Curtain Studio does not know this song.")
            if not song.get("title") or not song.get("duration"):
                raise ValueError("Music Assistant does not give this song's title or length, so Curtain Studio cannot remember your choice.")
            self.songs[key] = _new_entry(song)
        self.songs[key].update(pick=pick, picked=self.time.utcnow().isoformat())
        await self._save()
        self._tell(key, PICKED)

    def try_again(self, track: Track) -> None:
        """A song starts: a file that could not be read before gets another try."""
        for keys in self._matches(track):
            for key in keys:
                self._broken.pop(key, None)

    async def pictures(self, choreography: str) -> bytes:
        """A choreography's pictures. Raises ChoreographyError."""
        return (await self._read(choreography))[0]

    async def bars(self, choreography: str) -> list[float]:
        """When the song's bars start, as the choreography's file has it: empty in a file without beats. Raises ChoreographyError."""
        return bar_times({"beats": await self.beats(choreography)})

    async def beats(self, choreography: str) -> dict[str, list[Any]]:
        """The song's beats as the choreography's file has them (see `beats_of`). Raises ChoreographyError."""
        return (await self._read(choreography))[1]

    async def diary(self, choreography: str) -> dict[str, Any] | None:
        """What a universal choreography heard in this song and did because of it. None: its file does not say. Raises ChoreographyError."""
        return (await self._read(choreography))[2]

    async def _read(self, choreography: str) -> tuple[bytes, dict[str, list[Any]], dict[str, Any] | None]:
        """A choreography's pictures, beats and diary. The last ones stay in memory.

        One that cannot be read does not play. A drawing of a universal one is forgotten, so the worker draws it again."""
        if (own := self.builtin.get(choreography)) is not None:
            return own.pictures, own.beats, None
        choreography = self._home(choreography)
        async with self._files:
            if choreography in self._pictures:
                self._pictures.move_to_end(choreography)
                return self._pictures[choreography]
            if not self.has(choreography):
                raise ChoreographyError("This song has no such choreography." if ":" in choreography else "This song has no choreography.")

            path = self._path(choreography)

            def read() -> tuple[bytes, dict[str, list[Any]], dict[str, Any] | None]:
                header, pictures = read_file(path.read_bytes())
                return pictures, beats_of(header), header.get("universal", {}).get("diary")

            try:
                found = await self.hass.async_add_executor_job(read)
            except (OSError, ChoreographyError) as err:
                why = f"The choreography's file cannot be read: {err}"
                key, _, universal = choreography.partition(":")
                if universal.startswith(EARLIER):
                    pass  # its file may be back later. Nobody can make this one again
                elif universal:
                    del self.songs[key]["universal"][universal]
                    self._drop_if_empty(key)
                    await self._save()
                else:
                    self._broken[key] = why
                raise ChoreographyError(why) from err
            self._remember(choreography, *found)
            return found

    def _remember(self, choreography: str, pictures: bytes, beats: dict[str, list[Any]], said: dict[str, Any] | None = None) -> None:
        self._pictures[choreography] = (pictures, beats, said)
        self._pictures.move_to_end(choreography)
        while len(self._pictures) > KEPT:
            self._pictures.popitem(last=False)

    def _forget_pictures(self, choreography: str) -> None:
        self._pictures.pop(choreography, None)
        self.lights.forget(choreography)
        self._broken.pop(choreography, None)

    async def has_played(self, track: Track) -> None:
        """A song starts to play. Then the one that has gone unplayed the longest may lose its drawings."""
        now = self.time.utcnow().isoformat()
        if keys := [k for group in self._matches(track) for k in group]:
            self.played.update(dict.fromkeys(keys, now))
            await self._save()
            await self.tidy()

    # ------------------------------------------------------ a song's real URIs
    def _heard_as(self, song: dict[str, Any]) -> str | None:
        """The key of the analysis of the same recording, under whatever address it was heard."""
        asked = Track("", song["title"], song["artist"], "", song["duration"])
        same = [(abs(e["song"]["duration"] - song["duration"]), k) for k, e in self.dossiers.index.items() if same_recording(e["song"], asked)]
        return min(same)[1] if same else None

    def awaits_play(self, key: str) -> bool:
        """Whether a choreography was asked for that cannot be designed before the song has played: nobody has measured this recording."""
        entry = self.songs.get(key) or {}
        request = entry.get("request")
        if not request or request["state"] != "waiting":
            return False
        if request.get("record_again"):
            return True
        return not self.dossiers.has(key) and (request.get("by") != PLAYLIST or self._heard_as(entry["song"]) is None)  # see _meet_analyses

    def is_recorded(self, key: str) -> bool:
        """Whether a song's recording waits for its analysis, or is analysed now."""
        song = self.songs[key]["song"]
        asked = Track("", song["title"], song["artist"], "", song["duration"])
        return self.recordings is not None and any(job["key"] == key or same_recording(job["song"], asked) for job in self.recordings.data["jobs"])

    def awaited(self, track: Track) -> list[str]:
        """The keys of the songs that a track may be and that wait for a play.

        A live source that fades a song reports it as shorter than it is, so two releases can fit. The one that the playlist names is the one that he
        plays. On 2026-12-30, the other one was recorded and analysed instead, and the playlist's went on waiting."""
        by_uri, same = self._matches(track)
        return [key for key in by_uri + same if self.awaits_play(key)]

    def awaited_uris(self, track: Track) -> list[str]:
        return [uri for key in self.awaited(track) for uri in self.songs[key]["song"].get("uris") or []]

    def uris_of(self, track: Track) -> list[str]:
        """The URIs of the song in the list that a track is: from his playlist, or from an analysis."""
        by_uri, same = self._matches(track)
        songs = dict(self._known())
        return next((list(uris) for key in by_uri + same if (uris := songs[key].get("uris"))), [])

    def without_uris(self, track: Track) -> list[str]:
        """The keys of this track's songs that were sent by hand, without a URI, and can take on the track's.

        If the track has its own choreography already, only a request can move there: neither choreography replaces the other."""
        by_uri, same = self._matches(track)
        taken = any(self.songs[k]["made"] for k in by_uri if k in self.songs)
        return [k for k in same if k in self.songs and not self.songs[k]["song"].get("uris") and (not taken or self.songs[k]["request"])]

    def analysed_uris(self, track: Track) -> list[str]:
        """The URIs under which a track was analysed."""
        return next((list(e["song"]["uris"]) for e in self.dossiers.index.values() if track.has_uri(e["song"].get("uris") or [])), [])

    def is_analysed(self, track: Track) -> bool:
        return any(self.dossiers.has(key) for keys in self._matches(track) for key in keys)

    def _analyses(self, track: Track) -> list[str]:
        """The keys of a track's analyses. That of the choreography which plays comes first: its times are the choreography's.

        A song that is on a single and on an album can have two, and one may begin with more silence. Between them, only the bars can be compared, and
        they do not say which bar is which. On 2026-12-30, the lights of a song were a whole bar early because of that."""
        playing = (self.find(track).id or "").partition(":")[0]
        return sorted((k for group in self._matches(track) for k in group if self.dossiers.has(k)), key=lambda k: k != playing)

    async def analysed_bars(self, track: Track) -> list[float]:
        """When the bars of an analysed track start."""
        for key in self._analyses(track):
            tempo = ((await self.dossiers.async_get(key)) or {}).get("tempo") or {}
            if bars := [float(bar["start"]) for bar in tempo.get("bars") or []]:
                return bars
        return []

    async def measured(self, track: Track, bands: Callable[[str], Awaitable[bytes | None]]) -> Measured | None:
        """What place.py needs of a track's analysis; `bands` reads the measurements of a song (measurements.py). None: there is no analysis."""
        for key in self._analyses(track):
            if (found := await bands(key)) is None:
                continue
            tempo = ((await self.dossiers.async_get(key)) or {}).get("tempo") or {}
            beats = [float(b["t"]) for b in tempo.get("beats") or []]
            beat = statistics.median(b - a for a, b in zip(beats, beats[1:], strict=False)) if len(beats) > 1 else 0.0
            return Measured(found, [float(bar["start"]) for bar in tempo.get("bars") or []], beat)
        return None

    async def adopt(self, track: Track, uris: list[str]) -> None:
        """Give this track's songs without a URI the track's URIs and key (docs/adr/017), with their files, request and choice."""
        new = dossier_key(uris)
        if new is None:
            return
        async with self._files:
            for old in self.without_uris(track):
                try:
                    await self._move(old, new, uris)
                except (OSError, ChoreographyError) as err:
                    _LOGGER.warning("Curtain Studio could not give the choreography of %s its URI: %s", track.describe(), err)

    async def _move(self, old: str, new: str, uris: list[str]) -> None:
        entry, there = self.songs[old], self.songs.get(new)
        both = bool(there and there["made"] and entry["made"])
        parts = [] if both else [("", "")] if entry["made"] else []
        if not both:
            parts += [(f":{u}", f":{u}") for u in entry["universal"] if not there or u not in there["universal"]]
            parts += [(f":{v}", f":{v}") for v in entry["earlier"]]
        files = [pair for a, b in parts for pair in zip(self._paths(old + a), self._paths(new + b), strict=True)]
        await self.hass.async_add_executor_job(_copy, files)
        there = self.songs.setdefault(new, _new_entry({**entry["song"], "uris": uris}))
        ours, theirs = entry["request"] or {}, there["request"] or {}
        his = theirs.get("state") == "waiting" and theirs.get("by") == PLAYLIST and ours.get("state") in ("waiting", "working") and not ours.get("by")
        if ours and (his or theirs.get("state") not in ("waiting", "working")):  # one of his own comes before one for the playlist
            there["request"] = ours
        entry["request"] = None
        if both:
            await self._save()
            return
        leaving = [*self._paths(old), *(path for u in (*entry["universal"], *entry["earlier"]) for path in self._paths(f"{old}:{u}"))]
        if entry["made"]:
            there.update(made=entry["made"], on=entry["on"], earlier={**entry["earlier"], **there["earlier"]})
        there["universal"] = {**entry["universal"], **there["universal"]}
        if _seconds(entry["picked"]) > _seconds(there["picked"]):
            there.update(pick=entry["pick"], picked=entry["picked"])
        if old in self.played:
            self.played[new] = max(self.played.pop(old), self.played.get(new, ""), key=_seconds)
        for choreography in [k for k in self._pictures if k.partition(":")[0] in (old, new)]:
            self._forget_pictures(choreography)
        self.moved[old] = new
        del self.songs[old]
        await self._save()
        await self.hass.async_add_executor_job(_delete, *leaving)

    # --------------------------------------------------------------- requests
    async def request(self, song: dict[str, Any], note: str = "", by: str | None = None) -> str:
        """The owner wants a choreography for a song, or another one. Returns the song's key. `by` is PLAYLIST if he did not ask himself."""
        if not song.get("title") or not song.get("duration"):
            raise ValueError("Music Assistant does not give this song's title or length, so it cannot get a choreography.")
        if song["duration"] > MAX_SONG_S:
            raise ValueError(f"Songs longer than {MAX_SONG_S // 60} minutes cannot get a choreography.")
        key = song_key(song)
        entry = self.songs.setdefault(key, _new_entry(song))
        there = entry["request"] or {}
        if there.get("state") == "waiting" and there.get("by") == PLAYLIST and by is None:
            there.update(by=None, note=note.strip()[:MAX_NOTE])  # it waited for the playlist; now it is his, and keeps its turn
        elif there.get("state") in ("waiting", "working"):
            mine = there.get("by") == PLAYLIST and there["state"] == "working"
            raise ValueError("The worker is already designing a choreography for this song." if mine else "You have already asked for a choreography for this song.")
        else:
            there = {}
        if self.recordings is not None:
            await self.recordings.try_again(key)
        if not there:
            entry["request"] = {
                "state": "waiting", "asked": self.time.utcnow().isoformat(), "note": note.strip()[:MAX_NOTE], "worker": None, "lease_until": None,
                "reason": None, "record_again": False, "by": by,
            }
        await self._save()
        return key

    async def request_again(self, key: str, note: str = "") -> str:
        """The same for a song that is analysed or has a choreography already."""
        if key in self.songs:
            return await self.request(self.songs[key]["song"], note)
        dossier = await self.dossiers.async_get(key)
        if dossier is None:
            raise ValueError("Curtain Studio does not know this song.")
        return await self.request(dossier["song"], note)

    async def cancel(self, key: str) -> None:
        """Take a request back. A design that is under way still arrives and is kept, because it is paid for."""
        entry = self._entry(key)
        entry["request"] = None
        self._drop_if_empty(key)
        await self._save()
        async_dispatcher_send(self.hass, SIGNAL_REMOVED, entry["song"])

    async def switch(self, key: str, on: bool) -> None:
        entry = self._entry(key)
        if not entry["made"]:
            raise ValueError("This song has no choreography.")
        entry["on"] = on
        await self._save()
        self._tell(key, NEW if on else GONE)

    async def delete(self, key: str) -> None:
        """Delete a song's own choreography for good. Of the others that were designed for it, the latest takes its place. A request for a new one stays."""
        entry = self._entry(key)
        if not entry["made"]:
            raise ValueError("This song has no choreography.")
        async with self._files:
            try:
                await self.hass.async_add_executor_job(_delete, *self._paths(key))
            except OSError as err:
                raise ValueError(f"The choreography's file cannot be deleted: {err}") from err
            entry["made"], entry["on"] = None, True
            if before := max(entry["earlier"], default=None):
                await self._put_in_place(key, before)
            elif entry["pick"] == OWN:
                entry["pick"], entry["picked"] = None, self.time.utcnow().isoformat()
            self._forget_pictures(key)
            self._drop_if_empty(key)
            async_dispatcher_send(self.hass, SIGNAL_REMOVED, entry["song"])  # before anything else runs: plays.py must not ask for it again
            await self._save()
        self._tell(key, NEW if entry["made"] else GONE)

    # ------------------------------------------- the choreographies of one song
    async def _put_aside(self, key: str) -> None:
        """Keep a song's own choreography beside the one that takes its place. Caller holds the lock and saves."""
        entry = self.songs[key]
        when = int(re.sub(r"\D", "", entry["made"]["stored"])[:14])
        while (name := f"{EARLIER}{when}") in entry["earlier"]:
            when += 1
        pairs = list(zip(self._paths(key), self._paths(f"{key}:{name}"), strict=True))
        await self.hass.async_add_executor_job(_copy, pairs)
        entry["earlier"][name] = {k: v for k, v in entry["made"].items() if k != "chosen"}
        await self.hass.async_add_executor_job(_delete, pairs[1][0])  # the next one has its own light, or none

    async def _put_in_place(self, key: str, name: str) -> None:
        """Make one of a song's other choreographies its own one. What was there is gone or put aside. Caller holds the lock and saves."""
        entry, paths = self.songs[key], self._paths(f"{key}:{name}")
        await self.hass.async_add_executor_job(_copy, list(zip(paths, self._paths(key), strict=True)))
        entry["made"] = {**entry["earlier"].pop(name), "chosen": self.time.utcnow().isoformat()}
        for choreography in (key, f"{key}:{name}"):
            self._forget_pictures(choreography)
        await self._save()
        await self.hass.async_add_executor_job(_delete, *paths)

    async def _bring_back(self, key: str, name: str) -> None:
        """The owner picks another one of the choreographies that were designed for a song. It plays from now on, also in the middle of the song."""
        async with self._files:
            entry = self._entry(key)
            if name not in entry["earlier"]:
                raise ValueError("This song has no such choreography.")
            try:
                if entry["made"]:
                    await self._put_aside(key)
                await self._put_in_place(key, name)
            except OSError as err:
                raise ValueError(f"The choreography's file cannot be read: {err.strerror or err}") from err
            entry["on"] = True
        self._tell(key, NEW)

    def version_of(self, key: str, made: str) -> str | None:
        """The id of the one of a song's choreographies that was made at this time."""
        entry = self.songs.get(key)
        if entry is None or (entry["made"] or {}).get("made") == made:
            return None if entry is None else key
        return next((f"{key}:{name}" for name, facts in entry["earlier"].items() if facts["made"] == made), None)

    def _versions(self, key: str) -> list[dict[str, Any]]:
        """The choreographies that were designed for a song, the one that plays first, then the latest."""
        entry = self.songs[key]
        there = [(OWN, entry["made"])] if entry["made"] else []
        there += sorted(entry["earlier"].items(), reverse=True)  # the ids say when they came
        return [{"id": name, **{k: facts[k] for k in ("designer", "made", "stored")}} for name, facts in there]

    def _drop_if_empty(self, key: str) -> None:
        entry = self.songs[key]
        if not entry["made"] and not entry["request"] and not entry["universal"] and entry["pick"] is None:
            del self.songs[key]

    def needs_recording(self, key: str) -> bool:
        """Whether a song has to be recorded although it is analysed: the worker lost what it had measured."""
        return bool(((self.songs.get(key) or {}).get("request") or {}).get("record_again"))

    async def recorded(self, key: str) -> None:
        """The worker analysed a song: a request that waited for it can start, and drawings that failed can be tried again."""
        self._unfit.discard(key)
        failed = [k for k in self.failed if k.startswith(f"{key}:")]
        for k in failed:
            del self.failed[k]
        if waits := self.needs_recording(key):
            self.songs[key]["request"]["record_again"] = False
        if waits or failed:
            await self._save()

    # ------------------------------------------------------------- the worker
    async def prune(self) -> None:
        """A design that took too long has failed. It is not started again by itself."""
        now, changed = self.time.utcnow(), False
        for entry in self.songs.values():
            request = entry["request"]
            if not request or request["state"] != "working":
                continue
            until = dt_util.parse_datetime(request["lease_until"] or "")
            if until is None or now >= until:
                request.update(state="failed", reason=f"The worker sent no choreography within {LEASE_S // 3600} hours. Check that it runs, then try again.")
                changed = True
        if changed:
            await self._save()

    def handed_today(self) -> int:
        """How many requests for songs on the playlist the worker got on this local calendar day."""
        return on_this_day(self.handed, self.time.utcnow())

    def _ready(self) -> tuple[list[str], list[str]]:
        """The songs whose requests the worker can have now, the oldest first, and those that wait for another day's limit.

        Requests for the playlist are made in advance, for songs that may be analysed much later. So it is not enough to limit how many are
        made in a day: a day on which he plays ten of these songs would start ten designs (docs/adr/018)."""
        waiting = sorted(
            (k for k, e in self.songs.items() if (r := e["request"]) and r["state"] == "waiting" and not r["record_again"] and self.dossiers.has(k)),
            key=lambda k: self.songs[k]["request"]["asked"],
        )
        marked = [k for k in waiting if self.songs[k]["request"].get("by") == PLAYLIST]
        held = marked[max(0, self.playlist_limit() - self.handed_today()) :]
        return [k for k in waiting if k not in held], held

    async def _meet_analyses(self) -> None:
        """Requests for the playlist that wait for an analysis which is there already, under the URI of another release.

        A playlist often names a song's single or its album, and he listened to the other one. Such a request goes to the analysed song. Without
        this, it waited for one more play and then paid for a second choreography of the same recording (2026-12-30)."""
        changed = False
        for key, entry in list(self.songs.items()):
            request = entry["request"]
            if not request or request["state"] != "waiting" or request.get("by") != PLAYLIST or request["record_again"] or self.dossiers.has(key):
                continue
            song = entry["song"]
            if (twin := self._heard_as(song)) is None:
                continue
            there = self.songs.get(twin) or {}
            if not there.get("made") and not there.get("request"):
                self.songs.setdefault(twin, _new_entry(self.dossiers.index[twin]["song"]))["request"] = request
            elif not there.get("made") and there["request"]["state"] not in ("waiting", "working"):
                continue  # that attempt failed: only he can ask for another one
            entry["request"], changed = None, True
            self._drop_if_empty(key)
        if changed:
            await self._save()

    async def next(self, worker: str, stand_in: bool = False) -> dict[str, Any] | None:
        """The oldest request for a song that is analysed, for the worker to design."""
        await self.prune()
        await self._meet_analyses()
        ready, _held = self._ready()
        if not ready:
            return None
        key = ready[0]
        entry = self.songs[key]
        if entry["request"].get("by") == PLAYLIST:  # saved below, before the worker gets it
            now = self.time.utcnow()
            self.handed = [t for t in self.handed if on_this_day([t], now)] + [now.isoformat()]
            entry["request"]["handed"] = now.isoformat()  # its place in that list, for a worker that gives the request back
        entry["request"].update(
            state="working", worker=worker[:200], stand_in=stand_in, lease_until=(self.time.utcnow() + timedelta(seconds=LEASE_S)).isoformat()
        )
        await self._save()
        return {"key": key, "song": entry["song"], "note": entry["request"]["note"], "lease_s": LEASE_S}

    async def fail(self, key: str, reason: str, record_again: bool = False, give_back: bool = False, *, stand_in: bool = False) -> bool:
        """The worker could not make it. Without its measurements it has not tried, so the request waits for a new recording.

        With `give_back` it has not tried either: the request waits as if nobody had taken it (docs/adr/020). A design whose time ran out has
        failed, and only the owner asks for it again, so that is settled first. If he did and the other worker is designing it now, this one is
        not heard."""
        if give_back:
            await self.prune()
        entry = self.songs.get(key)
        if entry is None or not (request := entry["request"]):
            return False
        working = request["state"] == "working"
        if (give_back and not working) or (working and request.get("stand_in", False) != stand_in):
            return False
        if give_back:
            entry["request"].update(state="waiting", worker=None, lease_until=None)
            entry["request"].pop("stand_in", None)
            if (handed := entry["request"].pop("handed", None)) in self.handed:
                self.handed.remove(handed)
            _LOGGER.info("Curtain Studio: the worker gave back the request for %s: %s", entry["song"]["title"], reason.strip()[:MAX_REASON] or "no reason given")
        elif record_again:
            entry["request"].update(state="waiting", record_again=True, worker=None, lease_until=None)
        else:
            entry["request"].update(state="failed", reason=reason.strip()[:MAX_REASON] or "The worker gave no reason.")
            _LOGGER.warning("Curtain Studio: no choreography for %s: %s", entry["song"]["title"], entry["request"]["reason"])
        await self._save()
        return True

    async def store(self, data: bytes) -> str:
        """Keep a song's own choreography that the worker sent; its song's key. Raises ChoreographyError."""
        header, pictures = await self.hass.async_add_executor_job(read_file, data)
        if "universal" in header:
            raise ChoreographyError("This is a drawing of a universal choreography. It has its own address: universal.")
        key = self._home(song_key(header["song"]))
        async with self._files:
            entry = self.songs.setdefault(key, _new_entry(header["song"]))
            if entry["made"] and entry["made"]["made"] != header["made"]:  # else it is the same one, sent again
                try:
                    await self._put_aside(key)
                except OSError as err:  # it could not play any more either
                    _LOGGER.warning("Curtain Studio could not keep the earlier choreography of %s: %s", header["song"]["title"], err)
            await self.hass.async_add_executor_job(_write, self._path(key), data)
            entry["made"] = {
                "stored": self.time.utcnow().isoformat(), "bytes": len(data),
                **{k: header[k] for k in ("made", "by", "designer", "idea", "strongest", "pictures")},
            }
            entry["on"], entry["request"] = True, None
            self._forget_pictures(key)
            self._remember(key, pictures, beats_of(header))
            await self._save()
        self._tell(key, NEW)
        return key

    # ------------------------------------------------ universal choreographies
    def _last_played(self, key: str) -> float:
        """When a song last played. Before Curtain Studio has seen it play, the time of its analysis stands in: the song was recorded then."""
        analysed = (self.dossiers.index.get(key) or {}).get("created")
        drawn = [d["stored"] for d in (self.songs.get(key) or {}).get("universal", {}).values()]
        return _seconds(self.played.get(key)) or _seconds(analysed) or max(map(_seconds, drawn), default=0.0)

    def by_last_play(self, keys: Iterable[str]) -> list[str]:
        """These songs, the last played first."""
        return sorted(keys, key=lambda k: (self._last_played(k), k), reverse=True)

    def _latest(self) -> list[str]:
        """The songs that keep their drawings, the last played first."""
        return self.by_last_play({*self.dossiers.index, *(k for k, e in self.songs.items() if e["universal"])})[:KEPT_SONGS]

    async def _drop_drawings(self, gone: list[tuple[str, str]]) -> None:
        """Forget drawings of universal choreographies and delete their files."""
        if not gone:
            return
        async with self._files:
            for key, uid in gone:
                if key in self.songs:
                    self.songs[key]["universal"].pop(uid, None)
                    self._drop_if_empty(key)
                self._forget_pictures(f"{key}:{uid}")
            await self._save()
            try:
                await self.hass.async_add_executor_job(_delete, *(path for k, u in gone for path in self._paths(f"{k}:{u}")))
            except OSError as err:
                _LOGGER.warning("Curtain Studio could not delete drawings of universal choreographies: %s", err)

    async def tidy(self) -> None:
        """Only the songs that played last keep their drawings. A song's own choreography always stays."""
        latest = set(self._latest())
        await self._drop_drawings([(k, u) for k, e in self.songs.items() if k not in latest for u in e["universal"]])

    async def _register(self, pieces: list[dict[str, Any]]) -> None:
        """What the worker has. The owner's switches stay; choreographies that the worker does not have any more are forgotten."""
        known = {p["id"]: {**{k: v for k, v in p.items() if k != "id"}, "on": self.universal.get(p["id"], {}).get("on", True)} for p in pieces}
        if known == self.universal and list(known) == list(self.universal):
            return
        lost = set(self.universal) - set(known)
        self.universal = known
        self.failed = {k: v for k, v in self.failed.items() if k.partition(":")[2] not in lost}
        await self._save()
        await self._drop_drawings([(k, u) for k, e in self.songs.items() for u in e["universal"] if u in lost])
        if lost:
            self._tell(None, GONE)

    async def _to_draw(self, key: str) -> dict[str, Any] | None:
        """An analysed song as the worker needs it, or None if no file can be made for it."""
        song = ((await self.dossiers.async_get(key)) or {}).get("song") or {}
        if not song.get("title") or not song.get("duration") or song["duration"] > MAX_SONG_S or song_key(song) != key:
            return None
        return _song(song)

    async def universal_next(self, pieces: Any, *, stand_in: bool = False, covers: bool = False) -> dict[str, Any] | None:
        """The next drawing that is missing, for the worker: of the song that played last, one that is switched on. Raises ChoreographyError.

        `covers`: the worker draws with as much of the cover's colours as the owner has chosen. A drawing with another share is missing too.

        A stand-in's list decides only what it can draw. What is missing from the main worker's list loses its drawings, and a stand-in may
        have other programs (docs/adr/020)."""
        try:
            pieces = PIECES(pieces)
        except vol.Invalid as err:
            raise ChoreographyError(f"pieces is wrong: {err}") from err
        if any(p["id"].startswith(EARLIER) for p in pieces):
            raise ChoreographyError(f"pieces is wrong: an id begins with {EARLIER}")
        if len({p["id"] for p in pieces}) != len(pieces):
            raise ChoreographyError("pieces is wrong: an id is there twice")
        if not stand_in:
            await self._register(pieces)
            await self.tidy()
        offered = {p["id"]: p["version"] for p in pieces}
        asked = {"cover": self.cover_share()} if covers and self.cover_share is not None else {}
        for key in self._latest():
            if key in self._unfit or not self.dossiers.has(key):
                continue
            drawn = (self.songs.get(key) or {}).get("universal", {})
            for uid, piece in self.universal.items():
                there, failed = drawn.get(uid), self.failed.get(f"{key}:{uid}")
                fresh = there is not None and there["version"] == piece["version"] and (not asked or there.get("cover") == asked["cover"])
                if not piece["on"] or offered.get(uid) != piece["version"] or fresh or piece["version"] == (failed or {}).get("version"):
                    continue
                song = await self._to_draw(key)
                if song is None:
                    self._unfit.add(key)
                    break
                (self._asked_share.add if asked else self._asked_share.discard)(f"{key}:{uid}")
                return {"key": key, "song": song, "id": uid, "version": piece["version"], **asked}
        return None

    async def universal_store(self, data: bytes) -> tuple[str, str]:
        """Keep a drawing that the worker sent; its song's key and the universal choreography's id. Raises ChoreographyError."""
        header, _pictures = await self.hass.async_add_executor_job(read_file, data)
        if "universal" not in header:
            raise ChoreographyError("The file's header is wrong: universal is missing")
        uid, version = header["universal"]["id"], header["universal"]["version"]
        if uid not in self.universal:
            raise ChoreographyError(f"Curtain Studio does not know the universal choreography {uid}. Name it in universal/next first.")
        key = self._home(song_key(header["song"]))
        if "cover" not in header["universal"] and f"{key}:{uid}" in self._asked_share:
            # Kept without it, it would look like an old drawing, and be asked for again and again.
            raise ChoreographyError("The file's header is wrong: universal.cover is missing, although the drawing was asked for with one")
        async with self._files:
            await self.hass.async_add_executor_job(_write, self._path(f"{key}:{uid}"), data)
            self.songs.setdefault(key, _new_entry(header["song"]))["universal"][uid] = {
                "version": version, "stored": self.time.utcnow().isoformat(), "bytes": len(data), "cover": header["universal"].get("cover"),
                **{k: header[k] for k in ("made", "strongest", "pictures")},
            }
            self.failed.pop(f"{key}:{uid}", None)
            self._forget_pictures(f"{key}:{uid}")
            await self._save()
        await self.tidy()
        self._tell(key, DRAWN)
        return key, uid

    async def universal_fail(self, key: str, uid: str, version: str, reason: str) -> bool:
        """The worker could not draw one. It is asked again after a new analysis or for a new version."""
        if uid not in self.universal or not (key in self.songs or self.dossiers.has(key)):
            return False
        self.failed[f"{key}:{uid}"] = {"version": version, "reason": reason.strip()[:MAX_REASON] or "The worker gave no reason."}
        _LOGGER.warning("Curtain Studio: the worker could not draw %s for the song %s: %s", uid, key, self.failed[f"{key}:{uid}"]["reason"])
        await self._save()
        return True

    async def universal_switch(self, uid: str, on: bool) -> None:
        """One that is switched off does not play and is not drawn. Its drawings stay."""
        if uid not in self.universal:
            raise ValueError("Curtain Studio does not know this choreography.")
        self.universal[uid]["on"] = on
        await self._save()
        self._tell(None, DRAWN if on else GONE)

    # ----------------------------------------------------------------- status
    @property
    def _where(self) -> str:
        """Where a song must be played to be recorded. With a listener, the Spotify app will do too (recording.py)."""
        return "" if self.records_live() else " in Music Assistant, not in the Spotify app"

    def _to_play(self, song: dict[str, Any], *, again: bool) -> str:
        """What is said about a song that has to be recorded."""
        if self.captures is not None and self.captures.is_recording(song):
            return "Recording now. Let the song play to the end."
        if self.captures is not None and (why := self.captures.why_not(song)):
            return f"The last recording failed. {why} Play it again from start to end{self._where}."
        if again:
            return f"This song's measurements are missing. Play it again from start to end{self._where} to record it once more."
        return f"Waiting for you to play the song from start to end{self._where}."

    def line(self, key: str) -> str:
        """What the panel says about a song."""
        entry = self.songs.get(key)
        request, made = (entry or {}).get("request"), (entry or {}).get("made")
        if request and request["state"] == "working":
            return "Being designed. This takes about 10 minutes."
        if request and request["state"] == "waiting" and request.get("by") == PLAYLIST and not self.playlist_limit():
            return "Waiting: playlist choreographies are switched off."
        if request and request["state"] == "waiting" and (step := self.recordings.step(key) if self.recordings is not None else None):
            return step
        if request and request["state"] == "waiting":
            if not request["record_again"]:
                if key in self._ready()[1]:
                    return "Today's playlist limit is reached. Waiting for another day."
                if self.dossiers.has(key):
                    return "Waiting for the worker."
            return self._to_play(entry["song"], again=request["record_again"])
        if request:
            return f"Not made: {request['reason']}"
        if made:
            if not entry["on"]:
                return "Switched off."
            return "Plays with the song." if self.choice(key).plays == OWN else "Its own choreography is ready."
        return "Analysed. It has no choreography of its own yet." if self.dossiers.has(key) else f"Not analysed yet. Play the song from start to end{self._where}."

    def step(self, key: str) -> str | None:
        """How far a request is: "design", "wait" (for the worker), "play" (the song has to play once from start to end), "failed", or None without one."""
        request = (self.songs.get(key) or {}).get("request")
        if not request:
            return None
        if request["state"] != "waiting":
            return "design" if request["state"] == "working" else "failed"
        return "play" if self.awaits_play(key) and not self.is_recorded(key) else "wait"

    def status(self) -> list[dict[str, Any]]:
        """Every song that is analysed, asked for or has a choreography; the latest first."""
        out = []
        for key in {**self.dossiers.index, **self.songs}:
            entry = self.songs.get(key)
            analysed = self.dossiers.index.get(key)
            song = entry["song"] if entry else analysed["song"]
            request, made = (entry["request"], entry["made"]) if entry else (None, None)
            when = max(_seconds((request or {}).get("asked")), _seconds((made or {}).get("stored")), _seconds((analysed or {}).get("created")))
            out.append({
                "key": key, "title": song.get("title", ""), "artist": song.get("artist", ""), "analysed": analysed is not None, "on": entry["on"] if entry else True,
                "made": made, "request": request, "step": self.step(key), "line": self.line(key), "at": when, **self._choices(self.choice(key), [key]),
            })
        return sorted(out, key=lambda s: s["at"], reverse=True)

    def _choices(self, choice: Choice, keys: list[str]) -> dict[str, Any]:
        """What the panel says about a song's choice: ``unavailable`` has the reason for each one that cannot play."""
        reasons = {pick: self._obstacle(keys, pick) for pick in (OWN, *self.universal)}
        own = choice.id if choice.plays == OWN else next((k for k in keys if k in self.songs and self.songs[k]["made"]), None)
        versions = self._versions(own) if own is not None else []
        return {
            "versions": versions,
            "pick": choice.pick, "plays": choice.plays, "why": choice.why, "unavailable": {pick: why for pick, why in reasons.items() if why},
            "drawn": [u for u in self.universal if any(self.has(f"{k}:{u}") for k in keys)],
            "lit": [pick for pick in (OWN, *self.universal) if any(self.lights.has(k if pick == OWN else f"{k}:{pick}") for k in keys)]
            + [v["id"] for v in versions if v["id"] != OWN and self.lights.has(f"{own}:{v['id']}")],
        }

    def of_track(self, track: Track) -> dict[str, Any]:
        """What the panel says about the song that a player plays; its ``key`` is None as long as Curtain Studio does not know it."""
        by_uri, same = self._matches(track)
        keys = by_uri + same
        return {"key": next(iter(keys), None), "title": track.title, "artist": track.artist, **self._choices(self.find(track), keys)}

    def universal_status(self) -> list[dict[str, Any]]:
        """The universal choreographies, with how many songs have a drawing and the song that a preview shows: the one that played last."""
        latest = self._latest()
        out = []
        for uid, piece in self.universal.items():
            keys = [k for k in latest if self.has(f"{k}:{uid}")]
            song = self.songs[keys[0]]["song"] if keys else None
            out.append({
                "id": uid, **piece, "songs": len(keys),
                "preview": {"song_key": keys[0], "title": song["title"], "artist": song["artist"]} if song else None,
            })
        return out


def _seconds(text: str | None) -> float:
    """A stored time as seconds, to put songs in order. The worker writes some of them, so they may be in any time zone."""
    when = dt_util.parse_datetime(text) if text else None
    return when.timestamp() if when is not None else 0.0


def _song(song: dict[str, Any]) -> dict[str, Any]:
    return {"title": str(song["title"]), "artist": str(song.get("artist") or ""), "duration": float(song["duration"]), "uris": list(song.get("uris") or [])}


def _new_entry(song: dict[str, Any]) -> dict[str, Any]:
    return {"song": _song(song), "on": True, "made": None, "earlier": {}, "request": None, "universal": {}, "pick": None, "picked": None}


def _dicts(stored: Any) -> dict[str, Any]:
    return {k: v for k, v in stored.items() if isinstance(v, dict)} if isinstance(stored, dict) else {}


def _delete(*paths: Path) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _copy(pairs: list[tuple[Path, Path]]) -> None:
    for old, new in pairs:
        if old.suffix == LIGHTS and not old.exists():
            continue  # its light has not come yet
        half = new.with_suffix(".new")
        shutil.copyfile(old, half)
        os.replace(half, new)


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix(".new")
    new.write_bytes(data)
    os.replace(new, path)
