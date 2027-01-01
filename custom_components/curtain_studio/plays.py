"""Songs that are played often go to a playlist, and its songs can get their own choreography (docs/adr/018).

`Plays` follows the players with auto shows (`autoshow.py` says which). A play counts once the player has played half of the
song or COUNT_AT_MOST_S seconds of it, whichever is less: the time between the player's reports that it plays, so pauses and
skipped parts are left out. With enough plays in the period, the song goes to the playlist chosen in the panel
(`music_list` in the show settings). Everything Music Assistant is asked goes through `ma.py`.

What must hold:

- A song goes to a playlist once. If the owner takes it off, it stays off. Each playlist is remembered for itself.
- The playlist is read before every try, and a read that failed is no answer. If an add gets no clear answer, the playlist is
  read again, and the next try, at the song's next play, starts with reading too.
- A choreography uses part of the owner's AI limit. Each song gets one attempt without him, and the attempt is saved before the
  request is made. A song he cancelled or deleted is his to ask for again.
- `per_day` limits two things: the requests made in a day, so that the list stays short, and the designs that the worker gets for
  them in a day (`choreography.py` counts those), because requests for songs that nobody plays wait and pile up.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import ma
from .autoshow import ACTIVE, song_key
from .choreography import PLAYLIST, SIGNAL_REMOVED, Choreographies, on_this_day, plain, same_recording
from .clock import PLAYING, REAL_TIME, TimeSource, Track
from .collect import Collector
from .light_test_sound import is_test
from .const import DOMAIN
from .ma import MusicAssistantMissing, parse_uri
from .showmodel import ShowStore

_LOGGER = logging.getLogger(__name__)

STORE_KEY = f"{DOMAIN}.plays"
STORE_VERSION = 1
COUNT_AT_MOST_S = 240.0
KEEP_DAYS = 30
START_S = 10.0  # a song that comes back to its first seconds after its end, or after a stop, starts again
END_S = 10.0
CHECK_GAP_S = 60.0  # skipping through songs ends one every few seconds; the playlist is not read each time
ANSWER_S = 60.0  # how long Music Assistant gets for one answer
SHOWN = 10
MOST_PER_DAY = 100  # the owner wants to use up what is left of his plan on some days (2026-12-29); 10 was too few

SETTINGS = vol.Schema(
    {
        vol.Optional("add", default=False): bool,
        vol.Optional("plays", default=3): vol.All(int, vol.Range(min=2, max=20)),
        vol.Optional("days", default=30): vol.In((7, 30)),
        vol.Optional("choreographies", default=False): bool,
        vol.Optional("per_day", default=2): vol.All(int, vol.Range(min=1, max=MOST_PER_DAY)),
        vol.Optional("skip", default=False): bool,  # collect.py: skip the songs that are ready
    }
)

TRY_AGAIN = "Curtain Studio will try again the next time this song plays."
CHECK_AGAIN = "The next time this song plays, Curtain Studio will check the playlist and add the song only if it is missing."
OTHER_PLAYLIST = "Choose one that you can edit in Music Assistant."
BY_HAND = "Add it to the playlist in Music Assistant, or play another version."
NEXT_SONG = "Curtain Studio will try again after the next song."


# --------------------------------------------------------------------- rules
def counts_after(duration: float | None) -> float:
    """Seconds of listening after which a play counts."""
    return min(duration / 2, COUNT_AT_MOST_S) if duration else COUNT_AT_MOST_S


def song_id(title: str, artist: str) -> str:
    """One name for all recordings of a song. A title of nothing but punctuation keeps it."""
    return f"{plain(title) or title.strip().casefold()}|{plain(artist)}"


def recent(plays: list[str], now: datetime, days: int) -> list[str]:
    """The plays of the last `days` days, counted back from now."""
    since = now - timedelta(days=days)
    return [p for p in plays if (at := dt_util.parse_datetime(p)) is not None and at > since]


def same_song(song: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two songs, as Music Assistant lists them, are one recording: by URI, else by title, artist and length.

    When one of the lengths is missing, title and artist decide."""
    if {u.casefold() for u in song.get("uris") or []} & {u.casefold() for u in other.get("uris") or []}:
        return True
    lengths = (song.get("duration"), other.get("duration"))
    mine, theirs = (float(n) for n in lengths) if all(lengths) else (0.0, 0.0)
    track = Track("", str(other.get("title") or ""), str(other.get("artist") or ""), "", theirs)
    return same_recording({"title": str(song.get("title") or ""), "artist": str(song.get("artist") or ""), "duration": mine}, track)


