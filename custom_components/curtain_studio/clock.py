"""Time for shows: a replaceable time source and the clocks that say where the song is.

`MediaClock` follows a media player; `PushedClock` is told the position by the app that plays the song
(docs/adr/010). Both run and glide the same way (`SongClock`).

The media clock (docs/adr/001) turns a media player's reported position into a
position that moves smoothly between updates:

- while the player plays, the position is extrapolated from `media_position`
  and `media_position_updated_at`;
- every state update re-anchors it. A difference under GLIDE_LIMIT is glided
  away (the clock runs at most GLIDE_RATE faster or slower until it agrees), so
  a show never stutters on a jittery report. A larger difference is a seek and
  the clock jumps;
- pause and buffering freeze the position; a new track or a player that stops
  ends what the clock follows;
- Music Assistant's players report whole seconds, cut off. A report that says no
  more than the clock already knows is ignored, or the clock would lose up to a
  second at every pause. After a pause, the first report may still have the time
  from before it, and the song would seem to have played on;
- a group can go on saying that it plays while its speakers are paused. The clock
  stops with the speakers, and goes on with the first one that plays;
- a group also says late that a song begins. Its speaker says so as soon as it is
  heard, so a song from a live source begins with the speaker (`ahead`).

All show code reads time through a TimeSource, so the tests can run whole
shows on a virtual clock.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import DOMAIN

GLIDE_LIMIT = 0.080  # seconds; smaller differences are glided, larger ones are seeks
GLIDE_RATE = 0.10  # while gliding, the clock runs at most 10 % fast or slow

RESUMED_S = 2.7  # Home Assistant tells so much later that a song of a live source goes on after a pause
# Paused in the Spotify app, Music Assistant's group said "playing" for up to 120 s more, six times in 40 hours, and the lights went on in silence. Its
# speaker was "paused" at once (2027-01-01). Around a new song, a speaker is paused for up to 0.84 s while the group plays, and that is no pause.
SPEAKERS_REST_S = 1.0
SPEAKER_RESUMED_S = 0.6  # a speaker tells 2.1 s before its group that the song goes on
# Measured with the listener on 2027-01-01: when a speaker says that it plays, it is so far in the song. Its group says so 0.9 s later after a long
# silence, and 2.1 s later when the song was chosen during a pause. Until then, all lights waited while the music could be heard already.
BEGUN_S, BEGUN_IN_PAUSE_S = 0.5, 1.0
SAME_PLACE_S = 1.5  # a place reported after a pause that is as near as this is the one where the song was paused

PLAYING = "playing"
PAUSED_STATES = ("paused", "buffering")


class TimeSource:
    """Monotonic seconds, the wall clock, sleeping and calculations that take time. Shows use only this."""

    def now(self) -> float:
        return time.monotonic()

    def utcnow(self) -> datetime:
        return dt_util.utcnow()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    async def work(self, func: Callable[..., Any], *args: Any) -> Any:
        """Run a calculation in a thread, so it does not hold up Home Assistant."""
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    async def wait(self, events: list[asyncio.Event], timeout: float | None) -> bool:
        """Sleep `timeout` seconds (None = no limit) unless one of `events` is set first.

        Returns True when an event ended the wait."""
        if any(e.is_set() for e in events):
            return True
        if timeout is not None and timeout <= 0:
            await asyncio.sleep(0)
            return any(e.is_set() for e in events)
        waiters = [asyncio.ensure_future(e.wait()) for e in events]
        if timeout is not None:
            waiters.append(asyncio.ensure_future(self.sleep(timeout)))
        try:
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waiters:
                w.cancel()
        return any(e.is_set() for e in events)


REAL_TIME = TimeSource()

LIVE_SOURCE = re.compile(r"^[A-Za-z0-9_.\-]+://audio_source/")  # what Music Assistant 2.11 reports for Spotify Connect and the like
SAME_LENGTH_S = 2.0  # two recordings of a song that differ by more are different ones
# A live source may fade a song into the next one. It then reports only the time until the next one starts. Music Assistant 2.11 fades for at most
# 12 s, and which songs it fades is up to Spotify.
LONGEST_FADE_S = 12.0
_ADDED = re.compile(r"\s+-\s.*$|\s*[(\[][^)\]]*[)\]]")  # "Song - 2011 Remaster", "Song (feat. Somebody)"


def plain(text: str) -> str:
    """Title or artist without what sources write differently: case, spaces, punctuation."""
    return "".join(c for c in text.casefold() if c.isalnum())


_NEXT_ARTIST = re.compile(r"\s+[/&]\s+|[,;]\s+")  # not the bare / of a band's name


def artists(text: str) -> set[str]:
    """Each artist that a source names, as `plain` writes them."""
    return {name for part in _NEXT_ARTIST.split(text) if (name := plain(part))}


_ONLY_A_WORD = {"version", "edit", "mix", "recording", "the", "a", "of", "from"}


def version(title: str) -> set[str]:
    """The words with which a title names its version: {"piano"} for "Song - Piano Version". Empty: it names none."""
    return set(re.findall(r"\w+", title.partition(" - ")[2].casefold())) - _ONLY_A_WORD


def short_title(title: str) -> str:
    """A title without its version and guests, which Music Assistant keeps apart from the title and Spotify does not."""
    return _ADDED.sub("", title).strip() or title


@dataclass(frozen=True)
class Track:
    """What a player says it plays.

    A live source (Spotify Connect, docs/adr/021) has one address for all its songs. It is kept in `source`, and `content_id` stays empty,
    so everything tells such songs apart by title and artist."""

    content_id: str
    title: str
    artist: str
    album: str
    duration: float | None
    source: str = ""

    @classmethod
    def from_state(cls, state: State | None) -> Track | None:
        if state is None:
            return None
        a = state.attributes
        duration = a.get("media_duration")
        try:
            duration = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration = None
        address = str(a.get("media_content_id") or "")
        live = LIVE_SOURCE.match(address) is not None
        return cls(
            "" if live else address,
            str(a.get("media_title") or ""),
            str(a.get("media_artist") or ""),
            str(a.get("media_album_name") or ""),
            duration,
            address if live else "",
        )

    def same_song(self, other: Track | None) -> bool:
        if other is None:
            return False
        if self.content_id and other.content_id:
            return self.content_id == other.content_id
        return (self.title.casefold(), self.artist.casefold()) == (other.title.casefold(), other.artist.casefold())

    def called(self, title: str, artist: str) -> bool:
        """Whether a song goes by this title and artist, however its source writes them. A live source adds the version to the title. One artist in common
        is enough: releases of a song name its guests in another order, or not all of them (2026-12-30)."""
        if not plain(title):
            return False
        if plain(self.title) != plain(title):
            if not self.source or plain(short_title(self.title)) != plain(short_title(title)):
                return False
            mine, theirs = version(self.title), version(title)
            if mine and theirs and not mine & theirs:
                return False  # "Song - Piano Version" and "Song - Summer Rework" are two songs, also when they are equally long (2026-12-29)
        mine, theirs = plain(self.artist), plain(artist)
        return not mine or not theirs or theirs in mine or mine in theirs or bool(artists(self.artist) & artists(artist))

    def lasts(self, seconds: float | None) -> bool:
        """Whether a recording of this length may be the one that plays."""
        if self.duration is None or seconds is None:
            return False
        longer = LONGEST_FADE_S if LIVE_SOURCE.match(self.source) else SAME_LENGTH_S
        return -SAME_LENGTH_S <= seconds - self.duration <= longer

    def has_uri(self, uris: Iterable[str]) -> bool:
        """Whether the player's content id has one of these URIs. It may stand anywhere in it, and may be a part that somebody typed. But an id
        in it is a whole one: ``library://track/4`` is not in ``library://track/42``."""
        content = self.content_id.casefold()
        return any(re.search(re.escape(uri) + ("(?![a-z0-9])" if uri[-1].isalnum() else ""), content) for u in uris if (uri := u.casefold()))

    def describe(self) -> str:
        if self.title and self.artist:
            return f"{self.artist} – {self.title}"
        return self.title or self.content_id or "nothing"


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return dt_util.parse_datetime(value)
    return None


