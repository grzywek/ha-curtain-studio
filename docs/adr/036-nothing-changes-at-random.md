# 036: The room grows out of the curtain, and nothing changes at random

Date: 2026-12-30. Status: accepted. Replaces the rules for the lamps in Party from docs/adr/034. **Its second rule, light that shoots out of the curtain on every beat, was replaced by docs/adr/038 on the same day.**

## Context

After an evening with two strips, the owner wrote that the curtain is the best part so far. The strips work in slow songs and in some moments of club songs. At times, though, their movements and colours seem to change at random, like a machine. He would prefer to simply spread the curtain onto the strips, with lamps that blink in time.

We measured six songs in Party, on his two strips:

| What | As designed | In 2.31.0 | With this decision |
|---|---|---|---|
| How similar the light is when a part of the song comes back (1: the same) | 0.62–0.90 | 0.26–0.62 | 0.46–0.81 |
| Flashes that come on a beat | 76–94 % | 58–89 % | 89–99 % |
| Colour change from bar to bar inside a part (0: none) | 0.03–0.35 | 0.05–0.52 | 0–0.30 |

So the designs were mostly in order, and Curtain Studio disturbed them in three ways:

- It replaced still light with movements that changed every 16 beats.
- It counted beats to make strips and lamps take turns.
- It cut the song into phrases without knowing its parts.

## Decision

**Curtain Studio adds no movements of its own.** In Party, the strips and the other lamps follow two rules (`party.py`):

1. **One pulse for everything.** Light that moves in the design stays as it is. Still light is brightest on the beat and fades until the next one, exactly like the curtain.
2. **One gesture from the curtain.** On each beat, light shoots out of the curtain along every strip and is gone by the next beat.
   - If the design keeps a strip still for the whole song, the strip shows its own colours this way.
   - While the room is dark, the strips show only a short, weak version. It has the main colour of the curtain's nearer side in this part of the song. On the first beat of a bar, it has the curtain's second colour, the one that contrasts most with the main one.
   - In Normal, only this weak version runs, on every second beat.

**Whole parts of a song are open or dark** (`darkness.stretches`). Parts that sound alike are treated alike, so every refrain opens the room. The part names come from the lights file. If a file has none, the song is still divided by its bars. In Party, everything goes black for two beats only when the room opens after a dark part.

**The designers plan the room first.** The brief in the worker's repository asks for at most three gestures in a song. Each belongs to one voice of the music, and the same part always gets the same gesture. The worker's check measures how well a design follows this.

**Songs without a lights file** keep one colour for the light that runs through the room, instead of two that take turns.

## Consequences

- All finished songs change at once, and no design has to be paid for again. Most older designs keep the strips still, so they get the simple gesture the owner described.
- The worker can add part names to older files without a new design.
- The Darkness setting works in steps, because it switches whole parts.
- The measurements show order, not beauty. Only the owner can judge the result.

## Rejected

- **Playing the curtain's edge on the strips all the time, for every song.** This is the simplest version, but it would throw away the designs in which the room has a part of its own.
- **More and better movements to choose from.** A program that chooses movements does not know why, and people notice it.
- **A setting for the kind of movement.** The owner would have to find out what fits each song.
