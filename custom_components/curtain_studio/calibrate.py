"""Guided sync: a click track on the speaker, the owner's taps, and each fixture against the screen.

The click track (clicktrack.py) plays on the Music Assistant player; a ClickSession follows its position
with a media clock. The page flashes on the high click that starts each bar, at the moment it should be
audible (the player's position plus the speaker delay), so the screen, not a fixture with its own unknown
delay, is the reference. Each fixture then flashes on the same clicks, and its own reaction time is set
from the owner's answers to "which lit up first?" (OffsetSearch). One flash every two seconds is slow enough
to tell which came first; a flash on every click was not (owner, 2026-12-12).

Taps on the click track (`tap_delay`): the speaker delay from the owner's taps on the clicks they hear.

Steady taps on a periodic click only give the delay modulo one beat: a speaker 1.2 s late reads as 0.2 s
at 120 BPM. So the click track starts after a few seconds of silence, and the owner taps as soon as the
first click is heard, then keeps tapping, on every click or on the high one that starts each bar.

- Coarse, absolute: the first tap's position minus the first click minus a typical reaction time
  (REACTION_S). Reaction times vary, so this is only good to about a tenth of a second.
- Fine: each steady tap's distance to the click nearest to (tap minus coarse). Their median, after
  dropping taps far from the rest, is the speaker delay: the coarse estimate picks the whole number of
  beats, the steady taps the rest.
- Refused: a first tap that came before the first click could be heard or later than any speaker delays
  (it was missed), steady taps that do not follow the first tap, too few or too scattered taps, and a fine
  estimate more than MAX_DISAGREE_BEATS from the coarse one (then the whole number of beats is unsure).

Taps along with a song (`song_tap_delay`, docs/adr/022): the owner taps the strong beats of the song that plays, and
its bars are known. That gives the delay modulo one bar, about two seconds, which is more than most speakers lag. Of
the delays that fit, the one nearest to the delay in use is taken, or the shortest when none is set.

A position is the player's position when the owner tapped; a click at `b` is heard at `b + delay`.
"""

from __future__ import annotations

import bisect
import math
import statistics
from dataclasses import dataclass, field, replace
from typing import Any

from homeassistant.core import HomeAssistant

from .clicktrack import BEATS_PER_BAR, FILE_NAME, SECONDS, beat_times
from .clock import MediaClock, TimeSource

MIN_TAPS = 6  # the first tap included: 10 seconds of strong beats (the owner tapped those, 2026-12-27, and 8 did not fit in the time)
REACTION_S = 0.2  # typical time from hearing an unexpected click to tapping it
MIN_REACTION_S = 0.08  # a first tap sooner than this after the first click left the player was not a reaction
MAX_DISAGREE_BEATS = 0.2  # the first tap and the steady taps must agree within this share of the time between taps
FIRST_GAP_BEATS = 1.5  # the steady taps start at most this many beats later than the next click they follow
OUTLIER_FLOOR_S = 0.05  # a tap this close to the median is never an outlier
OUTLIER_MADS = 3.0  # beyond this many (scaled) median absolute deviations a tap is dropped
MAX_DROPPED_SHARE = 0.3
MAX_SPREAD_S = 0.08  # taps that vary more than this do not follow the beat
MAX_ERROR_S = 0.025  # the standard error of the delay: few taps must be closer together than many
MAD_TO_SIGMA = 1.4826
EARLY_S = 0.05  # people tap a little before the beat, so a speaker without a delay can read as slightly early
BAR_VARIES = 0.3  # a gap between bars this far from the usual one is a hole in the analysis, not a bar
STARTS_WITHIN_S = 8.0  # a speaker may take this long to play the click track
AGAIN = "Press Play click track again, and tap as soon as you hear the first click."


@dataclass
class TapResult:
    ok: bool
    message: str
    delay_s: float | None = None  # the speaker delay
    coarse_s: float | None = None  # from the first tap alone
    spread_s: float | None = None  # standard deviation of the steady taps that were used
    used: int = 0
    dropped: int = 0
    differences: list[float] = field(default_factory=list)
    more: bool = False  # refused, but further taps may still help
    bar_s: float | None = None  # how long a bar of the song is
    per_bar: int = 1  # how many times a bar the owner tapped


def _nearest(marks: list[float], t: float) -> float:
    i = bisect.bisect_left(marks, t)
    return min((marks[j] for j in (i - 1, i) if 0 <= j < len(marks)), key=lambda m: abs(t - m))


def _too_few(count: int) -> TapResult:
    return TapResult(False, f"{count} of {MIN_TAPS} taps. Keep tapping.", more=True)


