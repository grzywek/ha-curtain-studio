# 038: The beat is brightness, and it is shared out

Date: 2026-12-30. Status: accepted. Replaces the second rule of docs/adr/036, and the small light from docs/adr/035.

## Context

With docs/adr/036, light shot out of the curtain along the strips on every beat. The owner listened to one song with it and wrote:

- These movements in time with the beat are hard to bear, in Normal too, and boring by the middle of the song.
- The beat can be shown in other ways, for example with more brightness.
- The lights could share the work: one marks the beat, while the others only breathe with it and follow the choreography.

We counted the share of beats on which a light ran along his two strips, in Party:

| | As designed | With docs/adr/036 | With this decision |
|---|---|---|---|
| Five songs | 9 to 42 % | 78 to 91 % | 0 to 3 % |

## Decision

**Nothing moves because of a beat.** In Party, still light brightens on the beat and fades until the next one. Movement that is part of a design stays as it is.

**One side of the room marks the beat, the other breathes** (`party.roles`). The two sides are the curtain on one hand, and the strips and lamps on the other:

| Situation | Who marks the beat |
|---|---|
| The design of one side already shows the beat | That side; the other fades by only 15 % |
| Neither design shows it | They take turns from part to part; the same part always has the same roles |
| The strongest part | Both |
| The room is dark | The curtain, more gently, and only in every second kind of part (a verse, a bridge); in the others, nobody |

The pauses are deliberate: people stop noticing a beat that is shown from the first second to the last.

**The strips continue the curtain's picture.** The worker now also draws what lies beyond the curtain's edges, and the lights file names the strips that show it (`wings`). They keep playing when the room is dark, with less light.

**Other strips show the edge of the picture while the room is dark** (`party.Glow`). They take the colours of the curtain's nearer edge, weak, slow and without the beat, so they do not seem to have stopped.

**The room opens and closes from the curtain.** When a strong part begins, light fills the strips from the curtain's side. When it ends, the light goes back there. This happens a few times in a song.

**Songs without a lights file** follow the same rules in `live_light.py`: the picture flows out of the curtain, and the beat is brightness.

## Consequences

- All finished songs change at once. Those with `wings` need a new lights file, which the worker makes without an AI program.
- In a room without strips, the curtain marks the beat all the time, because nothing else can.
- Party is calmer than before. A song that needs more must get it from its design.

## Rejected

- **Fewer of the same movements,** for example only on the first beat of a bar. The movement would still have no reason in the song.
- **A setting for who marks the beat.** The answer is different in every part of a song.
