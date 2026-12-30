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
- **A 1 and a 0 give the same light in the same time.** Otherwise the curtain gets brighter while many 1s are sent. A picture
  with one bright side then flickers as often as it is sent, about 17 times a second.
  - **Cause:** at first, the power was on for the same share of a 1 and a 0. But the LEDs give no light for almost 1 µs each
    time the power comes on, so such pictures flickered on the owner's curtain.
  - **Test:** the owner moved a slider until the flicker was weakest. With breaks (power off) of 1 µs in a 0, a 1 needs breaks of 5 to 5.5 µs
    when half the curtain is white and half is red, and of 6.7 µs when only the five farthest strands are lit, both at 750 mA. With
    those five strands at 370 mA, 5 µs was best.
  - **Choice:** no single value suits all three cases, so the component sets the breaks of the 1s for each picture. The breaks get
    longer with the current and with its distance along the cable. They follow a straight line that is within 0.4 µs of the three
    results. At first, only the distance counted, and the far strands flickered at low current. Other pictures are untested.
- **Strands far from the cable get less current.** Even with the diodes, the first LEDs went dark when only the far strands
  were bright. On 2026-12-25, the owner tested five white strands at a time, with the first strand dim. The last row is from
  another test, with the whole curtain:

  | White strands | Highest limit with all LEDs lit |
  |---|---|
  | 2 to 6 | 1000 mA, the end of the slider |
  | 9 to 13 | 750 mA; not tried above |
  | 16 to 20 | 370 mA; at 390 mA, one LED blinked; at 416 mA, one was dark; at 750 mA, 7 were dark |
  | all 20 | 750 mA; at 800 mA, one LED was dark |

  The component weights each strand by its position cubed, the simplest rule that fits all four rows. A square, tried first,
  left one LED dark. We don't know why a cube fits. Our wire calculation is wrong here: it predicts no dark LEDs with the diodes.
- **A second pair of wires to the far end lets the curtain be brighter** (`curtain_feeds: 2`). It halves the distance to the last strand.
  On 2026-12-25, the owner added the pair and tested it with the diodes and the shorter breaks described below:

  | White strands | Result |
  |---|---|
  | all 20 | all LEDs lit at 850 mA; from 900 mA, the whole curtain flickered |
  | 9 to 13 | all LEDs lit at 850 mA; not tried above |
  | 16 to 20 | all LEDs lit at 500 mA; at 600 mA, one LED blinked; at 800 or 850 mA, three were dark |

  Weighting each strand by the cube of its distance fits these results, too, so the same rule applies with the shorter distances. From
  900 mA, the whole curtain flickered, so we suspected the 5 V supply rather than the wires. The next point confirms it.
- **A stronger 5 V supply stops the whole curtain from flickering, but does not make it much brighter.** On 2026-12-30, the owner replaced the
  5 V supply. The curtain had the second pair of wires, breaks of 0.8 µs and no diodes:

  | White strands | Result |
  |---|---|
  | all 20 | all LEDs lit at 900 mA; at 950 mA, the first one blinked; at 1000 mA, one was dark and one blinked |
  | 16 to 20 | steady at 800 mA, but blinked slightly in two demanding animations; flickered at 850 and 900 mA |

  He then added four 1N4148 diodes. Strands 16 to 20 were steady at 800 mA and blinked slightly at 850 mA. With all 20 strands white at 1000 mA, two LEDs
  were dark. He was not sure he had connected the diodes correctly, so this says little about them. The limit stays at 800 mA.
- **The times with power can be set** (`curtain_zero_power`, `curtain_one_power`). With the defaults, the LEDs are lit only
  about half of the time. The owner's curtain now uses breaks of 0.8 µs, 3.5 µs of power in a 0 and 6.5 µs in a 1. By calculation, this gives
  about 36 % more light at the same level. The rate depends less on the picture: 16 to 24 pictures a second instead of 13 to 30.
  The owner found it clearly brighter.
  - **Limits found, with one rainbow at 750 mA:** in a 1, 5.9 µs worked. At 5.6 µs, a few LEDs flickered; at 5.3 µs, most did. In a 0, up to
    4.2 µs worked, the highest possible setting. Breaks of 0.5 µs worked.
  - **Why there is a margin:** with breaks of 0.6 µs and 6.2 µs in a 1, another picture at 850 mA turned into random colours. They stayed
    after the old times were restored, and came back after the curtain's supply had been unplugged for a moment. A few minutes later
    they were gone. We don't know the cause.
  - **Check:** seven demanding animations (fast stripes, a white bar, a checkerboard, sudden white, white edges, plasma, falling drops) ran
    without a fault at 800 mA. With the rule for the far strands in the firmware, the same animations ran without a fault again.
    So did a picture with only strands 16 to 20 in white, at which three LEDs had been dark before. The defaults stay the same because these times have been tried only with the second pair of wires.
- **The brightness slider sets a share of the current.** At first, it changed the colours before the current was limited. White
  needs the most current, so it stayed equally bright from 100 % down to about 16 %. Now a curtain at 50 % brightness may take half
  of the current for its LEDs, and every colour gets darker over the whole slider.
