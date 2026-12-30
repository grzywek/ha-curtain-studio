# 041: A light test with music of its own

Date: 2026-12-30. Status: accepted, and changed the same evening after the owner had seen and heard it.

## Context

The owner now has a curtain, two strips and three Hue lamps, reached in three different ways. He asked for a test of about a minute that shows what each light can do, one after another, and then all of them in time with sound. It should be more than beeps: "you could compose something with a piano". It should repeat until he switches it off, and show whether the Hue lamps work and whether everything stays on the beat.

A song cannot show this. Its light design decides what each lamp does, so nobody can tell whether a late, dim or dark lamp is a fault or intended.

## Decision

**The test plays like a song.** Music Assistant plays the sound on a speaker that has auto shows. If there are several, the user can choose. The lights are controlled the same way as in a song, so a delay in the test also happens in songs:

- The curtain's board gets its pictures ahead of time.
- The strips get their stream.
- The lamps get commands through Home Assistant.

**One score makes both sound and light.** `light_test_score.py` holds the notes of a 70-second piece. From them, `tools/light_test/render.py` makes the sound and `light_test_light.py` makes the light. The sound carries a fingerprint of its score, and an automated test checks that the two match.

| Bars | What happens |
|---|---|
| 0 to 2 | All lights are off. The piano begins alone. |
| 3 to 16 | Seven turns of two bars, starting with the curtain. In each turn, one light shows red, green, blue, warm and cold white, a slow wave and four fast flashes. The rest of the room is dark. Colours run along the strips and the curtain, so you can check direction and length. With fewer than seven lights, all of them share the remaining turns. With more, the last ones share a turn. |
| 17 to 32 | All lights play the piece. The curtain shows the notes like piano keys, the strips show the melody, and the ceiling lamps flash with the drum. |

**The lights go off before the first sound.** The test begins as soon as the speaker's player reports that it is playing. On the owner's speaker, that is about two seconds before anybody hears it.

In the first version, the lights waited until the listener, a program that hears the same sound as the speaker, knew the position in the piece. That took several seconds: the room kept its everyday light, and the curtain missed its turn. Now the listener finds the position during the three dark bars, and the lights move there unseen (docs/adr/031). For this, the repository stores the loudness of the piece in three bands. Without a listener, the test uses the delay set for the speaker.

**A real piano.** The first version generated the piano sound in code, and it sounded cheap to the owner. Now `render.py` uses the sampled grand piano of Logic Pro on the owner's Mac. Pad, bass, drums and hall are still generated. Logic's licence lets you use its sounds in your own music and publish that music, but you may not pass on single sounds. So the samples stay out of the repository.

**It repeats without a gap.** The loop is an MP3 without a header. It is a whole number of MP3 frames long, and no frame needs data from the one before, so the loop can follow itself. Home Assistant serves ten repeats as one file, which it puts together as it sends it. After these twelve minutes there is a short pause, because the test starts the file again.

**It looks the same in every mode** and at every brightness setting, because it shows what the lights can do. It does not change the mode or its settings. Because of the fast flashes, the user must first confirm the warning for the mode Party.

**Nothing else controls the lights during the test.** Auto shows wait, and the test does not count as a played song. When it ends, every light returns to its earlier state. If somebody starts a song, the test ends and the song plays on.

## Consequences

- The sound adds 2 MB to the integration. Making it again needs a Mac with Logic Pro and ffmpeg.
- A lamp in Home Assistant shows only two of the four fast flashes. Curtain Studio sends each lamp four commands a second, and a flash takes two. The test is showing a real limit here, so this is not a fault in the test.
- The test needs a curtain connected by wire, because the lamps only play next to a curtain's show (docs/adr/033).

## Rejected

- **The click track of the sync page.** It is made for tapping along, and nobody wants to hear it for long.
- **A recording of a real song.** Somebody else owns the rights.
- **Making the sound in Home Assistant.** Without numpy, the piano would take minutes.
- **A compressed WAV file.** The first version was one, in mono at 32 kHz. In stereo it would be more than 6 MB.
- **Silence at the beginning of the file, to have time for switching off.** Music Assistant can cut silence between two titles, and the lights would then be early.
- **Only Home Assistant's own test actions for the light.** They would show that a lamp works, but not whether it is in time.
