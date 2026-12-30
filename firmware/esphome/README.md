# ESPHome for a Hello Fairy curtain on two wires

This guide covers the curtain. For an LED strip on a board with ESPHome, see [LED strips on WLED](../../docs/wled-strips.md#a-strip-on-a-board-with-esphome).

With this component, an ESP32-S3 drives the LEDs of a 20×20 Hello Fairy curtain directly, without its Bluetooth controller. The curtain appears in Home Assistant as a light. The reasons and sources are in `docs/adr/013`.

It works only with curtains that have **two** wires between the controller and the curtain. Curtains with three wires use different LEDs.

## Parts

- **A LOLIN board with an ESP32-S3** (S3, S3 Pro, S3 Mini or S3 Mini Pro)
- **A MOSFET that a 3.3 V pin can switch.** The curtain takes less than 1 A here.
  - Use: a module with AOD4184A transistors, or a single IRLZ44N or AO3400 (a tiny surface-mount part). Others have driven this curtain with these.
  - Do not buy: modules with an optocoupler (too slow), or an IRF520 or IRFZ44N (rated for about 10 V at the gate). If you already have the red module with an IRF520, see below.
- **Resistors of 100 Ω and 10 kΩ**, only for a single MOSFET. The AOD4184A module has its own.
- **A fast diode** across the curtain's two wires: one Schottky diode for at least 1 A and 20 V (1N5819, 1N5822, SS34), or four
  1N4148 side by side. A 1N4001 or 1N4007 is too slow. Without the diode, the first LEDs go dark when the curtain gets bright.
- **A two-pole connector**, so you can reconnect the curtain to its own controller.

### The common red "MOS Module"

Its IRF520 transistor is rated for about 10 V at the gate, but some switch well enough at 3.3 V. The owner's module dims LED strips directly from a LOLIN, so test it before you replace anything:

1. Use a strip that draws at least 0.5 A, about as much as the curtain. Wire it the way you use it now.
2. Set the strip to full brightness.
3. Measure the voltage between V− and GND on the module.

| Voltage | What to do |
|---|---|
| below 0.3 V | Use the module as it is. |
| 0.3 to 0.7 V | Try it. If the curtain shows wrong colours, replace the transistor. |
| above 0.7 V | Replace the transistor. The curtain would get too little voltage. |

This test does not show whether the module is fast enough. Strips are dimmed with slow pulses, but the curtain's pulses last only 1.5 to 8 µs, and the module may switch up to about 1 µs late. The test pictures under "Check" will show whether it keeps up.

To replace the transistor:

1. Disconnect everything.
2. Fit an IRLZ44N, which has the same pin order.
3. Measure the resistance between SIG and the transistor's gate. If it is above about 220 Ω, swap that resistor for a 100 Ω one, because the IRLZ44N has a larger gate.

For the curtain, connect these terminals:

| Module | Connect to |
|---|---|
| V− | the curtain's side of the L1− wire |
| GND | the controller's GND and the LOLIN's GND |
| SIG | GPIO 4 |
| VCC, VIN, V+ | leave empty (the curtain's L+ stays on the controller) |

Measure between SIG and GND, too. If there is no resistor between them, add 10 kΩ, so that the curtain stays dark while the board starts.

## Install, before you wire anything

You need ESPHome Device Builder 2026.12 or later in Home Assistant, and Chrome or Edge.

1. In ESPHome Device Builder, click *Create device* and choose *New Device Setup*. Name the device, choose any ESP32-S3 board and enter your Wi-Fi details.
2. Click *Edit* to open the YAML. Replace the whole `esp32:` block with the one below, and add the `packages:` block at the end of the file. This works for the S3, S3 Pro, S3 Mini and S3 Mini Pro:

       esp32:
         board: esp32-s3-devkitc-1
         flash_size: 4MB
         framework:
           type: esp-idf

       packages:
         curtain:
           url: https://github.com/grzywek/ha-curtain-studio
           ref: main
           files: [firmware/esphome/curtain.yaml]
           refresh: 0s

3. Save. Connect the board to your computer by USB, with nothing else wired to it: a wire from the curtain's 5 V would work against the USB supply.
4. Click *Install* and choose *Plug into this computer*. The flasher opens in a new tab. Choose the board's port and install. This erases everything on the board. If the board is not listed, hold **0**, press **RST**, then release **0**.
5. When it is done, press **RST** once. Home Assistant finds the new device. Add it.

For later updates, choose *On the network* to install over Wi-Fi.

If the flasher does not work, choose *Download firmware binary*, install the factory file at https://web.esphome.io and continue with step 5.

### A board that already runs ESPHome

You can install over the network, without a USB cable:

1. Add the `packages:` block to the board's YAML.
2. Remove anything that uses the curtain's pin, GPIO 4.
3. Choose *Install*, then *On the network*.

If the board also runs an LED strip with `esp32_rmt_led_strip`, set `rmt_symbols: 48` for that strip. With its default, the strip and the curtain do not fit in the ESP32-S3's memory for LED signals.

### Another pin or name

To use another pin or name, add `substitutions:` with `curtain_pin` or `curtain_name`. The **S3 Mini Pro** has no GPIO 4 on its pins: set `curtain_pin: GPIO13` and use that pin instead of GPIO 4 below.

## Wire

**First unplug the curtain's supply and the board.**

- Never connect a GPIO pin to L1− or L+. They carry 5 V.
- Connect nothing to the controller's **VIN** pad. It carries the adapter's voltage: 13 V on another owner's KR-026-R1 controller. The VIN− terminal on the MOSFET module is a different connection.

![How the controller, the curtain, the MOSFET and the board are connected](wiring.svg)

Cut the curtain's **L1−** wire a few centimetres from the controller. Then connect (the controller's pads are marked):

| From | To, single MOSFET | To, module (for the red one, use the table above) |
|---|---|---|
| the curtain's side of the **L1−** wire | drain | OUT− or VOUT− |
| the controller's **GND** (the supply's minus) and the board's **GND** | source | VIN− and the GND next to TRIG |
| the board's **GPIO 4** | gate, through 100 Ω | TRIG, directly |
| the MOSFET's gate | GND, through 10 kΩ | already on the module |
| the diode's end **without** the stripe | drain | OUT− or VOUT− |
| the diode's end **with** the stripe | the controller's L+ | the controller's L+ |

