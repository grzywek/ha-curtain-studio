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
  up to level 30 or 31 of 255. That is what "today's brightness" means below.
- A picture takes 40 to 60 ms at today's brightness. The time varies because a 1 bit takes longer than a 0 bit. With a
  small reserve, and one picture on every beat, that gives 15 to 17 pictures a second for the owner's songs.

## Decision

- **An ESP32-S3 drives the curtain through a MOSFET in the return wire.** The curtain's own controller stays as the 5 V
  supply. A connector in the cut wire lets the owner undo the change.
- **The ESP32 runs ESPHome** with a small component for this curtain (`firmware/esphome`). The owner asked for ESPHome
  instead of WLED: his other devices run it, he manages them in Home Assistant, and the curtain becomes a light there.
- **Our component only makes the curtain's signal.** The rest is part of ESPHome: the light with its brightness and
  effects, the limit on the current, and the receiver for pictures.
- **The component sends the picture again and again, without a gap.** The first version sent each picture once. The curtain
  keeps showing it, but while no data is being sent it is much brighter and draws more than twice the current (measured
  by others). On the owner's curtain, every change flickered. At 10 % brightness and above the LEDs showed random
  colours, most likely because the 5 V gave way.
- **A 1 and a 0 have the power on for the same share of their time.** Otherwise the brightness would change with the data
  of each picture.
- **Pictures travel over Wi-Fi** as WLED's DRGB packets, which ESPHome's effect `wled` receives. One packet holds all 400
  LEDs.
- **Curtain Studio gets a second kind of connection** next to Bluetooth. Curtains that are not rebuilt work as before.
- **The first try happens without Curtain Studio** (`tools/try_by_wire.py`). We change the integration only after the
  owner's curtain has shown the pictures.

## Rejected options

| Option | Why rejected |
|---|---|
| WLED with a patch for this curtain | Built first, on the same day. It would be a second system to look after next to ESPHome, and every update would mean building it again. |
| Our own firmware | ESPHome already has Wi-Fi, updates, the connection to Home Assistant and the picture receiver. |
| ESPHome's own LED strip driver, without a component | It can produce the bits, but not the two bytes that start every picture. |
| Drive the controller's own transistor instead of adding one | It saves the MOSFET, but a tiny resistor has to come off the board. It stays an alternative in `firmware/esphome/README.md`. |
| Faster timing, up to 34 pictures a second | It worked on one curtain. The slower timing leaves more margin, and 15 to 17 pictures a second already look smooth on the preview page. |

## Consequences

- A rebuilt curtain no longer responds to the Hello Fairy app or its remote, and it loses its built-in effects. Curtain
  Studio's own effects stay, and ESPHome adds a few.
- At the default current, red, green and blue have only about 50 levels each. To make fades smooth, the component rounds
  neighbouring LEDs differently, so they change at different moments. The first version rounded all LEDs alike: fades had a
  fine flicker, a dimmed pink turned red, and the curtain went out at 2 % brightness. The downside is that neighbouring
  LEDs can differ in colour in a very dim picture.
- One setting, `curtain_max_current`, limits how bright the curtain gets. If a picture needs more current, the component dims it.
- The component needs ESPHome 2026.12 or later and an ESP32-S3. ESPHome changes its internal interfaces now and then, so
  an update may need a change in the component.
- ESPHome fetches the component from the owner's fork on GitHub (`grzywek/ha-curtain-studio`, branch `main`), so changes to it must be pushed there first.

## Open

- How much current can the curtain's controller supply? About 1 A on average for the curtain. This is calculated, not measured.
  - **Adapter:** the owner's is marked 12 V, 9 W. With 85 % efficiency and a fifth kept in reserve, it gives 1.2 A at 5 V.
  - **5 V chip:** it is marked CACBE, which no source explains. Its two resistors (73.2 and 10 kilohms) give 5 V only with a
    0.6 V reference. The chips of this size we found with that reference are made for 2 to 3 A.
  - **Curtain:** it draws current in pulses of 1.6 A for an average of 1 A. The adapter has to give the average, the chip
    the pulses. The default stays at 0.6 A, because other adapters may be weaker.
  - **ESP32:** if the controller powers it too, it briefly draws up to about 0.4 A. That leaves 0.8 A for the curtain.
- Why do the first LEDs of the owner's curtain stay dark? In white, three were dark at 100 % brightness, two at 50 % and none
  at 7 %. The first two had worked with the curtain's own controller.
  - **Probable cause:** when a new picture starts, all LEDs light up together and the 5 V drops for a moment. The first
    LEDs receive their data at that same moment.
  - **Never tested:** in each 1 bit for the first 12 LEDs, 12 µs of power instead of 6.5 µs. It was removed because it seemed
    not to help, but the board had already gone back to the version without it. Try it again if the pause does not help.
  - **Change, not yet tried on the curtain:** the pause before each picture is now 1 ms instead of 50 µs. The slider
    in `firmware/esphome/tuning.yaml` changes it while the curtain is lit.
  - **If that does not help:** try a capacitor of 470 to 1000 µF between L+ and GND.
- Do the sound and the pictures stay together over Wi-Fi during a whole song?
