# 040: In Party, light flashes and is gone

Date: 2026-12-30. Status: accepted. Changes docs/adr/034 and 039 for Party above a Darkness of 50.

## Context

The owner ran Party with *Darkness* at 100 % on a curtain, two strips and three ceiling lamps. He wrote that the room was still too bright. Turning the lights down only gave him less light. He wanted larger changes in brightness and faster flashes. The ceiling lamps glowed and got only a little brighter on the beat.

We measured twelve songs that play as they were designed (medians):

| What | As designed | Before, at Darkness 100 | Now, at Darkness 100 |
|---|---|---|---|
| Mean light of his strips, as a share of all their light | 9 % | 6 % | 3 % |
| Share of a song in which a ceiling lamp is dark | 62 % | 78 % | 96 % |
| Light of a ceiling lamp in the brightest hundredth of a song | 64 % | 49 % | 71 % |

There were three causes:

- For these songs, Darkness only changed the contrast. It also took light from the flashes, because hardly any flash is designed at full light.
- The designs let light fade for up to two seconds, and it fills the room during that time.
- A lamp that was dark for less than two seconds went to its lowest brightness instead of switching off.

## Decision

**In Party, Darkness from 50 to 100 removes steady light and strengthens flashes** (`struck.py`). There is no new mode for this.

- **Steady light goes.** Each point of a strip and each lamp loses the mean of its light over the last 0.17 seconds. Light that has just come on keeps its full strength.
- **The strongest tenth of a lamp's hits get all the light** that the lamp gives in Party with the brightness that is set. Weaker hits are dimmer.
- **Every song gets equally dark.** This was the owner's idea: add up the light of all lamps at each moment, and over the whole song, and use the sum as the measure for a mode. At 100, the strips and lamps in his room together give 2 % of their full light on average. Curtain Studio dims weak hits until the song reaches that level. Before, one song had almost twice the light of another.
- **Strips keep a glimmer** where the design has light, one step above dark. On 2026-12-29, strips that were dark for 43 seconds looked broken to him (docs/adr/035).
- **The curtain keeps its pictures.** They get darker between the hits of its design, and their brightest moments stay.
- **Lamps in Home Assistant are switched off between two flashes** in Party.

This also applies to songs that play as designed. Lights that the designer left dark stay dark, and the timing does not change. At 50, such a song plays exactly as it was designed.

**Older songs and universal choreographies** first get the rules of docs/adr/034 to 038 as at a Darkness of 50, and then the rules above. With the old rules at 100, whole parts of a song would be closed, and the strips would show nothing for up to a minute.

**Songs without a lights file** follow the same idea in `live_light.py`: light fades within 0.17 seconds after the beat, and a ceiling lamp flashes on the first beat of a bar.

## Consequences

- Darkness 100 is a dark club. For Party as it was designed, set it to 50.
- A design with slow light has few hits, so its strips only glimmer for a while.
- A lamp on Zigbee cannot flash for less than about a quarter of a second, because Curtain Studio sends it four commands a second. The Hue bridge has a faster way (docs/adr/019).
- The room preview follows the same rules.

## Rejected

- **A fourth mode, "Club".** Party was meant to be this from the start. Every song, switch and design would need the fourth mode too, and the slider already goes from as designed to a dark club.
- **Only more contrast.** It cannot tell a flash from a glow of the same brightness.
- **Designing the songs again.** There are more than 100, and a design costs about 2.60 USD at list prices.