**Warning:** Check the stripe before you switch on. A diode the wrong way round shorts the 5 V.

If the curtain shows random colours with the diode, make the breaks in the signal longer: set `curtain_breaks: 1.5us` in your
device's file, under `substitutions:`.

Leave the curtain's **L+** wire and its supply as they are.

### Second pair of wires

You can add a second pair of wires to the far end of the curtain. This is optional. It halves the distance the current travels to
the last strand, so the far strands need less dimming to keep the first LEDs lit.

1. Unplug the curtain's power supply and the board.
2. Behind the last strand, strip some insulation from both wires of the curtain's cable. Do not cut the wires.
3. Hold one probe of a continuity tester to the controller's **L+** to find out which wire is L+. **Warning:** swapping the two wires shorts the 5 V.
4. Connect the new wires:
   - Connect L+ to the controller's **L+**, and the other wire to the MOSFET's drain (**VOUT−** on the module).
   - Use wires of at least 0.5 mm² each, and keep them side by side or twisted.
   - Leave the first connection and the diode in place.
5. Before you switch on, check that there is no short between L+ and VOUT−.
6. Add `curtain_feeds: "2"` under `substitutions:` in your device's file, and install again.

**Without a MOSFET:** remove the resistor marked `511` from the controller, then connect GPIO 4 through 510 Ω to the pad that leads to the transistor's gate. The board's GND still goes to the controller's GND. You cut nothing, but the soldering is fine work.

### Power the board

Use either a USB charger or 5 V from the controller. To use the controller, add one wire from its **L+** pad to this pin:

| Board | Pin | Note |
|---|---|---|
| S3 | 5V | |
| S3 Mini | VBUS | joined directly to the USB socket |
| S3 Pro | VIN | do not connect a battery: without USB, this pin puts 5 V on it |
| S3 Mini Pro | 5V | |

**Warning:** Never use this wire and a USB cable at the same time. The two supplies would work against each other.

