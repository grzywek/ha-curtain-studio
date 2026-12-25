# 013: An ESP32 can drive a curtain by wire, without Bluetooth

Date: 2026-12-25. Status: accepted by the owner, to be tried on one curtain first.

## Context

The owner compared movements in time with a song on a preview page and concluded that Bluetooth is the obstacle.
Nothing can fade, and a pale cover hardly moves (docs/adr/010, 012). Over Bluetooth:

- One message changes at most 79 of the 400 LEDs.
- About ten messages fit into a second.
- An LED can show only 181 hues, two whites and off.

These limits come from the curtain's Bluetooth controller. The LEDs themselves can do more. Others have measured curtains
with the same app and the same colour values: [WLED issue 6012](https://github.com/wled/WLED/issues/6012),
[Sp0Q1](https://github.com/Sp0Q1/action-smart-led-curtain-2wire),
[hahavideoproductions-dev](https://github.com/hahavideoproductions-dev/Action-Hellofairy-two-wire-led-curtain). The
owner counted two wires between the controller and the curtain, as on those curtains.

- The two wires carry both power and data. The data are short breaks in the power.
- Every picture holds red, green and blue for all 400 LEDs, 8 bits each. The curtain's own controller goes
  up to level 30 or 31. That is what "today's brightness" means below.
- A picture takes 40 to 60 ms at today's brightness. The time varies because a 1 bit takes longer than a 0 bit. With a
  small reserve, and one picture on every beat, that gives 15 to 17 pictures a second for the owner's songs.

## Decision

- **An ESP32-S3 drives the curtain through a MOSFET in the return wire.** The curtain's own controller stays as the 5 V
  supply. A connector in the cut wire lets the owner undo the change.
- **The ESP32 runs WLED with a small patch for this curtain.** The patch adds 38 lines to official WLED. We build it
  ourselves from a fixed commit that we have read (`firmware/wled/build.sh`).
- **Pictures travel over Wi-Fi as DDP,** WLED's protocol for pictures from the network. One packet holds all 400 LEDs.
- **Curtain Studio gets a second kind of connection** next to Bluetooth. Curtains that are not rebuilt work as before.
- **The first try happens without Curtain Studio** (`tools/try_by_wire.py`). We change the integration only after the
  owner's curtain has shown the pictures.

## Rejected options

| Option | Why rejected |
|---|---|
| Our own firmware | WLED already has Wi-Fi setup, updates, a current limit, effects and a Home Assistant integration. |
| Ready-made images from other people's releases | They are for the older ESP32. We would also be running a program we cannot check on the home network. |
| ESPHome | It would need a driver for this signal, and it has no ready way to receive pictures from the network. |
| Drive the controller's own transistor instead of adding one | It saves the MOSFET, but a tiny resistor has to come off the board. It stays an alternative in `firmware/wled/README.md`. |
| Faster timing, up to 34 pictures a second | It worked on one curtain. The slower timing leaves more margin, and 15 to 17 pictures a second already look smooth. |

## Consequences

- A rebuilt curtain no longer responds to the Hello Fairy app or its remote, and it loses its built-in effects. Curtain
  Studio's own effects stay, and WLED adds its own.
- Red, green and blue have about 30 levels each at today's brightness, so dark parts show single steps. Curtain Studio
  rounds neighbouring LEDs differently to hide them.
- The patch is not part of official WLED, so each update means building again. If WLED adopts this type of LED, we
  will switch to the official version.

## Open

- Does the patch work on an ESP32-S3? Nobody has reported trying it. The build succeeds, and WLED supports the board.
- Does the owner's curtain accept the same signal? Nobody has measured it. The test pictures will show.
- How much can its supply give? The rating is unknown, so WLED limits the current to less than about 1 A. The pictures
  need 0.56 A at most, and the curtain's own controller takes about 0.49 A for its white (both calculated).
- Do the sound and the pictures stay together over Wi-Fi during a whole song?
