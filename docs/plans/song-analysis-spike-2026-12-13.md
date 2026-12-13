# Spike: song analysis for the dossier, clean audio and the relay's 8-bit mono (2026-12-13)

Status: done. This is slice 0 of `docs/plans/custom-shows-2026-12-13.md` (ADR 008). Lines and words are referred to by number. This document contains no lyric text.

## Verdict

Relay-form audio is good enough for every dossier item. No item needs full-quality audio. Where clean and relay results differ, the cause is one of these:
- the mono downmix
- the song itself (a live performance that departs from the lyric sheet)
- an unstable method

The 8-bit quantisation is not the cause.

| Dossier item | Relay form good enough? | Evidence (relay form against clean form unless stated) |
| --- | --- | --- |
| Word and line timing | Yes | Reference song: lines within 20 ms and words within 40 ms of the clean alignment. Against the hand reference, both forms have a median of 40 ms and 14 of 15 lines within 100 ms. Live song: lines 1–24 identical; lines 25–29 unreliable in both forms. |
| Beats and downbeats | Yes | beat_this: beat F = 0.98–1.00 and downbeat F = 0.975–1.00 (±70 ms), median offset 0 ms. |
| Structure | Yes, with lyric-based sections | Audio-only segmentation is unstable on its own (F at ±3 s = 0.60–0.93). Sections from lyric repetition depend only on the alignment, which does not change. allin1 did not install. |
| Chords and key | Yes | Same chord on 99.8–100% of beats, and same key on all three songs. |
| Stems and loudness per beat | Yes | Per-beat stem loudness differs by a median of 0.1–1.3 dB. The SDR loss comes from mono: relay against clean is within 0.6 dB of float-mono against clean. |
| Notes (melody, bass, rest) | Yes, for per-bar summaries | Median pitch per bar: median difference 0–0.5 semitones; range per bar 0–2 semitones. Individual notes agree only at onset F = 0.46–0.91, and float mono gives nearly the same figures. |

Two findings matter more than the relay form:

- **The worker cannot run BS-RoFormer on the NAS.** It costs about 1.5 TFLOP per second of audio. On the Ryzen R1600 that means an estimated 1.7–4 hours per song. HTDemucs costs about 30 times less, and on the two studio songs its voice stem gave equally good word timing. On the Mac, BS-RoFormer takes 2–5 minutes per song (MPS).
- **A live performance can break word timing, whatever the audio quality.** On *Niby nic (Live)* the last five lines had a line confidence (the mean token probability of their words) of 0.05–0.3, and the two forms placed them 7–70 s apart. The dossier must carry each line's and word's confidence. The designer must not tie a moment to a line below a threshold.

## Material

| Song | Recording | Length | Why it was chosen | Lyrics (Wokal) |
| --- | --- | --- | --- | --- |
| Grzegorz Hyży, *Niech pomyślą, że to ja* | studio pop, Polish, male voice | 224.8 s | It has the hand reference: 15 line onsets, 12 of them of high certainty (`data/lyrics-spike/niech-pomysla-ze-to-ja/reference.json`) | 28 lines, 168 words |
| Michael Bublé, *Home* | studio ballad, English, male voice | 226.3 s | A sparser ballad in another language, with a matching LRCLIB record (99% of the text) | 52 lines, 247 words |
| Kortez, *Niby nic (Live)* | live, Polish, male voice | 355.0 s | A live recording with tempo drift, the closest to *Miasto Szczęścia (Live)* | 29 lines, 168 words |

The originals are 44.1 kHz, 16-bit stereo FLAC files. *Niby nic (Live)* came from iCloud Drive/Wokal. The other two exist only in Wokal's media cache (`data/lyrics/<song>/media/`), and Wokal aligned them from there. Each song's saved alignment is in `data/lyrics/<song>/aligned-mms.jsonl`, together with its sheet. Wokal made it on its own BS-RoFormer voice stem of the clean file.

## Relay form

The relay form copies what MA 2.10.16 `tap.py` does: a mono downmix (the mean of the channels), then `np.rint(np.clip(x, -1, 1) * 127 + 128).astype(np.uint8)`. It was decoded back with `(u8 - 128) / 127` at the same 44.1 kHz.

