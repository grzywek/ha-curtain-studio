"""Guided sync: a click track on the speaker, the owner's taps, and each fixture against the screen.

The click track (clicktrack.py) plays on the Music Assistant player; a ClickSession follows its position
with a media clock. The page flashes on the high click that starts each bar, at the moment it should be
audible (the player's position plus the speaker delay), so the screen, not a fixture with its own unknown
delay, is the reference. Each fixture then flashes on the same clicks, and its own reaction time is set
from the owner's answers to "which lit up first?" (OffsetSearch). One flash every two seconds is slow enough
to tell which came first; a flash on every click was not (owner, 2026-12-12).

Tap-along: the speaker delay from the owner's taps on the clicks they hear.

Steady taps on a periodic click only give the delay modulo one beat: a speaker 1.2 s late reads as 0.2 s
at 120 BPM. So the click track starts after a few seconds of silence, and the owner taps as soon as the
first click is heard, then keeps tapping on every click.

- Coarse, absolute: the first tap's position minus the first click minus a typical reaction time
  (REACTION_S). Reaction times vary, so this is only good to about a tenth of a second.
- Fine: each steady tap's distance to the click nearest to (tap minus coarse). Their median, after
  dropping taps far from the rest, is the speaker delay: the coarse estimate picks the whole number of
  beats, the steady taps the rest.
- Refused: a first tap that came before the first click could be heard or later than any speaker delays
  (it was missed), steady taps that do not follow the first tap, too few or too scattered taps, and a fine
  estimate more than MAX_DISAGREE_BEATS from the coarse one (then the whole number of beats is unsure).

A position is the player's position when the owner tapped; a click at `b` is heard at `b + delay`.
"""

from __future__ import annotations

import bisect
import statistics
from dataclasses import dataclass, field

from homeassistant.core import HomeAssistant

from .clicktrack import beat_times
from .clock import MediaClock, TimeSource

MIN_TAPS = 8  # the first tap included
REACTION_S = 0.2  # typical time from hearing an unexpected click to tapping it
MIN_REACTION_S = 0.08  # a first tap sooner than this after the first click left the player was not a reaction
MAX_DISAGREE_BEATS = 0.2  # the first tap and the steady taps must agree within this share of a beat
FIRST_GAP_BEATS = 2.5  # the steady taps start within this many beats of the first tap
OUTLIER_FLOOR_S = 0.05  # a tap this close to the median is never an outlier
OUTLIER_MADS = 3.0  # beyond this many (scaled) median absolute deviations a tap is dropped
MAX_DROPPED_SHARE = 0.3
MAX_SPREAD_S = 0.05  # taps that vary more than ±50 ms do not set a delay
MAD_TO_SIGMA = 1.4826
AGAIN = "Press Play click track again. Tap as soon as you hear the first click, then keep tapping."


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


def tap_delay(positions: list[float], clicks: list[float], max_delay_s: float) -> TapResult:
    """The speaker delay from the player's position at each tap: the first on the first click, then steady taps."""
    clicks = sorted(clicks)
    if len(clicks) < 2:
        return TapResult(False, "The click track has no clicks to compare the taps with.")
    period = clicks[1] - clicks[0]
    positions = sorted(positions)
    if len(positions) < MIN_TAPS:
        return TapResult(False, f"Tap at least {MIN_TAPS} times. You tapped {len(positions)}. {AGAIN}")
    first, steady = positions[0], positions[1:]
    after = first - clicks[0]
    if after < MIN_REACTION_S:
        return TapResult(False, f"You tapped before the first click could be heard. {AGAIN}")
    coarse = after - REACTION_S
    if coarse > max_delay_s:
        return TapResult(False, f"Your first tap came {after:.1f} s after the first click. Curtain Studio sets delays up to "
                         f"{max_delay_s:.0f} s, so it takes this as a missed first click. {AGAIN}", coarse_s=coarse)
    if steady[0] - first > FIRST_GAP_BEATS * period:
        return TapResult(False, f"Your steady taps started {steady[0] - first:.1f} s after your first tap. Keep tapping right after the first one. {AGAIN}", coarse_s=coarse)
    differences = []
    for p in steady:
        i = bisect.bisect_left(clicks, p - coarse)
        nearest = min((clicks[j] for j in (i - 1, i) if 0 <= j < len(clicks)), key=lambda b: abs(p - coarse - b))
        differences.append(p - nearest)
    middle = statistics.median(differences)
    mad = statistics.median(abs(d - middle) for d in differences)
    limit = max(OUTLIER_FLOOR_S, OUTLIER_MADS * MAD_TO_SIGMA * mad)
    kept = [d for d in differences if abs(d - middle) <= limit]
    dropped = len(differences) - len(kept)
    if len(kept) < MIN_TAPS - 1 or dropped > MAX_DROPPED_SHARE * len(differences):
        return TapResult(False, f"Too many taps missed the click. {AGAIN}", coarse_s=coarse,
                         used=len(kept), dropped=dropped, differences=differences)
    delay = statistics.median(kept)
    spread = statistics.pstdev(kept)
    common = {"delay_s": delay, "coarse_s": coarse, "spread_s": spread, "used": len(kept), "dropped": dropped,
              "differences": differences}
    if spread > MAX_SPREAD_S:
        return TapResult(False, f"Your taps varied by ±{spread * 1000:.0f} ms. That is too much to rely on. {AGAIN}", **common)
    if abs(delay - coarse) > MAX_DISAGREE_BEATS * period:
        return TapResult(False, f"Your first tap and your steady taps differ by {abs(delay - coarse) * 1000:.0f} ms, "
                         f"so Curtain Studio can't tell how many whole clicks the speaker lags. {AGAIN}", **common)
    if abs(delay) > max_delay_s:
        return TapResult(False, f"Your taps give a speaker delay of {delay:.1f} s. Curtain Studio can set up to {max_delay_s:.0f} s.", **common)
    return TapResult(True, "", **common)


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
        self.searches: dict[str, OffsetSearch] = {}  # by fixture: each device's which-came-first questions

    def stop(self) -> None:
        self.clock.stop()
