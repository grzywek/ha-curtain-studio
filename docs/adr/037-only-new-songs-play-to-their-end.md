# 037: While songs are collected, only new ones play to their end

Date: 2026-12-30. Status: accepted. Adds to docs/adr/018 and 024.

## Context

Before a song can be analysed, it has to play once from start to end in real time: about 17 songs an hour. The owner wants choreographies for a whole playlist. Some of its songs are ready, and he does not want to replay them just to reach the new ones. He controls the music only from Spotify.

## Decision

**A setting under the playlist, *Skip songs that are ready*.** While it is on, `collect.py` checks each song that begins on a player with auto shows. If the song is ready, it presses "next" on the player, and Spotify Connect passes this on to the Spotify app. A song is ready when it:

- is analysed or has a choreography
- is recorded and waiting for analysis
- is longer than 15 minutes, so it cannot get a choreography

If two releases of a song fit what the player reports and one of them has not been recorded yet, the song counts as new and plays to its end. At first, the release that was ready decided. The other one was then skipped every time and never recorded.

The check happens 2.5 seconds after a song begins, because Spotify Connect briefly reports the length of the previous song. Grouped players count as one.

**The setting switches itself off** when a ready song that it has skipped comes round again with no new song in between, and 12 hours after it was switched on. Otherwise it would skip songs on a day when the owner only wants to listen.

## Consequences

- The owner plays his playlist as usual, also in random order, and can add songs while it plays.
- Each ready song is heard for a few seconds before it is skipped.
- The player must be able to play the next song. If it refuses, the song plays on, and the page *Music* says so.

## Rejected

- **A second playlist with only the missing songs.** Curtain Studio would have to create it in the owner's Spotify account and update it after every recording. Songs he adds during playback would appear in it late.
- **Getting the sound from somewhere else.** The streaming service does not allow songs to be fetched without being played.
- **Playing the songs faster.** The analysis needs the original sound.
