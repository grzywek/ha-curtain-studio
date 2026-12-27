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
  - a jump within the song
  - an end that comes more than 14 seconds early
  - more than 10 seconds missing at the start, or more than 10 seconds lost through pauses
  - lost sound
  - silence in more than a fifth of the song
- The recording has 16 bits per sample. The one from Music Assistant's relay has 8.

**Curtain Studio measures the delay between Spotify and the speaker.** The Spotify app reports when a song starts, and the speaker plays it later. The recording needs this delay, because the timing of every beat depends on it.

- **How it is measured:** most songs are separated by a moment of complete silence, and the song changes during it. Curtain Studio looks for the delay that best fits the silences of the last 8 changes. It uses that delay if at least 3 changes agree and they make up at least 60 % of the changes with a silence.
- **Until it is measured:** Curtain Studio uses the usual 1.93 seconds. With a crossfade there is no silence between songs, so the delay may never be measured. A small error does no harm: shows use the same delay as the recording, so the two errors cancel out. If a delay is measured later, songs recorded before are off by its difference from 1.93 seconds, which was a few hundredths on the owner's speaker.
- **In shows:** they use the measured delay too, unless the owner has set one. He no longer has to tap along for songs from the Spotify app (docs/adr/022).

## Songs are recorded as people listen to them (added on 2026-12-28)

At first, a pause or a crossfade made a recording unusable, and the first recordings waited for the measured delay. The panel asked the owner to switch the crossfade off. Under these rules, not one song from the Spotify app was recorded on the evening of 2026-12-27. The owner wants recordings to work the way he listens, so the rules changed:

- **Crossfade.** The recording runs to the real end of the song. Its last seconds fade out as the next song is mixed in. Its first seconds still contain the previous song, as they do whenever the song plays after a crossfade.
- **Pause.** The speaker throws away the 1 to 3 seconds of sound it had not played yet. Spotify then continues from 0.6 seconds before the position where it was paused, so Curtain Studio knows exactly where in the song the first sound after the pause belongs. The lost seconds stay silent in the recording.
- **A song that somebody skipped to.** It does not start after the usual delay: it took 1.06 seconds after the report in one case and about 3.4 seconds in another. Instead, its start is found from the sound: the previous song breaks off from loud music to complete silence, and the new song begins there.

**The lights use the same facts while the song plays.** After a skip or a pause, Curtain Studio asks the listener for a few seconds of sound and moves the show to where the song really is (`ShowManager.song_began`). Before, the lights were up to 1.5 seconds off for the rest of such a song. If the owner has set his own delay, its difference from the usual one is kept.

## What was measured

- **The delay:** four song changes on the owner's speaker agreed on 1.93 seconds. Until then, shows used 1.14 seconds, the delay for songs from Music Assistant, so the lights came 0.8 seconds early.
- **Pauses** (2026-12-28): one song was played twice, once with a pause and once without. Once put back together, the paused recording matched the other to within 0.03 seconds. The analysis found 229 of its 244 beats at the same places in the other recording, and no beats in the silent gap. A second song also continued from 0.59 seconds before the place where it was paused.
- **Lost sound:** at first, the silent speaker lost 2.7 seconds of a song in small pieces. Music Assistant sent the sound only 0.7 seconds ahead, and the speaker needed all of that. It now needs 0.3 seconds. The listener also compares the amount of sound with the time that passed, and refuses a song that misses more than 0.05 seconds.

## Rejected

- **Asking the owner to play each song once in Music Assistant.** This was the rule until now, but he doesn't use Music Assistant to play music.
- **Fetching the song from the streaming service.** Music Assistant's usage policy rules out fetching songs that nobody is listening to (docs/adr/023).
- **Using the reported start as it is, without a delay.** The beats of every analysed song would be about 2 seconds off.
- **Recording inside Home Assistant while the song plays.** This is not needed: the listener already knows when each sample is heard and whether any are missing, so one request after the song is enough.
- **Asking the owner to switch the crossfade off** (rejected on 2026-12-28, after one day as the rule). He should not have to change how he listens to music.
- **Dropping a song that was paused, and waiting for its next play.** He may hear a song only once.
