# 031: The sound says where in a song the lights belong

Date: 2026-12-28. Status: accepted. Changes how docs/adr/022 and 024 find the delay of songs from the Spotify app.

## Context

The Spotify app reports the position in a song, but the speaker plays that position later. The lights need to know how much later. Until now, the delay came from one of three sources:

- the owner's taps or slider (docs/adr/022)
- the silence between two songs (docs/adr/024)
- the usual 1.93 seconds

The owner listens with a crossfade, so there is no silence between songs, and every song used the usual 1.93 seconds. On 2026-12-28, the page Sync showed the lights 260 ms early in one song and 80 ms late in another. In a song that started from silence, the owner saw them more than a second early. The delay differs from song to song, so one fixed value cannot be right for all of them.

## Decision

**While an analysed song plays, Curtain Studio asks the listener which place in the song it hears, and moves the lights there.** The listener compares the last seconds of sound with the song's measurements. The decision 014 in the worker's repository, where the listener lives too, explains the method. In 13 minutes of music, it named no wrong place.

- **When it asks:** twice a second, from 3 seconds after the song starts until the place is known, and for 8 seconds after a new song, a jump or the end of a pause. After that, every 10 seconds.
- **Which answers count** (`place.Keeper`): those with a score of at least 0.9 and no other place that fits almost as well. Once the place is known, a different one counts only when two answers in a row agree.
- **Before the place is known**, in about the first 5 seconds, the lights use the usual delay. Curtain Studio now learns it from the last 8 songs that followed another one, so it fits the speaker better than 1.93 seconds.
- **A choreography from another recording:** nine of the owner's choreographies were made from files on his computer, but their songs are analysed from what the speaker played. The two recordings may start counting at different moments. `place.shift` compares their bars and corrects the difference.
- **A song that was analysed twice** (added on 2026-12-30): the same song can be on a single and on an album, and one recording may start with more silence. Curtain Studio now takes the place in the song from the analysis that the choreography was made from.

  Before, it chose the analysis whose length was nearest to the one the player reported. `place.shift` then lined up the bars of the two recordings, but bars alone do not show which bar is which. In one song, the recordings were 1.46 seconds apart and a bar takes 1.6 seconds. `place.shift` corrected 0.14 seconds the other way, so the lights were a whole bar off. It still does this for a choreography whose own recording was never analysed.
- **A recording at another speed** (added on 2026-12-29): one of these files runs 0.4 % faster than the same song in Spotify. Its lights gained 0.2 seconds every minute and were a second early at the end.

  Changing the delay cannot fix that. `place.shift` found nothing to correct, because the difference kept changing. `place.speed` now compares the bars before `place.shift` does and finds how much faster one recording is. The choreography then plays that much slower, also while the curtain's board shows it by its own clock (docs/adr/032). In that song, the median distance between the bars of the two recordings fell from 678 to 11 milliseconds.

  The speed is known only after the song has been analysed, which takes one full play. Until then, the page Sync recognises the steady drift and asks the owner to play the song once from start to end. It does not suggest another delay.

  The singing app is not covered. It plays its own files, and Curtain Studio does not compare them with a choreography made from Spotify.
- **A song on repeat** (added on 2026-12-29): when a song starts again, the Spotify app reports only a new position, not a new song. Curtain Studio used to treat the last seconds of a song as its end and stop listening, so it found the place only the first time. It now starts listening again when the song repeats, and also when the owner pauses in the last 14 seconds and then resumes.
- **Another version of a song:** if nothing fits for 45 seconds, the page Sync says that the sound doesn't match the analysis. The lights then keep the usual delay. If the listener can't tell the position in the song for 15 seconds, the diary on the page Sync says so and gives the reason.

- **An analysed song whose measurements are missing** (added on 2026-12-31): its place cannot be found, so the lights are about half a beat off, and up to 3 seconds after a jump. This happened to 124 songs in one night, because Curtain Studio kept the measurements of only 150 songs. It now keeps all of them ([ADR 020](020-a-stand-in-works-while-the-worker-is-away.md)). If a song has none, the diary on the page Sync says so.
- **A place before the report** (added on 2026-12-31): some songs begin with bars that sound the same. Right after such a song was chosen, the silence before it and its first bar also fitted later bars. The lights were up to 7.5 seconds ahead for as long as 15 seconds. A speaker cannot play a song before it is reported, so Curtain Studio now ignores such answers.

  **The limit was too strict** (changed on 2027-01-01). The owner chose another song while the music was paused, and the speaker skipped most of its first second. This put the song's start 0.66 seconds before the first report, but the limit was 0.5. The listener was sure of the place during the whole song, yet Curtain Studio refused it each time. The lights were more than a second late.

  The new rules:
  - After a pause, a place may be up to 3.2 seconds before the report, because Home Assistant can report the end of a pause 2.7 seconds late.
  - In all other cases, the limit stays at 0.5 seconds. But an earlier place counts once it has stayed the same for 15 seconds, because bars that sound the same are over by then.

- **Songs from Music Assistant's queue** (added on 2026-12-31): like Spotify's, they now follow their sound if the player has a listener and the song is analysed. For these songs, the delay the owner set for the speaker is only a starting estimate. Songs from the queue without an analysis, or on a player without a listener, still use that delay.

  Why: that day, Spotify kept stopping, so the owner played a song in Music Assistant. His new speaker had no delay set, so the lights were 2.5 seconds early for the whole song, even though the listener could hear the current position in the song.

Songs without an analysis don't use this method. Their lights follow the beats that the listener hears (docs/adr/023).

**Curtain Studio looks a song up again when Spotify corrects its length.** For about a quarter of a second, Spotify gives a new song the length of the one before it. Curtain Studio uses the length to tell versions of a song apart, so it missed the song's own choreography and played another picture for the whole song.

## Consequences

- The lights are in time about 5 seconds after an analysed song starts, also after a skip, a pause or a crossfade.
- A song has no analysis the first time it plays. It has one from the second play on.
- The listener has to answer `POST /place`. With an older one, everything works as before.
- The owner's own delay for Spotify still counts: its difference from the usual delay is added.

## Rejected

- **Correcting the delay by the difference between the song's beats and the beats heard.** Beats repeat, so an error of a whole beat cannot be seen, and errors here are often larger than half a beat.
- **Asking the owner to tap along in every song.** He should not have to do anything while he listens.
