# 035: Rhythm on the curtain, and a brightness for each kind of light

Date: 2026-12-30. Status: accepted. Changes docs/adr/034. How the small light runs is in docs/adr/036.

## Context

The owner tried version 2.31.0 with two strips and wrote that something is still missing for an immersive experience:

1. In Calm, more brightness brings a yellowish white. He wants a bright room in colours.
2. One slider changes the curtain, the strips and the lamps together. When one looks right, another can disappear.
3. In Party, the curtain shows no visible rhythm. It looks like a still picture.
4. The strips stop for a while and only play again after he moves the *Darkness* slider.

We checked points 3 and 4 with the song he had watched:

| What | In 2.31.0 | Now |
|---|---|---|
| Change in the curtain's light within a beat, in Party | 8 % | 69 % |
| Longest time without light on his strips, at his Darkness of 79 % | 43 s | 1.6 s |

At a Darkness of 100 %, the room had been dark for more than two minutes. Moving the slider only changed which bars were dark, so the strips seemed to wake up.

## Decision

- **The curtain pulses in Party** (`darkness.pulsed`). This applies to all choreographies, including finished ones.
  - The first beat of a bar is the brightest. The other beats give 70 % of that light.
  - After each pulse, the light falls to 15 to 50 % of the picture's own light within 0.35 seconds. The higher the Darkness, the deeper it falls.
  - A picture that already gets darker after a beat is not darkened again.
  - Above about 175 beats a minute, the curtain pulses on every second beat, so there are at most three pulses a second.
- **A dark stretch keeps one small light** (`party.quiet`).
  - It runs along the strips, on the beats in Party and once a bar in Normal.
  - It uses the design's colours or, where the design is dark, the clearest colour on the curtain.
  - One ceiling lamp glows in each bar.
  - Only the two beats before a phrase in Party stay completely black.
- **Each mode has a separate brightness for the curtain, the LED strips and the lamps in Home Assistant.**
  - Curtain: 100 % is the maximum and equals the brightness set for that curtain.
  - Strips and lamps: 50 % is still the brightness set for each of them, and 100 % is all their light.
  - The old single value is converted when Home Assistant starts, so the brightness stays as it was.
- **Calm gets brighter in its own colours** (`lamps.fuller`). Above 50 %, the designed colours get brighter as well as the strips. White is a setting of its own in Calm, *White* on the page and *White light* as an entity. It starts at 0.
- **The white LEDs only light up for colours close to white** (`wled_protocol.with_white`). Before, they gave the white part of every colour, and their warm white turned it yellowish. Clear colours still get a white value of 1, because at 0 WLED's setting *Dual* adds white by itself.

## Consequences

- *Curtain brightness*, *LED strip brightness*, *Lamp brightness* and *White light* replace the entity *Lighting brightness*. The strip and lamp entities appear only if such lights exist. The action `set_lighting_mode` still takes `brightness`, which sets all three at once.
- Every mode has up to five sliders. That is more to adjust, but the owner asked for it.
- The numbers come from calculations. Only the owner can say how they look in the room.

## Rejected

- **Leaving the rhythm to the designers.** Finished songs would stay as they are, and a design cannot follow the slider.
- **A pulse in Normal.** On 2026-12-22, the owner rejected a curtain that gets brighter and darker with every beat. In Party he misses it.
- **Shorter dark stretches.** The room would keep opening and closing, and the great moments would lose their contrast.
