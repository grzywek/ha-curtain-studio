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

- Why do the first LEDs of the first strand go dark when the curtain gets bright? On the owner's curtain, all LEDs work up to
  a current limit of 400 mA. Above that, about one more goes dark for every 50 mA, from the top down.
  - **What it does not depend on** (tried on the curtain): the LEDs' own colour and brightness, the length of the pause
    between pictures, and longer breaks at the start of a picture. The first strand works fine alone.
  - **What it depends on:** the current of the whole curtain, and which strands it flows to. When the same total current went
    mostly to the ten farthest strands, 7 LEDs went dark instead of 3.
  - **Probable cause:** the curtain's long wires act as coils. When the MOSFET cuts the power, current to the far strands
    keeps flowing for a moment. It pulls the voltage at the first LEDs below zero, which resets their chips. A rough
    calculation gave dark LEDs in the same place and at similar currents. It also gave some at the lower ends of the strands,
    which the owner does not see. The curtain's own controller switches more slowly (510 Ω at the gate), which probably
    avoids the problem.
  - **Next, not yet tried:** add a Schottky diode from the MOSFET's drain (anode) to L+ (cathode), and lengthen the breaks in
    the signal to about 2.5 µs (slider *breaks* in `firmware/esphome/tuning.yaml`). In the calculation, the diode keeps the
    voltage from dropping below zero, and the longer breaks keep the signal readable with it.
- How much current can the curtain's controller supply? We can't tell yet, because the first LEDs go dark before it reaches
  its limit. The adapter (12 V, 9 W) is enough for about 1.2 A at 5 V, after losses and with a fifth in reserve. The chip that
  makes the 5 V (marked CACBE, unknown) looks like a 2 to 3 A type.
- Do the sound and the pictures stay together over Wi-Fi during a whole song?
