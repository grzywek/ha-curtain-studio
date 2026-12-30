# 041: A light test with music of its own

Date: 2026-12-30. Status: accepted.

## Context

The owner now has a curtain, two strips and three Hue lamps, reached in three different ways. He asked for a test of about a minute that shows what each light can do, one after another, and then all of them in time with sound. It should be more than beeps: "you could compose something with a piano". It should repeat until he switches it off, and show whether the Hue lamps work and whether everything stays on the beat.

A song cannot answer that. Its light design decides what each lamp does, so nobody can tell whether a late, dim or dark lamp is a fault or intended.

## Decision

**The test plays like a song.** Music Assistant plays the sound on a speaker that has auto shows. If there are several, the user can choose. The light takes the same routes as in a song: the curtain's board gets its pictures ahead of time, the strips get their stream, and the lamps get commands through Home Assistant. A delay in the test therefore also happens in songs.

**One score makes both sound and light.** `light_test_score.py` holds the notes of a 64-second piece. From them, `tools/light_test/render.py` calculates the sound, a small piano and a soft drum; the result is in the repository. `light_test_light.py` makes the light from the same notes. An automated test compares the sound with the score.

| Bars | What happens |
|---|---|
| 0 to 13 | Seven turns of two bars. In each, one light shows red, green, blue, warm and cold white, a slow wave and four fast flashes, while the rest of the room is dark. The colours run along the strips and the curtain, so you can check direction and length. With fewer than seven lights, all of them share the remaining turns. |
| 14 to 29 | All lights play the piece. The curtain shows the notes like piano keys, the strips show the melody, and the ceiling lamps flash with the drum. |

**It repeats without a gap.** Home Assistant serves the loop ten times as one WAV file, which it puts together while sending. After these eleven minutes there is a short pause, because the test starts the file again.

**The listener detects when the sound is heard**, as for songs (docs/adr/031). For this, the repository stores the loudness of the piece in three bands. The light starts once the listener knows the position in the piece. Without a listener, the test uses the delay set for the speaker.

**It looks the same in every mode** and at every brightness setting, because it shows what the lights can do. It does not change the mode or its settings. Because of the fast flashes, Party's warning must be confirmed first.

**Nothing else controls the lights during the test.** Auto shows wait, and the test does not count as a played song. When it ends, every light returns to its earlier state. If somebody starts a song, the test ends and the song plays on.

## Consequences

- The sound adds 3 MB to the integration.
- A lamp in Home Assistant shows only two of the four fast flashes, because Curtain Studio sends it four commands a second and a flash takes two. This is a result of the test, not a fault in it.
- The test needs a curtain connected by wire, because the lamps only play next to a curtain's show (docs/adr/033).

## Rejected

- **The click track of the sync page.** It is made for tapping along, and nobody wants to hear it for long.
- **A recording of a real song.** Somebody else owns the rights.
- **Making the sound in Home Assistant.** Without numpy, the piano would take minutes.
- **MP3 or Ogg.** Both add silence at the ends of a file, so the loop would have a gap.
- **Only Home Assistant's own test actions for the light.** They would show that a lamp works, but not whether it is in time.