| Song | SNR, whole song | SNR, 10th percentile of 1 s windows | Levels used |
| --- | --- | --- | --- |
| Niech pomyślą | 41.3 dB | 32.8 dB | 255 |
| Home | 40.1 dB | 33.3 dB | 253 |
| Niby nic (Live) | 39.7 dB | 29.1 dB | 253 |

Fades below half a step (−48 dBFS) are lost completely: the quietest window of every song has an SNR of 0 dB.

A **float-mono control** (the downmix without quantisation) separates the cost of mono from the cost of 8 bits. It went through HTDemucs for every song, and through BS-RoFormer for the reference song.

Slice 1 must check these assumptions with a real capture:

- **No gaps or overlaps:** the relay sends every sample in consecutive windows. To verify, count the samples received per second against the sample rate.
- **Full level:** the tap sees the song at the file's level. If Music Assistant lowers the volume (volume normalisation) before the tap, each 6 dB of reduction costs one bit and lowers the SNR by 6 dB.
- **Sample rate:** the stream runs at 44.1 kHz. Spotify through Music Assistant usually does.

## Method

- **Folder:** `/Users/dawid/Code/curtain-studio-spike/` (outside every repository). Scripts are in `scripts/`, every run is logged to `out/runs.jsonl` and results are in `out/eval_*.json`. The pipeline runs under nohup through `scripts/pipeline.sh`. The folder holds the decoded audio and stems (1.5 GB). It can be deleted once this report has been reviewed.
- **Wokal (read-only):** the scripts imported from Wokal's venv (`pipeline/.venv`, Python 3.12, torch 2.15.0, audio-separator 0.48.0, librosa 1.0.0): `separate.pieces`, `DEMUCS`, `MDXC`, `MODELS` (300 s pieces with 10 s crossfades, BS-RoFormer at overlap 2) and `lyrics_sync.load_mms`, `emissions`, `align`, `time_sheet_from_lrc`. `WOKAL_DATA` pointed at the spike folder, which held symlinks to Wokal's models, so nothing was written to Wokal. No `uv run`, `uv sync` or server command was run in Wokal.
- **Spike venv** (`venv-tools`, Python 3.12, 1.0 GB, from PyPI and GitHub): torch 2.15.0, torchaudio 2.11.1, beat-this 1.1.0 (CPJKU GitHub main), madmom 0.17.dev0 (CPJKU GitHub, commit 27f032e), basic-pitch 0.4.0 (installed with `--no-deps` and run through onnxruntime 1.32.0), librosa 1.0.1, numba 0.68.1, numpy 2.5.5, scipy 1.18.1, scikit-learn 1.10.0, mir_eval 0.8.2, soxr 1.2.0, soundfile 0.14.0, einops 0.8.2, rotary-embedding-torch, pretty_midi 0.2.11, mido 1.3.3, resampy 0.4.3, cython 3.3.2.
- **Model downloads:** only the beat_this `final0` checkpoint (81 MB) had to be downloaded, from `cloud.cp.jku.at` (JKU). torch.hub's download stalled at 0 bytes for 7 minutes; curl fetched the file in seconds. The other models were already on the Mac or ship inside their packages:
  - from Wokal's `data/models`: BS-RoFormer ep_317 (610 MB), HTDemucs (80 MB) and MMS_FA (1.2 GB)
  - inside their wheels: basic-pitch's ONNX model (230 KB) and madmom's models (28 MB)
- **Timing:** full songs ran on MPS for separation and alignment, and on the CPU for the rest, partly in parallel. A separate pass timed each step alone on the same 60 s excerpt, with nothing else running. BS-RoFormer on two threads used a 30 s excerpt. Peak memory is macOS's "peak memory footprint" from `/usr/bin/time -l`, which includes MPS buffers.

## 1. Word and line timing

Wokal's MMS alignment ran on the BS-RoFormer voice stem of each form. The clean run reproduced Wokal's saved alignment exactly on all three songs (0 ms on every line and word), so the setup matches Wokal's.

