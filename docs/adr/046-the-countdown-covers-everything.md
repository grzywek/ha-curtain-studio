# 046: The countdown to the New Year covers everything else

Date: 2026-12-31. Status: accepted.

## Context

The owner wants a countdown on the curtain for his New Year's party. He switches it on and off while music plays or the projector is on, and it must match the countdown on television. A speaker should tick like a clock, starting without a wait when he switches it on. From two minutes before midnight until five minutes after it, the show controls all lights in the home.

## Decision

**The countdown is a cover on the curtain** (`WiredLink.cover`). While it is on, every picture sent to the curtain's board shows the countdown. Everything underneath keeps running, including a song's choreography, the television's light, the schedule and the lamps. When the cover is removed, the curtain immediately shows what is underneath. If the board was playing a choreography by itself (docs/adr/032), Home Assistant sends the pictures again while the cover is on.

**The lamps follow in three steps:**

| When | What happens |
|---|---|
| While the countdown shows | All lamps that are playing get dimmer, and so do other lights that are on, if the owner has named them. If somebody changes a light meanwhile, it stays that way. |
| From two minutes before midnight | `Lighting.hold` keeps shows and the television away from the lamps. Lights that cannot play go out. The lamps pulse with the seconds, go dark for the last ten, play everything at once for a minute, then flash with the fireworks on the curtain. |
| Five minutes after midnight | All lights return to how they were, and the countdown switches itself off. |

If someone switches a light on during the show, it stays on, also afterwards.

**The clock is Home Assistant's, adjusted to match the television's.** The television picture arrives seconds late, and each app has its own delay. The owner taps when the television's clock reaches a whole minute.

**The ticking plays all day, and only the volume changes.** Music Assistant needs about three seconds to start a speaker. So one endless sound plays at volume 0 and gets loud with the countdown. It is generated while it is sent, six seconds ahead. The player reports when the sound began, so each tick can be matched to a second of the countdown.

The sound begins with silence, and ticks are sent only after the speaker reports volume 0. In a test on 2026-12-31, a HomePod that was playing nothing ignored the command to be silent and ticked at 76 %.

**Five minutes before midnight, the countdown switches itself on,** because nobody at a party remembers in time. The owner can turn this off.

**A curtain on Bluetooth can show the countdown all the time.** It is a job of its own there, because one message carries at most 79 changed LEDs and takes about a tenth of a second (docs/adr/010). `countdown_bluetooth.py` stays within one message for each picture, except when large figures change. After midnight, the curtain shows fireworks for 12 hours. If something else takes the curtain, the countdown takes it back after two seconds.

## Consequences

- The countdown with lamps, sound and the show at midnight needs a curtain connected by wire. Over Bluetooth, a whole picture takes a quarter of a second or more.
- The strobes in the first minute flash up to 7.5 times a second if the warning for the mode Party was confirmed. Otherwise they stay below 3.
- Dashboards get a card, `custom:curtain-studio-countdown`. Home Assistant loads its file with every page.
- We don't know how long after its report a speaker is actually heard. The owner adjusts the ticks by ear.

## Rejected

- **The countdown as a show or a job of its own:** it would end the song's show, and the music's light would return only with the next song.
- **Starting the sound each time the countdown appears:** the owner asked for no wait, and a 20-second appearance would lose its first seconds.
- **Measuring the television's delay from its picture:** the clock is not always on screen, and apps with copy protection send a black picture.