def _titles_fit(one: str, other: str) -> bool:
    """Whether one title is the other with something added, as in "Song (Remastered)"."""
    a, b = plain(one), plain(other)
    return bool(a and b) and (a in b or b in a)


class Songs:
    """Songs to look others up in, also when there are hundreds of them (same_song)."""

    def __init__(self, songs: Iterable[dict[str, Any]] = ()) -> None:
        self._uris: dict[str, dict[str, Any]] = {}
        self._titles: dict[str, list[dict[str, Any]]] = {}
        for song in songs:
            self.add(song)

    def add(self, song: dict[str, Any]) -> None:
        for uri in song.get("uris") or []:
            self._uris.setdefault(uri.casefold(), song)
        self._titles.setdefault(plain(str(song.get("title") or "")), []).append(song)

    def find(self, song: dict[str, Any]) -> dict[str, Any] | None:
        for uri in song.get("uris") or []:
            if (found := self._uris.get(uri.casefold())) is not None:
                return found
        return next((s for s in self._titles.get(plain(str(song.get("title") or "")), []) if same_song(s, song)), None)


@dataclass
class Listening:
    """One start of a song on a player, and how much of it was played."""

    track: Track
    key: str
    heard: float = 0.0
    counted: bool = False
    stopped: bool = False
    since: float | None = None  # monotonic; while it plays
    pos: float | None = None  # as last reported, at `pos_at`
    pos_at: float = 0.0

    def heard_at(self, now: float) -> float:
        return self.heard + (now - self.since if self.since is not None else 0.0)

    def position(self, now: float) -> float | None:
        return None if self.pos is None else self.pos + (now - self.pos_at if self.since is not None else 0.0)

    def starts_again(self, pos: float | None, now: float) -> bool:
        """Whether a report of the same song at `pos` is a new start: it is back at the beginning after its end or a stop.

        A jump back to the beginning in the middle of the song is not."""
        if pos is None:
            return self.stopped
        if pos >= START_S:
            return False
        before = self.position(now)
        ended = before is not None and bool(self.track.duration) and before >= self.track.duration - END_S and pos + 2 < before
        return self.stopped or ended

    def report(self, state: State, track: Track, pos: float | None, now: float) -> None:
        self.heard = self.heard_at(now)
        self.since = now if state.state == PLAYING else None
        self.track, self.stopped = track, False
        self.pos, self.pos_at = pos, now

    def stop(self, now: float) -> None:
        self.pos, self.pos_at = self.position(now), now
        self.heard, self.since, self.stopped = self.heard_at(now), None, True


def reported_position(state: State, utcnow: datetime) -> float | None:
    """Where the song is now, as the player reports it."""
    pos, updated = state.attributes.get("media_position"), state.attributes.get("media_position_updated_at")
    try:
        pos = float(pos)
    except (TypeError, ValueError):
        return None
    if isinstance(updated, str):
        updated = dt_util.parse_datetime(updated)
    if state.state != PLAYING or updated is None:
        return pos
    return pos + max(0.0, (utcnow - updated).total_seconds())


class NotAdded(ValueError):
    """Why a song did not get onto the playlist, and what the owner can do."""

    def __init__(self, message: str, action: str) -> None:
        super().__init__(message)
        self.action = action


