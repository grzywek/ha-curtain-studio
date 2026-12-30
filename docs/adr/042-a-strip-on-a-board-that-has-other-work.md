# 042: An LED strip on a board that also does other work

Date: 2026-12-30. Status: accepted. Changes docs/adr/033, which rejected firmware of our own for strips.

## Context

The owner's third strip, a WS2805 strip along the hallway with 64 pieces (each has one chip and one colour), starts next to an ESP32-S2 that already runs ESPHome. The board moves a shutter, switches three lamps and reads a wall button. The owner wants it to drive the strip too, without adding a third WLED controller.

A board can run either WLED or ESPHome, and WLED cannot do this board's other work. ESPHome 2026.12 cannot drive a WS2805 by itself. The owner found an [ESPHome component for this chip](https://github.com/babeinlovexd/ESPHOME-WS2805), and with it the strip worked at once as a light in Home Assistant. For songs, it falls short in two ways:

- It has only one white for the whole strip.
- It does not understand what Curtain Studio sends to WLED.

## Decision

**We have our own ESPHome component that answers like a WLED controller** (`firmware/esphome/components/curtain_studio_strip`). The owner enters the board's address under *LED strip on WLED*, and Curtain Studio needs no change.

- **It accepts the same stream as WLED** (`stream.h`): DDP on port 4048, and the end of a stream on port 21324. Each piece gets its own colour and its own white. After 2.5 seconds without a picture, the strip returns to the light that is set in Home Assistant.
- **The board fades from each picture to the next.** Curtain Studio sends 30 pictures a second. On this 5 m strip, a moving light can jump by up to half a metre between pictures. The owner saw these jumps on the first evening, but not on his two 2 m strips, which run WLED. So the board takes the 33 ms until the next picture to fade to the newest one, in steps of 8 ms. As a result, changes finish up to 33 ms later than on WLED.
- **It serves the three pages that Curtain Studio reads** (`pages.h`): `/json/info`, `/json/state` and `/json/cfg`. They tell Curtain Studio whether the board is there and whether somebody has changed the light.
- **A song does not change the light.** During a song, the strip shows the stream, even if the light in Home Assistant is off. The light keeps its state.
- **The YAML must name a current limit** (`max_current`). ESPHome refuses it otherwise. A whole strip in one bright colour draws more than a small power supply can give.

Tests run the component's code against Curtain Studio's code for WLED (`tests/test_strip_firmware.py`).

## Consequences

- When Curtain Studio changes what it sends to WLED or reads from it, this component must change too. The tests fail if the two no longer fit.
- The board keeps doing its other work during a song. To help check a stuttering strip remotely, `/json/info` shows how many pictures arrived in the last second, the longest gap between two pictures, and how many the strip showed, with the steps of the fades.
- The strip gets each picture at the moment it is due, like the strips on WLED. The curtain's board stores pictures ahead of time (docs/adr/032); this one does not.

## Rejected

- **A separate WLED controller for this strip.** It would work today, but the owner wants to use the board that is already there.
- **The strip as an ordinary light in Home Assistant.** The whole strip would have one colour and about four changes a second. Its commands would also count towards the 18 messages a second that all lamps in Home Assistant share (`bulbs.py`).
- **Extending the component that the owner found.** Its licence (CC BY-NC-SA) does not fit this repository's MIT licence. None of its code is used here.
