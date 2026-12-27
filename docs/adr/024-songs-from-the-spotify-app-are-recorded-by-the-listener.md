# 024: Songs from the Spotify app are recorded by the listener

Date: 2026-12-27. Status: accepted.

## Context

A song gets a choreography only after the worker has analysed a recording of it. Until now, Curtain Studio recorded only songs started in Music Assistant, because Music Assistant passes the sound of the Spotify app only to the speakers (docs/adr/021).

The owner controls the music only from the Spotify app. On 2026-12-27, six requested choreographies were waiting for a play in Music Assistant that would never come. He said: "I want to control it only from Spotify."

The listener (docs/adr/023) is a program on another computer that finds the beats while the music plays. It gets the sound through a silent AirPlay speaker in the speaker's group, so it already has what a recording needs.

## Decision

**The listener keeps the last 20 minutes of sound in memory. Curtain Studio takes each song from there once it has played to its end.** The song then becomes a normal job for the worker, with the same limits and the same rules about which songs are recorded. The recording is deleted as before. The listener writes no sound to disk.

- `GET /sound` returns what was heard between two times. `listening.py` describes it.
- `recording.py` follows the song and decides whether its recording is usable. If it isn't, Curtain Studio tries again the next time the song plays. Any of these makes a recording unusable:
  - a pause
  - a jump within the song
  - a skipped end
  - more than 5 missing seconds at the start
  - lost sound
  - silence in more than a fifth of the song
  - a crossfade into the next song, because the recording would contain both (added on 2026-12-27)
- The recording has 16 bits per sample. The one from Music Assistant's relay has 8.

**Curtain Studio measures the delay between Spotify and the speaker.** The Spotify app reports when a song starts, and the speaker plays it later. The recording needs the exact delay, because the timing of every beat depends on it.

- Most songs are separated by a moment of complete silence, and the song changes during it. Curtain Studio looks for the delay that fits the silences of the last 8 changes. It uses that delay if at least 3 changes agree and they are at least 60 % of those with a silence.
- With a crossfade there is no silence between songs, so Curtain Studio cannot measure the delay. The panel then asks the owner to set *Crossfade duration (seconds)* to 0 in Music Assistant's Spotify Connect plugin.
- Recordings made before the delay is known wait in memory. When a fourth comes, the oldest is dropped.
- Shows use the measured delay too, unless the owner has set one. He no longer has to tap along for songs from the Spotify app (docs/adr/022).

## What was measured

- **The delay:** four song changes on the owner's speaker agreed on 1.93 seconds. Until then, the shows used 1.14 seconds, the delay for songs from Music Assistant, so the lights came 0.8 seconds early.
- **Lost sound:** at first, the silent speaker lost 2.7 seconds of a song in small pieces. Music Assistant sent the sound only 0.7 seconds ahead, and the speaker needed all of that. It now needs 0.3 seconds. The listener also compares the amount of sound with the time that passed, and refuses a song that misses more than 0.05 seconds.

## Rejected

- **Asking the owner to play each song once in Music Assistant.** This was the rule until now, but he doesn't use Music Assistant to play music.
- **Fetching the song from the streaming service.** Music Assistant's usage policy rules out fetching songs that nobody is listening to (docs/adr/023).
- **Using the reported start without a measured delay.** Any error in the delay would shift the beats of every analysed song by the same amount.
- **Recording inside Home Assistant while the song plays.** The listener already knows when each sample is heard and whether any are missing, so one request after the song is enough.
