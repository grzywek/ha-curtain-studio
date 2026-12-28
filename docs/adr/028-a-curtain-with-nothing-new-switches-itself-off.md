# 028: A curtain that shows nothing new switches itself off

Date: 2026-12-28. Status: accepted. Tested with both kinds of curtain in simulation, not yet on a real one.

## Context

When the music ends, the last picture stays on the curtain until somebody switches it off. On 2026-12-28 the owner asked for this: "after a few minutes without a change of the picture, it should switch off".

## Decision

- **A curtain switches itself off when nothing on it has changed for 5 minutes.** This applies to every still picture and colour, whoever set it. For each curtain, the owner can choose another time or "never" (*Settings → Switch off when nothing changes*). The time is `rest_after` in the entry's options, in minutes; 0 means never.
- **These stay on:**
  - moving pictures, and the curtain's own scenes and microphone music;
  - a show whose song is playing, even if its picture stands still;
  - a picture with a set duration: from the schedule, a playlist or a command.
- **The time counts from the last change.** Changing the brightness or switching the curtain on restarts it.
- **The running job continues.** If a song is paused long enough for the curtain to switch off, its show lights the curtain again when the song resumes. For the schedule, the switch-off is not a person's command: the next rule applies as usual.
- **The preview says why the curtain is off.**
- **After a restart of Home Assistant, the connection matters:**
  - Wired: the board reports that its light is still on, so a picture from before the restart goes out too, 5 minutes after the restart.
  - Bluetooth: nobody knows what the curtain shows, so it stays as it is until Curtain Studio shows something on it.

## Rejected

- **Switching off when the music stops:** the pictures between two songs would go out, and a still picture without music would stay on for good.
- **Leaving out pictures that somebody chose by hand:** the owner asked for a rule about the picture, not about who put it there. To keep a picture on, choose "never" or give the picture a duration.
- **Off by default:** a setting that nobody finds helps nobody.
