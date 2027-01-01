# 049: The New Year's film is an effect in full colour

Date: 2027-01-02. Status: accepted.

## Context

The owner wants a three-minute New Year animation on his garage curtain for some days after midnight. That curtain is getting an ESP32, which drives its LEDs by wire, so it can show every colour and 15 pictures a second (docs/adr/013). The countdown (docs/adr/046) is for one night only and ends five minutes after midnight.

Until now, only songs had long animations in full colour: choreographies and scenes. Effects, GIFs, drawings and everything else had one byte for the colour of each LED (docs/adr/012), even on a curtain by wire.

## Decision

- **The film is an effect, `new_year`.** The schedule, playlists, the library, the light's effect list and actions can use it without changes. It shows a sparkler that writes the year, snow over a town, fireworks, a toast, wishes that scroll by and the first morning.
- **An effect can have pictures in full colour** (`Effect.full_colour`, `Effect.light`). How the film looks depends on the connection:

  | Curtain | Colours | Speed |
  |---|---|---|
  | By wire | full colour | 15 pictures a second |
  | Bluetooth | colour bytes, only outlines visible | one picture every half second at most |

- **`new_year.py` calculates each picture from the time.** The film lasts 180 seconds. Its last picture is almost the same as its first, so it repeats without a visible cut. By wire, late pictures are skipped, so the film keeps its length.
- **No sound and no flashes of the whole curtain.** People who pass the garage did not choose to look. From one picture to the next, at most a quarter of the LEDs may change their light by more than a tenth of the full light in the same direction. `tests/test_new_year.py` checks this.
- **The year comes from the calendar.** In December, the film shows the next year.

## Consequences

- The wishes are in Polish and are part of the film. For another language, change `WISHES` and check that the words still fit between the toast and the morning.
- Home Assistant sends the pictures to the board one by one over the network, so weak Wi-Fi in the garage can make the film stutter. The board stores pictures in advance only for songs (docs/adr/032).

## Rejected

- **A choreography file.** Choreographies belong to songs and follow a player. The schedule and the library cannot use them.
- **A GIF or an animation in the library.** These have colour bytes and at most 300 pictures; the film has 2,700.
- **A longer countdown.** It covers everything else on the curtain and takes over the room's lamps, which is right for one night only.
