# 019: Lights in the room get their own track in a choreography

Date: 2026-12-27. Status: proposed. To be built after 2.18.0, when the lamps have arrived.

## Context

The owner is buying Philips Hue lamps: first three GU10 for the ceiling of the room with the curtain, later more for the whole flat. He will have a Hue Bridge. The lamps should complement a song's choreography, whether it is the song's own or a universal one (docs/adr/016, 017), and bring the beats into the room. Existing choreographies must work without a redesign.

Room lights already play in shows through Home Assistant, with a limit on commands per second (docs/adr/005, 006).

## Decisions

### The track

- **The lights have their own track**, next to the curtain's pictures. The pictures stay as they are.
- **The track describes places, not lamps.** The room has six: left, middle and right, each near the curtain and far from it. A seventh, "elsewhere", covers other rooms. The owner gives each lamp a place, and a new lamp needs nothing else.
- **It holds one colour for each place, 15 times a second**, at the same rate and on the same clock as the pictures. It is an optional part of the choreography file.
- **The worker makes it from the pictures and the beats, without an AI model.** It uses the picture's palette, mostly the colours the curtain shows little of at that moment, so the room complements the curtain. Each beat brightens the light a little, and the first beat of a bar brightens it more. When the curtain goes dark, so does the room.
- **A designer can write the track instead.** It then replaces the one made from the pictures.
- **Without a track, the lights play what Curtain Studio drafts from the beats**, as today.

### How it reaches the lamps

- **First, through Home Assistant**, which works with lamps of any maker. The runner picks the most important moments, starting with the first beat of each bar, and stays within each lamp's command limit.
- **Later, through the bridge's fast mode (Hue Entertainment)** for the room with the curtain. Curtain Studio sends the bridge the colours of all lamps as one stream. Philips allows 10 lamps in an area and one active area for each bridge. Further lamps and lamps of other makers in this room stay with Home Assistant.
- **Other rooms always use Home Assistant.**
- **Each lamp has its own delay setting**, like other lights in shows.

### Safety and order

- **When the music ends, the lamps return to their previous state.**
- **Lamps keep the limit of 3 flashes a second**, because faster flashes of light that fills the whole view can trigger seizures in people with photosensitive epilepsy.
- **If somebody switches off or changes a lamp during a song, the show leaves it alone** until the next song.

## Open

The first and the third question were answered in docs/adr/043.

- How can Home Assistant open the encrypted connection (DTLS with a shared key) without a new dependency?
- How many changes a second do the lamps really show? This has to be measured on the three GU10.
- How does the bridge treat other apps while the fast mode runs?

## Rejected

- **Adding lamps to the pictures:** every choreography would have to be redesigned.
- **A track for single lamps:** it would have no colours for a new lamp.
- **Letting the lamps listen to the music themselves:** docs/adr/001 rejects this for the curtain. The analysis knows the beats before they come.
