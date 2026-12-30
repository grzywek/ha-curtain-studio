# The lights file, version 1

A lights file describes what the lamps and LED strips of one room do during a song, in up to three lighting modes: `calm`, `normal` and `party`. It belongs to one choreography (docs/choreography-format.md) and does not change that choreography's pictures. The worker writes the file; Curtain Studio and the room preview play it. docs/adr/033 explains the design.

The file does not describe the lamps themselves. Their place and length are in the room file, and how each one is connected is a setting in Curtain Studio.

| Bytes | Content |
|---|---|
| 0–3 | `CSLT` |
| 4 | the version, 1 |
| 5–8 | the header length in bytes, big-endian |
| next | the header: a JSON object in UTF-8 |
| the rest | the light of all modes, compressed with zlib as one stream |

**The header:**

| Field | Meaning |
|---|---|
| `song` | `title`, `artist`, `duration` in seconds and `uris`, as in the choreography file |
| `choreography` | the `made` time of the choreography this file belongs to |
| `made`, `by`, `designer`, `idea` | as in the choreography file. `designer` is `automatic` when a program made the light from the pictures and the beats |
| `lights` | the lamps, in the order of the data: `{"id", "kind", "cells"}`. `id` is the lamp's `id` in the room file (docs/room-file.md). `kind` is `strip` or `spot`. `cells` is the number of colours along a strip, and 1 for a spot |
| `modes` | the lighting modes, in the order of the data: `{"id", "fps", "curtain"}`. `curtain` is optional: the pictures per second when this mode has its own curtain pictures |
| `parts` | optional: the parts of the song in order, as `[start, letter]`. Parts that sound alike have the same letter. Curtain Studio opens and darkens the room with them (docs/adr/036) |
| `as_designed` | optional: `true` if the designer made the beat and the darkness. Curtain Studio then plays the light as designed. The setting *Darkness* still changes its contrast (docs/adr/039), and above 50 in Party it removes steady light (docs/adr/040) |

**The light** is stored one mode after another. Each mode contains:

1. **The lamps:** `duration` × `fps` moments, rounded up. Each moment has three bytes (red, green, blue) for every cell of every light, in the order of `lights`. A strip begins at the end that the room file calls `from`.
2. **The curtain**, only if the mode has the field `curtain`: `duration` × `curtain` pictures, rounded up, in the form of the choreography file. In this mode, they replace the choreography's pictures.

How to read the data:

- **Time:** moment *n*, counted from 0, belongs to second *n* / `fps` of the choreography, and picture *n* of the curtain to second *n* / `curtain`.
- **Between two moments or pictures:** a player mixes the bytes of both, according to the time between them. The first one also holds before the song begins, and the last one after its end.
- **Lamp values:** a byte *b* means (*b* / 255)² of the lamp's brightest light in this mode. The square keeps enough steps for dark colours.
- **Curtain values:** linear light from 0 to 255, already corrected for the curtain, as in the choreography file.

**A lamp's brightest light** is a setting of the room, not of the file:

| Mode | Brightest light |
|---|---|
| `normal` | the lamp's `strength` |
| `calm` | 0.7 × `strength` |
| `party` | the lamp's `party`, or 5 × `strength` if it is missing. Neither is more than 1 |

These values apply when the mode's setting *LED strips* or *Lamps* is 50 %. In `normal` and `party`, Curtain Studio also keeps the room dark during the weaker parts of a song, with one small light on the strips. The setting *Darkness* controls how much. docs/adr/034 and 035 describe this settings.

**A program that plays the file:**

- refuses it if it does not start with `CSLT`, has another version, exceeds a limit below, has a wrong header, or if the data does not have the expected length
- refuses it for a choreography whose `made` time is not the file's `choreography`
- makes the light itself, from the pictures, for a mode that the file does not have
- ignores unknown fields
- if a strip's `id` is not in the file, gives it the light of the previous strip on the same WLED controller
- if any other lamp's `id` is not in the file, leaves it dark

**Limits:**

| Item | Maximum |
|---|---|
| Song | 15 minutes |
| `fps` | 60 |
| Room | 20 lights, with 600 cells in total |
| Whole file | 12,000,000 bytes |
| Its light, unpacked | 200,000,000 bytes |

## The worker's requests

These requests are part of the worker API, version 1 (`/api/curtain_studio/worker/v1`), and need its token.

| Request | Meaning |
|---|---|
| `GET lights/missing` | returns `{"missing": [{"id", "made"}]}`: the choreographies without a lights file, or with one for an older version, the newest first. `id` is the song's key, with `:` and the id of the universal choreography for one of its drawings. For a drawing, there are two more fields: `version`, the version of the program that drew it (a string), and `cover`, how much of its colours comes from the album cover (0 to 1, or null if the worker chose). The lamps need the light of the same program with the same colours, or they do not match the curtain. A stand-in and an analyst get an empty list while the main worker does this work. |
| `POST lights/<id>` | sends a lights file as the body. Returns 200 with `{"stored": id}`, 400 with `{"errors": [...]}`, or 413 if the file is too large |

An older Curtain Studio answers 404 to both. The worker then keeps its lights files and sends them after an update.
