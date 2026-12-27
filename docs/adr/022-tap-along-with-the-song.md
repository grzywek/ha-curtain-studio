# 022: Sync by tapping along with the song that plays

Date: 2026-12-27. Status: accepted. Replaces the click track of docs/adr/007 as the first way to set the speaker delay, and the delay of docs/adr/021, which was added to the speaker delay. Tested against a fake player and in the panel's test page; not yet tried on the owner's curtain.

## Context

On 2026-12-27, the owner tried to set the delay for songs from the Spotify app. The section had three delays, buttons for 10 ms steps and long instructions. Three things went wrong:

- The setting was hard to find. It was at the bottom of Settings, under the worker's token.
- The owner tapped only the click track's high click, once every 2 seconds, as the flashing box suggests. The panel collected taps for 10 seconds, needed 8 and answered "You tapped 6."
- The owner asked for a way to tap to the song itself, and called 10 ms steps absurd.

## Decisions

- **The owner taps the strong beats of the song that plays**, the first of each bar, from Spotify or from Music Assistant. The panel uses the same bars as the beat light: from the choreography's file, the worker's analysis or Music Assistant. This works even while the beat light is off.
- **Six taps are enough.** The panel checks them at the sixth tap and keeps collecting if they are too uneven. There is no time limit, but a pause of 5 seconds ends the round. The result needs a standard error of at most 25 ms, so a few taps must be more even than many.
- **The panel picks the delay nearest to the current one**, or the shortest if none is set. It has to choose because taps on a song give the delay only within one bar, about 2 seconds. Most speakers lag less than that. *One beat earlier* and *One beat later* correct the rest.
- **One slider replaces the buttons.** The running show follows the slider as it moves. The value is saved when the slider is released.
- **Each way of playing has its own complete delay**: `offset_ms` for songs from Music Assistant and `live_delay_ms` for songs from a live source.
  - The panel changes the delay that belongs to the song that plays and leaves the other as it is.
  - Until `live_delay_ms` is set, `offset_ms` applies to both.
  - Settings from 2.20.0 are converted when they are read.
- **The click track stays**, folded away, for when no song with known beats is at hand. It accepts taps on every click or on the high clicks only.
- **The section is above the worker's settings**, and the card of the playing song links to it.

## Rejected

- **Setting the delay from the position that the speaker itself reports.** Only some integrations report it, and only in whole seconds. Nobody has checked that it matches what is heard over AirPlay.
- **Listening with the phone's microphone.** Browsers allow this only over HTTPS, and most Home Assistant installations are opened over HTTP at home.
- **Refusing taps on every beat.** The panel asks for the strong beat because that leaves fewer possible delays, but many people tap every beat.

## Consequences

- If a speaker lags more than one bar and no delay is set, the first result is a whole bar short. The beat light then looks right, but changes in a choreography come one bar early. Pressing *One beat later* four times corrects it, because the buttons count a beat as a quarter of a bar in every song. After that, new taps keep the right bar.
- The result is only as good as the song's analysis. If the bars are wrong, the delay is wrong by the same amount, so it is worth checking with a second song.
- A panel that was open during the update must be reloaded, because `sync/delay` has replaced the `live` field of `calibration/offset`.
