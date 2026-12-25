"""The film's clicks and flashes give the delay between sound and light: made-up films with a known delay."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

import sync_from_film as sync  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


def film(path: Path, late_s: float, fps: float, *, player_late: float = 0.4, drift: float = 0.0, noise: float = 0.02) -> Path:
    """A film of a room: a dim picture with a curtain on the right that flashes, sound with noise and an echo."""
    rng = np.random.default_rng(5)
    length = sync.CLICKS[-1] + 3
    wav = path.with_suffix(".wav")
    sync.make(wav)
    raw = np.frombuffer(wav.read_bytes()[44:], "<i2").astype(float) / 32768
    sound = np.zeros(int(length * sync.RATE))
    for shift, gain in ((player_late, 0.5), (player_late + 0.031, 0.12)):
        first = int(shift * sync.RATE)
        part = raw[: len(sound) - first]
        sound[first : first + len(part)] += gain * part
    sound += rng.normal(0, noise, len(sound))
    pcm = path.with_suffix(".pcm")
    pcm.write_bytes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    frames = np.full((int(length * fps), 48, 64), 40.0)
    starts = np.array(sync.CLICKS) * (1 + drift) + player_late + late_s
    for k in range(len(frames)):
        # A picture collects light for as long as it lasts.
        a, b = k / fps, (k + 1) / fps
        lit = sum(max(0.0, min(b, s + 0.13) - max(a, s)) for s in starts) * fps
        frames[k, 8:40, 30:58] += 150 * min(lit, 1.0)
    frames += rng.normal(0, 4, frames.shape)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "64x48", "-r", str(fps), "-i", "-", "-f", "s16le", "-ar", str(sync.RATE),
         "-ac", "1", "-i", str(pcm), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        input=np.clip(frames, 0, 255).astype(np.uint8).tobytes(), check=True,
    )
    return path


@needs_ffmpeg
@pytest.mark.parametrize(("late_ms", "fps"), [(0, 30), (85, 30), (-140, 60), (1730, 30), (-2600, 60)])
def test_the_delay_is_found_to_a_few_milliseconds(tmp_path: Path, late_ms: int, fps: int):
    """Also delays longer than the distance between two clicks, as speakers on a network have them."""
    result = sync.measure(film(tmp_path / "film.mp4", late_ms / 1000, fps, player_late=3.0 if late_ms < -2000 else 0.4))
    assert result.pairs >= 17
    assert result.late_ms == pytest.approx(late_ms, abs=8)
    assert result.sure_ms < 5


@needs_ffmpeg
def test_a_drift_shows(tmp_path: Path):
    result = sync.measure(film(tmp_path / "film.mp4", 0.05, 60, drift=0.002))
    assert result.drift_ms == pytest.approx(120, abs=35)


@needs_ffmpeg
def test_a_film_without_flashes_gives_no_number(tmp_path: Path):
    with pytest.raises(ValueError, match="flash"):
        sync.measure(film(tmp_path / "film.mp4", 60.0, 30))


def test_flashes_at_random_give_no_number():
    rng = np.random.default_rng(1)
    with pytest.raises(ValueError, match="same distance"):
        sync.compare(np.array(sync.CLICKS), np.sort(rng.random(20) * 22))


def test_the_clicks_fit_their_own_times_only():
    """Moved by any other amount, few of them meet: a wrong delay cannot look right."""
    clicks = np.array(sync.CLICKS)
    for shift in np.arange(0.2, 6, 0.01):
        met = (np.abs(clicks[None, :] + shift - clicks[:, None]).min(axis=1) < sync.SAME_S / 2).sum()
        assert met <= 7, shift
