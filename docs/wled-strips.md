# LED strips on WLED

This guide shows how to set up an addressable LED strip so that Curtain Studio can play on it during a song. The strip hangs on an ESP32 board that already runs [WLED](https://kno.wled.ge/).

This guide is for WS2805 strips (red, green, blue, warm white and cold white, 24 V). They need WLED 0.15 or newer. The steps come from the source code of WLED 16.1 and 0.15.4. We use these settings ourselves: Curtain Studio plays songs on two WS2805 strips, each on a Gledopto controller with WLED 0.15.4.

During a song, Curtain Studio sends colours over the network, up to 30 times a second. When the song ends, WLED returns to its own colour or effect.

## 1. The strip: Config → LED Preferences

| Setting | Value |
|---|---|
| Output type | `WS2805 RGBCCT` for this strip, otherwise your strip's chip |
| Length | The number of pixels. On a 24 V WS2805 strip, a pixel is the piece between two cutting marks: 10 cm (6 LEDs) at 60 LEDs/m, or about 8.3 cm (7 LEDs) at 84 LEDs/m |
| Color Order | `RGB` for WS2805; other strips usually need `GRB`. Step 4 shows whether your choice is right |
| Auto-calculate W channel from RGB | `Dual`. Curtain Studio controls the white itself during songs, and you can use the white slider in WLED and Home Assistant the rest of the day. `Accurate` looks the same during songs but removes that slider |
| Calculate CCT from RGB | Off. Turning it on removes the slider for warm and cold white in WLED and Home Assistant |
| CCT additive blending | Set to 100 %. This lets the warm and cold white LEDs both shine at full power. At 0 %, they share the power, so the strip gives only about half as much white light |
| Enable automatic brightness limiter | On. Under Maximum PSU Current, enter the current that your power supply can deliver, in mA. Do not go above what it can deliver, because a song can light the whole strip at once. WLED's default of 850 mA keeps a long strip dim |

A WS2805 strip has two data lines. Connect the main one (`DI` or `D1`) to the board's data output. Connect the backup one (`BI` or `D2`) to minus, together with `GND`. The [chip's datasheet](https://www.world-semi.com/downloads/datasheets/en/ws2805-1.6.pdf) asks for this.

If you connect several strips to one board, give each its own output. Note the first pixel of each strip, counting from 0, and its length. You need them for the lamp's settings in Curtain Studio.

## 2. Light from the network: Config → Sync Interfaces → Realtime

**Force max brightness** is the only one of the settings in this table that you need to change on a new WLED. If somebody has used the board before, check the others too.

| Setting | Value | Why |
|---|---|---|
| Force max brightness | On | Otherwise the brightness slider in WLED dims the show too. How bright each lamp gets is a setting in Curtain Studio |
| Receive UDP realtime | On | Curtain Studio uses it to end the show. Without it, the strip keeps the last colours for some seconds |
| Use main segment only | Off | The show uses all strips on the board |
| Timeout | 2500 ms | If Home Assistant fails during a song, WLED returns to its own light after this time |
| Disable realtime gamma correction | On | The colours are already light values. The correction would make dark colours vanish |
| Realtime LED offset | 0 | Any other value moves the colours along the strip |
| DMX start address | 1 | Any other value moves the colours along the strip |

## 3. A fixed address

Give the board a fixed address, ideally in your router (often called DHCP reservation). A name like `wled-shelf.local` works only if Home Assistant can look up such names.

## 4. Try it

On a computer in the same network, open the folder of this repository and run:

```bash
python3 tools/try_wled.py --host <address> --pixels <length>
```

For the second strip on a board, add `--first` with the strip's first pixel, counting from 0. For `--pixels`, enter the length of that strip only.

The tool checks the settings above and tells you which ones do not fit. Then a dot runs along the strip, the colours appear one after another, and flashes show the beat.

| What you see | What to do |
|---|---|
| The dot runs from the wrong end | Set the strip to reversed in Curtain Studio |
| The dot ends too early or too late | Correct the length |
| Red, green and blue are mixed up | Change Color Order |
| White looks blue where it should be warm | Choose `WW & CW` under Swap, next to Color Order |
| Only every second pixel lights up, along the whole strip | Switch off the power and check the two data lines at the start of the strip. The main line (`DI` or `D1`) goes to the board's data output, the backup line (`BI` or `D2`) to minus. If they are already connected this way, swap the two lines: the labels can be wrong |
| The first two pixels always show the same colour | The second pixel is reading the backup data line. Check that this line is on minus, and keep the data wire short. If that doesn't help, set Length to one pixel less, so that the picture ends at the end of the strip. The first two pixels then stay alike, and everything else works |
| The flashes are uneven | The board's Wi-Fi is probably weak. Try a board with a network cable or an antenna |

## During a song

You can still control the strip yourself. If someone switches it on or changes its colour, effect or brightness in WLED or Home Assistant, it is normal light until it is switched off again. If someone switches it off, it stays dark until the next song. Curtain Studio checks WLED once a second, so it reacts within about a second.

There is one exception: if the strip was already off before the song, WLED does not notice when you switch it off again. To end the show on that strip, switch it on.

At low brightness, a strip has only a few steps of light: 12 % of full light is 30 of 255. Curtain Studio spreads the steps over neighbouring pixels so that slow fades look smooth.

## A strip on a board with ESPHome

If your ESP32 already runs ESPHome for other things, it can drive the strip as well. Installing WLED would replace everything else on the board.

ESPHome 2026.12 cannot drive a WS2805 by itself, so Curtain Studio provides a component for it. Curtain Studio talks to it just as it does to WLED. You need:

- ESPHome 2026.12 or newer
- an ESP32, ESP32-S2, ESP32-S3 or ESP32-C3

Add this to the board's YAML. If it already has `external_components:` or `light:`, add only the entries below that line.

```yaml
external_components:
  - source:
      type: git
      url: https://github.com/grzywek/ha-curtain-studio
      ref: main
      path: firmware/esphome/components
    refresh: 0s
    components: [curtain_studio_strip]

light:
  - platform: curtain_studio_strip
    name: Hallway strip
    pin: GPIO4
    num_leds: 64
    max_current: 3.5A
    effects:
      - addressable_rainbow:
```

| Setting | Value |
|---|---|
| `pin` | The pin for the strip's main data line (`DI` or `D1`). Use a short wire, without a MOSFET in between. Connect the backup line (`BI` or `D2`) to minus, and the board's `GND` to the minus of the strip's power supply |
| `num_leds` | The number of pixels, as under Length in step 1. Use the Rainbow effect to check that the colours reach the end |
| `max_current` | The current that the strip's power supply can deliver, with some margin: `3.5A` for 100 W at 24 V. If a picture needs more, the whole picture is dimmed |
| `channel_order` | Optional; the default is `RGBWWCW`. If the colours are mixed up, change the first three letters. If warm and cold white are swapped, end with `CWWW`: `RGBCWWW` |

Then connect the strip:

1. Install the new configuration on the board.
2. Give the board a fixed address, as in step 3 of this guide.
3. In Curtain Studio, connect the strip as *LED strip on WLED*, with this address and the number of pixels.

The settings in steps 1 and 2 of this guide are only for WLED. This component already behaves as they ask.

In Home Assistant, the strip is a light with colours, warm and cold white and ESPHome's effects. During a song, it behaves as described above: if somebody switches it on or changes the light, it is normal light until it is switched off.
