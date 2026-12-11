# 002: Music analysis comes from Music Assistant first, then local files, then the owner

Date: 2026-12-11. Status: accepted; amended 2026-12-12 (Music Assistant's visualizer relay).

## Context

A show needs each song's beats, bars, sections and energy. Most songs will stream from Spotify through Music Assistant, so there is no audio file to analyse. What we found on 2026-12-11:

- Spotify closed its audio-analysis and audio-features endpoints to new apps in November 2024.
- Music Assistant 2.7+ analyses every track it plays. Its API returns the energy curve (`audio_analysis/wave_form`, 1800 bins) and `audio_metadata` (BPM, key, energy). It stores beat and downbeat positions but does not expose them.

## Decision

Use these sources for a show's beats, bars and sections, in this order. Each show stores which source it used, so its grid can be fitted again when a better source appears (for example, exact beats from Music Assistant).

1. **Music Assistant's visualizer relay** (amended 2026-12-12). Music Assistant 2.10 has a MilkDrop Visualizer plugin (experimental, off by default). It streams over a WebSocket on the Music Assistant server (`/milkdrop_visualizer?player=…`):
   - every remaining beat of the playing track, with a downbeat flag and the time it will be audible, taken from the Smart Fades analysis;
   - a clock-sync exchange;
   - the album-art colours and a live waveform.

   Curtain Studio uses these beats when the owner has turned the plugin on. It signs in with the URL and token of Home Assistant's Music Assistant integration. Smart Fades analyses a song live during its first play, so on a first play the beats arrive 5–10 s into the track. The wire format is experimental, so contract tests pin it and an unknown frame is an error.

2. **Music Assistant's API**, when the relay gives no beats. Curtain Studio reaches it through the client of Home Assistant's Music Assistant integration.
   - Fit the beat grid from the song's BPM and energy curve.
   - The API has no BPM or energy curve for a streamed song until its first play through Music Assistant. Until then, only the relay (source 1) and sources 3 and 4 can help.
   - When Music Assistant exposes beats and downbeats in its API, use them instead of the fitted grid. A pull request that adds such an API is prepared and not yet submitted.

3. **Own analysis of local audio files** (in `/media` or uploaded through the panel). ffmpeg (already in Home Assistant) decodes the audio and numpy analyses it. The algorithms are classic and small enough to maintain ourselves:
   - an onset envelope
   - tempo by autocorrelation
   - Ellis's dynamic-programming beat tracker
   - Foote novelty for sections

4. **The owner**, with two tools:
   - tap tempo;
   - a record mode: while the song plays, the owner presses keys in the panel to drop the looks prepared for that song.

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