- **A fast diode sits across the curtain's two wires, at the MOSFET.** Without it, the first LEDs of the first strand went dark
  above a current limit of 400 mA: about one more LED for every extra 50 mA. The colour of those LEDs did not matter. What
  counted was the current of the whole curtain, especially the current to the far strands.
  - **Cause:** the long wires act as coils. When the MOSFET cuts the power, the current keeps flowing for a moment and pulls
    the voltage at the first LEDs below zero. This was calculated, and the diode's effect fits it.
  - **Result:** with four 1N4148 and the whole curtain white, all LEDs worked up to 750 mA. One went dark at 800 mA and two at 1000 mA. Breaks from
    0.5 to 2.5 µs worked equally well at 750 mA. The component uses 1 µs: shorter breaks give more pictures and more light,
    and 1 µs leaves some margin.
  - **What did not help:** a longer pause between pictures, and longer breaks at the start of a picture only.
- **A single LED may be brighter than when the whole curtain is lit** (`curtain_led_boost`, 1.5 by default). At first, each LED
  was limited to the level at which the whole curtain in one colour uses all the available current. The brightness of an LED
  then hardly depended on the others, but three songs used on average only 310 to 560 mA of 750 mA (calculated). With a boost
  of 1.5, a picture that needs too much current is still dimmed as a whole, but this is rare in these songs. With higher
  values, the background dips when a large shape lights up.
- **Pictures travel over Wi-Fi** as WLED's DRGB packets, which ESPHome's effect `wled` receives. One packet holds all 400
  LEDs.
- **Curtain Studio gets a second kind of connection** next to Bluetooth. Curtains that are not rebuilt work as before.
- **A new version stays after a restart** (`enable_ota_rollback: false`). By default, ESPHome brings back the old version if the board
  restarts within a minute of an update. The owner's board gets its power from the curtain's controller. On 2026-12-25, it lost power a
  few seconds after each update, so every update was undone. The board was already mounted, and USB must not be connected together with
  that supply. We suspect that the voltage drops when the curtain gets power, but nobody has measured it. The first update with this setting stayed
  installed, although the board lost power again. Safe mode still protects the
  board: after ten failed starts, it accepts updates without lighting the curtain.
- **The first try happens without Curtain Studio** (`tools/try_by_wire.py`). We change the integration only after the
  owner's curtain has shown the pictures.

## Rejected options

| Option | Why rejected |
|---|---|
| WLED with a patch for this curtain | Built first, on the same day. It would be a second system to look after next to ESPHome, and every update would mean building it again. |
| Our own firmware | ESPHome already has Wi-Fi, updates, the connection to Home Assistant and the picture receiver. |
| ESPHome's own LED strip driver, without a component | It can produce the bits, but not the two bytes that start every picture. |
| Confirm a new version from an automation at start (`safe_mode.mark_successful`) | It also resets the count of failed starts, so safe mode would never start. |
| Drive the controller's own transistor instead of adding one | It saves the MOSFET, but a tiny resistor has to come off the board. It stays an alternative in `firmware/esphome/README.md`. |
| Faster timing, up to 34 pictures a second | It worked on one curtain. The slower timing leaves more margin, and 15 to 17 pictures a second already look smooth on the preview page. |

## Consequences

- A rebuilt curtain no longer responds to the Hello Fairy app or its remote, and it loses its built-in effects. Curtain
  Studio's own effects stay, and ESPHome adds a few.
- At the default 600 mA and boost, red, green and blue have only about 80 levels each. To make fades smooth, the component rounds
  neighbouring LEDs differently, so they change at different moments. The first version rounded all LEDs alike: fades had a
  fine flicker, a dimmed pink turned red, and the curtain went out at 2 % brightness.
- Below level 4 of the LED's 255, all LEDs of the same colour are rounded to the same, nearest level. When they were rounded
  differently there too, every fade showed coloured specks, because a white LED had only some of its three colours lit (seen on
  2026-12-26). Now the whole curtain takes its last steps together: a white curtain goes dark at about 2 % brightness, other
  colours at 1 % or less. The owner prefers this to specks. The downside is that very dim pictures have only a few steps of brightness.
- At every level, the three colours of an LED round together, so white has no tint.
- One setting, `curtain_max_current`, limits how bright the curtain gets. If a picture needs more current, the component dims it.
- The component needs ESPHome 2026.12 or later and an ESP32-S3. ESPHome changes its internal interfaces now and then, so
  an update may need a change in the component.
- ESPHome fetches the component from the owner's fork on GitHub (`grzywek/ha-curtain-studio`, branch `main`), so changes to it must be pushed there first.

## Open

- Why did the board restart once on 2026-12-30, with the reason "interrupt watchdog"? It happened with the diodes connected, a few seconds after the limit went
  up to 1000 mA. This reason had not appeared in the nine days before.
- How much current can the curtain's controller supply? At least 850 mA for a few minutes; from 900 mA, the curtain flickered. A stronger 5 V supply in its place stopped that. Nobody has measured the 5 V. The adapter (12 V, 9 W) is enough for about 1.2 A at 5 V, after losses and with a fifth in reserve. The chip that
  makes the 5 V (marked CACBE, unknown) looks like a 2 to 3 A type.
- Do the sound and the pictures stay together over Wi-Fi during a whole song?
