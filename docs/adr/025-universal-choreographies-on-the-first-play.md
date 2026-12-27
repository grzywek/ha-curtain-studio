# 025: A listener draws universal choreographies while a song plays for the first time

Date: 2026-12-27. Status: accepted. Tested with a simulated curtain, player and listener. Changed by 026: the drawing starts with the song.

## Context

A universal choreography is a program that draws pictures for any song. The worker on the owner's computer runs it for a song only after the song has been analysed (docs/adr/017). On its first play, a song therefore shows only its scene. The owner plays most songs from playlists, many of them once: "I'll never see even the universal choreographies in sync". docs/adr/023 matched the scene to the song's beats. The owner then asked for more live information, so that universal choreographies work on the first play too.

The listener from docs/adr/023 hears each song a moment before the speaker plays it. It runs on a computer that also has the universal choreographies.

## Decisions

- **The listener draws, and Curtain Studio plays.** The choreographies are Python programs written by an AI. They need numpy and a sandbox, and Home Assistant has neither. The listener sends finished pictures, each with the time to show it. `live_drawing.py` describes the request.
- **The drawing replaces the scene.** The song starts with its scene. After about 8 seconds, when the listener has found the beat, the curtain fades to the drawing. If the pictures stop, it fades back to the scene.
- **Anything already made for the song comes first:** a saved show, its own choreography or a universal one that is already drawn. Curtains on Bluetooth keep the scene, because they are too slow for these pictures.
- **The owner's settings apply:**
  - *Scene* in the song's card turns drawing off for that song.
  - If the owner picked a universal choreography for the song, that one is drawn.
  - A choreography that is switched off is not used.
  - On *Automatic*, the song decides, by the same rule as in docs/adr/017.
- **The pictures are timed by the sound,** like the beats in docs/adr/023. A wrong speaker delay therefore does not put the drawing out of time with the music.
- **After a jump of more than 1.5 seconds, the drawing restarts from the new position.** Smaller differences come from Music Assistant, which reports the position of a Spotify song in whole seconds.
- **If a drawing gives no picture, Curtain Studio asks again, three times in all.** After that, the scene stays for the rest of the song.

## Consequences

- The drawing knows only what it has heard so far. It guesses when a chorus begins and how long a part lasts, so its scenes change at different places than in the drawing the worker makes later.
- Some songs get their Spotify address only after the first play. This changes the song's key, which the *Automatic* rule uses, so such a song can get a different universal choreography from then on.
- This works only with a listener that can draw. Without one, nothing changes.

## Rejected

| Option | Why |
|---|---|
| Drawing in Home Assistant with a simplified copy of each choreography | Every new choreography would need a copy, and the two would drift apart. docs/adr/017 rejected it for the same reason. |
| Analysing the first 30 seconds of the song, then drawing the rest | The later parts are not known yet. Every wrong guess would mean throwing the drawing away. |
| Fetching songs before they play, to analyse them in advance | Music Assistant's rules do not allow fetching streamed songs that nobody listens to. |
| Sending the listener's findings (parts, chords, loudness) and drawing from them in Home Assistant | Only the scenes of `prelude_rgb.py` can be drawn there, and they do not know what to do with a chorus or a chord. |
