"""A song's own choreography: finished pictures that follow the song (docs/adr/016, docs/choreography-format.md).

The owner asks for one in the panel. The worker takes the request (`worker_api.py`), designs the choreography on its own computer and
sends the finished pictures. Here they are checked, kept in ``curtain_studio/choreographies/`` in the configuration folder, and played by
the action type ``choreography`` (`sources.py`). Auto shows put it where the song's scene would be (`autoshow.py`).

A request is tried once: a design uses up the owner's paid limit, so only he can ask again. The choreography he has stays until a new one
arrives.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import zlib
from collections import OrderedDict
from datetime import timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .clock import REAL_TIME, TimeSource, Track
from .const import DOMAIN, PIXELS
from .dossier import DossierStore, dossier_key

_LOGGER = logging.getLogger(__name__)

MAGIC, VERSION = b"CSCH", 1
FPS = 15
PICTURE_BYTES = PIXELS * 3
MAX_SONG_S = 900
MAX_HEADER_BYTES = 100_000
MAX_FILE_BYTES = 12_000_000
MAX_IDEA = 4000
MAX_NOTE = 300
MAX_REASON = 300

STORE_KEY = f"{DOMAIN}.choreographies"
STORE_VERSION = 1
SIGNAL_CHOREOGRAPHY = f"{DOMAIN}_choreography"  # one was stored or switched on or off; carries its song's key
SIGNAL_REMOVED = f"{DOMAIN}_choreography_removed"  # the owner took a song's request or choreography away; carries the song (plays.py)
LEASE_S = 3 * 3600
SAME_LENGTH_S = 2.0  # two recordings of a song that differ by more are different ones
KEPT = 2  # songs whose pictures stay in memory: this one and the one before


class ChoreographyError(ValueError):
    """Why a file is no choreography, or why there is none to play."""


# ------------------------------------------------------------------ the file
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


def picture_at(pictures: bytes, position: float) -> list[int]:
    """The picture nearest to a second of the song; the first one before it starts and the last one after it."""
    n = min(max(0, int(position * FPS + 0.5)), len(pictures) // PICTURE_BYTES - 1)
    return list(pictures[n * PICTURE_BYTES : (n + 1) * PICTURE_BYTES])


# ------------------------------------------------------------------ which song
def plain(text: str) -> str:
    """Title or artist without what sources write differently: case, spaces, punctuation."""
    return "".join(c for c in text.casefold() if c.isalnum())


def song_key(song: dict[str, Any]) -> str:
    """The name of a song in the store: that of its analysis, or one made of title, artist and length for a song without a URI."""
    if (key := dossier_key(song.get("uris") or [])) is not None:
        return key
    text = f"{plain(song['title'])}|{plain(song['artist'])}|{round(song['duration'])}"
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def same_recording(song: dict[str, Any], track: Track) -> bool:
    """Whether a player's track is the recording a choreography was made for, going by its title, artist and length."""
    title, artist = plain(song["title"]), plain(song["artist"])
    if not title or plain(track.title) != title:
        return False
    theirs = plain(track.artist)
    if artist and theirs and artist not in theirs and theirs not in artist:
        return False
    return track.duration is not None and abs(track.duration - song["duration"]) <= SAME_LENGTH_S


def _has_uri(song: dict[str, Any], track: Track) -> bool:
    content = track.content_id.casefold()
    return bool(content) and any(uri.casefold() in content for uri in song.get("uris") or [])


