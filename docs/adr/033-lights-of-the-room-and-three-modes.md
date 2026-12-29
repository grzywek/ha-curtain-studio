# 033: The room's lights are designed with the song, in three lighting modes

Date: 2026-12-29. Status: accepted. Replaces the track of docs/adr/019; its rules for safety and for the lamps' own delay stay.

## Context

Three ceiling lamps (Hue GU10) and three LED strips with separately coloured points are coming to the owner's room. In the 3D preview (docs/adr/029), the light that flows out of the curtain's picture worked surprisingly well. Two wishes followed:

- Whoever designs a choreography should know these lamps and strips and use them to the full.
- There should be three lighting modes: **calm** stays in the background, with slow and blurred movement and no sudden darkness, so that people can talk. **Normal** is what plays today. **Party** uses everything the system can do, and the whole flat may flash.

docs/adr/019 planned one colour for each of seven places in the room, made from the pictures. That is too coarse for strips with up to 70 colours, along which light can run.

## Decision

- **The light of the room is a file of its own** (docs/lights-format.md) beside the choreography. It has the lamps' colours for each mode. The choreography's pictures stay as they are, so choreographies that the owner likes keep playing.
- **It is made for the lamps of the room file**, by their ids. The designers get each lamp's place, its length and how fast it can follow. All five sockets in the ceiling get light, also those without a bulb, so a new bulb needs nothing else.
- **Two ways to make it:**
  - *Designed:* the AI model that designs a choreography designs the light with it. For a finished choreography, a shorter run designs only the light.
  - *Automatic:* a program makes it from the pictures and the beats, without an AI model. It is there for every choreography at once, and a designed file replaces it.
- **The curtain takes part in the modes.** In calm, it shows a softened version of the pictures, which is in the file too. In normal and party, it shows the choreography's own pictures unless the designer made others.
- **Calm is guaranteed.** Whatever a designer writes, the worker limits how fast the calm light may change and how dark it may get.
- **Speed belongs to the lamp.** The file always has the full movement. A lamp behind Zigbee gets a few commands a second from it, chosen so that beats come first, and a strip gets everything.
- **Strips play over the network with stock WLED**, which returns to its earlier state by itself when the stream ends. Hue lamps start on Zigbee through Home Assistant, without a bridge. The bridge's fast mode of docs/adr/019 can be added later without touching the files.
- **The mode is one setting** in Home Assistant, which people and automations can change during a song.
- **Flashes:** calm has none, and normal keeps the limit of 3 a second. In party, short bursts may be faster. Before party plays on real lamps for the first time, the owner confirms a warning, because fast flashes that fill the room can trigger seizures in people with photosensitive epilepsy.

## Rejected

- **Three designs for each song:** three times the cost, and the modes would not look like the same song.
- **Making the modes only by dimming and filtering one light:** party needs movements that normal does not have.
- **Putting the light into the choreography's file:** a new light would mean sending the pictures again, and older versions of Curtain Studio refuse data they do not know.
- **Our own firmware for the strips:** WLED knows the strip's chip with its two whites, and ESPHome's strip driver does not. Our board's advance playback (docs/adr/032) may become worth it if the network makes the strips stutter.
