"""Guided sync: a click track on the speaker, the owner's taps, and each fixture against the screen.

The click track (clicktrack.py) plays on the Music Assistant player; a ClickSession follows its position
with a media clock. The page flashes on every click at the moment it should be audible (the player's
position plus the speaker delay), so the screen, not a fixture with its own unknown delay, is the
reference. Each fixture's own reaction time is then set against the screen.

Tap-along: the speaker delay from the owner's taps on the clicks (or beats) they hear.

The owner taps on every beat for about 10 s while the calibration show runs. Each tap's moment is turned
into the song position the show assumed was audible then (the player's position minus the current speaker
delay). Its distance to the nearest beat of the show's grid (Music Assistant's MilkDrop beats, or the
fitted grid) is how much later, or earlier, the speaker really plays. The median of those distances,
after dropping taps far from the rest, is the change to the speaker delay.

Limits, said plainly to the owner:
- A tap can only be matched to the nearest beat, so the taps move the delay by at most half a beat. A
  speaker that lags more than that needs the delay set roughly first.
- The taps measure when the speaker plays. The curtain's own Bluetooth delay comes on top; the -10/+10 ms
  buttons with the curtain as the reference fold it into the speaker delay.
"""

from __future__ import annotations

import bisect
import statistics
from dataclasses import dataclass, field

from homeassistant.core import HomeAssistant

from .clicktrack import beat_times
from .clock import MediaClock, TimeSource

MIN_TAPS = 8
OUTLIER_FLOOR_S = 0.05  # a tap this close to the median is never an outlier
OUTLIER_MADS = 3.0  # beyond this many (scaled) median absolute deviations a tap is dropped
MAX_DROPPED_SHARE = 0.3
MAX_SPREAD_S = 0.05  # taps that vary more than ±50 ms do not set a delay
MAX_SHARE_OF_BEAT = 0.4  # a median this close to half a beat may belong to the neighbouring beat
MAD_TO_SIGMA = 1.4826


@dataclass
class TapResult:
    ok: bool
    message: str
    change_s: float | None = None  # add this to the speaker delay
    spread_s: float | None = None  # standard deviation of the taps that were used
    used: int = 0
    dropped: int = 0
    differences: list[float] = field(default_factory=list)


def tap_delay(positions: list[float], beats: list[float], unit: str = "beat") -> TapResult:
    """The change to the speaker delay from tap positions (song seconds the show assumed audible) and beats.

    `unit` names a beat in the messages: "click" for the click track, "beat" for a song.
    """
    beats = sorted(beats)
    if len(beats) < 2:
        return TapResult(False, "The song has no beat grid to compare the taps with.")
    gaps = sorted(b - a for a, b in zip(beats, beats[1:], strict=False))
    period = gaps[len(gaps) // 2]
    differences = []
    for p in positions:
        i = bisect.bisect_left(beats, p)
        near = [beats[j] for j in (i - 1, i) if 0 <= j < len(beats)]
        nearest = min(near, key=lambda b: abs(p - b))
        if abs(p - nearest) <= period / 2 + 1e-9:
            differences.append(p - nearest)
    if len(differences) < MIN_TAPS:
        return TapResult(False, f"Tap at least {MIN_TAPS} times on the {unit}s you hear (got {len(differences)}).", differences=differences)
    middle = statistics.median(differences)
    mad = statistics.median(abs(d - middle) for d in differences)
    limit = max(OUTLIER_FLOOR_S, OUTLIER_MADS * MAD_TO_SIGMA * mad)
    kept = [d for d in differences if abs(d - middle) <= limit]
    dropped = len(differences) - len(kept)
    if len(kept) < MIN_TAPS or dropped > MAX_DROPPED_SHARE * len(differences):
        return TapResult(False, f"Too many taps missed the {unit}. Try again and tap steadily on every {unit}.",
                         used=len(kept), dropped=dropped, differences=differences)
    change = statistics.median(kept)
    spread = statistics.pstdev(kept)
    if spread > MAX_SPREAD_S:
        return TapResult(False, f"The taps varied by ±{spread * 1000:.0f} ms, which is too much to rely on. Try again and tap along with the {unit}s.",
                         change_s=change, spread_s=spread, used=len(kept), dropped=dropped, differences=differences)
    if abs(change) > MAX_SHARE_OF_BEAT * period:
        return TapResult(False, f"The taps fell about halfway between two {unit}s, so they may match the next or previous one. "
                         "Under Advanced, set a rough speaker delay, then tap again.",
                         change_s=change, spread_s=spread, used=len(kept), dropped=dropped, differences=differences)
    return TapResult(True, "", change_s=change, spread_s=spread, used=len(kept), dropped=dropped, differences=differences)


class ClickSession:
    """The click track playing on one media player, followed by a media clock."""

    def __init__(self, hass: HomeAssistant, player: str, time_source: TimeSource) -> None:
        self.player = player
        self.beats = beat_times()
        self.clock = MediaClock(hass, player, time_source)
        self.clock.start()

    def stop(self) -> None:
        self.clock.stop()