Relay form against clean form (the same as relay against Wokal's saved alignment), in ms:

| Song | Line starts: median / p90 / max | Lines within 100 ms | Word starts: median / p90 / max | Words within 100 ms | Mean word confidence, clean → relay |
| --- | --- | --- | --- | --- | --- |
| Niech pomyślą | 0 / 20 / 20 | 28 / 28 | 0 / 0 / 40 | 168 / 168 | 0.78 → 0.77 |
| Home | 0 / 20 / 320 | 48 / 52 | 0 / 0 / 320 | 242 / 247 | 0.54 → 0.54 |
| Niby nic (Live) | 0 / 7320 / 70400 | 24 / 29 | 0 / 7326 / 70400 | 145 / 168 | 0.31 → 0.30 |

Line starts against the hand reference, *Niech pomyślą*, in ms (+ = late):

| Alignment | All 15 lines: median / p90 / max | Within 100 ms | Bias | 12 high-certainty lines: median / p90 / max | Within 100 ms |
| --- | --- | --- | --- | --- | --- |
| Wokal's saved alignment (= clean) | 40 / 92 / 200 | 14 / 15 | +35 | 25 / 60 / 100 | 12 / 12 |
| Relay form | 40 / 84 / 180 | 14 / 15 | +33 | 30 / 60 / 100 | 12 / 12 |
| Clean, HTDemucs voice stem | 40 / 92 / 160 | 14 / 15 | +32 | not computed | not computed |
| Relay, HTDemucs voice stem | 40 / 84 / 160 | 14 / 15 | +33 | not computed | not computed |

In every row the worst line is line 23: a long held first vowel, which Wokal's spike also found.

What moved in the relay form:

- **Home:** lines 13, 22, 33 and 51 moved by 120–320 ms. Their line confidence (0.38–0.53) is ordinary for this song (median 0.53). In both forms, though, the first word of each line had a token confidence of 0.00–0.04. A first word below about 0.05 is a better warning sign than the line's mean.
- **Niby nic (Live):** lines 1–24 are identical within 0.1 s. Lines 25–29, the closing refrain, have a line confidence of 0.05–0.30 in both forms and land 7–70 s apart. Here the live performance does not follow the sheet. Wokal recorded that LRCLIB's text matches only 90% of it, and LRCLIB's record belongs to another recording (its line times are 12–227 s off). Neither form can be called right for those lines.

**Coarse check against LRCLIB** (Wokal's `time_sheet_from_lrc`; only differences over 1 s count):
- *Niech pomyślą*: 27 of 28 lines within 1 s in both forms. Line 23 is LRCLIB's known 3 s error.
- *Home*: LRCLIB times 51 of the 52 lines; 50 of them are within 1 s in both forms. Line 52 is 1.9 s off.
- *Niby nic (Live)*: LRCLIB cannot be used.

**HTDemucs voice stem instead of BS-RoFormer** (relay form against Wokal's saved alignment):
- *Niech pomyślą*: all lines within 40 ms.
- *Home*: 47 of 52 lines and 240 of 247 words within 100 ms (BS-RoFormer relay: 48 and 242).
- *Niby nic (Live)*: 22 of 29 lines (BS-RoFormer relay: 24).

HTDemucs is enough for studio songs. On the live song it is somewhat worse.

**Not measured:** word starts against a hand reference. Wokal's saved alignment comes from the same model, so the word figures show consistency, not accuracy. Only the line onsets of one song have a hand reference.

## 2. Beats and downbeats

| Song | Tool | Beats F (±70 ms) | Downbeats F | BPM p5 / median / p95 (clean, 8-beat windows) | Beats per bar (clean) |
| --- | --- | --- | --- | --- | --- |
| Niech pomyślą | beat_this | 0.997 | 0.996 | 136 / 136 / 140 | 4 in 123 of 126 bars |
| | beat_this + DBN | 1.000 | 1.000 | 136 / 136 / 140 | 4 in all 127 |
| | librosa `beat_track` | 0.968 | – | 86 / 92 / 94 | – |
| Home | beat_this | 0.978 | 0.979 | 64 / 64 / 128 | 4 in 43 of 72; 2 in 10; 1–8 in the rest |
| | beat_this + DBN | 0.970 | 0.941 | 64 / 64 / 94 | 4 in all 59 |
| | librosa | 1.000 | – | 126 / 129 / 129 | – |
| Niby nic (Live) | beat_this | 0.979 | 0.975 | 74 / 122 / 231 | 2, 3, 4 and 6 about equally often |
| | beat_this + DBN | 0.873 | 0.879 | 67 / 80 / 125 | 4 in all 112 |
| | librosa | 0.981 | – | 77 / 81 / 85 | – |

Matched beats have a median offset of 0 ms between the forms.

How each tool handles tempo drift:

- **beat_this** has no tempo model, so it follows a drifting tempo. On the ballad and the live song it switches between metrical levels: half-time and double-time stretches, and bars of 2, 3 or 6 beats.
- **The DBN** (madmom's, through beat_this's `dbn=True`) forces bars of 4 beats. This removes the switching but breaks bars in 6/8 passages. On the live song its relay agreement falls to 0.87, because a small change in the activations flips its path.
- **librosa** assumes one global tempo (IBI CV 0.03–0.07). On *Niech pomyślą* it locked onto the wrong level: 92 against 136 BPM, with only F = 0.36 against beat_this. It is unusable here.

## 3. Structure

**allin1 (functional labels) did not install.** allin1 1.1 needs NATTEN 0.17.5, which has no macOS wheel. NATTEN's source build compiles as C++17, but torch 2.15's headers require C++20. Two attempts failed: a plain build, and a build with `CXXFLAGS=-std=c++20` (NATTEN's CMake sets its own standard). NATTEN 0.20 and later removed the functions allin1 calls. The spike's brief allowed two attempts per tool, so two options were left untried: patching NATTEN's CMake standard, and an older torch with NATTEN's Linux CPU wheels.

**Audio segmentation:** McFee & Ellis 2014 Laplacian segmentation (librosa's recipe) on beat-synchronous CQT and MFCC, 5 clusters, boundaries on beat_this beats.

| Song | Boundaries F, ±0.5 s | Boundaries F, ±3 s | Label pairwise F | Segments, clean / relay | Lyric section starts within 3 s of an audio boundary |
| --- | --- | --- | --- | --- | --- |
| Niech pomyślą | 0.73 | 0.91 | 0.94 | 7 / 6 | 4 of 8 |
| Home | 0.33 | 0.60 | 0.59 | 17 / 15 | 14 of 22 |
| Niby nic (Live) | 0.73 | 0.93 | 0.97 | 16 / 16 | 3 of 11 |

Most of the difference comes from the method itself, which is unstable on the ballad (k-means over 5 clusters). The audio explains little of it.

**Sections from lyric repetition** use the aligned lines, so they are equally good in both forms. The rules:
- Lines are split into blocks at gaps longer than 2 s (or the 75th percentile of gaps).
- Inside a block, runs of lines whose text recurs elsewhere become chorus; the other runs become verse.
- Runs of the same kind less than 8 s apart are joined.
- A gap of more than 8 s without lyrics becomes intro, instrumental or outro.

Results:
- *Niech pomyślą* comes out as the song's form: intro, verse (lines 1–4), chorus (5–9), verse (10–13), chorus (14–18), instrumental, chorus (19–23), chorus (24–28), outro.
- *Home* falls apart into 23 short sections, because single hook lines recur inside the verses.
- *Niby nic (Live)* labels its refrains as verse, because their words change slightly from one refrain to the next. It also inherits the unreliable placement of lines 25–29.

To label sections, the dossier needs:
- repetition of groups of at least two lines, with fuzzy matching
- boundaries snapped to downbeats
- instrumental parts found from the voice stem's loudness
- the audio segmentation as a second opinion

Each section label then states its source.

## 4. Stems

The table compares each relay-form stem with the clean-form stem of the same model, both as mono. Per-beat level is the RMS of each beat_this beat interval in which the clean stem is above −50 dB.

| Song | Stem | SDR relay vs clean | SDR float-mono vs clean | SDR relay vs float-mono | Per-beat level: median / p95 difference | Correlation |
| --- | --- | --- | --- | --- | --- | --- |
| Niech pomyślą | HTDemucs vocals | 16.2 dB | 16.4 dB | 25.0 dB | 0.13 / 2.98 dB | 0.988 |
| | HTDemucs drums | 16.5 dB | 17.1 dB | 24.0 dB | 0.63 / 0.87 dB | 0.975 |
| | HTDemucs bass | 12.7 dB | 13.0 dB | 19.9 dB | 0.35 / 1.64 dB | 0.893 |
| | HTDemucs other | 11.1 dB | 11.2 dB | 18.6 dB | 0.46 / 2.64 dB | 0.958 |
| | BS-RoFormer vocals | 16.4 dB | 16.5 dB | 30.8 dB | 0.53 / 2.31 dB | 0.942 |
| | BS-RoFormer instrumental | 20.8 dB | 21.1 dB | 34.8 dB | 0.32 / 0.43 dB | 1.000 |
| Home | HTDemucs vocals | 20.6 dB | 20.5 dB | 26.5 dB | 0.25 / 0.98 dB | 0.996 |
| | HTDemucs drums | 14.0 dB | 13.9 dB | 19.3 dB | 0.25 / 1.68 dB | 0.996 |
| | HTDemucs bass | 12.5 dB | 12.6 dB | 23.0 dB | 0.13 / 2.04 dB | 0.990 |
| | HTDemucs other | 13.5 dB | 13.6 dB | 22.4 dB | 0.89 / 1.43 dB | 0.987 |
| | BS-RoFormer vocals | 21.4 dB | – | – | 0.33 / 0.60 dB | 0.992 |
| Niby nic (Live) | HTDemucs vocals | 16.3 dB | 16.7 dB | 22.5 dB | 0.10 / 1.28 dB | 0.949 |
| | HTDemucs drums | 10.6 dB | 10.5 dB | 20.4 dB | 0.90 / **15.8** dB | 0.978 |
| | HTDemucs bass | 17.5 dB | 17.4 dB | 22.3 dB | 0.15 / 0.44 dB | 0.996 |
| | HTDemucs other | 9.6 dB | 10.2 dB | 19.6 dB | 1.26 / 1.68 dB | 0.986 |
| | BS-RoFormer vocals | 20.5 dB | – | – | 0.08 / 0.50 dB | 0.991 |

What the figures show:
- **The mixes** differ by 39.7–41.3 dB (the quantisation noise).
- **Mono** changes the stems by an error 10–21 dB below the signal (float-mono against clean).
- **The 8 bits** add an error 19–35 dB below the stem, which is small next to the change that mono causes.

One flaw: in quiet passages the quantisation noise ends up in the drums stem (*Niby nic (Live)*, p95 difference 15.8 dB). The worker should treat stem loudness as unreliable in beats where the mix is very quiet.

## 5. Harmony and notes

**Chords and key:** madmom's CNN chord features with its CRF decoder (24 major and minor chords plus no-chord), and madmom's CNN key recogniser. The chord was read at the middle of each beat_this beat.

| Song | Same chord on beats | majmin WCSR, relay vs clean | Key, clean / relay | Distinct chords, changes |
| --- | --- | --- | --- | --- |
| Niech pomyślą | 100% of 503 | 0.999 | C minor / C minor | 6, 98 |
| Home | 100% of 273 | 0.999 | G major / G major | 7, 91 |
| Niby nic (Live) | 99.8% of 574 | 0.997 | C major / C major | 7, 81 |

The vocabulary has no sevenths or inversions.

**Notes:** basic-pitch (ONNX) on the BS-RoFormer and HTDemucs voice stems and on the HTDemucs bass and other stems. Onset F is at ±50 ms with the same pitch (mir_eval). The per-bar figures use beat_this's downbeats.

| Song | Stem | Notes, clean / relay | Onset F relay vs clean | Onset F float-mono vs clean | Bar note count correlation | Bar median pitch, median difference | Bar range, median difference |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Niech pomyślą | RoFormer vocals | 538 / 498 | 0.73 | 0.75 | 0.91 | 0 st | 0 st |
| | HTDemucs bass | 743 / 792 | 0.54 | 0.54 | 0.74 | 0 st | 1 st |
| | HTDemucs other | 2268 / 2282 | 0.73 | 0.73 | 0.93 | 0.5 st | 0 st |
| Home | RoFormer vocals | 466 / 449 | 0.91 | – | 0.97 | 0 st | 0 st |
| | HTDemucs bass | 237 / 251 | 0.46 | 0.50 | 0.76 | 0.5 st | 0 st |
| | HTDemucs other | 2293 / 2213 | 0.76 | 0.77 | 0.97 | 0 st | 2 st |
| Niby nic (Live) | RoFormer vocals | 484 / 450 | 0.78 | – | 0.89 | 0 st | 0 st |
| | HTDemucs bass | 323 / 289 | 0.55 | 0.55 | 0.66 | 0 st | 0 st |
| | HTDemucs other | 4146 / 4076 | 0.78 | 0.78 | 0.96 | 0 st | 0 st |

Float mono matches relay against clean to within 0.05. The note-level differences therefore come from the mono separation and from basic-pitch's sensitivity to small input changes. The 8 bits are not the cause. The plan asks for per-bar summaries (range, density, direction), and they hold.

On the HTDemucs voice stem of the live song, onset F falls to 0.53. That stem gave 802 notes, against 484 on the BS-RoFormer stem, which suggests it contains more of the band.

## 6. Run time and memory

Times are seconds per minute of audio, from the quiet 60 s pass (BS-RoFormer on 2 threads: from 30 s). Peak memory is the largest process footprint on a full song (MPS and CPU-only tools) or on the 60 s excerpt (torch models on the CPU).

| Step | Mac MPS | Mac CPU, 10 threads | Mac CPU, 2 threads | GFLOP per second of audio | NAS estimate, 4-minute song | Peak memory |
| --- | --- | --- | --- | --- | --- | --- |
| HTDemucs, 4 stems | 2.9 | 11.3 | 16.4 | 50 | 3–8 min | 4.8 GB (MPS), 2.3 GB (CPU) |
| BS-RoFormer, voice + rest, overlap 2 | 29.7 | 56 | 98 | 1529 | 1.7–4 h | 6.2 GB (MPS), 3.4 GB (CPU) |
| MMS emissions (alignment itself < 0.1 s) | 0.5 | 1.4 | 2.4 | about 35 (estimate) | 2.5–5.5 min | 4.5 GB (MPS), 3.5 GB (CPU) |
| beat_this | 1.3 | 0.5 | 0.9 | 3.4 | 15–35 s | 1.0 GB |
| beat_this + DBN | – | 0.5 | 1.0 | 3.4 + DBN | 20–45 s | 1.7 GB |
| librosa beat_track (after numba compilation, 0.8 s on the first call) | – | < 0.1 | < 0.1 | – | seconds | 0.7 GB |
| madmom chords + key (one thread) | – | 11.6 (1 thread) | – | – | 2.5–4 min | 0.5 GB |
| basic-pitch, per stem | – | 0.4 | 0.7 | – | 10–15 s per stem | 0.7 GB |
| Structure (Laplacian), whole song | – | – | 1.5 s per song | – | 5–10 s | 0.8 GB |

Full songs on MPS: BS-RoFormer took 123–175 s for the 225 s songs and 220–320 s for the 355 s song (0.55–0.9× real time, varying with load). HTDemucs took 8–14 s per song. Before a reboot interrupted this spike, the first BS-RoFormer run took 910 s while six CPU jobs ran beside it. On the Mac, the worker should run separation alone.

**NAS estimate:** the Ryzen Embedded R1600 has 2 Zen cores and 4 threads at 2.6–3.1 GHz, with two 128-bit FMA units per core. That gives a peak of about 80–100 GFLOP/s in FP32. PyTorch inference on a CPU like this typically reaches 25–60 GFLOP/s.
- **Torch rows:** the FLOP count (torch's `FlopCounterMode`, 10 s excerpt) divided by that range.
- **MMS:** the counter failed on its weight-norm layer, so the estimate comes from the parameter count: 315 M parameters at 50 frames per second gives about 35 GFLOP per second.
- **numpy, numba and ONNX code** (madmom, librosa, basic-pitch): the Mac's time multiplied by 3–5, for an M4 Max core against a Zen 1 core.

The Mac's CPU timings do not stand in for a Linux machine. Through Accelerate, torch runs single-precision matrix multiplication on the matrix unit at 3.2 TFLOP/s on one thread (`time-calib` in `out/runs.jsonl`). That is about 70 times a Zen 1 core's peak. This is why BS-RoFormer needs only 1.6 times the song's length on two Mac threads but would need hours on the NAS. Home Assistant shares the NAS's two cores, so a worker there gets less than this estimate assumes. The estimates were not measured on Linux: audio stays on this Mac, so the dev VM was not used.

**Estimated time per song:**

| Host and setup | Time | Notes |
| --- | --- | --- |
| Mac with MPS, BS-RoFormer voice, all other steps | 3–7 min | Mostly BS-RoFormer |
| Mac, HTDemucs only | about 1.5–2.5 min | Mostly madmom's chords, which run on one thread |
| NAS, HTDemucs only | about 10–20 min | Acceptable for a job that runs once per song, after its first play |
| NAS with BS-RoFormer | hours | Ruled out |

Every process stayed under 6.3 GB, below the Mac's 12 GB guard. Wokal's 300 s pieces cover a 6-minute song in two pieces.

## Operational findings for the worker

- **librosa and numba crashed when run in parallel.** Six processes compiling numba's cache at once corrupted it. After that, every librosa run died with a segfault until the cache files were deleted. Give each worker process its own `NUMBA_CACHE_DIR`, or warm the cache once at install.
- **Model downloads need a timeout and a checksum.** torch.hub stalled on the beat_this checkpoint with no error. Fetch models at install, not inside a job.
- **beat_this runs faster on the CPU than on MPS** (0.5 against 1.3 s per minute). Only separation and MMS gain from MPS.

## Recommended tool set for the worker

| Dossier item | Tool | Why |
| --- | --- | --- |
| Stems and loudness per beat | HTDemucs (4 stems, Wokal's pieces) | It gives the voice, drums, bass and rest the dossier needs. Its per-beat loudness survives the relay form, and any host can afford it. |
| Voice for word timing | BS-RoFormer on the Mac (MPS); HTDemucs voice on a CPU-only host | Both are equally good on studio songs. BS-RoFormer is better on the live song but needs a GPU or Apple's matrix unit. |
| Lines and words | Wokal's MMS method (`lyrics_sync`), with Music Assistant's `lrc_lyrics` as a check for gross errors, as Wokal uses LRCLIB | Relay and clean forms give the same times. Keep every word's confidence. Flag lines whose first word is below about 0.05 or whose line confidence is below about 0.2. |
| Beats, downbeats, tempo | beat_this (`final0`, no DBN); the relay's beats as a check | Agreement is 0.98–1.00, and it follows a drifting tempo. Bars come from its downbeats, and the dossier marks stretches where the number of beats per bar changes. The DBN forces 4/4 and is less stable on live audio. librosa picks the wrong metrical level. |
| Sections | Lyric repetition (groups of lines, fuzzy matching) plus gaps in the voice stem, snapped to downbeats; the Laplacian segmentation as a second opinion | allin1 does not install, and audio-only segmentation is unstable. |
| Chords and key | madmom CNN chords + CRF, madmom CNN key | Stable under the relay form, but limited to major and minor triads. |
| Notes | basic-pitch (ONNX) on the voice, bass and other stems; the dossier keeps per-bar summaries | The summaries survive the relay form; single notes are noisy. |

**Licences.** Slice 2 must verify these before anything enters the public repository. Models stay downloaded at runtime.

| Component | Licence |
| --- | --- |
| madmom code | BSD |
| madmom model files | as far as I know, CC BY-NC-SA 4.0 |
| Meta's MMS models | CC-BY-NC 4.0 |
| Demucs | MIT |
| basic-pitch | Apache 2.0 |
| beat_this checkpoint, BS-RoFormer ep_317 weights | not checked |

Non-commercial terms suit the owner's home use, but the README must name them.

## Not measured, and why

- **Functional section labels from a trained model:** allin1 did not install (section 3).
- **Ground truth for beats, downbeats, chords, notes and sections:** none was available. These figures compare the relay form with the clean form, plus cross-checks between tools. Only the line onsets of one song have a hand reference.
- **Female voices and a live orchestral recording:** none was among the owner's aligned songs. *Miasto Szczęścia (Live)* exists only on Spotify, so no file was available.
- **The real relay stream:** gapless windows, Music Assistant's level before the tap and the sample rate are assumptions (see *Relay form*).
- **Linux and NAS run times:** these are estimates from FLOP counts and per-core factors. Audio stays on the Mac.
- **madmom's own RNN downbeat tracker:** it was started before the reboot and not rerun. beat_this with madmom's DBN covers the same ground.
- **A second note transcriber:** none was tried. Transkun, which Wokal uses, handles piano only.

## Addendum, the same evening: allin1 on macOS

The owner asked for allin1 even if it does no better than sections from the lyrics, so it got a third attempt in a separate venv (`venv-allin1`, Python 3.11).

**How it installed:**
- **torch 2.5.1.** NATTEN 0.17.5 imports `flex_attention`, which needs torch 2.5. torch 2.4.1 is too old, and torch 2.15 needs C++20, which NATTEN 0.17.5's build does not use.
- **`CXXFLAGS=-Wno-invalid-specialization`.** Apple clang 21 rejects torch 2.5's specialisation of `std::is_arithmetic` in its headers. With this flag, NATTEN 0.17.5 builds from source (about 20 s).
- **A patch in NATTEN** (`natten/utils/misc.py`): `get_device_cc` asks for a CUDA device at import time, so on a machine without CUDA it now returns 0.
- **A patch in allin1** (`allin1/models/dinat.py`): NATTEN 0.17 renamed `natten1dqkrpb` and `natten1dav` to `na1d_qk` (with `rpb=`) and `na1d_av`, and the same for 2D. The patch maps the old names to the new ones.

**Sections, clean form against relay form** (see *Relay form* above; allin1 `harmonix-fold0`, CPU):

| Song | Boundaries within 0.5 s | Same label where matched |
| --- | --- | --- |
| Niech pomyślą | 12 of 13 | 12 |
| Niby nic (Live) | 13 of 16 | 12 |

**Against the sections from the lyrics** (*Niech pomyślą*, the song whose form is known):
- Every start of a lyric section has an allin1 boundary within 0.4 s: lines 1, 5, 10, 14, 19 and 24.
- allin1 finds the instrumental part (at 123.7 s).
- allin1 also splits sections into 8-bar phrases: at 28.1, 87.2, 152.6 and 181.1 s.
- One label differs. Lines 19–23 are a chorus by the lyrics, while allin1 calls them a verse and starts the chorus at 152.6 s.
- The 8-model ensemble (`harmonix-all`) gives the same boundaries as one model on the clean form. It only names the instrumental part *inst* instead of *break*.

**Time:**
- The model alone, with one fold, took about 30 s for *Niech pomyślą* (225 s). That run reused stems already separated.
- A whole run, including allin1's own HTDemucs separation and its spectrograms, took 155–162 s for *Niby nic (Live)* (355 s) while other heavy jobs ran on the Mac.
- The ensemble runs the model 8 times.
- NATTEN has no MPS kernels, so allin1 runs on the CPU.
- Linux was not tried. NATTEN publishes Linux CPU wheels for older torch versions.

**For the worker:**
- Use allin1 with one fold as the second opinion on sections. It gives the labels, the instrumental parts and the phrase boundaries, which the lyrics cannot give.
- Run it in its own venv and subprocess, because it needs torch 2.5.1 and the rest of the worker uses torch 2.15.
- `curtain-worker setup` has to apply the two patches and pin these versions.
- allin1 accepts stems that were already separated (`demix_dir`), so the worker's HTDemucs stems can save it the separation.
