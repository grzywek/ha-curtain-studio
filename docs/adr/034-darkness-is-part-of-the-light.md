# 034: Darkness is part of the light, and each mode has its own brightness

**Changed in part by docs/adr/035:** the strips keep a small light in dark stretches, the curtain pulses in Party, Brightness is split into three settings, and white in Calm has a setting of its own. **docs/adr/036** replaces how Party moves the lamps: no movements are added any more, and whole parts of a song are open or dark.

Date: 2026-12-29, changed on 2026-12-30. Status: accepted. Adds to docs/adr/033.

## Context

On the first evening with a real strip, the one under the cupboards, the owner found the room too bright. The best moments were those when only a few LEDs on the curtain were lit and the rest of the room was dark. Party was the worst mode: many colours all the time, and no club mood.

We calculated the light of 20 songs designed by an AI model, from the lights files and the room file (`tools/light_meter.py`). The numbers are medians, in lumens:

| Mode | Curtain | Strip under the cupboards | All planned lamps | Share of a song in which the room is dark |
|---|---|---|---|---|
| Normal | 3 | 9 | 77 | 13 % |
| Party | 3 | 28 | 312 | 20 % |

"Dark" means less than 5 % of the light of the song's brightest moments, counting the curtain and this one strip.

Through most of a Party song, the strip alone was about ten times brighter than the curtain. All planned lamps together would be about a hundred times brighter. The designers' brief had asked for light in every part of a song and called the first designs too dark. Within a song, the designs do follow the music: louder bars get more light (correlation about 0.8).

The owner also wants to choose how bright the room is. In Calm, he sometimes wants a bright room and sometimes an almost dark one. He hopes he won't have to adjust it all the time.

## Decision

**Curtain Studio decides when the lamps play, after the design is made.** `darkness.py` divides a song into open and dark stretches. In open stretches, which contain the strongest bars, the lamps play. In dark stretches, only the curtain plays.

A bar's strength is the amount of light the design gives the lamps and the curtain there. It is compared with the whole song and with the 40 seconds around it. This way the first refrain opens the room even if the last one is louder.

- **Normal:** the lamps come up within a beat and go out within a bar. In dark stretches, a weak glow stays. The curtain's pictures do not change.
- **Party:** the lamps are off in dark stretches. Open stretches work like this:
  - They are divided into phrases of about 8 bars.
  - Before each phrase, the lamps go off and the curtain goes almost dark for two beats. The light then returns at once, on the first beat of a bar.
  - Light is short (`party.py`). Lights come on at once and fade within about a beat, even if the design leaves them on. Movements in the design keep their path and rhythm.
  - A strip that would only shine gets a movement instead: a light runs along it, jumps, chases others, fills the strip or sparkles. The movement changes every 16 beats and doubles in speed at the end of a phrase. The whole strip flashes on the first beat of a bar.
  - The ceiling lamps take turns blinking with the beat. All of them flash on the first beat of a bar.
  - The design's colours and gradients all stay.
- **Limits:** every stretch lasts at least 6 seconds. If a dark stretch is longer than 45 seconds, the room opens at its strongest bar.

**Each mode has a Brightness, and Normal and Party also have a Darkness.** Both go from 0 to 100, and every mode remembers its own values.

| Setting | What it does | Values |
|---|---|---|
| **Brightness** | Sets how bright the lamps and the wired curtains are. A curtain on Bluetooth looks the same in all modes (docs/adr/033) | 50: a lamp is as bright as its setting in the room says. 100: it gives all its light. 0: it is off. Starts at 50 in every mode. |
| **Darkness** | Sets how much of a song the room is dark: 0.85 % of the song for each step | 0: the light plays as designed. Starts at 60 in Normal and 70 in Party. |

In Calm, colours get paler above a Brightness of 50, because a bright room in deep colours is not pleasant to sit in.

**The sliders are on the page, under the modes.** They are also available as two entities, *Lighting brightness* and *Lighting darkness*, and as fields of the action `set_lighting_mode`. A button on the wall can therefore set a mode and its brightness together.

**Songs without a lights file follow the same rule** as far as possible (`live_light.py`). The rest of such a song is unknown, so the limit between bright and dark is learned while it plays.

**The room preview does the same** (`frontend/room_dark.js`). Both versions must give the same results for the examples in `tests/fixtures/darkness.json`.

**Results with the first values**, for one strip and the same 20 songs:

| Mode | Share of a song in which the room is dark | Light kept in the brightest moments |
|---|---|---|
| Normal | 29 % | all |
| Party | 63 % | about half |

In Normal, the lamps are down for about half of a song. The weak glow and the curtain often give more than 5 % of the brightest light, so the room counts as dark less often.

## Consequences

- All finished songs and all universal choreographies change at once. No design has to be paid for again, and no file has to be sent again.
- The designer's idea for the lamps shows only in open stretches. In Party, a strip that the designer left shining gets a standard movement in the design's colours. The brief in the worker's repository tells the next designers about this.
- The numbers are calculated, not measured in the room. Only the owner can say whether 60 and 70 are right.
- Other lights in the room, such as ceiling lamps, are not touched. If they are on, a party is not dark.

## Rejected

- **One colour for each phrase in Party.** This was the first version, on 2026-12-29. The owner rejected it before seeing it: he wants less light, more movement and all the colours.
- **Making all lamps weaker.** The great moments would get weaker too, and the room would still not go dark.
- **Designing the light of all songs again.** That costs about 2.60 USD a song at list prices, and a design cannot follow a slider.
- **A light sensor.** Those that Home Assistant can read report every few seconds at best, and we already know what the lamps give. A sensor could still be useful for noticing how bright the day is.
- **A separate slider for the number of colours or the speed.** The owner does not want to adjust things all the time.
