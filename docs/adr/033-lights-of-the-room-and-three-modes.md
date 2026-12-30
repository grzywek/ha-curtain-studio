# 033: The room's lights are designed with the song, in three lighting modes

Date: 2026-12-29. Status: accepted. Replaces the separate light track that docs/adr/019 planned. That decision's rules for safety and for the lamps' own delay stay.

## Context

The owner's room is getting three ceiling lamps (Hue GU10) and three LED strips with separately coloured points. In the 3D preview (docs/adr/029), the light flowing out of the curtain's picture worked surprisingly well. Two wishes followed:

- Whoever designs a choreography should know these lamps and strips and use them to the full.
- There should be three lighting modes:

| Mode | What it does |
|---|---|
| **Calm** | Stays in the background so that people can talk: slow, blurred movement and no sudden darkness |
| **Normal** | What plays today |
| **Party** | Uses everything the system can do; the whole flat may flash |

The same night, the owner added that the mode applies to all the light in the home. From now on, the curtain, the strips and the lamps are one light system. He wants to change the mode during a party, depending on what people are doing.

docs/adr/019 planned one colour for each of seven places in the room, made from the pictures. That is too coarse for strips with up to 70 colours, along which light can run.

## Decision

- **The light of the room has its own file** (docs/lights-format.md) beside the choreography, with the lamps' colours for each mode. The choreography's pictures stay as they are, so choreographies the owner likes keep playing.
- **The light is made for the lamps in the room file**, by their ids. The designers get each lamp's place, its length and how fast it can follow. All five ceiling sockets get light, although only three have a bulb today, so a new bulb works without further changes.
- **There are two ways to make it:**
  - *Designed:* the AI model that designs a choreography also designs its light: one program that knows the mode and draws all three, with the same idea and colours. For a finished choreography, a shorter run designs only the light.
  - *Automatic:* a program makes the light from the pictures and the beats, without an AI model. Every choreography has this version at once, and a designed file replaces it.
- **The curtain follows the modes too.** In calm, it shows a softened version of the pictures, also stored in the file. In normal and party, it shows the choreography's own pictures unless the designer made others.
- **Calm is guaranteed** on the lamps and on curtains by wire. Whatever a designer writes, the worker limits how fast the calm light may change and how dark it may get.
- **Each lamp plays at the speed it can handle.** The file always has the full movement. A strip gets all of it. A lamp behind Zigbee gets a few commands a second, with beats first.
- **Strips play over the network with stock WLED**, which returns to its earlier state by itself when the stream ends. Hue lamps start on Zigbee through Home Assistant, without a bridge. The bridge's fast mode from docs/adr/019 can be added later without touching the files.
- **The mode is one setting for the home** (`lighting.py`). The page, an entity and an action can change it, even during a song. It reaches every curtain and every lamp, whatever plays: a song's own choreography, a universal one, a scene, an album's colours, a saved show, or the colours of the singing app.
- **Without a lights file, the light is made live** (`live_light.py`) from what the curtain shows at that moment, in the same three modes. So the room takes part in every song from its first play.
- **If the curtain has no pictures of its own for a mode**, `moods.py` makes them. Calm softens the pictures over about a second; in party, a scene swells with the beats. A curtain on Bluetooth keeps its usual pictures in all modes, because it cannot show enough of them for slow transitions. So such a curtain can still flash in calm.
- **Between two songs,** the lamps keep their light for a few seconds, so the room does not switch to its everyday light and back.
- **Flashes:** calm has none, and normal keeps the limit of 3 a second. In party, short bursts may be faster, up to 10 a second. Fast flashes that fill the room can trigger seizures in people with photosensitive epilepsy, so the owner must confirm a warning before party is switched on for the first time. The warning asks him to think of everybody in the room. It does not come back for each new lamp.

## Rejected

- **A separate design for each mode:** three designs would cost three times as much, and the modes would not look like the same song.
- **Making the modes only by dimming and filtering one light:** party needs movements that normal does not have.
- **Putting the light into the choreography's file:** a new light would mean sending the pictures again, and older versions of Curtain Studio refuse data they do not know.
- **Our own firmware for the strips:** WLED supports the strip's chip with its two whites, and ESPHome's strip driver does not. Our board's advance playback (docs/adr/032) may become worth it if the network makes the strips stutter. (docs/adr/042 adds a component of our own for a strip on a board that already runs ESPHome.)
