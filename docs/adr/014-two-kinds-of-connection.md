# 014: A curtain is connected by Bluetooth or by wire

Date: 2026-12-25. Status: accepted.

## Context

An ESP32 now drives the living-room curtain over the curtain's own two wires (docs/adr/013). Until now, only a script on
a computer could send it pictures, because Curtain Studio supported only Bluetooth. The garage curtain stays on
Bluetooth for about a year.

The two connections differ in more than how a picture travels:

| | Bluetooth | By wire |
|---|---|---|
| Time to send a picture | 0.25 to 3 s | 35 to 70 ms |
| Colours | one byte for each LED (docs/adr/012) | red, green and blue for each LED |
| Built-in scenes, microphone music | in the curtain's controller | none |
| Movements (loop, slide, blink, breathe) | in the curtain's controller | none |
| What comes back | its state, and an answer to commands | the state of the board's light, and that the board refuses a picture |

## Decisions

- **One engine for each kind.** `WiredEngine` derives from `CurtainEngine` and takes a `WiredLink` instead of a
  `CurtainLink`. Both share the code for jobs, playlists, the schedule, the view and shows.
- **A curtain keeps its address when its connection changes.** The schedule, shows, visible area and delays are all
  stored under that address. *Reconfigure* on the config entry changes only `connection` and its settings. An entry
  without `connection` uses Bluetooth. A curtain added by wire gets its board's MAC address.
- **The owner picks a light, not a network address.** Curtain Studio uses the light to find its ESPHome entry, which has
  the board's current address even after it changes. It also switches the light on with the effect *Curtain Studio*,
  because the board accepts pictures only while that effect runs.
- **Whoever changes the light wins.** If somebody switches it off or picks another effect, the running job ends without
  an error. Curtain Studio takes over again only when somebody starts something new.
- **A restart of the board is not a choice.** After a power cut, the board's light is off, although nobody switched it off.
  Curtain Studio can tell because the light was unavailable before. It switches the light on again and sends the last
  picture. After a second restart within a minute, it leaves the light off: a curtain that draws too much current
  restarts its board each time it lights up.
- **The board keeps a picture for good** (255 as the number of seconds in WLED's packet), even while Home Assistant
  restarts. Packets can get lost, so Curtain Studio resends the last picture once a second.
- **At most 15 pictures a second, enforced where pictures are sent.** Effects and scrolling text ask for the next
  picture without a pause. Bluetooth slowed them down. By wire, without a limit, they would send pictures nonstop and
  Home Assistant would stop responding.
  Home Assistant wakes up a few milliseconds late each time, so each picture's turn is counted from when the last one
  should have left. Counted from when it was sent, only 14.2 pictures a second instead of 15 reached the owner's curtain
  (2026-12-28). If a picture is more than 20 ms late, the next turn is counted from that picture.
- **Effects keep the speed they have on Bluetooth.** They move one step per picture, so by wire a step without its own
  pause takes 0.25 s. This is decided in one place: `WiredEngine.source`.
- **Home Assistant draws the movements.** Nobody has measured how fast the Bluetooth controller moves pictures at a
  given speed. By wire, the ranges are:
  - loops and slides: 1 to 15 LEDs a second
  - a breath: 6 to 2 s
  - blinking: 0.5 to 2 flashes a second, below the safety limit of 3 (WCAG 2.3.1)
- **Colours are sent as light values.** A frame holds either 400 colour bytes or 1200 values of red, green and blue as
  linear light. One table converts colour bytes to light. The red, green and blue of every colour add up to 170 for each
  LED, so the board can show a fully lit curtain without dimming it. Hues look as they do on a screen, so the preview
  matches the curtain.
- **Brightness scales the light.** Half the brightness halves every value, like the slider of the board's own light.
  Dimming resends the same picture, so shows can dim any picture. The Brightness test finds out whether Bluetooth can do
  that, so a curtain by wire counts as having passed it.
- **What a curtain cannot do is refused with a reason.** Playlists, the schedule and shows skip built-in scenes and say
  so. `capabilities` in the snapshot tells the page what to leave out.
- **A light that belongs to a curtain cannot be a show's light.** Otherwise two parts of a show would drive the same
  LEDs.

## Rejected options

| Option | Why rejected |
|---|---|
| Use the ESPHome integration's own actions for each picture | They are made for commands, not for 15 pictures of 1200 bytes a second. |
| Let the owner type the board's address | It can change, and Home Assistant already knows it. |
| Add a new curtain for the wire instead of changing the existing one | The schedule, shows, visible area and delays would have to be set up again. |
| Run effects at 15 steps a second | They would run almost four times as fast as on the garage curtain. |
| Let the page work out from the connection what to hide | Every new kind of connection would need a change in the page. |

## Consequences

- An address is now a Bluetooth address or a board's MAC address. A curtain that came from Bluetooth can go back. One
  that was added by wire cannot, because its address is the board's: it has to be added again.
- The curtain appears as two lights in Home Assistant: the board's own and Curtain Studio's. The board's effects
  (Rainbow, Twinkle) still work, and starting one ends what Curtain Studio plays.
- Curtain Studio does not know whether a picture arrived. It only learns when the board refuses pictures. The curtain
  then counts as unavailable until the board accepts a picture.
- The time a picture takes is calculated from the default times and current in `firmware/esphome/curtain.yaml`, because
  the board does not report its settings. With the living-room curtain's settings, the real time can differ by some
  milliseconds.
- Effects, texts and pictures still use colour bytes. Full-colour animations come in the next step of
  `docs/plans/lights-with-music-2026-12-25.md`.

## Open

- Curtain Studio has not sent a picture to a real curtain by wire yet. White and warm white have not been tuned by eye.
- The side of the first strand is a setting, because it depends on how the curtain hangs. On the living-room curtain, it
  is the left side. If the letter F in `tools/try_by_wire.py --check` appears mirrored, the other side is right.
