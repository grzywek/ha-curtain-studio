# The lights file, version 1

A lights file holds what the lamps and LED strips of one room do during a song, in up to three lighting modes: `calm`, `normal` and `party`. It goes with one choreography (docs/choreography-format.md), whose pictures it does not change. The worker writes it, Curtain Studio and the room preview play it. docs/adr/033 explains the design.

| Bytes | Content |
|---|---|
| 0–3 | `CSLT` |
| 4 | the version, 1 |
| 5–8 | the header length in bytes, big-endian |
| next | the header: a JSON object in UTF-8 |
| the rest | the light, compressed with zlib |

**The header:**

| Field | Meaning |
|---|---|
| `song` | `title`, `artist`, `duration` in seconds and `uris`, as in the choreography's file |
| `choreography` | the `made` time of the choreography this file belongs to |
| `made`, `by`, `designer`, `idea` | as in the choreography's file. `designer` is `automatic` when a program made the light from the pictures and the beats |
| `lights` | the lamps, in the order of the data: `{"id", "kind", "cells"}`. `kind` is `strip` or `spot`; `cells` is the number of colours along a strip, and 1 for a spot |
| `modes` | the lighting modes, in the order of the data: `{"id", "fps", "curtain"}`. `curtain` is optional: how many pictures a second the curtain has of its own in this mode |

`id` of a light is the `id` that the room file gives it (docs/room-file.md).

**The light** of each mode follows that of the mode before:

1. **The lamps:** `duration` × `fps` moments, rounded up. Each moment has three bytes (red, green, blue) for every cell of every light, in the order of `lights`. A strip begins at the end that the room file calls `from`.
2. **The curtain**, only if the mode has the field `curtain`: `duration` × `curtain` pictures, rounded up, in the form of the choreography file. They take the place of the choreography's pictures in this mode.

- **Time:** moment *n*, counted from 0, belongs to second *n* / `fps` of the choreography.
- **Between two moments,** a player mixes the bytes of both by the time between them.
- **Values of the lamps:** a byte *b* stands for the share (*b* / 255)² of the light that the lamp gives in this mode at most. So dark colours keep enough steps.
- **Values of the curtain:** linear light from 0 to 255, already corrected for the curtain, as in the choreography file.

**How bright a lamp gets** at a share of 1 is a setting of the room and not of the file:

| Mode | Its brightest light |
|---|---|
| `normal` | the lamp's `strength` |
| `calm` | 0.7 × `strength` |
| `party` | the lamp's `party`, or 5 × `strength` when it is missing, and never more than 1 |

A program that plays the file refuses it if its header is wrong or the data does not have the promised length. It ignores unknown fields, and it leaves lamps dark whose `id` is not in the file. A song has at most 15 minutes, a room at most 20 lights with together at most 600 cells. The whole file has at most 12 MB.
