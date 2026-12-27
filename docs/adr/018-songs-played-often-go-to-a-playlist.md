# 018: Songs that are played often go to a playlist

Date: 2026-12-27. Status: accepted. Built and tested with a simulated curtain, worker and Music Assistant; not tried on the real ones yet.

## Context

The owner keeps a playlist called *Curtain Studio* for songs that deserve their own choreography (slice 7 of `docs/plans/lights-with-music-2026-12-25.md`). He wants songs to be added automatically after a set number of plays within a week or a month.

## Decisions

### Counting

- **Only songs on players with auto shows count**, because Curtain Studio sees no other plays.
- **A play counts after half of the song or 4 minutes of listening**, whichever is less. Pausing is fine, but skipped parts do not count. Each start of a song counts at most once.
- **Two recordings of one song count together** if title and artist match, ignoring case and punctuation.
- **The period is the last 7 or 30 days**, counted back from now. With calendar weeks, the count would start again every Monday.
- **Curtain Studio keeps the times of plays for 30 days**, with the song's title, artist and URI.

### The playlist

- **The setting is off until the owner chooses a playlist.** The default is 3 plays in 30 days; he can choose 2 to 20 plays.
- **Music Assistant adds the song**, so it also appears in the playlist on Spotify. Curtain Studio first checks whether the song is already there.
- **A song is added once.** If the owner removes it, it stays out.
- **The panel shows** which songs were added, which are close to the required number of plays, and why adding a song failed. After a failure, Curtain Studio tries again the next time the song is played.
- **A button adds the playing song at once.** It also shows whether Music Assistant may change the playlist.

### Choreographies for the songs on the playlist

- **A second switch, off by default, gives songs on this playlist their own choreography.** By switching it on, the owner requests these choreographies in advance. This is an exception from docs/adr/016, where he asks song by song.
- **There is a daily limit on designs, 2 by default** (1 to 10), because each choreography uses part of the owner's AI limit. It counts the designs that the worker gets on one local calendar day. Limiting only requests is not enough. A request for a song that is not analysed waits until the song's next full play, so requests pile up. If the owner then plays ten of these songs in one day, ten designs could start.
- **Curtain Studio marks the requests it makes for the playlist.** The daily limit applies only to these. The owner's own requests do not wait for it and do not count. If the owner asks for a song whose marked request is waiting, it becomes the owner's own request.
- **The same limit applies to the number of requests made each day**, so the list stays short. If a request is waiting because of the limit, the panel says so.
- **Switching the setting off pauses the marked requests that have not started.** Switching it on again lets them continue. A design that has already started is finished, because it is paid for.
- **Each song gets one attempt.** If it fails, or if the owner deletes or cancels the choreography, only he can ask again.
- **A song that is not analysed yet** waits for its next full play, as in docs/adr/016.

## Rejected

- **Music Assistant's own play counts:** they have no times, so they cannot show how often a song was played within a month.
- **Counting every start:** songs skipped after a few seconds would reach the playlist.
- **A daily limit on requests only:** requests for songs that are not analysed pile up, and one day of listening could start many designs at once.
