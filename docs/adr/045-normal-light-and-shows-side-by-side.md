# 045: Normal light and shows side by side

Date: 2026-12-31. Status: accepted. Changes the rule for lamps that somebody uses in docs/adr/033.

## Context

The strips and Hue lamps in the owner's living room are also his normal light. On the evening before a party, he asked for buttons and a page in Home Assistant that can always switch normal light on and off.

Three things stood in the way:

- **Nothing in Home Assistant could stop songs from getting lights.** Stopping a show ended it for one song only.
- **A lamp that somebody switched on during a song stayed theirs only until the next song.** Then the show took it again.
- **A Hue lamp did not switch at all.** While its bridge streams, it ignores all other commands for every lamp in the area, but reports them as done. Home Assistant showed the lamp as white while it stayed coloured on the ceiling.

## Decision

**A new switch, *Light with music*,** is the counterpart of *Light with television*. While it is off, songs are still followed, counted and recorded, but get no lights. A show that runs by itself ends at once. Shows that somebody starts, the light test and the singing app (docs/adr/010) still work. With both switches off, all lamps are normal lamps.

**A lamp that somebody switches on during a show is normal light until they switch it off,** even during the next songs and with the television. Once switched off, it rejoins the show at once.

- If no other lamp is in the show at that moment, they have switched off the whole room, so the lamp stays dark until the next song.
- A lamp that somebody switches off while it plays stays dark until the next song, as before.
- A lamp that was on before the first song still joins the show. People forget lights, and a party must not lack half of its lamps.

**Lamps and the curtain that somebody switches off during a pause come back when the music plays again** (added on 2027-01-01). The owner wants to pause a song, switch everything off and press play, and have the lights start with the first beat.

- **Switched off during the pause:** the lamp or the curtain comes back on play, because the pause counts as the end of a song for it.
- **A lamp switched off while the music played:** it stays dark until the next song, as before.
- **Another picture put on the curtain during the pause:** that picture stays.

**The action `release_lamps`** takes lamps out of the show right before a button switches them on. Without it, a strip that was already on as white light, covered by the show, would look unchanged to its controller. The attribute `playing` of *Light with music* tells a button which lamps are in the show.

**The action `rejoin_lamps`** is the way back (added later the same day). When the owner switched a strip off, it was dark for up to three seconds before the show took it again: Curtain Studio had to notice it first, and then to wait whether the whole room goes dark. With the action, a strip passes from its white straight into the show, and its own light is switched off below the stream. A Hue lamp passes over inside the stream.

**The stream to the Hue bridge shows the Home Assistant state** of each lamp in the area that is not in the show. Brightness, colour, on and off therefore work as usual for these lamps. When the stream ends, Curtain Studio sends the bridge the last state of each of these lamps.

**While a Hue lamp plays through the stream, only an action in Home Assistant counts as somebody using it.** A change of its state no longer counts, because the bridge reports what the stream does, and Home Assistant names the last person who used the lamp as the reason.

## Consequences

- Nobody has to know about shows to use a light. The buttons are automations in Home Assistant, because every home has other buttons and lamps.
- After a restart of Home Assistant, a lamp that was normal light during a show joins the next show.

## Rejected

- **One selection in Curtain Studio with the choices music, television and nothing.** What "automatic" means depends on the home, for example on whether the projector is on. Two switches are enough to build it in Home Assistant.
- **Taking a lamp out of the bridge's area when somebody uses it.** The stream would have to end for all lamps and begin again.
