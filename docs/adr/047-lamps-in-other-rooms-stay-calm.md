# 047: Lamps in other rooms play along calmly

Date: 2026-12-31. Status: accepted. Adds to docs/adr/033 and 045.

## Context

The owner is getting three Hue lamps for his bathroom. He wants them to show the colours of the music, as in calm mode, in sync with the rest of the flat. A double click on the bathroom's button should switch between normal light and colours.

The existing room lamps (`lamps.py`) do not fit:

- They all follow the one mode of the home. During a party, the bathroom would flash and go dark.
- A show switches them on. Nobody wants the bathroom to light up with every song.
- The page saves them together with the room file, so the next save would remove any lamp that is not in the room.

## Decision

**Lamps in other rooms get their own list** (`elsewhere.py`), with their own `RoomLamps`. The living room's lamps, the countdown, the light test and the television do not use this list.

**They always play the calm light,** at full brightness, whatever mode the home is in. The bathroom does not get dark: in twelve of the owner's songs, a lamp's calm light never fell below 4 % and was usually between 50 and 80 %.

**Each one copies a lamp of the room** (`like`), because the light designs do not include lamps in other rooms. If a song's light does not have that lamp, it copies another one, a single lamp rather than a strip.

**A show never switches them on or off.** It only colours lamps that are already on:

- A lamp that somebody switches off stays off, also in the next songs. It plays again once somebody switches it on.
- Without music, a lamp returns to its earlier normal light.
- `only_while` can name an entity in Home Assistant, such as a helper that a button toggles. The lamp plays only while that entity is on, and otherwise gives normal light.

**Their commands go through Home Assistant, at most one a second for each lamp.** That is enough, because calm light changes slowly. The bathroom does not depend on the stream to the bridge, and the lamps keep their own white.

## Consequences

- The buttons are automations in Home Assistant, as in ADR 045.
- While the room follows the television, these lamps give normal light.
- This list has no page yet. The command `curtain_studio/lighting/elsewhere` saves it.

## Rejected

- **A mode for each lamp of the room.** Everything that uses the lamps asks for the one mode of the home: strips, bulbs, the stream, the countdown and the television. All of it would have had to change a few hours before the owner's New Year's party.
- **The fast mode of the bridge.** It is made for beats, and calm has none. While a bridge streams, it ignores other commands for the lamps in the stream (docs/adr/045), so the bathroom's switch would depend on it.