1. Before you connect the wire, install ESPHome over USB. Later updates go over Wi-Fi.
2. Measure between L+ and GND on the controller. It must be about 5 V. If it is not, use a USB charger.
3. Unplug the curtain's supply and the USB cable, then connect the wire.
4. Light the whole curtain white at full brightness and measure L+ again. It should stay above 4.75 V.
5. After ten minutes, check the controller. It must not be too hot to touch.

Steps 4 and 5 matter because nobody has measured how much current the controller can give. The curtain and the board together may briefly take about 1 A.

If L+ falls below 4.75 V, the controller gets too hot or the board restarts, lower `curtain_max_current` (see [Brightness](#brightness)) or use a USB charger.

## Check

1. If the board has its own charger, plug it in first. Then plug in the curtain.
2. In Home Assistant, switch on the curtain's light with the effect *Curtain Studio* at 100 % brightness. It stays dark until pictures arrive.
3. Run this command on the computer that has this repository. `ADDRESS` is the board's IP address, which ESPHome Device Builder and the router show.

       python3 tools/try_by_wire.py --curtain ADDRESS --check

The curtain should show red, green, blue, white and an F.

| What you see | What to do |
|---|---|
| nothing | Try a plain colour from Home Assistant, without the effect. If that stays dark too, check the shared GND, then the MOSFET's pins. |
| wrong or jumping colours | Measure L+ while the curtain is lit. It should stay near 5 V: another curtain of this type failed at 4.3 V. If it drops, lower `curtain_max_current`. If L+ is fine and you use the red module, replace its transistor. |
| the first LEDs of the first strand stay dark | Add the diode (see [Wire](#wire)), or set `curtain_max_current` to 400 mA. |
| the F is mirrored | Add `--mirror` to this command and to the one that plays a song. |

When the check is fine, connect the curtain to Curtain Studio ([A curtain by wire](../../README.md#a-curtain-by-wire)). If the F was mirrored, choose *On the left* for the first strand there.

You can also play a song from the list the preview page uses. This one needs the test environment from `CLAUDE.md`:

    PYTHONPATH=. .venv/bin/python tools/try_by_wire.py --curtain ADDRESS --songs tools/beat_preview/local/songs.json --song 1 --style waves

## After an update

Before you install an update, switch the curtain off in Home Assistant. When the board restarts, the curtain gets power at the same
moment. If the board is powered from L+, this can make it restart once more; a dark curtain may prevent it.

The update stays installed either way. By default, ESPHome goes back to the previous version if the board restarts within the first
minute, but `curtain.yaml` turns this off.

To check the update:

1. Open the board's device page in Home Assistant and see when the installed version was built.
2. If it still shows the old time, open *Logs* in ESPHome Device Builder. `OTA rollback detected!` means that the board went back to the
   previous version.
3. In that case, make sure that your own configuration does not set `enable_ota_rollback: true`, then install the update again.

If the board fails to start ten times in a row, ESPHome starts it in safe mode for five minutes. The curtain stays dark, but you can still
update the board over Wi-Fi. Then the board tries to start normally again.

## Choreographies from the board

Curtain Studio sends the pictures of a song's choreography about 20 seconds ahead, and the board shows them by its own clock. This way, a busy network or Home Assistant can't delay them.

Curtain Studio sends these pictures to the board's TCP port 21325. **Keep the board in your home network:** this port has no password, and neither does UDP port 21324, which receives single pictures.

`curtain_buffer` sets how much memory the board uses for these pictures:

- The default, `64kB`, is enough for 13 to 30 seconds, depending on how detailed the pictures are. Pictures that don't fit yet follow as soon as there is room.
- The board needs another 30 kB to unpack the pictures.
- If your board has PSRAM and your configuration turns it on, the pictures are stored there.

To free the memory for something else, set `curtain_buffer` to `"0"`. The board then closes port 21325, and Curtain Studio sends each picture at the moment it is due:

    substitutions:
      curtain_buffer: "0"

When the board starts, the log shows the setting as `Memory for pictures ahead of time`. If it says 0 bytes and you did not turn the feature off, the board did not have enough memory. Curtain Studio then sends each picture when it is due, or you can try a smaller buffer, down to `32kB`.

## Tuning

Six sliders in Home Assistant let you adjust the signal, the current limit and the brightness of single LEDs while the curtain is lit. To get them, add
`tuning.yaml` to the package in your device's file:

    files: [firmware/esphome/curtain.yaml, firmware/esphome/tuning.yaml]

| Slider | What it does |
|---|---|
| breaks | Sets how long the power is off in each bit. Start with 1 µs. Shorter breaks give more pictures a second and more light, but breaks that are too short cause random colours. The curtain needs at least 0.35 µs, and the diode uses up part of every break. We haven't measured how much, so try it out. |
| breaks in a 1 | Sets how long the power is off in a 1; *breaks* then applies only to a 0. At 0, the board chooses the length for each picture: 4 to 7 µs with the default times. Any other value applies to every picture. If a picture with only one bright side still flickers, move this slider to where it flickers least. |
| power in a 0 | Sets how long the power is on in a 0. Longer times give more light. The curtain reads up to 4.4 µs as a 0. |
| power in a 1 | Sets how long the power is on in a 1. Shorter times give more pictures a second. The curtain reads 4.9 µs and more as a 1. |
| current limit | Does the same as `curtain_max_current`. |
| LED boost | Does the same as `curtain_led_boost` (see [Brightness](#brightness)). |

The signal is made of bits. In each, the power is off for a moment and then on; how long it stays on tells a 1 from a 0. If LEDs sparkle or
show wrong colours, the curtain is misreading the signal. Move the slider you changed last back until this stops, then a little
further as a margin: 0.1 µs for the breaks and 0.3 µs for the power.

After a restart, the sliders return to their configured values. To keep values you like, save them in `curtain_breaks`,
`curtain_one_breaks`, `curtain_zero_power`, `curtain_one_power`, `curtain_max_current` and `curtain_led_boost`.

## Brightness

`curtain_max_current` sets how much current the curtain may use at 100 % brightness. The brightness slider in Home Assistant sets
a share of it, so every colour dims over the slider's full range. In the last few percent, the brightness drops in coarse steps:
a white curtain turns off at about 2 %, other colours at 1 % or less. This avoids coloured specks while the light fades in or out.

At 100 %, an all-white curtain uses the whole current. White needs three times as much as red, green or blue for the same
level, so its LEDs run at a lower level.

The default, 600 mA, is close to what the original controller needs for white. Without a limit, all LEDs at full white would
need almost 7 A. To make the curtain brighter, add the setting to your device's file:

    substitutions:
      curtain_max_current: 750mA

Raise it by 50 mA at a time. After each step, light the whole curtain white at 100 % and check that:

- L+, measured against GND on the controller, stays above 4.75 V.
- After ten minutes, the controller is not too hot to touch.
- The colours are right. Random colours mean that the 5 V has dropped or, with the diode, that the breaks are too short.
- The first LEDs of the first strand are lit.

If a check fails, go back one step. Only one curtain has been tried so far (adapter 12 V, 9 W). Everything was right up to
400 mA without the diode and up to 750 mA with four 1N4148. With them, one LED went dark at 800 mA and two at 1000 mA. These results are for an all-white
curtain. Bright strands far from the cable make the
first LEDs go dark sooner, so the board gives a picture less current when most of its light is there ([ADR 013](../../docs/adr/013-a-curtain-by-wire.md)).

With a [second pair of wires](#second-pair-of-wires), the same curtain worked correctly up to 850 mA; from 900 mA, all of it flickered. A stronger 5 V supply stopped this, but when only the far strands were lit, they still flickered from 850 mA. The
settings below leave some margin. They are clearly brighter than the defaults and ran demanding animations without faults. They have not
been tried with one pair of wires:

    substitutions:
      curtain_feeds: "2"
      curtain_max_current: 800mA
      curtain_breaks: 0.8us
      curtain_zero_power: 3.5us

`curtain_led_boost` (1 to 3, default 1.5) sets how bright a single LED may get when the rest of the curtain is dim. The
current limit stays the same.

- With 1, each LED is limited to the brightness at which the whole curtain in one colour just fits the current limit. Most
  pictures then leave some current unused.
- A higher value uses that current. But when a picture needs more than the limit, the whole curtain gets darker, so a large
  bright shape can make the background dip.
