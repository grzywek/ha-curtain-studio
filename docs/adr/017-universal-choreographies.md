# 017: Universal choreographies are drawn for each song by the worker

Date: 2026-12-27. Status: accepted. Built and tested with a simulated curtain, worker and Music Assistant; not tried on the real ones yet.

## Context

The owner wants four choreographies that go with any song. In Curtain Studio he wants to preview them, switch them on and off, and change to another one while a song plays. He also wants to preview, delete and redo a song's own choreography there (docs/adr/016).

A universal choreography is a Python program written by an AI model. It reads the analysis of a song (beats, parts, loudness, chords, words) and draws every picture. Home Assistant must not run such a program, and has no numpy. The worker can draw all pictures of a song in a few seconds, without using the owner's AI limit.

## Decisions

### Where they come from

- **The programs stay on the Mac**, in `<data folder>/universal/<id>/`:
  - `piece.py`: the program
  - `idea.md`: its first line is the name
  - `piece.json`: `designer` and `made`

  The id has 1 to 20 characters from `a-z`, `0-9` and `-`. The version is the start of the SHA-256 of `piece.py`, so a changed program is drawn again.
- **The worker draws them for each analysed song** and sends one file per song and choreography. The file uses the format of docs/adr/016, with one more header field, `universal`. It has its own address in the worker API, because an older Curtain Studio would mistake it for the song's own choreography. `docs/choreography-format.md` describes the requests.
- **Home Assistant says what is missing.** The worker lists the universal choreographies it has, and Home Assistant answers with the next song to draw. This happens only when no analysis or requested design is waiting.
- **The 40 most recently played songs keep their files.** The four drawings of a 4-minute song take 4.3 MB (measured), so 40 songs take about 170 MB. More would make Home Assistant's backups too large, because they contain this folder. When another song plays, the song that has gone unplayed the longest loses its files. Drawing them again costs nothing.
- **A choreography that is switched off is not drawn.** Its existing files stay until their song is no longer among those 40.

### Which one plays

Each song has a choice, `pick`:

| Choice | What plays |
|---|---|
| Automatic (default) | the first available: the song's own choreography if switched on, a universal one, the scene |
| The song's own | the song's own choreography |
| A universal one | the chosen universal choreography |
| Scene | the scene, as for a song without a choreography |

- **Automatic picks the universal one by the song**, so a song looks the same each time and different songs look different. It picks only from those that are switched on and drawn for this song.
- **A choice that cannot play falls back to Automatic**, for example when its file is missing. The panel says so.
- **The choice can change while the song plays.** The curtain fades to the new one at the same place in the song. Curtain Studio remembers the choice for this song.
- **Drawings that arrive while their song plays** replace the scene. If a choreography is already playing, it continues.
- **The first play shows only the scene**, because the song is not analysed yet.
- **Two rules stay the same:** saved shows come first, and a curtain on Bluetooth shows the scene.

### What the owner can do with a song's own choreography

- **Preview** the whole song: play, pause and move to any place. The panel fetches the pictures in pieces.
- **Delete** it. The panel asks first, because this cannot be undone. The song then plays as Automatic without its own choreography.
- **Make it again**, with a wish. As before, the old one stays until the new one arrives.

**A choreography that was sent by hand has no URI.** It takes on the song's URIs and key the first time the song plays. Otherwise a new version would wait forever for a recording that is kept under another key.

## Rejected

- **Porting the four to plain Python inside Curtain Studio:** they would also work on the first play. But every new one would need a port, and they would lose what the analysis knows about the song.
- **Drawing a song when it starts:** the Mac may be asleep, and the drawing arrives only after the worker's next question, up to a minute later.
- **Choosing at random on each play:** the owner could not find again what he liked.