def in_music_assistant(state: State) -> bool:
    """Whether this is one of Music Assistant's players, and not the same speaker in another integration."""
    return state.attributes.get("mass_player_type") is not None


def speakers(hass: HomeAssistant, state: State | None) -> list[State]:
    """The speakers of a group that can be heard. The listener's silent one is none of them: it says "playing" during a pause, too."""
    shows = hass.data.get(DOMAIN, {}).get("shows")
    silent = {one["speaker"] for one in shows.listeners().values()} if shows is not None else set()
    members = (state.attributes.get("group_members") or []) if state is not None else []
    return [found for member in members if member not in silent and (found := hass.states.get(member)) is not None]


def ahead(hass: HomeAssistant, state: State | None) -> State | None:
    """What a group is going to say in a moment: that it plays. One of its speakers plays this song of a live source already. None: nothing of the kind."""
    if state is None or state.state == PLAYING or not in_music_assistant(state):
        return None
    track = Track.from_state(state)
    if not track.source or not track.title:
        return None
    for speaker in speakers(hass, state):
        if speaker.entity_id != state.entity_id and speaker.state == PLAYING and track.same_song(Track.from_state(speaker)):
            place = max((state, speaker), key=_reported_at).attributes
            return State(state.entity_id, PLAYING, {
                **state.attributes, "media_position": place.get("media_position"), "media_position_updated_at": place.get("media_position_updated_at"),
            })
    return None


