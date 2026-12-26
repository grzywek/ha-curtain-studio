# Pictures and movement for a curtain by wire

For anyone designing animations or choreographies for a curtain that an ESP32 drives by wire (`firmware/esphome/`,
[ADR 013](adr/013-a-curtain-by-wire.md)). Curtains on Bluetooth can do much less; see the end.

The living-room curtain displayed all four test colours over UDP. The F read correctly with strand 0 on the left,
seen from the front. Sync with sound and the actual display rate still need to be measured.

## In short

| | |
|---|---|
| Size | 20 × 20 LEDs, each with its own red, green and blue |
| Values | 0 to 255 for each colour, as **linear light** (not sRGB) |
| Rate | plan for **15 pictures a second**; 16 to 18 are possible |
| Total light | the sum of all 1200 values is **at most 68,000**; aim for 35,000 to 55,000 |
| Background | black between sharp shapes; in flowing colours without shapes, the brightest colour of an LED is from 25 to 90 |
| Accents | up to 255 on a few LEDs |
| Flashes of large areas | at most 3 a second, for safety (see below) |

## Colour

- Any mix works: pale, dark, and white next to a saturated colour.
- Convert sRGB colours (covers, CSS) to linear light first. Otherwise dark and medium tones look too bright and pale.
- Calculate fades on the perceived scale: `value = 255 * p ** 2.2`. The eye sees 22 % of the light as about half as bright.
- **A drawing looks darker on a screen than on the curtain.** With the same linear values, half of full light looks like two
  thirds on the curtain, and a tenth looks like a quarter. The owner compared four drawings with the LEDs on 2026-12-26.
  - Pictures judged on a screen: before sending, multiply all three colours of an LED by `(top / 255) ** 0.77`, where `top` is
    the largest of the three. Its hue stays, and its brightness is raised to the power of 1.77.
  - Pictures approved on the curtain need no correction.
- White is mixed from the three colours and has not been tuned on this curtain. Start with 15 parts of red, 10 of green and
  15 of blue in linear light, as the original controller does. For warm white, lower blue and tune it by eye.

## Brightness

- **Keep the sum within 68,000.** Above that, the device dims the whole picture: an accent darkens the background and the
  curtain seems to pump. With all LEDs lit, a pure colour fits up to 170 and white up to 56. The maximum sum is 102,000
  divided by `curtain_led_boost`, which is 1.5 by default. Changing `curtain_max_current` makes the curtain brighter or
  darker, but does not change the maximum sum.
- Design for the scale from 0 to 255 and leave the conversion to the device. 255 becomes level 104 with the living-room
  curtain's 750 mA, so one level is about 2.5 steps of your value.
- **Light far from the cable counts more.** The device dims a picture whose light is mostly in the far strands. Otherwise the
  first LEDs of the strand next to the cable go dark. When only the 5 farthest strands are lit, they get less than half of the
  current that the whole curtain would get. `fits()` below takes this into account. With a second pair of wires at the far end
  (`curtain_feeds: "2"`, as in the living room), they get more than half.
- Check the sum in the finished picture, after rounding.
- Do not add your own dithering. Neighbouring LEDs already round differently, which keeps slow fades smooth.
- Use values below about 10 only for "almost dark", and give a colour that people should recognise more light. Below 10 there are
  only four steps of brightness, and the hue is rough. An LED stays dark if its highest value of red, green and blue is 1 or less.
- Keep the curtain's light in Home Assistant at 100 %. The slider scales everything you send.

## Time

- A picture takes 35 ms (dark) to about 70 ms (all white) to reach the curtain. The movements in `tools/beat_preview` reach 16
  to 18 pictures a second.
- Send each picture about 60 ms before its beat, so that it is complete in time. The exact lead has to be tuned with sound.
- Give every accent at least two pictures, about 130 ms. If you send faster than the curtain can keep up, it shows only the
  newest picture, and a short flash can get lost.
- Write a movement as a function that takes the song's time and returns 400 colours, not as a list of frames. Pictures can
  then fall exactly on the beats, and the rate can change. See `Wired` in `tools/beat_preview/wired.py`; its light of 1.0 is
  sent as 150, which leaves room for accents.

## Sharp shapes that move smoothly

The owner approved this look on the real curtain on 2026-12-25, after two complete runs of three songs. It applies to every
scene, choreography and preview.

