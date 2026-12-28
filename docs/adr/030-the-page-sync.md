# 030: The Sync page shows what the lights follow and how far they are from the sound

Date: 2026-12-28. Status: accepted. Tested in simulation; the pings were also tested in the owner's network. Not yet used with a real show.

## Context

On 2026-12-28 the owner wrote: "At times I had the impression that something drifted apart, and I didn't know where to start checking." He asked for one place that shows how each part of a show is kept in time with the beats. It should also show the devices, their pings and the network quality.

Many parts have to agree: the player that reports the position, the delay until the sound is heard, the source of the beats, Home Assistant, the network and the curtain's board. Until now, each kept what it knew to itself.

## Decision

- ***Music → Sync* shows everything on one page:** whether the lights are in step, what to check first, what each part follows, the devices, and what has happened.
- **The listener is the judge.** This program on another computer hears the actual sound (docs/adr/023). A song's own beats can't reveal a wrong delay, because they are placed using that same delay and the player's position. For every bar that passes, `Steps` compares when the lights showed its start with the nearest beat the listener heard. The result is the median of the bars in the last 30 seconds.

  | Difference | Meaning |
  |---|---|
  | Up to 50 ms | In step |
  | Up to 100 ms | Worth a look |
  | More | Out of step |

  - A new song, a jump or a new delay restarts the comparison. After a jump, the bars up to the reported position don't count, because the speaker is still playing the old place.
  - If the listener counts twice as fast as the song, nothing is compared.
  - The comparison uses only the nearest beat, so it can't tell whether the lights are a whole beat off. If the listener hears the strong beat elsewhere in the bar, the page says so.
- **Without the song's own beats, there is nothing to compare.** Lights that follow the listener are timed by the sound itself, and the page says that. Without a listener, it says that nobody hears the music.
- **Devices are pinged every 2 seconds while a show plays or the page is open.**
  - These are Music Assistant's server, the speakers, the listener, the boards of wired curtains, and lights whose address Home Assistant knows. Only addresses in the home network are pinged.
  - The pings use icmplib, which comes with Home Assistant, with one thread per device. Its `multiping` lost about 3 of 100 answers that the system's own ping received at the same time.
- **Signal strength comes from the device's own sensor in Home Assistant, if it has one.** For Bluetooth, it comes from the connection.
- **The page also measures how late Home Assistant's timers run,** because its pictures leave just as late.
- **The history stays in memory.** It holds half an hour of measurements and the last 200 events, such as jumps, pauses, late pictures and a listener that doesn't answer. The button *Something is off now* adds what is known at that moment. Restarting Home Assistant deletes the history.

## Rejected

- **Correcting the delay automatically.** The measurement has to prove itself first, because the listener sometimes counts twice as fast. Automatic correction can be added later.
- **Asking the board which pictures arrived.** The protocol (WLED's UDP) has no answers. Pings to the board reveal a bad connection, but not a single lost picture.
- **Home Assistant sensors for all of this.** Every 2 seconds, they would fill its database with numbers that matter for only a few minutes.
