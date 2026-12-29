"""What the page Sync shows: whether the lights are in step with the sound, what each part of a show follows, and how well the devices are
reached (docs/adr/030).

A show that knows its song's beats follows the player's position and a delay (docs/adr/022, 024). Nothing in that tells whether the delay is
right. A listener does: it says when each beat is heard (docs/adr/023). `Steps` compares the two for every bar. What a listener's beats drive
by themselves, or what is drawn from its sound, is in time by definition.

`SyncWatch` keeps half an hour of these differences, of the pings (network.py) and of how late Home Assistant's own timers run, and a diary of
what can put lights and music out of step. It works while a show plays or somebody looks at the page, and all of it is lost with a restart.
"""

from __future__ import annotations

import asyncio
import bisect
import statistics
from collections import deque
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from . import ma
from .choreography import FPS
from .clock import REAL_TIME, TimeSource
from .const import DOMAIN
from .fixtures import CurtainFixture, LightFixture
from .listening import IN_TIME, LiveBeats
from .network import EVERY_S, Network, Ping, Series, host_of, ping, signal_level, worst_of
from .runner import CurtainWorker, LaneWorker, LightWorker, ShowManager, ShowRunner
from .showmodel import ShowStore

LAG_EVERY_S = 0.25
LAG_WARN_S, LAG_BAD_S = 0.1, 0.3
WATCHED_S = 15.0  # the page asks every second
SPEAKERS_S = 300.0  # how long Music Assistant's answer about its speakers holds
NEXT_TRY_S = 30.0
LATELY_S = 30.0  # the difference is the middle one of the bars in this time
LEAST_BARS = 3
IN_STEP_S, NEAR_S = 0.05, 0.1
UNSTEADY_S = 0.06
DRIFTS, DRIFT_BARS, DRIFTED_S = 0.001, 14, 0.1  # seconds in a second, over so many bars, and together at least so much: the song runs at another speed
ON_LINE_S = 0.03  # the bars of a steady drift are so close to its line
HALF = 0.3  # of a beat: from here on, the next beat may be the one that was meant
MOST_IN_BAR = 7.5  # more beats in a bar than this: the listener counts twice as fast as the song
MOVED_S = 0.02  # the song is somewhere else than before, or its delay has changed: the comparison starts again
JUMPED_S = 0.5  # more than any change of the delay by hand while it plays
EVENTS, SAME_S = 200, 60.0
OFTEN = ("delay", "late", "jump")  # events that come in bursts: one line in the diary stands for all of them
CHART_BINS, CHART_BIN_S = 60, 30.0  # half an hour
STALLS_S = 0.2  # the longest time between two pictures by wire that nobody sees; the beat light takes a slot now and then
DRAWN = ("prelude", "choreography")


