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

**The show is dark, and then it strikes** (changed on the same day, after the owner's first test). The owner said: "not enough punch, and too bright; any song has better lights than our fireworks". The first version lit the room at 15 to 20 % of its full light on average. A designed song averages 2 % in Party.

- **First minute:** a score of flashes for the curtain, the strips and the lamps (`countdown_art.score`). Each of its eight parts has its own idea, such as a duel, a silence, a drop, lightning or a build-up.
- **Flashes:** each one uses the full light and is gone in about a tenth of a second. The room is dark for more than half of the first minute and for three quarters of the fireworks.
- **Fireworks:** six kinds of shells, fired in salvos with darkness between them.

**The number has all the light, and nothing stands beside it.** A photo from the owner's living room showed the dim background shining nearly as brightly as the figures. On these LEDs, a tenth of the light looks like a quarter ([pictures by wire](../curtain-by-wire-pictures.md)). The background now goes out when a second strikes, then swells and flickers until the next one.

**The lamps keep a quarter of their light while the countdown shows** (2026-12-31). The quarter is calculated from the actual light, not from the brightness setting. At 100 %, that setting means all the light a strip has. The first version kept a third of the setting, which was almost dark, and the light of the strip over the owner's sofa jumped. The lamps now dim over 1.2 seconds, in steps that look even.

**The buttons for the tests act at once.** The speaker already has the ticks for the next few seconds, so while the ticking is on, a test starts nine seconds earlier in the countdown. Until 2.43.0, it waited nine seconds instead, and the owner thought the buttons did not work.

**The ticking has two sounds:** one for the evening and one for the last minute. The owner found a third sound between them too much.

**White is only for single flashes.** After the second version, the owner said: "white comes on for quite long at times and lights the room too much, but the idea is nice". A strobe with all lamps at once, eight times a second, looks like constant white light, so it now jumps from lamp to lamp. A firework lights one strip and one lamp in its own colour.

## Consequences

- The countdown with lamps, sound and the show at midnight needs a curtain connected by wire. Over Bluetooth, a whole picture takes a quarter of a second or more.
- The lights flash up to 10 times a second if the warning for the mode Party was confirmed. Otherwise, everything that follows a flash within 0.36 seconds is left out, which keeps them below 3.
- Dashboards get a card, `custom:curtain-studio-countdown`. Home Assistant loads its file with every page.
- We don't know how long after its report a speaker is actually heard. The owner adjusts the ticks by ear.

## Rejected

- **The countdown as a show or a job of its own:** it would end the song's show, and the music's light would return only with the next song.
- **Starting the sound each time the countdown appears:** the owner asked for no wait, and a 20-second appearance would lose its first seconds.
- **Measuring the television's delay from its picture:** the clock is not always on screen, and apps with copy protection send a black picture.
