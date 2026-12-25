# WLED for a Hello Fairy curtain on two wires

This firmware lets an ESP32-S3 drive the LEDs of a 20×20 Hello Fairy curtain directly, without its Bluetooth controller.
The reasons and sources are in `docs/adr/013`.

It works only with curtains that have **two** wires between the controller and the curtain. Curtains with three wires use different LEDs.

## Parts

- **A LOLIN board with an ESP32-S3:**
  - S3 or S3 Pro: image `lolin_s3.bin`
  - S3 Mini or S3 Mini Pro: image `lolin_s3_mini.bin`
- **A MOSFET that a 3.3 V pin can switch:** a module with AOD4184A transistors, or a single IRLZ44N or AO3400. Others have driven this curtain with them, and it takes less than 1 A here. Avoid modules with an optocoupler (too slow) and the IRFZ44N (needs more than 3.3 V).
- **Resistors of 100 Ω and 10 kΩ**, only for a single MOSFET. The module has them.
- **A two-pole connector**, so you can reconnect the curtain to its own controller.

## Build

    firmware/wled/build.sh ~/wled-hellofairy

You need git, node, uv and about 5 GB of space. The build takes about five minutes and puts the images in `~/wled-hellofairy/images`.

## Flash and set up, before you wire anything

1. Connect the board to the computer by USB. Hold **0**, press **RST**, then release **0**.
2. In the folder with the images, flash the one for your board (`lolin_s3_mini.bin` for the Mini boards). This erases everything on the board:

       uvx esptool --chip esp32s3 erase-flash
       uvx esptool --chip esp32s3 write-flash 0x0 lolin_s3.bin

3. Press **RST**. On a phone, join the Wi-Fi network `WLED-AP` (password `wled1234`) and enter your home network details. WLED then shows its address; the router and the WLED app list it, too.
4. Send the curtain's settings to WLED: `python3 tools/try_by_wire.py --wled ADDRESS --setup`

## Wire

**First unplug the curtain's supply and the board.** Never connect a board pin to L1− or L+: they carry 5 V.

![How the controller, the curtain, the MOSFET and the board are connected](wiring.svg)

Cut the curtain's **L1−** wire a few centimetres from the controller. Then connect (the controller's pads are marked):

| From | To, single MOSFET | To, module |
|---|---|---|
| the curtain's side of the **L1−** wire | drain | OUT− |
| the controller's **GND** (the supply's minus) | source | VIN− and the GND next to TRIG |
| the board's **GND** | source | VIN− and the GND next to TRIG |
| the board's **GPIO 4** | gate, through 100 Ω | TRIG, directly |
| the MOSFET's gate | GND, through 10 kΩ | already on the module |

Leave the curtain's **L+** wire and its supply as they are. Power the board by USB.

**Without a MOSFET:** remove the resistor marked `511` from the controller, then connect GPIO 4 through 510 Ω to the pad that leads to the transistor's gate. The board's GND still goes to the controller's GND. You cut nothing, but the soldering is fine work.

## Check

Plug in the board first, then the curtain.

    python3 tools/try_by_wire.py --wled ADDRESS --check

The curtain should show red, green, blue, white and an F.

| What you see | What to do |
|---|---|
| nothing | Check the shared GND, then the MOSFET's pins. |
| wrong or jumping colours | Measure L+ while the curtain is lit. It should stay near 5 V: another curtain of this type failed at 4.3 V. |
| the F is mirrored | Add `--mirror` to this command and to the one that plays a song. |

WLED keeps the curtain's current below about 1 A. Keep that limit unless you know how much the supply can deliver: all LEDs at full white would need almost 7 A.

Then play a song from the list the preview page uses:

    PYTHONPATH=. .venv/bin/python tools/try_by_wire.py --wled ADDRESS --songs tools/beat_preview/local/songs.json --song 1 --style waves
