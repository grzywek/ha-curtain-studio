# 021: Songs from the Spotify app

Date: 2026-12-27. Status: accepted. Built and tested against the states of the owner's player; this version has not been tried on his curtain yet.

## Context

Music Assistant's *Spotify Connect* plugin makes its players appear as speakers in the Spotify app. The owner set it up on 2026-12-27, and his curtain showed "Fallback look: Spotify Connect" for every song.

A capture and the source code show what his Music Assistant 2.11.2 reports for such a song:

- **One address for every song**, `spotify_connect://audio_source/<player>`. Curtain Studio told songs apart by their address, so it saw a single endless song.
- **Correct title, artist, album, length and cover.** The source gives its own name first, and the song's 0.3 s later.
- **No queue and no Spotify id.** Music Assistant knows the id, but its API leaves it out.
- **No sound and no beats.** The MilkDrop Visualizer relay reads only the queue's sound, and Smart Fades does not analyse live sources.
- **Spotify's position, and not the speaker's.** On the owner's A26 (his living-room speaker) the sound came about 1.2 s later.

## Decisions

- **A live source's address is not a song's address.** `Track` keeps it in `source` and leaves `content_id` empty, so all code tells these songs apart by title and artist.
- **Titles are compared without Spotify's additions**, such as "- 2011 Remaster" or "(feat. …)", because Music Assistant stores these separately from the title. This applies only to songs from a live source.
- **The recording may be up to 12 s longer than the reported length** (added on 2026-12-27). When *Crossfade duration* is set in the Spotify Connect plugin, Music Assistant reports only the time until the next song starts. The owner's player reported 206 s for a song of 212 s, and ten songs in a row were not found. The limit is 12 s because that is the plugin's longest crossfade. If several recordings fit, one from the same album comes first, then one that Curtain Studio still has to record (see below), then the one with the nearest length. For songs from Music Assistant's queue and from Wokal, the lengths must match within 2 s.
- **Curtain Studio finds the song's address with Music Assistant's search** when it needs one: for the analysis, for the playlist and for a choreography that the owner asks for. Title, artist and length must match. If nothing matches, it looks in its own list of songs for one with the same title, artist and length, and takes the address from there. If that fails too, it says so and does not use the nearest result. The second step was added on 2026-12-30. The search knew a song of the playlist only by its English title, and without an address nothing records a song, although it played from start to end.
- **When several releases of a song fit and the album does not decide, Curtain Studio takes the one that still has to play once so that it can be recorded.** It finds it in its own list of songs. With a crossfade, Spotify reports a song as shorter than it is, so its length can fit more than one release. On 2026-12-30, Curtain Studio recorded and analysed a different release from the one on the playlist, which was left waiting.
- **One artist in common is enough for a match.** Releases of a song may list guests in a different order, or list different guests. Title and length must still match, as before.
- **An address from a search is not stored with a choreography that was sent by hand.** The song may be on several albums, so the match may be a different release. The choreography still plays, matched by title, artist and length.
- **The delay has its own setting**, because these songs come later than those from the queue. In 2.20.0, it was added to the speaker delay. Since docs/adr/022, it is the whole delay, and the owner sets it by tapping along with a song.
- **Such a song is not recorded for the worker**, and nothing waits for its beats. The panel says that the song has to be started once in Music Assistant, where it can be recorded and analysed.
- **A play counts for the playlist** like any other (docs/adr/018).
- **The lights stop when the speakers stop** (added on 2027-01-01). When the owner paused a song in the Spotify app, Music Assistant's group sometimes kept reporting "playing" for up to 120 seconds, so the lights kept running in silence. This happened six times in 40 hours.

  The speaker in the group reports "paused" at once, so the clock (`MediaClock`) now checks the speakers too:
  - **Pause:** no speaker is playing and one has been paused for a second.
  - **Resume:** the lights start again as soon as any speaker plays.

  The one-second wait is needed because a speaker also reports "paused" for up to 0.84 seconds between songs. The clock ignores the silent speaker that the listener hears the music through (docs/adr/023), because it reports "playing" again 0.2 seconds after the pause.

- **The lights start with the speaker, not with the group** (added on 2027-01-01). The owner pressed play and heard music well before he saw light. The listener's recording showed why:
  - The speaker reported "playing" within 0.1 seconds of the first sound.
  - The group reported it 0.9 seconds after the speaker when the music had stopped for a long time, and 2.1 seconds after it when the music was paused.
  - Spotify's position was up to 3.6 seconds ahead of the sound.

  Now a song from the Spotify app starts as soon as one of the group's speakers plays it (`clock.ahead`). Its position counts from the first sound until the listener has found the exact place in the song. Songs from Music Assistant's queue still start with the group.

  The curtain also hid the first beats, because it took 1.2 seconds to fade in at every start. Now, if the curtain's light was off when the song started, a choreography fades in within 0.15 seconds.

## Rejected

- **Reading the song from Home Assistant's Spotify integration.** It has the id, but it needs another sign-in and asks Spotify only every 30 s.
- **A default delay of one second.** It would be wrong for most speakers, and a wrong delay looks like a fault in the show.

## Consequences

- If the speaker runs out of sound and repeats a part, it falls behind Spotify's position. The lights are then early until playback restarts. On the same day, the owner's A26 was 18 s behind after a few such moments. Curtain Studio cannot detect this, because Music Assistant does not report it.
- The search can go when Music Assistant's API gives the Spotify id. The recording exception can go when its relay passes on the sound of live sources.
