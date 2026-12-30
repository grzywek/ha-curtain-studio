"""Makes the sound of the light test from its score (custom_components/curtain_studio/light_test_score.py).

    uv run --no-project --with numpy tools/light_test/render.py               # writes the files in custom_components/curtain_studio/sounds
    uv run --no-project --with numpy tools/light_test/render.py --wav a.wav   # also a file to listen to: twice in a row, to hear the seam

It needs a Mac with Logic Pro, its Studio Piano (Logic Pro → Sound Library) and ffmpeg. The piano is Logic's sampled grand: every key, struck with five
different forces. Logic's licence allows its sounds in music of one's own, which may be published, but no handing on of the single sounds: they stay out
of the repository. Pad, bass, drums, hall and echo are calculated. The first version calculated the piano too, and it sounded cheap to the owner (2026-12-30).

What rings on after the end goes to the beginning, so the piece can begin again without a gap. For the same reason the MP3 is cut out of three rounds in a
row: the loop is a whole number of its frames long, and none of them needs data of the one before. So the file can be repeated by writing it out again.

`light-test.bands.npy` has the loudness of three bands, 50 times a second: the listener finds with it where in the piece the sound is (place.py). It is
calculated as the listener does it (`_bands` in the worker's choreography/song.py), and goes a little beyond the end, so that a place across the seam is
found too. `light-test.score` says which score the sound was made from, for tests/test_light_test.py.
"""

from __future__ import annotations

import argparse
import importlib.util
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
HOME = HERE.parents[1] / "custom_components" / "curtain_studio"
# The score alone: the integration's package would need Home Assistant.
_spec = importlib.util.spec_from_file_location("score", HOME / "light_test_score.py")
song = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(song)

LOGIC = Path("/Library/Application Support/Logic")
INSTRUMENT = LOGIC / "Sampler Instruments/z_Internal/Studio Piano/Studio Grand Piano (One Mic).exs"
RECORDINGS = LOGIC / "EXS Factory Samples/Studio Piano/Studio Grand Piano"
STRUCK = "Sustain_BK"  # the instrument's group with the struck keys

RATE, BEAT_S = 44100, song.BEAT_S
FRAME, KBPS = 1152, 256  # samples in a frame of an MP3
CODEC_LATE = 1105  # samples by which encoder and decoder delay the sound together
LENGTH = round(song.LOOP_S * RATE)
TAIL = 8 * RATE
BANDS_SR, BANDS_RATE, BEYOND_S = 16000, 50, 8
FORCES = ((0, 23), (24, 53), (54, 85), (86, 115), (116, 127))  # the piano's layers

RNG = np.random.default_rng(1230)


# ------------------------------------------------------------------ helpers: a sound has two rows, left and right
def seconds(long: float) -> np.ndarray:
    return np.arange(int(long * RATE)) / RATE


def filtered(sound: np.ndarray, gain) -> np.ndarray:
    """`gain`: how much of each frequency stays."""
    freqs = np.fft.rfftfreq(sound.shape[-1], 1 / RATE)
    return np.fft.irfft(np.fft.rfft(sound) * gain(freqs), sound.shape[-1])


def low(sound: np.ndarray, cutoff: float, steep: int = 2) -> np.ndarray:
    return filtered(sound, lambda f: 1 / np.sqrt(1 + (f / cutoff) ** (2 * steep)))


def high(sound: np.ndarray, cutoff: float) -> np.ndarray:
    return sound - low(sound, cutoff)


def brighter(sound: np.ndarray, above: float, decibels: float) -> np.ndarray:
    more = 10 ** (decibels / 20) - 1
    return filtered(sound, lambda f: 1 + more * (f / above) ** 2 / (1 + (f / above) ** 2))


def thinner(sound: np.ndarray, around: float, decibels: float) -> np.ndarray:
    less = 10 ** (decibels / 20) - 1
    return filtered(sound, lambda f: 1 + less * np.exp(-((np.log2(np.maximum(f, 1) / around) / 0.9) ** 2)))