Shapes:

- A line that sits exactly on a row of LEDs lights only that row. Leave black gaps between shapes.
- Leave out soft glows, shadows, shifted copies of a line and any mix of a picture with the one before or after it. With so few
  LEDs, the owner saw them as blur.
- A short, weak trail is fine when it is part of the shape, like the falling lights of *Cascade* or the satellite of *Saturn*.

Movement:

- When a line is between two rows, both are partly lit. This alone makes the movement smooth.
- Move by at most one LED per picture, which is 15 LEDs a second. The middle is 14 LEDs from a corner, so give a wave from
  there at least one second.
- Crossfade from one scene to the next within 0.65 s. Keep both moving during that time. This is the only place where two
  pictures are mixed.

Beat:

- On a beat, brighten within one picture, hold for two, then fade out over 300 to 500 ms.
- Keep slow changes running all the time and let the beat add to them. A curtain that stops between beats looks broken.

The light of an LED, from 0 to 1, at `d` LEDs from the middle of a line:

    a = max(0, 1 - abs(d) / 0.967)
    light = (a * a * (3 - 2 * a)) ** 1.25

`reach` and `bell` in `custom_components/curtain_studio/prelude_rgb.py` calculate it.

## Flashes

Large areas may flash at most 3 times a second. Faster flashing can trigger seizures in people with photosensitive epilepsy.
The curtain itself could flash faster; the limit comes from the accessibility guidelines
([WCAG 2.3.1](https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html)). The shows in Curtain Studio
follow it too.

The limit applies when more than a quarter of the central field of vision flashes together. From 3 m away, that field is a
circle about half a metre wide. Single LEDs scattered over the curtain may sparkle faster.

## What the owner wants

- For scenes that go with any song, the album cover can decide the colours; a setting says how much. A choreography made for one
  song has its own colours and may take ideas from the cover.
- The beat and the parts of the song decide the movement.
- Flowing colours without shapes, such as the album's colours, stay in the background and are as smooth as Plasma and Rainbow.
  Flowing colours are better than blinking LEDs.
- LEDs may blink only in time with the music.
- The whole curtain must not pulse. He rejected that on 2026-12-22 because it looked like a fault.
- One song's colours blend into the next song's without a cut.
- Scenes and choreographies are sharp shapes on black (see above). His standard for quality is *Tunel*, neon frames that open
  from the middle on the beat.

## Sending

Turn on the ESP32's light with the effect *Curtain Studio*. Then send one UDP packet for each picture to its port 21324:

    bytes([2, 2]) + 1200 bytes

| Part | Meaning |
|---|---|
| First byte | the packet type (WLED's DRGB) |
| Second byte | how many seconds the last picture stays if nothing follows; then the curtain goes dark |
| 1200 bytes | red, green and blue of each LED, strand by strand, each from the top: `index = strand * 20 + row` |

By default, `packet()` puts strand 0 on the right. On the living-room curtain it is on the left, so use
`packet(mirrored(rows))`. The test tool applies this correction for addresses in
`tools/beat_preview/local/mirrored-curtains.txt` (one address per line). Use `--mirror` or `--no-mirror` to override it.
Check that the F reads correctly from the front, red at the top and blue at the bottom.

Tools:

- `packet()` in `tools/try_by_wire.py` takes a picture in rows from the top left and returns the whole packet.
- `tools/beat_preview/build.py` makes a page that plays movements with the song's sound.
- `tools/try_by_wire.py --songs` plays them on the curtain.

Helper functions:

    def linear(c: int) -> int:  # an sRGB value, 0 to 255
        v = c / 255
        return round(255 * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4))

    def fits(picture: bytes) -> bool:  # with the default boost of 1.5 and one pair of wires
        strands = [sum(picture[n * 60 : n * 60 + 60]) for n in range(20)]  # the first is next to the cable
        far = sum(light * (n + 1) ** 3 for n, light in enumerate(strands)) / 2205  # the mean of 1 to 20 cubed
        return max(sum(strands), far) <= 68_000

## Curtains on Bluetooth

They take one byte for each LED: 180 saturated hues, warm white, white or off. Single LEDs cannot be dimmed. When few LEDs
change, they reach at most about 10 pictures a second. If a choreography has to run there too, show its movement through
changes in hue, not in brightness.
