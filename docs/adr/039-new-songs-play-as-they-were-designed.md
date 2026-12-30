# 039: New songs play as they were designed

Date: 2026-12-30. Status: accepted. Limits docs/adr/034 to 036 and 038 to songs that were designed before.

## Context

Since docs/adr/034, Curtain Studio has changed the light of the room after the design: when the lamps play, how the beat shows and what the strips do in the dark. Each change answered something the owner had said, and each brought a new complaint. He asked whether so many rules leave any room for creativity. The curtain, which he likes best, is played exactly as it was designed.

## Decision

**A lights file can say that it plays as designed** (`as_designed`). For such a song, Curtain Studio adds no beat, no darkness and no movement, on the curtain or on the lamps. The designer makes all three modes.

**Darkness is contrast there.** At 50, the light is as designed. Above that, dim light gets darker and the brightest light stays. Below it, dim light gets brighter. The time at which something happens does not change. The brightness settings work as before.

**Older songs, universal choreographies and songs without a lights file** keep the rules of docs/adr/034 to 038, because their light needs them.

## Consequences

- The quality of the room depends on the design alone. The brief for the designers is in the worker's repository (its docs/adr/019).
- The limits for people's eyes stay in the worker's check: flashes in Normal and Party, and sudden changes in Calm.

## Rejected

- **Playing the older songs as designed, too.** The first of them were designed with far too much light, and the rules were made for them.
