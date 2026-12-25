# A curtain by wire (2026-12-25)

Status: started. The owner approved the direction on 2026-12-25, after comparing Bluetooth and the wire on the preview page. Why the wire: `docs/adr/013`.

## Goal

The curtain follows a song smoothly, on the beat, with the cover's true colours, soft waves and fading sparks. Songs from Music Assistant and Wokal share the same look.

## Steps

1. **Try it on one curtain.**
   - Install ESPHome with the curtain's component, wire the curtain and check the test pictures. Then watch a song (`firmware/esphome/README.md`, `tools/try_by_wire.py`).
   - The owner watches the curtain itself and chooses the movements he wants.
   - If the pictures flicker or the colours are wrong, stop here until the reason is known.
2. **A second connection in Curtain Studio.**
   - You can add a curtain by choosing its ESPHome light.
   - Everything that exists today works on it: effects, gallery, text, playlists, the schedule and shows.
   - Pictures keep today's colours in this step. All LEDs change at once instead of 79 at a time.
   - Actions that only the Bluetooth controller knows (its scenes and its music mode) are hidden.
3. **True colours for songs.** The look `ground` draws red, green and blue on a curtain by wire, and today's hues on a Bluetooth one. One song fades into the next.
4. **Movement on the beat.** This uses the style chosen in step 1. Beats come from Wokal's song-metronome (this needs an OpenSpec change in Wokal, not written yet) and Music Assistant's MilkDrop relay. Without beats, the colours flow calmly.
5. **The garage curtain,** if the owner wants it. It needs its own ESP32.

## What each step must show before the next

| Step | Check |
|---|---|
| 1 | Red, green, blue and white are right, the letter F in the last test picture is readable, and a song plays for a minute without flicker |
| 2 | The whole test suite passes, and every type of action has been tried on the real curtain |
| 3 | The covers the owner judged on 2026-12-23 (gold letters, cream wall, grey wall) look right to him |
| 4 | The owner watches a song he knows, and the movement falls on the beat |
| 5 | The checks of step 1, on that curtain |

## Not planned

- Detecting beats live from the speaker (Beat This! Live) remains a later experiment.
