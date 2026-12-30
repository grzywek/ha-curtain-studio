"""Makes the sound of the light test from its score (custom_components/curtain_studio/light_test_score.py).

    uv run --no-project --with numpy tools/light_test/render.py               # writes the two files in custom_components/curtain_studio/sounds
    uv run --no-project --with numpy tools/light_test/render.py --wav a.wav   # also a file to listen to: twice in a row, to hear the seam

A small piano: each note is a sum of decaying partials, a little out of tune as strings are, with the knock of the hammer. Under it a soft drum. What rings
on after the end goes to the beginning, so the piece can begin again without a gap. Everything is calculated, so nobody else's recording is in it.

The second file has the loudness of three bands, 50 times a second: the listener finds with it where in the piece the sound is (place.py). It is calculated
as the listener does it (`_bands` in the worker's choreography/song.py), and goes a little beyond the end, so that a place across the seam is found too.
"""

from __future__ import annotations

import argparse
import importlib.util
import lzma
import wave
from pathlib import Path

import numpy as np

HOME = Path(__file__).resolve().parents[2] / "custom_components" / "curtain_studio"
# The score alone: the integration's package would need Home Assistant.
_spec = importlib.util.spec_from_file_location("score", HOME / "light_test_score.py")
song = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(song)

RATE = 32000  # as in light_test_sound.py, like the filters
FILTERS = [{"id": lzma.FILTER_DELTA, "dist": 2}, {"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME}]
BANDS_SR, BANDS_RATE, BEYOND_S = 16000, 50, 8

RNG = np.random.default_rng(1230)
LENGTH = round(song.LOOP_S * RATE)
TAIL = 4 * RATE


def seconds(long: float) -> np.ndarray:
    return np.arange(int(long * RATE)) / RATE


def low(sound: np.ndarray, cutoff: float) -> np.ndarray:
    """Without what is higher than `cutoff`, softly."""
    spectrum, freqs = np.fft.rfft(sound), np.fft.rfftfreq(len(sound), 1 / RATE)
    return np.fft.irfft(spectrum / np.sqrt(1 + (freqs / cutoff) ** 4), len(sound))


def piano(pitch: int, long: float, force: float) -> np.ndarray:
    first = 440 * 2 ** ((pitch - 69) / 12)
    t = seconds(min(long + 0.5, 4.2))
    stiff, slow = 0.00035 * 2 ** ((pitch - 60) / 14), 2.6 * 2 ** (-(pitch - 57) / 20)
    out = np.zeros_like(t)
    for n in range(1, 26):
        freq = n * first * np.sqrt(1 + stiff * n * n)
        if freq > 0.45 * RATE:
            break
        loud = abs(np.sin(np.pi * n / 7.3)) / n**1.05 * np.exp(-(n - 1) * (0.05 + 0.24 * (1 - force)))
        fades = slow / (1 + 0.32 * (n - 1))
        shape = 0.72 * np.exp(-t / (0.35 * fades)) + 0.28 * np.exp(-t / (1.9 * fades))
        phase = RNG.uniform(0, 2 * np.pi)
        out += loud * shape * (np.sin(2 * np.pi * freq * t + phase) + 0.6 * np.sin(2 * np.pi * freq * 1.0006 * t + phase * 1.7))
    knock = RNG.normal(size=len(t)) * np.exp(-t / 0.006)
    out = out / 1.6 + 0.05 * force * low(knock, 1800)
    out *= np.minimum(1, t / (0.0015 + 0.004 * (1 - force)))
    return out * force**1.4 * np.where(t < long, 1, np.exp(-(t - long) / 0.09)) * 2 ** (-(pitch - 60) / 60)


def kick(force: float) -> np.ndarray:
    t = seconds(0.32)
    way = 2 * np.pi * np.cumsum(46 + 78 * np.exp(-t / 0.028)) / RATE
    return force * np.sin(way) * np.exp(-t / 0.11) * np.minimum(1, t / 0.0015) + 0.12 * force * low(RNG.normal(size=len(t)), 2500) * np.exp(-t / 0.004)


def clap(force: float) -> np.ndarray:
    t = seconds(0.26)
    noise = RNG.normal(size=len(t))
    noise = low(noise, 5200) - low(noise, 900)
    bursts = sum(np.where(t >= at, np.exp(-(t - at) / fade), 0) for at, fade in ((0, 0.004), (0.010, 0.004), (0.020, 0.055)))
    return 0.55 * force * noise * bursts


def hat(force: float) -> np.ndarray:
    t = seconds(0.09)
    noise = RNG.normal(size=len(t))
    return 0.35 * force * (noise - low(noise, 6500)) * np.exp(-t / 0.018)


def room(sound: np.ndarray) -> np.ndarray:
    t = seconds(1.5)
    answer = low(RNG.normal(size=len(t)) * np.exp(-t / 0.33), 3800) * np.minimum(1, t / 0.012)
    size = len(sound) + len(answer)
    wet = np.fft.irfft(np.fft.rfft(sound, size) * np.fft.rfft(answer, size), size)[: len(sound)]
    return sound + 0.15 * wet * np.sqrt(np.mean(sound**2) / max(1e-12, np.mean(wet**2)))


def render() -> np.ndarray:
    keys, drums = np.zeros(LENGTH + TAIL), np.zeros(LENGTH + TAIL)
    shares = {"melody": 1.0, "chord": 0.62, "bass": 0.95, "wave": 0.75, "short": 0.6}

    def put(track: np.ndarray, at: float, sound: np.ndarray) -> None:
        first = round(at * song.BEAT_S * RATE)
        track[first : first + len(sound)] += sound[: len(track) - first]

    for note in song.notes():
        put(keys, note.at, shares[note.voice] * piano(note.pitch, note.long * song.BEAT_S, note.force))
    for hits, make in ((song.kicks(), kick), (song.claps(), clap), (song.hats(), hat)):
        for hit in hits:
            put(drums, hit.at, make(hit.force))
    whole = room(keys / np.abs(keys).max() * 0.85 + 0.1 * drums) + 0.62 * drums
    whole[:TAIL] += whole[LENGTH:]
    whole = np.tanh(1.25 * whole[:LENGTH] / np.quantile(np.abs(whole), 0.9995))
    return np.round(whole / np.abs(whole).max() * 0.89 * 32767).astype("<i2")


def bands(samples: np.ndarray) -> np.ndarray:
    """The loudness of three bands of the loop and of BEYOND_S more."""
    sound = np.concatenate([samples, samples[: BEYOND_S * RATE]]) / 32768
    spectrum = np.fft.rfft(sound)
    half = np.fft.irfft(spectrum[: len(sound) // 4 + 1], len(sound) // 2) / 2  # from 32 to 16 kHz
    step, padded, window = BANDS_SR // BANDS_RATE, np.pad(half, 1024), np.hanning(2048)
    starts = range(0, len(padded) - 2048, step)
    parts = [np.abs(np.fft.rfft(padded[at : at + 2048] * window)) for at in starts]
    levels = np.array([[np.linalg.norm(part[a:b]) for a, b in ((3, 20), (60, 300), (300, 1000))] for part in parts])
    levels = np.clip(levels / np.percentile(levels, 97, axis=0), 0, 1)
    soft = np.hanning(21) / np.hanning(21).sum()
    return np.stack([np.convolve(np.pad(band, 10, mode="edge"), soft, "valid") for band in levels.T], axis=1).astype(np.float32)


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--wav", type=Path)
    given = ask.parse_args()
    samples = render()
    sounds = HOME / "sounds"
    sounds.mkdir(exist_ok=True)
    (sounds / "light-test.pcm.xz").write_bytes(lzma.compress(samples.tobytes(), format=lzma.FORMAT_XZ, filters=FILTERS))
    np.save(sounds / "light-test.bands.npy", bands(samples))
    print(f"{len(samples) / RATE:.3f} s,", *(f"{path.name}: {path.stat().st_size / 1e6:.2f} MB" for path in sorted(sounds.iterdir())))
    if given.wav:
        with wave.open(str(given.wav), "wb") as out:
            out.setnchannels(1), out.setsampwidth(2), out.setframerate(RATE)
            out.writeframes(samples.tobytes() * 2)


if __name__ == "__main__":
    main()