def even(sound: np.ndarray) -> np.ndarray:
    return sound / np.sqrt(np.mean(sound**2))


def bars(first: float, last: float) -> slice:
    return slice(round(first * 4 * BEAT_S * RATE), round(last * 4 * BEAT_S * RATE))


class Track:
    def __init__(self) -> None:
        self.sound = np.zeros((2, LENGTH + TAIL))

    def put(self, at: float, sound: np.ndarray, loud: float = 1.0) -> None:
        first = max(0, round(at * RATE))
        part = sound[:, : self.sound.shape[1] - first]
        self.sound[:, first : first + part.shape[1]] += loud * part

    def loop(self) -> np.ndarray:
        """What rings on after the end is heard at the beginning."""
        out = self.sound[:, :LENGTH].copy()
        out[:, :TAIL] += self.sound[:, LENGTH:]
        return out


# ------------------------------------------------------------------ the piano
def strings() -> dict[tuple[int, int], tuple[str, int, int]]:
    """Which part of which recording belongs to a key and a layer. Read from Logic's instrument: blocks with a head of 84 bytes."""
    data, at, zones, groups, files = INSTRUMENT.read_bytes(), 0, [], [], []
    while at + 84 <= len(data):
        kind, size = struct.unpack_from("<II", data, at)
        name, body = data[at + 20 : at + 84].split(b"\0")[0].decode("latin1"), data[at + 84 : at + 84 + size]
        if (kind := kind >> 24 & 15) == 1:
            zones.append((body[1], body[9], *struct.unpack_from("<II", body, 12), *struct.unpack_from("<iI", body, 88)))
        elif kind in (2, 3):
            (groups if kind == 2 else files).append(name)
        at += 84 + size
    lowest = [first for first, _ in FORCES]
    return {(key, lowest.index(force)): (files[file], first, last) for key, force, first, last, group, file in zones if groups[group] == STRUCK}


def velocity(note) -> int:
    return int(np.clip(18 + 96 * note.force**1.15, 20, 118))


def layer(velocity: int) -> int:
    return next(k for k, (first, last) in enumerate(FORCES) if first <= velocity <= last)


def recordings(notes: list) -> dict[tuple[int, int], np.ndarray]:
    known, found = strings(), {}
    with tempfile.TemporaryDirectory() as folder:
        by_file: dict[str, list[str]] = {}
        for key in {(note.pitch, layer(velocity(note))) for note in notes}:
            file, first, last = known[key]
            by_file.setdefault(file, []).append(f"{first} {min(last - first, 6 * RATE)} {key[0]}-{key[1]}")
        for file, lines in by_file.items():
            subprocess.run(["swift", HERE / "pieces.swift", RECORDINGS / file, folder], input="\n".join(lines) + "\n", text=True, check=True)
        for path in Path(folder).iterdir():
            pitch, force = map(int, path.stem.split("-"))
            found[pitch, force] = np.fromfile(path, np.float32).reshape(2, -1).astype(float)
    return found


def piano(notes: list) -> tuple[np.ndarray, np.ndarray]:
    """The left hand with the chords, and the melody."""
    left, right, struck = Track(), Track(), recordings(notes)
    shares = {"melody": 1.0, "chord": 0.8, "bass": 0.9, "wave": 0.72, "short": 0.62}
    for note in notes:
        # Nobody strikes twice with the same force, and no hand is exactly on time. The melody and what a lamp has to be in time with nearly are.
        force, key = velocity(note) * (1 + RNG.normal(0, 0.04)), (note.pitch, layer(velocity(note)))
        loud = 10 ** ((force - sum(FORCES[key[1]]) / 2) / 54)
        hold, fade = note.long * BEAT_S + (0 if note.voice == "short" else 0.05), {"short": 0.09, "wave": 0.5}.get(note.voice, 0.32)
        sound = struck[key][:, : int((hold + 5 * fade) * RATE)]
        t = np.arange(sound.shape[1]) / RATE
        late = RNG.uniform(0, 0.004) + (0 if note.voice in ("melody", "short", "bass") else abs(RNG.normal(0, 0.006)))
        (right if note.voice in ("melody", "wave") else left).put(
            note.at * BEAT_S + late, sound * np.where(t < hold, 1, np.exp(-(t - hold) / fade)), shares[note.voice] * loud,
        )
    left, right = left.loop(), right.loop()
    size = np.sqrt(np.mean((left + right) ** 2))
    return left / size, right / size