# ------------------------------------------------------------------ the store
class Choreographies:
    """The choreographies that are here, and the owner's requests for new ones.

    An entry per song: ``song``, ``on`` (the owner can switch a choreography off), ``made`` (the file's facts, or None) and ``request``
    (None, or its ``state``: waiting, working or failed)."""

    def __init__(self, hass: HomeAssistant, dossiers: DossierStore, time_source: TimeSource = REAL_TIME, *, directory: str | None = None) -> None:
        self.hass = hass
        self.dossiers = dossiers
        self.time = time_source
        self.dir = Path(directory or hass.config.path(DOMAIN, "choreographies"))
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self.songs: dict[str, dict[str, Any]] = {}
        self._pictures: OrderedDict[str, bytes] = OrderedDict()
        self._reading = asyncio.Lock()
        self.recordings: Any = None  # worker_api.WorkerQueue: what became of a song's recording

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict) and isinstance(stored.get("songs"), dict):
            self.songs = {
                k: {"song": v["song"], "on": v.get("on", True) is not False, "made": v.get("made"), "request": v.get("request")}
                for k, v in stored["songs"].items()
                if isinstance(v, dict) and isinstance(v.get("song"), dict)
            }

    async def _save(self) -> None:
        await self._store.async_save({"songs": self.songs})

    def _path(self, key: str) -> Path:
        return self.dir / f"{key}.csch"

    def _entry(self, key: str) -> dict[str, Any]:
        if key not in self.songs:
            raise ValueError("Curtain Studio does not know this song.")
        return self.songs[key]

    # ---------------------------------------------------------------- playing
    def has(self, key: str) -> bool:
        return bool((self.songs.get(key) or {}).get("made"))

    def find(self, track: Track | None) -> str | None:
        """The choreography that plays for a track: by its URI, else the newest one for the same recording. Switched off ones do not count."""
        if track is None:
            return None
        ready = {k: e for k, e in self.songs.items() if e["made"] and e["on"]}
        by_uri = [k for k, e in ready.items() if _has_uri(e["song"], track)]
        found = by_uri or [k for k, e in ready.items() if same_recording(e["song"], track)]
        return max(found, key=lambda k: ready[k]["made"]["stored"]) if found else None

    async def pictures(self, key: str) -> bytes:
        """A song's pictures. The last songs stay in memory. Raises ChoreographyError."""
        async with self._reading:
            if key in self._pictures:
                self._pictures.move_to_end(key)
                return self._pictures[key]
            if not self.has(key):
                raise ChoreographyError("This song has no choreography.")

            def read() -> bytes:
                return read_file(self._path(key).read_bytes())[1]

            try:
                pictures = await self.hass.async_add_executor_job(read)
            except OSError as err:
                raise ChoreographyError(f"The choreography's file cannot be read: {err}") from err
            self._remember(key, pictures)
            return pictures

    def _remember(self, key: str, pictures: bytes) -> None:
        self._pictures[key] = pictures
        self._pictures.move_to_end(key)
        while len(self._pictures) > KEPT:
            self._pictures.popitem(last=False)

    # --------------------------------------------------------------- requests
    async def request(self, song: dict[str, Any], note: str = "") -> str:
        """The owner wants a choreography for a song, or another one. Returns the song's key."""
        if not song.get("title") or not song.get("duration"):
            raise ValueError("Music Assistant does not give this song's title or length, so it cannot get a choreography.")
        if song["duration"] > MAX_SONG_S:
            raise ValueError(f"Songs longer than {MAX_SONG_S // 60} minutes cannot get a choreography.")
        key = song_key(song)
        entry = self.songs.setdefault(key, {"song": _song(song), "on": True, "made": None, "request": None})
        if (entry["request"] or {}).get("state") in ("waiting", "working"):
            raise ValueError("You have already asked for a choreography for this song.")
        if self.recordings is not None:
            await self.recordings.try_again(key)
        entry["request"] = {
            "state": "waiting", "asked": self.time.utcnow().isoformat(), "note": note.strip()[:MAX_NOTE], "worker": None, "lease_until": None,
            "reason": None, "record_again": False,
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
        if not entry["made"]:
            del self.songs[key]
        await self._save()
        async_dispatcher_send(self.hass, SIGNAL_REMOVED, entry["song"])

    async def switch(self, key: str, on: bool) -> None:
        entry = self._entry(key)
        if not entry["made"]:
            raise ValueError("This song has no choreography.")
        entry["on"] = on
        await self._save()
        async_dispatcher_send(self.hass, SIGNAL_CHOREOGRAPHY, key)

    def needs_recording(self, key: str) -> bool:
        """Whether a song has to be recorded although it is analysed: the worker lost what it had measured."""
        return bool(((self.songs.get(key) or {}).get("request") or {}).get("record_again"))

    async def recorded(self, key: str) -> None:
        """The worker analysed a song: a request that waited for it can start."""
        if self.needs_recording(key):
            self.songs[key]["request"]["record_again"] = False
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

    async def next(self, worker: str) -> dict[str, Any] | None:
        """The oldest request for a song that is analysed, for the worker to design."""
        await self.prune()
        ready = [
            (e["request"]["asked"], k) for k, e in self.songs.items()
            if e["request"] and e["request"]["state"] == "waiting" and not e["request"]["record_again"] and self.dossiers.has(k)
        ]
        if not ready:
            return None
        key = min(ready)[1]
        entry = self.songs[key]
        entry["request"].update(state="working", worker=worker[:200], lease_until=(self.time.utcnow() + timedelta(seconds=LEASE_S)).isoformat())
        await self._save()
        return {"key": key, "song": entry["song"], "note": entry["request"]["note"], "lease_s": LEASE_S}

    async def fail(self, key: str, reason: str, record_again: bool = False) -> bool:
        """The worker could not make it. Without its measurements it has not tried, so the request waits for a new recording."""
        entry = self.songs.get(key)
        if entry is None or not entry["request"]:
            return False
        if record_again:
            entry["request"].update(state="waiting", record_again=True, worker=None, lease_until=None)
        else:
            entry["request"].update(state="failed", reason=reason.strip()[:MAX_REASON] or "The worker gave no reason.")
            _LOGGER.warning("Curtain Studio: no choreography for %s: %s", entry["song"]["title"], entry["request"]["reason"])
        await self._save()
        return True

    async def store(self, data: bytes) -> str:
        """Keep a choreography that the worker sent; its song's key. Raises ChoreographyError."""
        header, pictures = await self.hass.async_add_executor_job(read_file, data)
        key = song_key(header["song"])
        await self.hass.async_add_executor_job(_write, self._path(key), data)
        entry = self.songs.setdefault(key, {"song": header["song"], "on": True, "made": None, "request": None})
        entry["made"] = {
            "stored": self.time.utcnow().isoformat(), "bytes": len(data), **{k: header[k] for k in ("made", "by", "designer", "idea", "strongest", "pictures")},
        }
        entry["on"], entry["request"] = True, None
        self._remember(key, pictures)
        await self._save()
        async_dispatcher_send(self.hass, SIGNAL_CHOREOGRAPHY, key)
        return key

    # ----------------------------------------------------------------- status
    def line(self, key: str) -> str:
        """What the panel says about a song."""
        entry = self.songs.get(key)
        request, made = (entry or {}).get("request"), (entry or {}).get("made")
        if request and request["state"] == "working":
            return "Being designed. This takes about 10 minutes."
        if request and request["state"] == "waiting" and (step := self.recordings.step(key) if self.recordings is not None else None):
            return step
        if request and request["state"] == "waiting":
            if request["record_again"]:
                return "Waiting for you to play the song again from start to end. The worker lost its measurements."
            return "Waiting for the worker." if self.dossiers.has(key) else "Waiting for you to play the song from start to end."
        if request:
            return f"Not made: {request['reason']}"
        if made:
            return "Plays with the song." if entry["on"] else "Switched off."
        return "Analysed. It has no choreography yet."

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
                "made": made, "request": request, "line": self.line(key), "at": when,
            })
        return sorted(out, key=lambda s: s["at"], reverse=True)


def _seconds(text: str | None) -> float:
    """A stored time as seconds, to put songs in order. The worker writes some of them, so they may be in any time zone."""
    when = dt_util.parse_datetime(text) if text else None
    return when.timestamp() if when is not None else 0.0


def _song(song: dict[str, Any]) -> dict[str, Any]:
    return {"title": str(song["title"]), "artist": str(song.get("artist") or ""), "duration": float(song["duration"]), "uris": list(song.get("uris") or [])}


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix(".new")
    new.write_bytes(data)
    os.replace(new, path)
