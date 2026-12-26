# 016: A song's own choreography is a file of pictures, made on request

Date: 2026-12-26. Status: accepted. Built and tested with a simulated curtain and a simulated worker. It has not run on the real curtain yet.

## Context

The owner compared choreographies that AI models designed for single songs (`docs/plans/lights-with-music-2026-12-25.md`, *Which model designs*). They were made from recordings on his Mac and shown on a separate page. On 2026-12-26 he asked how to get them for any song, for example one he plays from Spotify through Music Assistant.

What exists already:

- Home Assistant records a song on its first full play and hands it to the analysis worker on the Mac. The worker returns a description of the song: beats, parts, words and chords (docs/adr/008).
- A song's scene follows the player's position and stays on the curtain when the beats arrive (docs/adr/015).

Limits:

- The recording must still be deleted once the song is analysed.
- A design takes about 10 minutes and uses up part of the owner's Claude or ChatGPT limit, so the worker cannot design every song that plays.
- The owner's Home Assistant has two slow cores and no numpy. It must not run programs that an AI model wrote.

## Decisions

### What is stored

- **A choreography is a file of finished pictures: 15 a second, for the whole song.** `docs/choreography-format.md` describes the file. Five minutes take 0.2 to 0.8 MB (15 files measured), and Home Assistant unpacks one in under 25 ms on the owner's Mac.
- **The pictures hold the light the LEDs get.** The worker corrects them for the curtain before sending them, so Home Assistant only plays them.
- **Files are in `curtain_studio/choreographies/` in Home Assistant's configuration folder**, so backups include them. The store `curtain_studio.choreographies` lists them, together with the owner's requests.
- **A choreography belongs to one recording of a song.** Home Assistant looks for a match in this order:
  1. The song's URI.
  2. The same title and artist, ignoring punctuation and case, with lengths at most 2 seconds apart.

  So a choreography made from a file also plays when the same recording comes from Spotify, and a live version keeps its own.

### Who asks for one

- **The owner asks for each song, in the panel.** Songs on a chosen playlist will follow later (slice 7 of `docs/plans/lights-with-music-2026-12-25.md`).
- **He can ask before the song is analysed.** The request then waits for the first full play.
- **The worker tries each request once.** If the design fails or takes longer than 3 hours after it started, the panel shows the reason and the owner decides whether to ask again. Automatic retries would use up his limit without his knowledge.
- **The last choreography stays until a new one arrives**, even when the owner asks for another version. He can switch it off, which brings back the scene.

### How it plays

- **It replaces the song's scene on the curtain.** The action type `choreography` follows the song like a scene does. Lights in the room keep the show that Curtain Studio drafts from the beats (docs/adr/006). If the owner has saved a show for the song, that show plays instead.
- **A curtain on Bluetooth still shows the song's scene.** It takes about 5 pictures a second in pure colours, and choreographies are made for 15 in full colour.
- **If a choreography arrives while its song plays, the curtain fades into it.**
- **The curtain shows the picture nearest to the song's position.** If pictures are late, Curtain Studio skips some to stay in time.

### What the worker keeps

- **It keeps a song's measurements.** The sound is deleted, as before. A designer works from these measurements: the description of the song, its loudness in three bands, its parts and the picture of its album cover. A new version needs no new recording.
- **If the measurements are gone, the worker says so.** Home Assistant then records the song again on its next play.

## Rejected

- **Designing every song that plays:** it would use up the owner's limits on songs he never asked for.
- **Sending the drawing program to Home Assistant:** unsafe, and too slow for its processor.
- **Storing only the differences between pictures:** the files got up to 27 % larger.
- **A separate list of songs on the Mac:** the owner would have to look in two places.