# --------------------------------------------------------------------- store
class Plays:
    """Counts plays, adds songs to the playlist and asks for its songs' choreographies."""

    def __init__(self, hass: HomeAssistant, shows: ShowStore, choreographies: Choreographies, time_source: TimeSource = REAL_TIME) -> None:
        self.hass = hass
        self.shows = shows
        self.choreographies = choreographies
        choreographies.playlist_limit = self._designs_a_day
        self.time = time_source
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self.settings: dict[str, Any] = SETTINGS({})
        # Per song: title, artist, uri, plays (times), added ({playlist: time}) and failed (the playlist it should have got onto).
        self.songs: dict[str, dict[str, Any]] = {}
        self.attempts: list[dict[str, Any]] = []  # songs that had their one attempt: song and at
        self._attempted = Songs()
        self.asked: list[str] = []  # when Curtain Studio asked for choreographies, for the daily limit
        self.error: dict[str, Any] | None = None  # the last one, until the same thing works
        self._now: dict[str, Listening] = {}
        self._timers: dict[str, asyncio.Task] = {}
        self._tasks: set[asyncio.Task] = set()
        self._players: tuple[str, ...] = ()
        self._unsub: CALLBACK_TYPE | None = None
        self._unsub_removed: CALLBACK_TYPE | None = None
        self._adding = asyncio.Lock()
        self._asking = asyncio.Lock()
        self._checked: float | None = None
        self._read: tuple[dict[str, str], float, list[dict[str, Any]]] | None = None  # the playlist, when it was read and its songs
        self.collector = Collector(hass, choreographies, time_source, self._stop_skipping)

    async def _stop_skipping(self, why: str) -> None:
        self.settings = {**self.settings, "skip": False}
        self.collector.note = why
        await self._save()

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        try:
            self.settings = SETTINGS(stored.get("settings") or {})
        except vol.Invalid as err:
            _LOGGER.warning("Curtain Studio: the stored settings for often played songs are wrong and stay off: %s", err)
        for key, song in (stored.get("songs") or {}).items():
            self.songs[key] = {"title": "", "artist": "", "uri": "", "plays": [], "added": {}, "failed": None, **song}
        self.attempts = list(stored.get("attempts") or [])
        self._attempted = Songs(a["song"] for a in self.attempts)
        self.asked = list(stored.get("asked") or [])
        self.error = stored.get("error")

    async def _save(self) -> None:
        now = self.time.utcnow()
        for key, song in list(self.songs.items()):
            song["plays"] = recent(song["plays"], now, KEEP_DAYS)
            if not (song["plays"] or song["added"] or song["failed"]):
                del self.songs[key]
        self.asked = recent(self.asked, now, 2)
        await self._store.async_save(
            {"settings": self.settings, "songs": self.songs, "attempts": self.attempts, "asked": self.asked, "error": self.error}
        )

    def playlist(self) -> dict[str, str] | None:
        """The playlist chosen in the panel, and the player whose Music Assistant has it."""
        chosen = self.shows.settings().get("music_list") or {}
        return chosen if chosen.get("player") and chosen.get("uri") else None

    async def save_settings(self, changes: dict[str, Any]) -> None:
        new = SETTINGS({**self.settings, **changes})
        chosen = self.playlist()
        started = {k for k in ("add", "choreographies") if new[k] and not self.settings[k]}
        if started and chosen is None:
            raise ValueError("Choose a playlist first.")
        if "add" in started:
            try:
                await self._answer(ma.check_editable(self.hass, chosen["player"], chosen["uri"]))
            except MusicAssistantMissing as err:
                raise ValueError(f"{err} {OTHER_PLAYLIST}" if err.reason == "not_editable" else str(err)) from err
        if new["skip"] and not self.settings["skip"]:
            self.collector.begin()
        self.settings = new
        if (self.error or {}).get("about") == "playlist" and not new["choreographies"]:
            self.error = None
        await self._save()
        if "choreographies" in started:
            self._checked = None
            self._spawn(self.ask_for_choreographies())
        if changes.get("skip"):  # also for the song that plays already
            for player in self._players:
                self._collect(player)

    async def playlist_changed(self) -> None:
        """The owner chose another playlist, or none. Without one, both settings go off, so a playlist chosen later starts nothing."""
        self.error = None
        if self.playlist() is None:
            self.settings = {**self.settings, "add": False, "choreographies": False}
        await self._save()

    # ----------------------------------------------------------------- players
    @callback
    def start(self) -> None:
        """Home Assistant has started: check the playlist for songs without a choreography."""
        self._unsub_removed = async_dispatcher_connect(self.hass, SIGNAL_REMOVED, self._removed)
        self._spawn(self.ask_for_choreographies())

    @callback
    def follow(self, players: tuple[str, ...]) -> None:
        """Count plays on these players: those with auto shows."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        for gone in set(self._players) - set(players):
            self._now.pop(gone, None)
            self._disarm(gone)
        new = set(players) - set(self._players)
        self._players = tuple(players)
        if players:
            self._unsub = async_track_state_change_event(self.hass, list(players), self._state_event)
        for player in sorted(new):
            self._heard(player, self.hass.states.get(player))

    async def shutdown(self) -> None:
        for unsub in (self._unsub, self._unsub_removed):
            if unsub is not None:
                unsub()
        self._unsub = self._unsub_removed = None
        tasks = [*self._timers.values(), *self._tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        task = self.hass.async_create_background_task(coro, name="curtain_studio plays")
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error("Curtain Studio: counting plays or asking for choreographies failed", exc_info=task.exception())

    @callback
    def _state_event(self, event: Event[EventStateChangedData]) -> None:
        self._heard(event.data["entity_id"], event.data["new_state"])

    @callback
    def _heard(self, player: str, state: State | None) -> None:
        """A player reported something: keep the listening time of its song."""
        now, before = self.time.now(), self._now.get(player)
        track = Track.from_state(state) if state is not None and state.state in ACTIVE else None
        if is_test(track):
            track = None  # the light test is no song
        key = song_key(track)
        self._disarm(player)
        if state is None or track is None or not key:
            if before is not None and not before.stopped:
                before.stop(now)
                self._count(player, before, now)
                self._song_ended()
            return
        pos = reported_position(state, self.time.utcnow())
        listening = before
        if before is None:
            listening = Listening(track, key, counted=self._counted_before(track, pos))
        elif before.key != key or before.starts_again(pos, now):
            if not before.stopped:
                before.stop(now)
                self._count(player, before, now)
                self._song_ended()
            listening = Listening(track, key)
        self._now[player] = listening
        if listening is not before:
            self._collect(player)
        listening.report(state, track, pos, now)
        self._count(player, listening, now)
        if listening.since is not None and not listening.counted:
            left = counts_after(track.duration) - listening.heard
            self._timers[player] = self.hass.async_create_background_task(self._wait(player, listening, left), name="curtain_studio play")

    @callback
    def _collect(self, player: str) -> None:
        """Let the collector look at the song that a player begins."""
        track = self._playing(player)
        if self.settings["skip"] and track is not None:
            self._spawn(self.collector.song_began(player, track, lambda: self._playing(player)))

    def _playing(self, player: str) -> Track | None:
        state = self.hass.states.get(player)
        return Track.from_state(state) if state is not None and state.state == PLAYING else None

    @callback
    def _disarm(self, player: str) -> None:
        if (timer := self._timers.pop(player, None)) is not None:
            timer.cancel()

    async def _wait(self, player: str, listening: Listening, seconds: float) -> None:
        await self.time.sleep(seconds)
        self._count(player, listening, self.time.now())

    def _counted_before(self, track: Track, pos: float | None) -> bool:
        """Whether this start was counted already, for a song that plays while Home Assistant starts."""
        song = self.songs.get(song_id(track.title, track.artist))
        if song is None or not song["plays"] or pos is None or pos < START_S:
            return False
        started = self.time.utcnow() - timedelta(seconds=pos + 5)
        return bool([p for p in song["plays"] if (at := dt_util.parse_datetime(p)) is not None and at >= started])

    @callback
    def _count(self, player: str, listening: Listening, now: float) -> None:
        """Count the play once enough of it was heard."""
        track = listening.track
        if listening.counted or listening.heard_at(now) + 0.01 < counts_after(track.duration):
            return
        listening.counted = True
        parsed = parse_uri(track.content_id)
        known = parsed is not None and parsed[1] == "track"
        if not self.settings["add"] or self.playlist() is None or not track.title.strip() or not (known or (track.source and track.artist)):
            return
        self._spawn(self._played(player, track))

    # ---------------------------------------------------------------- the playlist
    def _song(self, track: Track) -> dict[str, Any]:
        song = self.songs.setdefault(song_id(track.title, track.artist), {"plays": [], "added": {}, "failed": None})
        song.update(title=track.title[:200], artist=track.artist[:200], uri=track.content_id[:500])
        return song

    async def _played(self, player: str, track: Track) -> None:
        if track.source:
            try:
                track = await self._answer(ma.known_track(self.hass, player, track))
            except MusicAssistantMissing as err:
                _LOGGER.warning("Curtain Studio did not count a play of %s: %s", track.describe(), err)
                return
        song, now = self._song(track), self.time.utcnow()
        # A new start cannot count this soon after the last one: another speaker plays the same song in time with this one.
        if song["plays"] and (now - dt_util.parse_datetime(song["plays"][-1])).total_seconds() < counts_after(track.duration) - 2:
            return
        song["plays"].append(now.isoformat())
        await self._save()
        async with self._adding:
            chosen = self.playlist()
            if chosen is None or chosen["uri"] in song["added"]:
                return
            enough = len(recent(song["plays"], self.time.utcnow(), self.settings["days"])) >= self.settings["plays"]
            if not enough and song["failed"] != chosen["uri"]:
                return
            try:
                await self._add(player, track, song, chosen)
            except NotAdded as err:
                _LOGGER.warning("Curtain Studio could not add %s to the playlist: %s", track.describe(), err)

    async def add_playing(self, player: str) -> str:
        """Add the song that plays now, because the owner asked. Returns what happened."""
        chosen = self.playlist()
        if chosen is None:
            raise ValueError("Choose a playlist first.")
        state = self.hass.states.get(player)
        track = Track.from_state(state) if state is not None and state.state in ACTIVE else None
        if track is None or not track.title.strip():
            raise ValueError("Nothing is playing on this player.")
        try:
            track = await self._answer(ma.known_track(self.hass, player, track))
        except MusicAssistantMissing as err:
            raise ValueError(str(err)) from err
        async with self._adding:
            return await self._add(player, track, self._song(track), chosen)

    async def _answer(self, coro: Coroutine[Any, Any, Any], limit: float = ANSWER_S) -> Any:
        """What Music Assistant answers, or MusicAssistantMissing when it takes too long."""
        answer, late = asyncio.ensure_future(coro), asyncio.ensure_future(self.time.sleep(limit))
        try:
            await asyncio.wait((answer, late), return_when=asyncio.FIRST_COMPLETED)
            if answer.done():
                return answer.result()
            raise MusicAssistantMissing("no_answer", f"Music Assistant did not answer within {limit:.0f} s.")
        finally:
            answer.cancel()
            late.cancel()

    async def _add(self, player: str, track: Track, song: dict[str, Any], chosen: dict[str, str]) -> str:
        """Put a song on the playlist unless it is there. Raises NotAdded, which the panel shows until it works."""
        about = song_id(track.title, track.artist)
        song["failed"] = chosen["uri"]  # until it is there; saved before Music Assistant is asked to add anything
        try:
            found = await self._try_to_add(player, track, chosen)
        except NotAdded as err:
            self._failed(about, track.describe(), str(err), err.action)
            await self._save()
            raise
        song["failed"] = None
        song["added"][chosen["uri"]] = self.time.utcnow().isoformat()
        if (self.error or {}).get("about") == about:
            self.error = None
        await self._save()
        return "This song is already on the playlist." if found else "Added to the playlist."

    async def _try_to_add(self, player: str, track: Track, chosen: dict[str, str]) -> bool:
        """True: the song was on the playlist before. False: it is there now. NotAdded: it is not, or nobody knows."""
        home, uri = chosen["player"], chosen["uri"]
        try:
            if ma.find_client(self.hass, player) is not ma.find_client(self.hass, home):
                raise NotAdded("This player and the playlist are in different Music Assistants.", "Choose a playlist from this player's Music Assistant.")
            wanted = await self._answer(ma.fetch_track(self.hass, player, track.content_id))
            before = await self._answer(ma.playlist_songs(self.hass, home, uri))
            if Songs(before).find(wanted) is not None:
                return True
            await self._answer(ma.check_editable(self.hass, home, uri))
        except MusicAssistantMissing as err:
            raise NotAdded(str(err), OTHER_PLAYLIST if err.reason == "not_editable" else TRY_AGAIN) from err
        except ValueError as err:
            if isinstance(err, NotAdded):
                raise
            raise NotAdded(str(err), TRY_AGAIN) from err
        await self._save()
        unclear, why = "", None
        try:
            why = await self._answer(ma.add_to_playlist(self.hass, home, uri, track.content_id, self.time))
        except MusicAssistantMissing as err:
            unclear = str(err)
        # Only the playlist says whether the song is on it now, whatever the answer was.
        try:
            after = await self._answer(ma.playlist_songs(self.hass, home, uri))
        except (MusicAssistantMissing, ValueError) as err:
            raise NotAdded(f"The song may not have been added: {unclear or err}", CHECK_AGAIN) from err
        if Songs(after).find(wanted) is not None:
            return False
        known = {u for s in before for u in s["uris"]}
        if any(not known.intersection(s["uris"]) and _titles_fit(wanted["title"], s["title"]) for s in after):
            return False  # the version that the playlist's provider has, under another URI and with another length
        if unclear:
            raise NotAdded(f"The song may not have been added: {unclear}", CHECK_AGAIN)
        if why:
            raise NotAdded(f"Music Assistant did not add the song: {why}", TRY_AGAIN)
        raise NotAdded("Music Assistant finished without adding the song. The playlist's music service may not have it.", BY_HAND)

    def _failed(self, about: str, name: str, message: str, action: str) -> None:
        self.error = {"about": about, "song": name, "message": message, "action": action, "at": self.time.utcnow().isoformat()}

    # ------------------------------------------------------------ choreographies
    @callback
    def _removed(self, song: dict[str, Any]) -> None:
        """The owner cancelled or deleted a song's choreography: only he can ask for it again."""
        if self._note(song):
            self._spawn(self._save())

    def _note(self, song: dict[str, Any]) -> bool:
        """Remember that a song had its attempt. False when that is known."""
        if self._attempted.find(song) is not None:
            return False
        kept = {"title": song.get("title", ""), "artist": song.get("artist", ""), "duration": song.get("duration"), "uris": list(song.get("uris") or [])}
        self.attempts.append({"song": kept, "at": self.time.utcnow().isoformat()})
        self._attempted.add(kept)
        return True

    def _note_own(self) -> bool:
        """Remember the songs that have a choreography or a request, whoever asked. One that he deletes later does not come back by itself."""
        noted = [self._note(e["song"]) for e in self.choreographies.songs.values() if e.get("made") or e.get("request")]
        return any(noted)

    def asked_today(self) -> int:
        """Choreographies that Curtain Studio asked for by itself on this local calendar day."""
        return on_this_day(self.asked, self.time.utcnow())

    def _designs_a_day(self) -> int:
        """How many of its requests the worker may get in a day: none while the setting is off."""
        return self.settings["per_day"] if self.settings["choreographies"] and self.playlist() is not None else 0

    @callback
    def _song_ended(self) -> None:
        self._spawn(self.ask_for_choreographies())

    async def _read_playlist(self, chosen: dict[str, str]) -> list[dict[str, Any]]:
        songs = await self._answer(ma.playlist_songs(self.hass, chosen["player"], chosen["uri"]))
        self._read = chosen, self.time.now(), songs
        return songs

    async def listed(self) -> dict[str, Any]:
        """The songs on the playlist in its order, for the list of choreographies: `songs` is None without a playlist, or if it cannot be read (`error`).
        A song's `key` is its key in that list, or None if it is not there yet. The playlist is read at most once a minute."""
        chosen = self.playlist()
        if chosen is None:
            return {"songs": None, "error": None}
        if self._read is None or self._read[0] != chosen or self.time.now() - self._read[1] >= CHECK_GAP_S:
            try:
                await self._read_playlist(chosen)
            except (MusicAssistantMissing, ValueError) as err:
                return {"songs": None, "error": str(err)}
        store = self.choreographies
        known = [{**e["song"], "key": k, "first": 0 if e["made"] else 1 if e["request"] else 2} for k, e in store.songs.items()]
        known += [{**e["song"], "key": k, "first": 2} for k, e in store.dossiers.index.items() if k not in store.songs]
        there = Songs(sorted(known, key=lambda song: song["first"]))  # of two releases of a song, the one with a choreography is the one that plays
        return {"songs": [{"title": s["title"], "artist": s["artist"], "key": (there.find(s) or {}).get("key")} for s in self._read[2]], "error": None}

    async def ask_for_choreographies(self, now: bool = False) -> dict[str, Any]:
        """Ask for the choreographies of the songs on the playlist that had no attempt yet, within the daily limit.

        This happens after a song and at start-up, at most once a minute, and at once (`now`) when the owner refreshes the list: on 2026-12-31 he had
        added 89 songs, and the list did not name them because no song had ended since. Returns how many were `asked` for, how many are `left` for
        another day, and the `error` that kept the playlist from being read."""
        done: dict[str, Any] = {"asked": 0, "left": 0, "error": None}
        if not self.settings["choreographies"] or self.playlist() is None:
            return done
        if not now and (self._asking.locked() or self.asked_today() >= self.settings["per_day"]
                        or (self._checked is not None and self.time.now() - self._checked < CHECK_GAP_S)):
            return done
        async with self._asking:
            chosen = self.playlist()
            if chosen is None:
                return done
            self._checked = self.time.now()
            try:
                songs = await self._read_playlist(chosen)
            except (MusicAssistantMissing, ValueError) as err:
                _LOGGER.warning("Curtain Studio could not read the playlist for choreographies: %s", err)
                self._failed("playlist", "", f"Can't read the playlist: {err}", NEXT_SONG)
                await self._save()
                return {**done, "error": str(err)}
            if (self.error or {}).get("about") == "playlist":
                self.error = None
                await self._save()
            if self._note_own():
                await self._save()
            # A song that is analysed is asked for by the URIs of its analysis: they name the request, so it finds the analysis.
            analysed = {uri.casefold(): e["song"]["uris"] for e in self.choreographies.dossiers.index.values() for uri in e["song"].get("uris") or []}
            names = [(next((analysed[u.casefold()] for u in s["uris"] if u.casefold() in analysed), None), s) for s in songs]
            # Those that can be designed now come first. Otherwise songs that nobody plays could use up the limit day after day.
            for uris, song in sorted(names, key=lambda pair: pair[0] is None):
                if not self.settings["choreographies"] or self.playlist() != chosen:
                    break
                if self.asked_today() >= self.settings["per_day"]:
                    done["left"] = sum(self._attempted.find(one) is None for one in songs)
                    break
                if self._note(song):
                    done["asked"] += await self._ask({**song, "uris": uris or song["uris"]})
        return done

    async def _ask(self, song: dict[str, Any]) -> bool:
        """One request. The attempt is noted and saved first: a crash after this costs the song its attempt, not the owner a second design."""
        self.asked.append(self.time.utcnow().isoformat())
        await self._save()
        try:
            await self.choreographies.request(song, by=PLAYLIST)
        except ValueError as err:
            self.asked.pop()  # refused before anything was asked for
            name = " – ".join(filter(None, (song.get("artist"), song.get("title"))))
            self._failed("refused", name, str(err), "Curtain Studio skips this song and goes on with the others.")
            await self._save()
            return False
        return True

    # -------------------------------------------------------------------- panel
    def status(self) -> dict[str, Any]:
        """What the panel shows."""
        chosen, now, need = self.playlist(), self.time.utcnow(), self.settings["plays"]
        uri = (chosen or {}).get("uri")
        added = [{"title": s["title"], "artist": s["artist"], "at": s["added"][uri]} for s in self.songs.values() if uri in s["added"]]
        close = []
        for song in self.songs.values():
            count = len(recent(song["plays"], now, self.settings["days"]))
            if uri not in song["added"] and count * 2 >= need:
                close.append({"title": song["title"], "artist": song["artist"], "plays": count})
        return {
            "settings": dict(self.settings),
            "playlist": chosen,
            "added": sorted(added, key=lambda s: s["at"], reverse=True)[:SHOWN],
            "added_count": len(added),
            "close": sorted(close, key=lambda s: s["plays"], reverse=True)[:SHOWN] if self.settings["add"] and chosen else [],
            "started_today": self.choreographies.handed_today(),
            "skip_note": self.collector.note,
            "error": {k: v for k, v in self.error.items() if k != "about"} if self.error else None,
        }