def player_state(hass: HomeAssistant, player: str) -> State | None:
    """A player's state, and a group's as soon as its speaker plays."""
    state = hass.states.get(player)
    return ahead(hass, state) or state


def _reported_at(state: State) -> float:
    at = _as_datetime(state.attributes.get("media_position_updated_at"))
    return at.timestamp() if at is not None else 0.0


def _cut_off(state: State) -> bool:
    """Whether the player's positions are whole seconds with the rest cut off: Home Assistant does that for Music Assistant's players."""
    return in_music_assistant(state)


def _says_no_more(reported: float, current: float) -> bool:
    return reported == int(reported) and 0 <= current - reported < 1


class SongClock:
    """The position in a song, smooth between the updates that anchor it.

    Listeners get one word for every change:
      "glide"  re-anchored, within GLIDE_LIMIT (nothing to redo)
      "seek"   the position jumped
      "pause"  playback paused or is buffering
      "resume" playback continues
      "track"  another song started
      "gone"   the player stopped, went idle or off, or disappeared
    """

    def __init__(self, time_source: TimeSource = REAL_TIME) -> None:
        self.time = time_source
        self.track: Track | None = None
        self.playing = False
        self.active = False  # the player plays or pauses something
        self.has_position = False
        self._anchor_pos = 0.0
        self._anchor_mono = 0.0
        self._glide_err = 0.0
        self._glide_start = 0.0
        self._glide_len = 0.0
        self.jumped = 0.0  # how far the last jump went, in seconds: ahead or back (docs/adr/030)
        self.paused_at = 0.0  # when (monotonic seconds) the last pause began. The clock may learn of it a second later
        self._listeners: set[Callable[[str], None]] = set()

    # ----------------------------------------------------------------- set-up
    @callback
    def start(self) -> None:
        """Begin to follow the song."""

    @callback
    def stop(self) -> None:
        self._listeners.clear()

    @callback
    def add_listener(self, cb: Callable[[str], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    @callback
    def _tell(self, kind: str | None) -> str | None:
        if kind is not None:
            for cb in list(self._listeners):
                cb(kind)
        return kind

    # ---------------------------------------------------------------- reading
    def position(self, now: float | None = None) -> float:
        """Seconds into the song, as the player reports it, extrapolated to `now`."""
        now = self.time.now() if now is None else now
        pos = self._anchor_pos + (now - self._anchor_mono if self.playing else 0.0)
        if self._glide_err and self._glide_len > 0:
            left = 1.0 - (now - self._glide_start) / self._glide_len
            if left > 0:
                pos += self._glide_err * left
        return pos

    @property
    def zero(self) -> float:
        """When (monotonic seconds) the song was at 0 according to the player's last report, as if it had played on without a pause."""
        return self._anchor_mono - self._anchor_pos

    def mono_at(self, position: float) -> float:
        """When (monotonic seconds) the clock will reach `position`, if it keeps playing.

        The glide in progress counts: it ends at glide_start + glide_len, after which
        the clock runs on the anchor's line again."""
        if not self.playing:
            now = self.time.now()
            return now + (position - self.position(now))
        after_glide = self._anchor_mono + (position - self._anchor_pos)
        glide_end = self._glide_start + self._glide_len
        if not self._glide_err or self._glide_len <= 0 or after_glide >= glide_end:
            return after_glide
        # Inside the glide: position(m) = A + (m - M) + E * (1 - (m - S) / L), solved for m.
        e, s, length = self._glide_err, self._glide_start, self._glide_len
        return (position - self._anchor_pos + self._anchor_mono - e - e * s / length) / (1 - e / length)

    def _anchor_at(self, target: float, now: float, current: float, *, jump: bool) -> bool:
        """Anchor at `target`; returns True when the clock jumped there instead of gliding."""
        diff = target - current
        self._anchor_pos, self._anchor_mono = target, now
        if jump or abs(diff) >= GLIDE_LIMIT:
            self._glide_err = 0.0
            self.jumped = diff
            return True
        # Keep showing `current` and close the gap slowly.
        self._glide_err = -diff
        self._glide_start = now
        self._glide_len = abs(diff) / GLIDE_RATE
        return False


class MediaClock(SongClock):
    """The playback position of one Home Assistant media player."""

    def __init__(self, hass: HomeAssistant, entity_id: str, time_source: TimeSource = REAL_TIME) -> None:
        super().__init__(time_source)
        self.hass = hass
        self.entity_id = entity_id
        self._unsub: CALLBACK_TYPE | None = None
        self._paused_report: datetime | None = None  # when the position was reported that a pause began with
        self._members: list[str] = []  # the players in the group, if this is one
        self._unsub_members: CALLBACK_TYPE | None = None
        self._rest_since: float | None = None  # since when none of the group's speakers plays and one is paused
        self._resting = False  # that is a pause, whatever the group says
        self._rest_task: asyncio.Task | None = None
        self._unsaid = False  # the song began with the speaker, and the group has not said so yet

    @callback
    def start(self) -> None:
        if self._unsub is None:
            self._unsub = async_track_state_change_event(self.hass, [self.entity_id], self._state_event)
        state = self.hass.states.get(self.entity_id)
        self._follow_members(state)
        self.update(state)

    @callback
    def stop(self) -> None:
        for unsub in (self._unsub, self._unsub_members):
            if unsub is not None:
                unsub()
        self._unsub = self._unsub_members = None
        self._members, self._resting = [], False  # nobody is told any more that the song goes on
        self._forget_rest()
        super().stop()

    @callback
    def _state_event(self, event: Event[EventStateChangedData]) -> None:
        self._follow_members(event.data["new_state"])
        self.update(event.data["new_state"])

    # ------------------------------------------------------------ the speakers of a group
    @callback
    def _follow_members(self, state: State | None) -> None:
        if state is None or state.state not in (PLAYING, *PAUSED_STATES):
            self._forget_rest()  # the next song begins without a pause
        members = list(state.attributes.get("group_members") or []) if state is not None else []
        if members == self._members:
            return
        self._members = members
        if self._unsub_members is not None:
            self._unsub_members()
            self._unsub_members = None
        if others := [m for m in members if m != self.entity_id]:
            self._unsub_members = async_track_state_change_event(self.hass, others, self._member_event)
        self._look_at_speakers()

    @callback
    def _member_event(self, _event: Event[EventStateChangedData]) -> None:
        self._look_at_speakers()
        state = self.hass.states.get(self.entity_id)
        if state is not None and state.state != PLAYING and (self.playing or ahead(self.hass, state) is not None):
            self.update(state)  # the speaker is ahead of its group, or it was and has stopped

    @callback
    def _look_at_speakers(self) -> None:
        states = [s.state for s in speakers(self.hass, self.hass.states.get(self.entity_id))]
        if not states or PLAYING in states:
            self._forget_rest()
        elif "paused" in states and self._rest_since is None:
            self._rest_since = self.time.now()
            self._rest_task = self.hass.async_create_background_task(self._rest(), name=f"curtain_studio speakers of {self.entity_id}")

    async def _rest(self) -> None:
        await self.time.sleep(SPEAKERS_REST_S)
        self._resting = True
        if not self.playing or self._rest_since is None:
            return  # the group says so, too
        position = max(0.0, self.position(self._rest_since))
        self._pause(self._rest_since, self.hass.states.get(self.entity_id))
        self._anchor_pos, self._anchor_mono, self._glide_err = position, self.time.now(), 0.0
        self._tell("pause")

    @callback
    def _forget_rest(self) -> None:
        task, self._rest_task, self._rest_since = self._rest_task, None, None
        if task is not None:
            task.cancel()
        if self._resting:
            self._resting = False
            state = self.hass.states.get(self.entity_id)
            if self.active and not self.playing and state is not None and state.state == PLAYING:
                self.update(state, SPEAKER_RESUMED_S)

    def _pause(self, since: float, state: State | None) -> None:
        self.playing, self.paused_at = False, since
        self._paused_report = _as_datetime(state.attributes.get("media_position_updated_at")) if state is not None else None

    # --------------------------------------------------------------- updates
    @callback
    def update(self, state: State | None, late: float = RESUMED_S) -> str | None:
        """Re-anchor from a player state. Returns the change (see SongClock) or None. `late`: how long a live source may have played on after a pause."""
        return self._tell(self._apply(state, late))

    def _apply(self, state: State | None, late: float) -> str | None:
        now = self.time.now()
        current = self.position(now)
        if (early := ahead(self.hass, state)) is not None:
            return self._begin_early(early, now, current, in_pause=state.state in PAUSED_STATES)
        track = Track.from_state(state)
        if state is None or state.state not in (PLAYING, *PAUSED_STATES):
            was_active = self.active
            self.active = self.playing = self._unsaid = False
            self._anchor_pos, self._anchor_mono, self._glide_err = current, now, 0.0
            return "gone" if was_active else None
        if self.track is not None and self.active and not self.track.same_song(track):
            self.track, self._unsaid = track, False
            self._anchor(state, now, current, jump=True)
            self.playing = state.state == PLAYING
            if self.playing and self._resting:
                self._pause(now, state)
            return "track"
        self.track = track
        was_playing, was_active = self.playing, self.active
        self.active = True
        if self._resting and state.state == PLAYING and was_active and not was_playing:
            return None  # the group says that it plays, and its speakers are still paused
        if state.state != PLAYING or self._resting:
            self.playing = False
            reported = self._reported(state, now, playing=False)
            if was_playing or not was_active:
                self.paused_at = now
            self._paused_report = _as_datetime(state.attributes.get("media_position_updated_at"))
            known = reported is None or (was_active and _cut_off(state) and _says_no_more(reported, current))
            self._anchor_pos = current if known else reported
            self._anchor_mono, self._glide_err = now, 0.0
            return "pause" if was_playing or not was_active else None
        self.playing = True
        if not was_playing and was_active and self._is_from_before_the_pause(state):
            on = min(late, now - self.paused_at) if track is not None and track.source else 0.0
            self._anchor_at(current + on, now, current, jump=True)
            return "resume"
        if self._unsaid:  # the group says it at last. Spotify has counted from the moment of "play", up to 3.6 s before the first sound
            self._unsaid, self._paused_report = False, _as_datetime(state.attributes.get("media_position_updated_at"))
        if was_playing and self._is_from_before_the_pause(state):
            return "glide"  # only the volume changed, for example: this position is as old as the pause is long
        jumped = self._anchor(state, now, current, jump=not was_playing)
        if not was_playing:
            return "resume"
        return "seek" if jumped else "glide"

    def _begin_early(self, state: State, now: float, current: float, *, in_pause: bool) -> str | None:
        """The speaker plays, and its group still says something else. The place counts from what is heard, and not from what Spotify reports."""
        track = Track.from_state(state)
        same = self.active and self.track is not None and self.track.same_song(track)
        if same and self.playing:
            return None
        other = self.active and not same
        reported = self._reported(state, now, playing=False)
        if same and (reported is None or abs(reported - current) < SAME_PLACE_S or self._is_from_before_the_pause(state)):
            at = current + min(SPEAKER_RESUMED_S, now - self.paused_at)
        else:
            at = (reported or 0.0) + (BEGUN_IN_PAUSE_S if in_pause else BEGUN_S) + self._usual_delay()
        self.track, self.active, self.playing, self._unsaid = track, True, True, True
        self._anchor_at(at, now, current, jump=True)
        return "track" if other else "resume"

    def _usual_delay(self) -> float:
        """Whoever asks for the place takes off how much later than reported the player is heard. That is not in a place that was heard."""
        shows = self.hass.data.get(DOMAIN, {}).get("shows")
        if shows is None:
            return 0.0
        return shows.player_offset(self.entity_id) if shows.live_delay(self.entity_id) is None else shows.usual_delay(self.entity_id)

    def _reported(self, state: State, now: float, *, playing: bool) -> float | None:
        """The reported position, extrapolated to `now` when playing."""
        pos = state.attributes.get("media_position")
        try:
            pos = float(pos)
        except (TypeError, ValueError):
            self.has_position = False
            return None
        self.has_position = True
        if not playing:
            return pos
        updated = _as_datetime(state.attributes.get("media_position_updated_at"))
        age = (self.time.utcnow() - updated).total_seconds() if updated else 0.0
        return pos + max(0.0, age)

    def _is_from_before_the_pause(self, state: State) -> bool:
        return self._paused_report is not None and _as_datetime(state.attributes.get("media_position_updated_at")) == self._paused_report

    def _anchor(self, state: State, now: float, current: float, *, jump: bool) -> bool:
        """Anchor at the reported position; returns True when the clock jumped."""
        target = self._reported(state, now, playing=True)
        if target is not None and not jump and _cut_off(state):
            said = float(state.attributes["media_position"])
            if said > 0 and _says_no_more(said, current - (target - said)):
                target = current
        if target is None:
            # The player gives no position: keep counting from where we were.
            target = current
        return self._anchor_at(target, now, current, jump=jump)


class PushedClock(SongClock):
    """The position an app that plays the song itself reports (docs/adr/010).

    A report counts from the moment it arrives: on a home network it is a few hundredths of a second old,
    and small differences between reports are glided away like a media player's."""

    def __init__(self, track: Track, time_source: TimeSource = REAL_TIME) -> None:
        super().__init__(time_source)
        self.track = track
        self.has_position = True

    @callback
    def push(self, position: float, playing: bool) -> str | None:
        """The app is at `position` and plays or waits there. Returns the change (see SongClock) or None."""
        now = self.time.now()
        current = self.position(now)
        was_playing, was_active = self.playing, self.active
        if not playing:
            if was_playing:
                self.paused_at = now
            self.playing = False
            self._anchor_pos, self._anchor_mono, self._glide_err = position, now, 0.0
            self.active = True
            return self._tell("pause" if was_playing or not was_active else None)
        jumped = self._anchor_at(position, now, current, jump=not was_playing)
        self.playing = self.active = True
        if not was_playing:
            return self._tell("resume")
        return self._tell("seek" if jumped else "glide")
