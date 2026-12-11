# 002: Music analysis comes from Music Assistant first, then local files, then the owner

Date: 2026-12-11. Status: accepted.

## Context

A show needs each song's beats, bars, sections and energy. Most songs will stream from Spotify through Music Assistant, so there is no audio file to analyse. What we found on 2026-12-11:

- Spotify closed its audio-analysis and audio-features endpoints to new apps in November 2024.
- Music Assistant 2.7+ analyses every track it plays. Its API returns the energy curve (`audio_analysis/wave_form`, 1800 bins) and `audio_metadata` (BPM, key, energy). It stores beat and downbeat positions but does not expose them.

## Decision

Use these sources in this order. Each show stores which source it used, so its grid can be fitted again when a better source appears (for example exact beats from Music Assistant).

1. **Music Assistant**, through the client of Home Assistant's Music Assistant integration. A streamed song has no analysis until it has played once through Music Assistant; until then its show can use only sources 2 and 3. Fit the beat grid from its BPM and energy curve. When Music Assistant exposes beats and downbeats, use them instead of the fitted grid. Consider proposing an upstream pull request for that API.
2. **Own analysis of local audio files** (in `/media` or uploaded through the panel). ffmpeg (already in Home Assistant) decodes the audio and numpy analyses it. The algorithms are classic and small enough to maintain ourselves:
   - an onset envelope
   - tempo by autocorrelation
   - Ellis's dynamic-programming beat tracker
   - Foote novelty for sections
3. **The owner**: tap tempo, and a record mode where keys pressed in the panel drop looks prepared for the song while it plays. Both are available.

Store only the derived data. Discard audio files after analysis.

## Rejected options

| Option | Why rejected |
|---|---|
| Spotify Web API audio analysis | Closed to new apps. |
| librosa, madmom, essentia or aubio inside Home Assistant | Heavy native dependencies (numba, llvmlite) that may have no wheels for Home Assistant's Alpine-based images. The licences do not fit this MIT repository: madmom's models are licensed for non-commercial use only, aubio is GPL and essentia is AGPL. |
| essentia.js in the browser | AGPL, and it only helps with files the browser has. |
| Neural trackers (beat_this, BeatNet, All-In-One) | Need PyTorch, which is too heavy for a Home Assistant host. |
| BPM lookup services (GetSongBPM, ReccoBeats, SoundStat) | Give tempo without beat positions, and send listening data to a third party. |
| Downloading the audio from YouTube or similar | Breaks those services' terms. |