# ------------------------------------------------------------------ what lies under it
def harmony(bar: int) -> tuple[int, ...]:
    if bar < song.INTRO:
        return song.INTRO_HANDS[bar]
    if bar < song.TOGETHER:
        chord, bass = song.TURNS[(bar - song.INTRO) // 2]
        return (*bass, *(pitch - 12 for pitch in chord[:3]))
    return song.HANDS[bar - song.TOGETHER]


def hertz(pitch: int) -> float:
    return 440 * 2 ** ((pitch - 69) / 12)


def pad_and_bass() -> tuple[np.ndarray, np.ndarray]:
    pad, bass, long = Track(), Track(), 4 * BEAT_S
    t = seconds(long + 1.4)
    for bar in range(song.BARS):
        chord = sorted(set(harmony(bar)[1:5]))
        sound = np.zeros((2, len(t)))
        for pitch, share in [*((pitch, 1.0) for pitch in chord), (chord[-1] + 12, 0.5)]:
            for side in (0, 1):
                for cents in (-7, 1, 8):
                    freq, phase = hertz(pitch) * 2 ** ((cents + (2 if side else -2)) / 1200), RNG.uniform(0, 2 * np.pi)
                    sound[side] += share * sum(np.sin(2 * np.pi * k * freq * t + phase * k) / k for k in range(1, 1 + int(min(18, 5000 / freq))))
        swells = np.minimum(1, t / 0.55) * np.where(t < long, 1, np.exp(-(t - long) / 0.4))
        level = next(level for end, level in ((song.INTRO, 0.3), (song.A, 0.24), (song.B, 0.42), (song.C, 0.62), (song.D, 1.0), (song.BARS, 0.55)) if bar < end)
        pad.put(bar * long, low(sound, 700 if bar < song.B else 1100 if bar < song.C else 1900, 1) * swells, level)
        if bar >= song.A:
            freq = hertz(harmony(bar)[0])
            freq = freq / 2 if freq > 70 else freq
            tone = (np.sin(2 * np.pi * freq * t) + 0.22 * np.sin(4 * np.pi * freq * t)) * np.minimum(1, t / 0.02) * np.where(t < long - 0.03, 1, np.exp(-(t - long + 0.03) / 0.03))
            bass.put(bar * long, np.stack([tone, tone]), 1.0 if song.B <= bar < song.D else 0.6)
    pad, bass = pad.loop(), bass.loop()
    return even(pad), bass / np.sqrt(np.mean(bass[:, bars(song.B, song.D)] ** 2))


# ------------------------------------------------------------------ the drums
def kick(force: float) -> np.ndarray:
    t = seconds(0.42)
    way = 2 * np.pi * np.cumsum(47 + 95 * np.exp(-t / 0.022) + 220 * np.exp(-t / 0.004)) / RATE
    sound = np.tanh(1.6 * np.sin(way) * np.exp(-t / 0.15)) * np.minimum(1, t / 0.0008) + 0.25 * low(RNG.normal(size=len(t)), 4200) * np.exp(-t / 0.0035)
    return force * np.stack([sound, sound]) * np.where(t > 0.3, np.exp(-(t - 0.3) / 0.03), 1)


def clap(force: float) -> np.ndarray:
    t, out = seconds(0.5), []
    for side in (0, 1):
        hands = ((0, 0.003, 0.7), (0.009 + 0.001 * side, 0.003, 0.7), (0.019, 0.004, 0.8), (0.028, 0.075, 1))
        out.append(high(low(RNG.normal(size=len(t)), 7500), 1000) * sum(np.where(t >= at, np.exp(-(t - at) / fade), 0) * share for at, fade, share in hands))
    return force * np.stack(out)


def shaker(force: float) -> np.ndarray:
    t = seconds(0.16)
    noise = RNG.normal(size=(2, len(t)))
    return force * high(low(0.75 * noise[:1] + 0.35 * noise, 11000), 5200) * np.minimum(1, t / 0.008) * np.exp(-t / 0.045)


def drums() -> list[np.ndarray]:
    out = []
    for hits, make in ((song.kicks(), kick), (song.claps(), clap), (song.hats(), shaker)):
        track = Track()
        for hit in hits:
            track.put(hit.at * BEAT_S, make(hit.force))
        out.append(track.loop())
    return out


# ------------------------------------------------------------------ the room and the whole
def hall(sound: np.ndarray, _made: list[np.ndarray] = []) -> np.ndarray:  # noqa: B006 - one hall for all
    """The answer of a large room, calculated in a circle so that the loop has no seam."""
    if not _made:
        t = seconds(3.2)
        answer = np.zeros((2, LENGTH))
        for lowest, highest, fade in ((0, 400, 0.62), (400, 2500, 0.55), (2500, 7000, 0.28)):
            noise = low(RNG.normal(size=(2, len(t))), highest)
            answer[:, 794 : 794 + len(t)] += (high(noise, lowest) if lowest else noise) * np.exp(-t / fade) * np.minimum(1, t / 0.02)
        _made.append(np.fft.rfft(answer / np.sqrt((answer**2).sum(axis=1, keepdims=True))))
    return np.fft.irfft(np.fft.rfft(sound) * _made[0], LENGTH)


def echo(sound: np.ndarray) -> np.ndarray:
    """Dotted eighths, from side to side."""
    out, soft, step = np.zeros_like(sound), low(sound.mean(axis=0), 2600), round(0.75 * BEAT_S * RATE)
    for k in range(1, 5):
        out[k % 2] += np.roll(soft, k * step) * 0.42**k
    return out


def gives_way() -> np.ndarray:
    """How loud pad, bass and left hand are around each kick."""
    out, t = np.ones(LENGTH), seconds(0.42)
    for hit in song.kicks():
        first = int(hit.at * BEAT_S * RATE)
        dip = 1 - 0.75 * hit.force * np.minimum(1, t / 0.004) * np.exp(-np.maximum(0, t - 0.02) / 0.13)
        part = out[first : first + len(dip)]
        part[:] = np.minimum(part, dip[: len(part)])
    return out


def ceiling(sound: np.ndarray, top: float) -> np.ndarray:
    """No sample above `top`: it gets quieter 3 ms before one would be."""
    wide, need = int(0.003 * RATE), np.minimum(1, top / np.maximum(1e-9, np.abs(sound).max(axis=0)))
    least = np.lib.stride_tricks.sliding_window_view(np.pad(need, wide, mode="wrap"), 2 * wide + 1).min(axis=1)
    return sound * np.convolve(np.pad(least, wide, mode="wrap"), (soft := np.hanning(2 * wide + 1)) / soft.sum(), "valid")


def render() -> np.ndarray:
    (left, right), (pad, bass), (kicks, claps, hats), way = piano(song.notes()), pad_and_bass(), drums(), gives_way()
    keys = brighter(thinner(left * (0.6 + 0.4 * way) * 0.85 + right * 1.15, 330, -3.5), 2200, 7)
    whole = 0.115 * keys + 0.115 * hall(0.24 * high(keys, 200) + 0.05 * high(pad, 250)) + 0.0345 * echo(brighter(right, 2200, 5))
    whole += 0.030 * way * high(thinner(pad, 300, -3), 140) + 0.050 * way * bass + 0.30 * kicks + 0.17 * claps + 0.09 * hall(claps) + 0.20 * hats
    whole = high(whole, 27)
    loud = np.sqrt(np.maximum(1e-9, low((whole**2).mean(axis=0), 4)))
    whole = whole * np.minimum(1, (loud / 0.10) ** -0.25)  # a little more even
    return ceiling(whole * 10 ** (-13.5 / 20) / np.sqrt(np.mean(whole[:, bars(song.C, song.D)] ** 2)), 0.93)


# ------------------------------------------------------------------ the files
def ffmpeg(data: bytes, *options: str) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", *options, "-"], input=data, capture_output=True, check=True).stdout


def samples(sound: np.ndarray) -> bytes:
    return np.round(sound * 32767).astype("<i2").T.tobytes()


def mp3(sound: np.ndarray) -> bytes:
    """The loop as frames that can follow themselves."""
    assert LENGTH % FRAME == 0
    raw = ("-f", "s16le", "-ar", str(RATE), "-ac", "2")
    whole = ffmpeg(
        samples(np.roll(sound, -CODEC_LATE, axis=1)) * 3, *raw, "-i", "-", "-c:a", "libmp3lame", "-b:a", f"{KBPS}k", "-reservoir", "0", "-write_xing", "0",
        "-id3v2_version", "0", "-f", "mp3",
    )
    at, frames = 0, []
    while at < len(whole):
        size = 144 * KBPS * 1000 // RATE + (whole[at + 2] >> 1 & 1)
        assert whole[at] == 0xFF and whole[at + 1] & 0xE0 == 0xE0
        frames.append(whole[at : at + size])
        at += size
    loop = b"".join(frames[LENGTH // FRAME : 2 * (LENGTH // FRAME)])
    # What a player makes of two rounds has to be the piece, twice, at the right time, also across the seam.
    heard = np.frombuffer(ffmpeg(loop * 2, "-f", "mp3", "-i", "-", *raw), "<i2").reshape(-1, 2).T / 32767
    assert heard.shape[1] == 2 * LENGTH
    wrong = (heard - np.tile(sound, 2))[:, FRAME:]
    share = np.sqrt(np.mean(wrong**2) / np.mean(sound**2))
    assert share < 0.05, f"{share:.0%} of the sound is not that of the piece"  # an MP3 leaves out about 2 %
    return loop


def bands(sound: np.ndarray) -> np.ndarray:
    """The loudness of three bands of the loop and of BEYOND_S more."""
    whole = np.concatenate([sound, sound[:, : BEYOND_S * RATE]], axis=1).mean(axis=0)
    count = round(len(whole) * BANDS_SR / RATE)
    slow = np.fft.irfft(np.fft.rfft(whole)[: count // 2 + 1], count) * count / len(whole)
    step, padded, window = BANDS_SR // BANDS_RATE, np.pad(slow, 1024), np.hanning(2048)
    parts = [np.abs(np.fft.rfft(padded[at : at + 2048] * window)) for at in range(0, len(padded) - 2048, step)]
    levels = np.array([[np.linalg.norm(part[a:b]) for a, b in ((3, 20), (60, 300), (300, 1000))] for part in parts])
    levels = np.clip(levels / np.percentile(levels, 97, axis=0), 0, 1)
    soft = np.hanning(21) / np.hanning(21).sum()
    return np.stack([np.convolve(np.pad(band, 10, mode="edge"), soft, "valid") for band in levels.T], axis=1).astype(np.float32)


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--wav", type=Path)
    given = ask.parse_args()
    sound = render()
    sounds = HOME / "sounds"
    sounds.mkdir(exist_ok=True)
    (sounds / "light-test.mp3").write_bytes(mp3(sound))
    np.save(sounds / "light-test.bands.npy", bands(sound))
    (sounds / "light-test.score").write_text(song.fingerprint() + "\n")
    print(f"{LENGTH / RATE:.3f} s,", *(f"{path.name}: {path.stat().st_size / 1e6:.2f} MB" for path in sorted(sounds.iterdir())))
    if given.wav:
        with wave.open(str(given.wav), "wb") as out:
            out.setnchannels(2), out.setsampwidth(2), out.setframerate(RATE)
            out.writeframes(samples(sound) * 2)


if __name__ == "__main__":
    main()