class Steps:
    """How far a show's lights are from the beats that are heard: later is more, earlier is less than nothing."""

    def __init__(self) -> None:
        self.run = ""
        self.base = 0.0
        self.last = -1e9
        self.bars: deque[tuple[float, float, float, bool]] = deque(maxlen=60)  # when it was shown, the difference, the beat's length, on a heard bar start
        self.twice = False  # the listener counts faster than the song

    def compare(self, runner: ShowRunner, beats: list[tuple[float, bool]], now: float) -> None:
        """Take the bars that have just passed. `beats`: when the listener heard them, and which start a bar."""
        if not runner.clock.playing or not runner.following or len(beats) < 4:
            return
        base = runner.deadline(0.0, 0.0)
        if runner.id != self.run or abs(base - self.base) > MOVED_S:
            if runner.id != self.run:
                self.last = -1e9
            elif abs(base - self.base) > JUMPED_S:
                self.last = runner.clock.position()  # up to here, the sound was still that of the place before
            self.bars.clear()
            self.run, self.base, self.twice = runner.id, base, False
        times = [at for at, _ in beats]
        pace = statistics.median(b - a for a, b in zip(times, times[1:], strict=False))
        pos, starts = runner.lane_time(0.0), runner.downbeats
        for i in range(bisect.bisect_right(starts, max(self.last, pos - 6.0)), bisect.bisect_right(starts, pos - 0.3)):
            shown = runner.deadline(starts[i], 0.0)
            if not times[0] - pace / 2 <= shown <= times[-1] + pace / 2:
                continue
            self.last = starts[i]
            around = starts[i + 1] - starts[i] if i + 1 < len(starts) else starts[i] - starts[i - 1] if i else 0.0
            self.twice = around / pace > MOST_IN_BAR
            if self.twice:
                continue
            k = min(range(len(times)), key=lambda n: abs(times[n] - shown))
            self.bars.append((shown, shown - times[k], pace, beats[k][1]))

    def drift(self) -> float:
        """How many seconds the lights get later in a second (less than 0: earlier). 0 when they keep their distance or nothing steady can be seen.

        A bar is compared with the beat next to it, so a drift jumps back by a beat whenever it has reached half of one. The jumps are taken out here."""
        bars = list(self.bars)
        if len(bars) < DRIFT_BARS:
            return 0.0
        whole, before = [bars[0][1]], bars[0][1]
        for _, off, beat, _ in bars[1:]:
            whole.append(whole[-1] + (off - before) - beat * round((off - before) / beat))
            before = off
        times = [b[0] for b in bars]
        slope, start = statistics.linear_regression(times, whole)
        steady = statistics.median(abs(w - start - slope * t) for t, w in zip(times, whole, strict=True)) <= ON_LINE_S
        return slope if steady and abs(slope) >= DRIFTS and abs(slope) * (times[-1] - times[0]) >= DRIFTED_S else 0.0

    def result(self, now: float) -> dict[str, Any] | None:
        lately = [b for b in self.bars if b[0] >= now - LATELY_S]
        if len(lately) < LEAST_BARS:
            return None
        off = statistics.median(b[1] for b in lately)
        spread = statistics.median(abs(b[1] - off) for b in lately)
        size, drift = abs(off), self.drift()
        return {
            "drift_ms": round(drift * 60_000),  # in a minute
            "ms": round(off * 1000), "spread_ms": round(spread * 1000), "bars": len(lately), "steady": spread < UNSTEADY_S,
            "level": "bad" if drift else "ok" if size <= IN_STEP_S else "warn" if size <= NEAR_S else "bad",
            "beat_ms": round(statistics.median(b[2] for b in lately) * 1000),
            "unsure": size > HALF * statistics.median(b[2] for b in lately),
            "bar_starts": round(sum(b[3] for b in lately) / len(lately), 2),
        }


def signed_chart(series: Series, now: float) -> list[int | None]:
    """The difference in milliseconds over the last half hour, None where there was nothing to compare."""
    bins: list[list[float]] = [[] for _ in range(CHART_BINS)]
    for t, value in series.values:
        i = CHART_BINS - 1 - int((now - t) / CHART_BIN_S)
        if value is not None and 0 <= i < CHART_BINS:
            bins[i].append(value)
    return [round(statistics.median(b)) if b else None for b in bins]


def words(ms: float, drift_ms: float = 0) -> str:
    """A difference in words."""
    if drift_ms:
        more = f"{abs(drift_ms) / 1000:.1f} s"
        return f"The lights are drifting out of time: every minute they {f'fall another {more} behind' if drift_ms > 0 else f'get another {more} ahead of'} the music."
    if abs(ms) <= IN_STEP_S * 1000:
        return "The lights are in step with the sound."
    return f"The lights are {abs(round(ms))} ms {'late' if ms > 0 else 'early'}."


