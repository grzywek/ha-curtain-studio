# 001: Music shows are planned timelines that follow the media player's position

Date: 2026-12-11. Status: accepted. Terms (cue, accent, look, fixture): `docs/plans/music-shows-2026-12-11.md`.

## Context

The owner wants curtains and room lights to play a show made for a specific song. The song comes from Home Assistant, mostly through Music Assistant. Two limits shape the design:

- Uploading a full picture (all 400 pixels) to the curtain over Bluetooth takes about 1–1.3 s.
- Home Assistant never receives the audio that Music Assistant streams to a speaker.

## Decision

- A show is a timeline of cues and accents, prepared before the song plays.
- Home Assistant plays the show by following the position the media player reports. Between updates, it extrapolates the position.
- Each picture is uploaded early, so it appears on the beat. The lead time is estimated per cue from the fixture's measured upload times (the plan's *Runner*).
- A calibrated offset for each media player and each fixture cancels speaker delay and the Bluetooth or network delay of the fixture.

## Rejected options

- **React to the audio in real time** (FFT of a live stream, one frame per beat). The curtain cannot take frames fast enough. Home Assistant also has no access to the audio Music Assistant sends to speakers.
- **Use the curtain's own microphone mode as the music feature.** It reacts only to loudness and cannot be planned. A show can still use it as one of its looks.
- **Time the show from the moment `play_media` is called.** Buffering differs between speakers, and seeking or pausing would break the timing. The reported position matches what the listener hears, apart from a fixed delay that calibration removes.