def _steady(positions: list[float], marks: list[float], coarse: float, **known: Any) -> TapResult:
    """The delay from steady taps on the marks, given one that is right to less than half the time between marks."""
    differences = [p - _nearest(marks, p - coarse) for p in positions]
    middle = statistics.median(differences)
    mad = statistics.median(abs(d - middle) for d in differences)
    limit = max(OUTLIER_FLOOR_S, OUTLIER_MADS * MAD_TO_SIGMA * mad)
    kept = [d for d in differences if abs(d - middle) <= limit]
    found = {"used": len(kept), "dropped": len(differences) - len(kept), "differences": differences, **known}
    if len(kept) < MIN_TAPS - 1 or found["dropped"] > MAX_DROPPED_SHARE * len(differences):
        return TapResult(False, "Too many taps missed the beat. Keep tapping.", more=True, **found)
    spread = statistics.pstdev(kept)
    found.update(delay_s=statistics.median(kept), spread_s=spread)
    if spread > MAX_SPREAD_S or spread / math.sqrt(len(kept)) > MAX_ERROR_S:
        return TapResult(False, f"Your taps were too uneven (±{spread * 1000:.0f} ms). Keep tapping.", more=True, **found)
    return TapResult(True, "", **found)


def tap_delay(positions: list[float], clicks: list[float], max_delay_s: float) -> TapResult:
    """The speaker delay from the player's position at each tap: the first on the first click, then steady taps."""
    clicks = sorted(clicks)
    if len(clicks) < 2:
        return TapResult(False, "The click track has no clicks to compare the taps with.")
    period = clicks[1] - clicks[0]
    positions = sorted(positions)
    if len(positions) < MIN_TAPS:
        return _too_few(len(positions))
    first, steady = positions[0], positions[1:]
    after = first - clicks[0]
    if after < MIN_REACTION_S:
        return TapResult(False, f"You tapped before the first click could be heard. {AGAIN}")
    coarse = after - REACTION_S
    if coarse > max_delay_s:
        return TapResult(False, f"Your first tap came {after:.1f} s after the first click. Curtain Studio sets delays up to "
                         f"{max_delay_s:.0f} s, so it takes this as a missed first click. {AGAIN}", coarse_s=coarse)
    # On every click, or only on the high one.
    every = BEATS_PER_BAR if round(usual_gap(steady) / period) == BEATS_PER_BAR else 1
    if steady[0] - first > (every + FIRST_GAP_BEATS) * period:
        return TapResult(False, f"Your steady taps started {steady[0] - first:.1f} s after your first tap. Keep tapping right after the first one. {AGAIN}", coarse_s=coarse)
    result = _steady(steady, clicks[::every], coarse, coarse_s=coarse, per_bar=BEATS_PER_BAR // every, bar_s=BEATS_PER_BAR * period)
    if not result.ok:
        return result
    problem = ""
    if abs(result.delay_s - coarse) > MAX_DISAGREE_BEATS * period * every:
        problem = (f"Your first tap and your steady taps differ by {abs(result.delay_s - coarse) * 1000:.0f} ms, "
                   f"so Curtain Studio can't tell how many whole clicks the speaker lags. {AGAIN}")
    elif abs(result.delay_s) > max_delay_s:
        problem = f"Your taps give a speaker delay of {result.delay_s:.1f} s. Curtain Studio can set up to {max_delay_s:.0f} s."
    return replace(result, ok=not problem, message=problem)


def usual_gap(times: list[float]) -> float:
    """The time from one to the next, whatever single ones do."""
    return statistics.median(b - a for a, b in zip(times, times[1:], strict=False))


def song_tap_delay(positions: list[float], bars: list[float], current_s: float, max_delay_s: float) -> TapResult:
    """How much later than its reported position a song is heard, from the position at each tap on its strong beats.

    `bars`: when the song's bars start. `current_s`: the delay in use, 0 when none is set."""
    positions = sorted(p for p in positions if p >= 0)
    if len(positions) < MIN_TAPS:
        return _too_few(len(positions))
    here = [b for b in sorted(bars) if positions[0] - max_delay_s - 10 <= b <= positions[-1] + 10]
    if len(here) < 3:
        return TapResult(False, "The strong beats aren't known in this part of the song. Try another part.")
    bar = usual_gap(here)
    # One tap a bar is asked for. Whoever taps every beat, or every other one, is as welcome, with more delays that fit.
    per_bar = max(1, round(bar / usual_gap(positions)))
    pieces = [(a, b) for a, b in zip(here, here[1:], strict=False) if abs((b - a) / bar - 1) <= BAR_VARIES]
    marks = sorted({a + (b - a) * k / per_bar for a, b in pieces for k in range(per_bar + 1)})
    turns = []  # where between two marks each tap fell, as an angle, so that just before one and just after it are close
    for p in positions:
        for a, b in pieces:
            if a <= p < b:
                turns.append(2 * math.pi * ((p - a) / (b - a) * per_bar))
    if len(turns) < MIN_TAPS - 1:
        return TapResult(False, "The strong beats aren't known in this part of the song. Try another part.")
    turn = math.atan2(sum(map(math.sin, turns)), sum(map(math.cos, turns))) / (2 * math.pi) % 1
    step = bar / per_bar
    low = current_s - step / 2 if current_s < 0 else -EARLY_S
    fits = [d for k in range(-math.ceil(max_delay_s / step) - 1, math.ceil(max_delay_s / step) + 1)
            if low <= (d := (turn + k) * step) <= max_delay_s]
    if not fits:
        return TapResult(False, f"Your taps give a delay above {max_delay_s:.0f} s, more than Curtain Studio can set.")
    chosen = min(fits, key=lambda d: abs(d - current_s)) if current_s else min(fits)
    result = _steady(positions, marks, chosen, per_bar=per_bar, bar_s=bar)
    if result.ok and -EARLY_S * 2 <= result.delay_s < 0 <= current_s:
        return replace(result, delay_s=0.0)
    return result


DEVICE_FIRST = "device_first"
TOGETHER = "together"
SCREEN_FIRST = "screen_first"
ANSWERS = (DEVICE_FIRST, TOGETHER, SCREEN_FIRST)
FIRST_STEP_MS = 160
MIN_STEP_MS = 10
MAX_STEP_MS = 640
DOUBLE_AFTER = 2  # this many moves the same way in a row, and the step doubles (a device far off gets there sooner)


@dataclass
class OffsetSearch:
    """A device's reaction time from the owner's answers to "which lit up first, the device or the screen?".

    Judging how many milliseconds apart two flashes are is too hard, and telling which came first is not, so
    the owner only answers that, like at an eye test. A device that lit up after the screen reacts later than
    set: its commands go out earlier by one step. A device that lit up first: later by one step. A step keeps
    its size while the answers agree and doubles after DOUBLE_AFTER moves the same way; when the answer
    flips, the step halves. "Together" ends the search; so does a flip at the finest step, half a step back
    between the two values that were too early and too late.

    The search starts from the device's saved reaction time each time, so a hand-made 10 ms step in between
    counts.
    """

    step_ms: int = FIRST_STEP_MS
    direction: int = 0  # the last move: +1 sent earlier (the device was late), -1 later
    streak: int = 0
    answers: int = 0
    done: bool = False

    def answer(self, answer: str, offset_ms: int, limit_ms: int) -> int:
        """The new reaction time after one answer, given the saved one."""
        if answer not in ANSWERS:
            raise ValueError(f"unknown answer {answer!r}")
        if self.done:
            raise ValueError("This device is set. Press Flash with the box to check it again.")
        self.answers += 1
        if answer == TOGETHER:
            self.done = True
            return offset_ms
        direction = 1 if answer == SCREEN_FIRST else -1
        if self.direction and direction != self.direction:
            if self.step_ms <= MIN_STEP_MS:
                self.done = True
                return _clamp(offset_ms + direction * MIN_STEP_MS // 2, limit_ms)
            self.step_ms = max(MIN_STEP_MS, self.step_ms // 2)
            self.streak = 1
        else:
            self.streak += 1
            if self.streak > DOUBLE_AFTER:
                self.step_ms = min(MAX_STEP_MS, self.step_ms * 2)
        self.direction = direction
        return _clamp(offset_ms + direction * self.step_ms, limit_ms)


def _clamp(value: int, limit: int) -> int:
    return max(-limit, min(limit, value))


class ClickSession:
    """The click track playing on one media player, followed by a media clock."""

    def __init__(self, hass: HomeAssistant, player: str, time_source: TimeSource) -> None:
        self.player = player
        self.beats = beat_times()
        self.clock = MediaClock(hass, player, time_source)
        self.clock.start()
        self.started = time_source.now()
        self.searches: dict[str, OffsetSearch] = {}  # by fixture: each device's which-came-first questions

    def sounds(self) -> bool:
        """Whether the clicks play now. The session stays after the track has ended or the owner has started a song."""
        if self.clock.time.now() - self.started < STARTS_WITHIN_S:
            return True
        track = self.clock.track
        if not self.clock.active or track is None or track.source:
            return False
        return FILE_NAME.removesuffix(".wav") in f"{track.content_id} {track.title}" or abs((track.duration or 0) - SECONDS) < 2

    def stop(self) -> None:
        self.clock.stop()