class SyncWatch:
    """Measures while a show plays, and answers the page."""

    def __init__(self, hass: HomeAssistant, store: ShowStore, manager: ShowManager, ears: LiveBeats, time_source: TimeSource = REAL_TIME,
                 ping_all: Ping | None = None) -> None:
        self.hass, self.store, self.manager, self.ears, self.time = hass, store, manager, ears, time_source
        self.network = Network(ping_all or self._ping)
        self.steps: dict[str, Steps] = {}
        self.history: dict[str, Series] = {}
        self.said: dict[str, tuple[str, str]] = {}  # which show, and the level that the diary mentioned last for it
        self.silent: dict[str, str] = {}  # why a player's listener does not answer
        self.lags = Series()
        self.events: deque[dict[str, Any]] = deque(maxlen=EVENTS)
        self.speakers: dict[str, tuple[float, list[dict[str, Any]], str]] = {}  # when it was asked, the speakers, why there are none
        self.watched: dict[str, float] = {}
        self._task: asyncio.Task | None = None
        self._looking: asyncio.Task | None = None
        self._stopped = False
        manager.watch = self
        ears.heard = self.heard

    async def _ping(self, hosts: list[str]) -> dict[str, float | None]:
        return await self.hass.async_add_executor_job(ping, hosts)

    # ------------------------------------------------------------- while it plays
    def _playing(self) -> list[ShowRunner]:
        return [r for r in self.manager.runners.values() if not r.done and r.trigger != "calibration" and r.clock.playing]

    def _players(self) -> set[str]:
        """The players that a show plays on, and those somebody looks at."""
        now = self.time.now()
        self.watched = {p: at for p, at in self.watched.items() if now - at < WATCHED_S}
        return {r.player for r in self._playing()} | set(self.watched)

    @callback
    def wake(self) -> None:
        if not self._stopped and (self._task is None or self._task.done()):
            self._task = self.hass.async_create_background_task(self._run(), name="curtain_studio sync watch")

    async def shutdown(self) -> None:
        self._stopped = True
        for task in (self._task, self._looking):
            if task is not None:
                task.cancel()

    async def _run(self) -> None:
        look_at, worst = self.time.now(), 0.0
        while self._players():
            began = self.time.now()
            await self.time.sleep(LAG_EVERY_S)
            now = self.time.now()
            worst = max(worst, now - began - LAG_EVERY_S)
            if now < look_at:
                continue
            look_at = now + EVERY_S
            self.lags.add(now, max(0.0, worst))
            worst = 0.0
            self._tick(now)
            if self._looking is None or self._looking.done():
                self._looking = self.hass.async_create_background_task(self._look(), name="curtain_studio pings")

    def _tick(self, now: float) -> None:
        for runner in self._playing():
            found = self.steps[runner.player].result(now) if runner.player in self.steps and self.steps[runner.player].run == runner.id else None
            if found is None:
                continue
            self.history.setdefault(runner.player, Series()).add(now, found["ms"])
            run, before = self.said.get(runner.player, ("", "ok"))
            before = before if run == runner.id else "ok"
            if found["level"] != before and (found["level"] == "bad" or (before == "bad" and found["level"] == "ok")):
                self.said[runner.player] = (runner.id, found["level"])
                self.note(runner.player, "step", words(found["ms"], found["drift_ms"]), found["level"])

    async def _look(self) -> None:
        """Ping every device of the shows and pages that are open."""
        hosts: set[str] = set()
        for player in self._players():
            await self._ask_speakers(player)
            hosts |= {d["host"] for d in self.devices(player) if d["host"]}
        await self.network.look(hosts, self.time.now())

    async def _ask_speakers(self, player: str) -> None:
        now, known = self.time.now(), self.speakers.get(player)
        if not player.startswith("media_player.") or (known is not None and now - known[0] < (SPEAKERS_S if known[1] else NEXT_TRY_S)):
            return
        try:
            self.speakers[player] = (now, await ma.speakers(self.hass, player), "")
        except ma.MusicAssistantMissing as err:
            self.speakers[player] = (now, known[1] if known else [], str(err))

    # --------------------------------------------------------------- what is told
    @callback
    def note(self, player: str, kind: str, text: str, level: str | None = None) -> None:
        """For the diary. The same thing again within a minute, a slider that moves for example, replaces the line before."""
        now = self.time.utcnow()
        last = next((e for e in reversed(self.events) if e["player"] == player), None)
        again = last is not None and last["kind"] == kind and (kind in OFTEN or (last["text"] == text and kind != "marked"))
        if last is not None and again and now - last["at"] < timedelta(seconds=SAME_S):
            last.update(text=text, level=level, at=now, count=last["count"] + 1)
        else:
            self.events.append({"at": now, "player": player, "kind": kind, "text": text, "level": level, "count": 1})
        self.wake()

    @callback
    def heard(self, player: str, beats: list[tuple[float, bool]], error: str) -> None:
        """The listener has answered, or not."""
        if bool(error) != bool(self.silent.get(player)):
            self.note(player, "listener", f"The listener doesn't answer: {error}" if error else "The listener answers again.", "bad" if error else "ok")
        self.silent[player] = error
        for runner in self.manager.running_on(player):
            if runner.trigger != "calibration" and runner.knows_beats:
                self.steps.setdefault(player, Steps()).compare(runner, beats, self.time.now())
        self.wake()

    def mark(self, player: str) -> str:
        """The owner saw something go wrong. What is known now goes into the diary."""
        report = self.report(player)
        step = report["step"]
        said = [step["line"]]
        said += [f"Delay {report['delay_s']:.2f} s."] if report["delay_s"] is not None else []
        said += [f"{d['name']}: {d['ping']['now_ms']:.0f} ms." if d["ping"]["now_ms"] is not None else f"{d['name']}: no answer."
                 for d in report["devices"] if d["ping"] is not None]
        if report["lag"]["worst_ms"] is not None:
            said.append(f"Home Assistant up to {report['lag']['worst_ms']} ms behind.")
        self.note(player, "marked", " ".join(said))
        return " ".join(said)

    # ---------------------------------------------------------------- the devices
    def _fixtures(self, player: str) -> list[CurtainFixture | LightFixture]:
        """What takes part in a player's shows: now, or else the next time."""
        runner = self._runner(player)
        if runner is not None:
            return [w.fixture for w in runner.workers]
        chosen = self.store.auto_settings().get(player)
        return self.manager.resolve_fixtures(chosen.get("fixtures"))[0] if chosen else []

    def _runner(self, player: str) -> ShowRunner | None:
        """The show on a player, or else the one that follows an app's own clock."""
        running = [r for r in self.manager.runners.values() if not r.done and r.trigger != "calibration"]
        return next((r for r in running if r.player == player), None) or next((r for r in running if r.pushed), None)

    def _taken_by(self, player: str) -> str | None:
        """The speaker whose show runs on this player's lights (2026-12-28: the page said that no show was running, and the curtain played one)."""
        mine = {fixture.id for fixture in self._fixtures(player)}
        for runner in self.manager.runners.values():
            if not runner.done and runner.player != player and mine & {w.fixture.id for w in runner.workers}:
                state = self.hass.states.get(runner.player)
                return state.name if state is not None else runner.player
        return None

    def devices(self, player: str) -> list[dict[str, Any]]:
        """Every device between a song and the lights: what it does, and where it is in the network."""
        out: list[dict[str, Any]] = []

        def add(name: str, role: str, host: str | None, entity: str | None = None, note: str = "", dbm: float | None = None) -> None:
            if host is None or all(d["host"] != host for d in out):
                out.append({"name": name, "role": role, "host": host, "note": note, "dbm": self._signal(entity) if dbm is None else dbm})

        runner = self._runner(player)
        if player.startswith("media_player.") and not (runner is not None and runner.pushed):
            if (server := ma.server_address(self.hass, player)) is not None:
                add("Music Assistant", "Plays the music and reports the position in the song", host_of(server))
            _, found, why = self.speakers.get(player, (0.0, [], ""))
            silent = self.ears.players[player].speaker if self.ears.has(player) else None
            for one in found:
                if one["entity"] is None or one["entity"] != silent:
                    add(one["name"], "Speaker", one["host"], one["entity"], "" if one["host"] else "Music Assistant doesn't know this device's address.")
            if not found:
                state = self.hass.states.get(player)
                add(state.name if state is not None else player, "Speaker", None, player, why)
            if self.ears.has(player):
                add("Listener", "Hears the music and finds the beats", host_of(self.ears.players[player].address))
        for fixture in self._fixtures(player):
            if isinstance(fixture, LightFixture):
                add(fixture.name, "Light", self._light_host(fixture.entity_id), fixture.entity_id)
            elif fixture.engine.capabilities["rgb"]:
                link = fixture.engine.link
                add(fixture.name, "Curtain by wire: its board", link.host(), link.entity_id, link.last_error or "")
            else:
                link = fixture.engine.link
                add(fixture.name, "Curtain on Bluetooth", None, note=link.last_error or "", dbm=link.rssi)
        return out

    def _light_host(self, entity_id: str) -> str | None:
        entity = er.async_get(self.hass).async_get(entity_id)
        entry = self.hass.config_entries.async_get_entry(entity.config_entry_id) if entity is not None and entity.config_entry_id else None
        host = entry.data.get("host") if entry is not None else None
        return host_of(str(host)) if host else None

    def _signal(self, entity_id: str | None) -> float | None:
        """How strongly a device receives the Wi-Fi, if it has a sensor for that."""
        registry = er.async_get(self.hass)
        entity = registry.async_get(entity_id) if entity_id else None
        if entity is None or entity.device_id is None or dr.async_get(self.hass).async_get(entity.device_id) is None:
            return None
        for one in er.async_entries_for_device(registry, entity.device_id):
            state = self.hass.states.get(one.entity_id)
            if state is None or state.attributes.get("device_class") != "signal_strength" or state.attributes.get("unit_of_measurement") != "dBm":
                continue
            try:
                return float(state.state)
            except ValueError:
                continue
        return None

    # ---------------------------------------------------------------- the answer
    def report(self, player: str) -> dict[str, Any]:
        """Everything the page shows for a player."""
        now = self.time.now()
        self.watched[player] = now
        self.wake()
        runner = self._runner(player)
        key = runner.player if runner is not None else player
        devices = [
            {**d, "ping": (seen := self.network.of(d["host"], now)), "signal": signal_level(d["dbm"]),
             "level": worst_of(seen["level"] if seen else None, signal_level(d["dbm"]))}
            for d in self.devices(player)
        ]
        lag = self._lag(now)
        step = self._step(player, key, runner, now)
        parts = self._parts(player, runner, step, now)
        track = runner.clock.track if runner is not None else None
        return {
            "song": track.describe() if track is not None else None, "playing": runner is not None and runner.clock.playing,
            "delay_s": round(runner.player_offset, 3) if runner is not None and not runner.pushed else None,
            "step": {**step, "chart": signed_chart(self.history[key], now) if key in self.history else []},
            "parts": parts, "devices": devices, "lag": lag, "ping_error": self.network.error,
            "advice": self._advice(player, runner, step, parts, devices, lag),
            "events": [{**e, "at": e["at"].isoformat()} for e in reversed(self.events) if e["player"] in (player, key)],
        }

    def _lag(self, now: float) -> dict[str, Any]:
        late = [v for v in self.lags.since(now - 300) if v is not None]
        worst = max(late) if late else None
        often = sorted(late)[int(0.95 * (len(late) - 1))] if late else None
        level = None if often is None else "bad" if often > LAG_BAD_S else "warn" if often > LAG_WARN_S else "ok"
        return {
            "worst_ms": None if worst is None else round(worst * 1000), "slow_ms": None if often is None else round(often * 1000), "level": level,
            "chart": [None if v is None or v is False else round(v * 1000) for v in self.lags.chart(now)],
        }

    def _step(self, player: str, key: str, runner: ShowRunner | None, now: float) -> dict[str, Any]:
        """Whether the lights are in step, or why nobody knows."""
        out: dict[str, Any] = {"state": "none", "ms": None, "drift_ms": 0, "level": None, "line": "", "note": ""}
        listener = self.ears.players.get(player) if self.ears.has(player) else None
        if runner is None:
            state = self.hass.states.get(player)
            playing = state is not None and state.state == "playing"
            if playing and (other := self._taken_by(player)) is not None:
                return {**out, "line": f"These lights follow another speaker now: {other}. Choose it above, or switch off its auto shows in the settings."}
            return {**out, "line": "No show is running for this song." if playing else "Nothing is playing."}
        if runner.pushed:
            return {**out, "state": "app", "line": "The singing app reports the position in the song. Nothing here hears its sound, so the lights can't be compared with it."}
        if not runner.clock.playing:
            return {**out, "state": "paused", "line": "The music is paused."}
        if not runner.knows_beats:
            if runner.heard is not None and runner.heard[0]:
                return {**out, "state": "sound", "level": "ok", "line": "The lights follow the beats the listener hears, so the sound itself sets their timing."}
            return {**out, "state": "waiting", "line": runner.listening or runner.no_beats or "This song's beats aren't known, so there is nothing to compare."}
        if listener is None:
            return {**out, "state": "deaf", "line": "Nothing is listening to the music, so the lights can't be compared with it. A listener could do that (Settings → Sync with the music)."}
        if listener.error or listener.state != IN_TIME:
            return {**out, "state": "waiting", "line": listener.line}
        steps = self.steps.get(key)
        found = steps.result(now) if steps is not None and steps.run == runner.id else None
        if found is None:
            line = "The listener is counting twice as fast as this song right now, so there is nothing to compare. This can pass by itself." if steps is not None and steps.twice else (
                "Comparing the lights with the beats the listener hears. This takes a few bars.")
            return {**out, "state": "waiting", "line": line}
        note = []
        if found["drift_ms"]:
            line = words(found["ms"], found["drift_ms"])
            return {**out, **found, "state": "compared", "line": line,
                    "note": "This number is the gap to the nearest beat. The real difference can be larger."}
        if found["unsure"]:
            note.append("That is close to half a beat, so lights that look late may really be early, and the other way round.")
        if not found["steady"]:
            note.append(f"The difference varies by about {found['spread_ms']} ms from bar to bar.")
        if found["bars"] >= 6 and found["bar_starts"] < 0.25:
            note.append("The listener hears the strong beat at a different place in the bar than the song's analysis. If the lights flash on a weak beat, press One beat earlier or One beat later in the settings.")
        return {**out, **found, "state": "compared", "line": words(found["ms"]), "note": " ".join(note)}

    # -------------------------------------------------- what each part follows
    def _parts(self, player: str, runner: ShowRunner | None, step: dict[str, Any], now: float) -> list[dict[str, Any]]:
        parts = []
        if runner is not None:
            parts.append(self._position_part(player, runner))
        if self.ears.has(player) and not (runner is not None and runner.pushed):
            parts.append(self._listener_part(player))
        if runner is not None:
            parts.append(self._beats_part(runner))
            parts += [self._worker_part(runner, w, step, now) for w in runner.workers]
            if runner.beat_light:
                note = runner.beat_note
                parts.append({"name": "Beat light", "follows": "The first beat of each bar", "level": "warn" if note else "ok", "facts": [note] if note else []})
        return parts

    def _position_part(self, player: str, runner: ShowRunner) -> dict[str, Any]:
        """Where the song is, and how much later it is heard."""
        if runner.pushed:
            return {"name": "Singing app", "follows": "Its own player's clock", "level": "ok" if not runner.jumps else "warn", "facts": self._jumps(runner)}
        state = self.hass.states.get(player)
        track, facts, level, guess = runner.clock.track, [], "ok", False
        live = track is not None and bool(track.source)
        delay = f"{runner.player_offset:.2f} s"
        settings = self.store.settings()["players"].get(player, {})
        if live and runner.began is not None:
            facts.append(f"You hear the song {delay} later than reported. The sound of this song showed that.")
        elif live and settings.get("live_delay_ms") is not None:
            facts.append(f"You hear the song {delay} later than reported. You set that.")
        elif live and self.store.delay_is_measured(player):
            facts.append(f"You hear the song {delay} later than reported. That was measured in earlier songs.")
        elif live and self.ears.has(player) and not runner.knows_beats:
            facts.append("This song hasn't been analysed, so the lights follow the beats the listener hears and not this position.")
        elif live:
            facts.append(f"Curtain Studio assumes you hear the song {delay} later than reported. That is the usual delay for Spotify; it hasn't been measured on this speaker.")
            level, guess = "warn", True
        elif settings.get("offset_ms"):
            facts.append(f"You hear the song {delay} later than reported. You set that.")
        else:
            facts.append("No delay is set for this speaker, so Curtain Studio assumes you hear the song at once.")
            level, guess = "warn", True
        if live and player in self.manager.unlike:
            facts.append("The sound doesn't match the analysis of this song, so its place in the song can't be found. It may be another version of it.")
            level = "warn"
        facts += self._jumps(runner)
        if runner.jumps > 2:
            level = "bad"
        elif runner.jumps:
            level = "warn"
        if not runner.clock.has_position:
            facts, level = ["The player doesn't report its position in the song. The lights keep their own time from the start."], "bad"
        name = state.name if state is not None else player
        return {"name": name, "follows": "The Spotify app's position" if live else "The player's position", "level": level, "facts": facts,
                "guess": guess}

    @staticmethod
    def _jumps(runner: ShowRunner) -> list[str]:
        if not runner.jumps:
            return []
        return [f"The position has jumped {runner.jumps} time{'' if runner.jumps == 1 else 's'} in this song, last by {abs(runner.last_jump):.2f} s."]

    def _listener_part(self, player: str) -> dict[str, Any]:
        one = self.ears.players[player]
        facts = [one.join_error] if one.join_error else []
        facts.append(one.line)
        level = "bad" if one.error or one.join_error else "ok" if one.state == IN_TIME else "warn" if one.state else None
        if one.clocks and not one.error:
            took = statistics.median(t for t, _ in one.clocks)
            ahead = [a for t, a in one.clocks if t <= 2 * took + 0.01]
            facts.append(f"It answers in {took * 1000:.0f} ms. Its clock is known to within {max(1, round(min(t for t, _ in one.clocks) * 500))} ms.")
            if max(ahead) - min(ahead) > IN_STEP_S:
                facts.append(f"Its clock shifted by {(max(ahead) - min(ahead)) * 1000:.0f} ms against Home Assistant's.")
                level = worst_of(level, "warn")
        return {"name": "Listener", "follows": "The sound itself", "level": level, "facts": facts}

    def _beats_part(self, runner: ShowRunner) -> dict[str, Any]:
        if runner.knows_beats:
            count = len(runner.downbeats)
            return {"name": "Beats", "follows": "The song's analysis", "level": "ok", "facts": [f"{count} bars are known. They follow the song's position."]}
        if runner.heard is not None and runner.heard[0]:
            return {"name": "Beats", "follows": "The listener", "level": "ok", "facts": ["This song hasn't been analysed, so the listener finds the beats while it plays."]}
        why = runner.listening or runner.no_beats or ("The singing app hasn't sent any." if runner.pushed else "Nobody has looked for them.")
        return {"name": "Beats", "follows": "Nothing yet", "level": "warn", "facts": [why]}

    def _worker_part(self, runner: ShowRunner, worker: LaneWorker, step: dict[str, Any], now: float) -> dict[str, Any]:
        facts, level = [], "ok"
        late = [e for e in runner.late if e["fixture"] == worker.fixture.id]
        if late:
            facts.append(f"{len(late)} change{'' if len(late) == 1 else 's'} came late in this song, the last by {late[-1]['late_s']:.2f} s.")
            level = "warn"
        if worker.fixture.offset:
            facts.append(f"Its changes are sent {worker.fixture.offset * 1000:.0f} ms early, as set for this device.")
        if worker.finished:
            return {"name": worker.fixture.name, "follows": "Nothing: it left the show", "level": "bad", "facts": [*facts, "The reason is under What happened."]}
        if isinstance(worker, LightWorker):
            if worker.answers:
                facts.append(f"It answers commands in {statistics.median(worker.answers) * 1000:.0f} ms.")
            return {"name": worker.fixture.name, "follows": "The show's plan, at the song's position", "level": level, "facts": facts}
        return self._curtain_part(runner, worker, step, facts, level, now)

    def _curtain_part(self, runner: ShowRunner, worker: CurtainWorker, step: dict[str, Any], facts: list[str], level: str, now: float) -> dict[str, Any]:
        look, live = worker.look_type(), runner.live
        engine = worker.engine
        drawn_now = look == "prelude" and worker.by_wire and live is not None and live.came and live.ended is None
        if drawn_now:
            follows = "The sound itself: the listener draws its pictures"
            ready = live.pictures[-1][0] - now if live.pictures else 0.0
            facts.append(f"The pictures arrive {ready:.1f} s before they are due, which is early enough." if ready > 0 else "The pictures arrive too late.")
            level = worst_of(level, "ok" if ready > 0.1 else "bad")
        elif look == "choreography":
            follows = "The song's position: its pictures were drawn in advance"
            if step["state"] == "compared":
                level = worst_of(level, step["level"])
        elif look == "prelude":
            follows = "The song's position and its beats" if runner.knows_beats or runner.heard is not None else "The song's position"
        elif look == "ground":
            follows = "Nothing: its colours flow freely"
        else:
            follows = "The show's plan, at the song's position"
        if worker.by_wire and engine.link.plays_itself and worker.ahead is not None:
            level = worst_of(level, self._board_facts(worker, facts))
        elif worker.by_wire:
            pace = engine.link.pace() if look in DRAWN else None
            if pace is not None:
                often, gap = pace
                facts.append(f"{often:.0f} pictures a second, at most {gap * 1000:.0f} ms apart. The board needs {engine.ahead * 1000:.0f} ms for each, so they are sent that much earlier.")
                if gap > STALLS_S:
                    level = worst_of(level, "warn")
            if look == "choreography" and engine.board_plays and engine.link.player.can is False:
                facts.append("The board gets each picture when it's due. With its newest firmware, it would get them in advance, and a busy network couldn't hold them up.")
            if engine.link.last_error:
                facts.append(engine.link.last_error)
                level = "bad"
        else:
            took = engine.status.get("last_upload_s")
            facts.append(f"The last picture took {took:.1f} s over Bluetooth." if took else "Over Bluetooth, a picture takes a second or more.")
        return {"name": worker.fixture.name, "follows": follows, "level": level, "facts": facts}

    @staticmethod
    def _board_facts(worker: CurtainWorker, facts: list[str]) -> str:
        """What a board says that shows the pictures by its own clock (docs/adr/032)."""
        state, held = worker.engine.link.player.state, worker.ahead.stored_s
        facts.append("The curtain's board gets the pictures in advance and shows them by its own clock, so a busy network or Home Assistant can't hold them up.")
        if state is None:
            facts.append("The board can't be reached right now, but it keeps showing the pictures it already has.")
            return "warn"
        often, missed = worker.engine.status.get("fps"), state.missed - worker.ahead_missed
        facts.append(f"The board has the next {max(0.0, held):.0f} s of the song" + (f" and shows {often:.0f} pictures a second." if often else "."))
        if missed > 0:
            facts.append(f"{missed} picture{' was' if missed == 1 else 's were'} left out since the board took over.")
        return "warn" if missed > FPS else "ok"

    def _why_it_drifts(self, runner: ShowRunner | None) -> str:
        choreography = runner is not None and any(
            isinstance(w, CurtainWorker) and w.shown is not None and w.cues[w.shown]["look"].get("type") == "choreography" for w in runner.workers)
        store, track = self.hass.data[DOMAIN].get("choreographies"), runner.clock.track if runner is not None else None
        if choreography and store is not None and track is not None and not store.is_analysed(track):
            return ("This choreography was made from a recording of the song that runs at a different speed. Play the song once from start to end, so Curtain "
                    "Studio can analyse it and adjust the choreography.")
        return "This song plays at a different speed from the recording the show was made from, so a delay can't fix the timing."

    # -------------------------------------------------------------- where to start
    def _advice(self, player: str, runner: ShowRunner | None, step: dict[str, Any], parts: list[dict[str, Any]], devices: list[dict[str, Any]],
                lag: dict[str, Any]) -> list[dict[str, Any]]:
        """What to look at first, the most likely cause on top. `do`: what the page can open for it."""
        out: list[dict[str, Any]] = []

        def say(level: str, text: str, do: str | None = None) -> None:
            out.append({"level": level, "text": text, "do": do})

        listener = self.ears.players.get(player) if self.ears.has(player) else None
        if listener is not None and runner is not None and not runner.pushed and (listener.error or listener.join_error):
            say("bad", listener.join_error or f"{listener.line}. Check that its computer is running. Without the listener, new songs have no beats.", "listener")
        for d in devices:
            seen = d["ping"]
            if seen is not None and seen["gone"]:
                say("bad", f"{d['name']} doesn't answer. Check that it has power and is connected to the network.")
            elif seen is not None and seen["level"] in ("bad", "warn"):
                lost = f"{seen['lost_count']} of {seen['count']} pings were lost" if seen["lost_count"] else f"some answers take {seen['slow_ms']:.0f} ms"
                weak = f" Its Wi-Fi signal is weak ({d['dbm']:.0f} dBm)." if d["signal"] in ("bad", "warn") else ""
                say(seen["level"], f"The connection to {d['name']} is unsteady: {lost}.{weak}")
            elif d["signal"] in ("bad", "warn"):
                say(d["signal"], f"{d['name']} has a weak signal ({d['dbm']:.0f} dBm). If you can, move it closer to a Wi-Fi access point or its Bluetooth adapter.")
        if step["state"] == "compared" and step["drift_ms"]:
            say("bad", f"{step['line']} {self._why_it_drifts(runner)}")
        elif step["state"] == "compared" and step["level"] != "ok":
            guess = any(part.get("guess") for part in parts)
            why = " The delay is only assumed, so start there." if guess else " The delay may be wrong for this song."
            say(step["level"], f"{step['line']}{why} Tap along with the song or move the slider.", "tap")
        if runner is not None and runner.jumps > 2:
            say("bad", "The player's position keeps jumping, and the lights jump with it. Check the player and its connection.")
        if lag["level"] in ("bad", "warn"):
            say(lag["level"], f"Home Assistant is busy: its timers run up to {lag['worst_ms']} ms late, so pictures are sent late too. Check what else is running on its computer.")
        order = {"bad": 0, "warn": 1}
        return sorted(out, key=lambda a: order[a["level"]])

