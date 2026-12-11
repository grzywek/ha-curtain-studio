# 005: How a running show treats budgets, brightness, flashing and the end of the song

Date: 2026-12-11. Status: accepted. Terms (cue, accent, look, lane, fixture, budget): `docs/plans/music-shows-2026-12-11.md`.

## Context

Phase 2 of the music-shows plan added the runner that plays a show, but left several rules open. This record settles
them, so that the editor (phase 4) and the AI-draft compiler (phase 5) follow the same rules as the runner. The
runner and the budget checker share their code in `budget.py`.

## Decisions

- **A light's budget is a minimum gap between commands.** With a budget of 4 commands a second, two commands are at
  least 0.25 s apart.
- **The runner may drop accents and brightness steps. It does not drop cues.**
  - A cue that cannot go out on time goes out as soon as the budget allows, and the runner reports it as late.
  - When the show starts, the runner drops the accents and the light brightness steps that do not fit the budget or
    the flash cap.
  - While the show plays, it skips an accent that would come more than 80 ms late, and a brightness step that the
    next step has already overtaken.
  - Each accent costs two commands: the flash or pulse, and the fall back.
- **The flash cap applies to every accent, per fixture.** Pulses on the beat count, as well as strobe flashes. The
  default cap is 3 a second. A higher cap needs `strobe_warning_accepted` in the fixture's settings.
- **Curtain brightness before hardware check 3.** *Settings → Brightness test* answers that check. Until the owner
  confirms there that one `D0` packet dims the picture currently on the curtain:
  - the runner reads a picture's brightness from the lane's brightness track at the cue's time and sends it with that
    cue's upload;
  - the look's later frames keep that brightness.

  After the test passes, the runner sends brightness steps and accents as single packets between uploads, within the
  curtain's packet budget (default 4 a second; check 4 has not measured it yet).

  Built-in scenes, music mode and colours change brightness with their own mode command, whether or not the test
  passed. The engine already did this before shows existed.
- **Offsets.** A media player's offset is the speaker's delay, so the show runs that much later. A fixture's offset
  is its reaction time, so its commands go that much earlier.
- **When a show ends, the lights go back and the curtains stay.** The lights return to the `scene.create` snapshot
  however the show ends: the song ends, another song starts, the player stops, `stop_show`, or Home Assistant stops.
  Each curtain keeps its last look.
- **The schedule waits for a show.** The scheduler skips a curtain while a show runs on it. It applies its rule on
  the next tick after the show.
- **Shows run on an injected clock.** All show code reads time through `clock.TimeSource`. Tests replace it with a
  virtual clock (`tests/fakes.py`) and play whole shows on a real `CurtainEngine` with a fake link, light and player.

## Rejected options

| Option | Why rejected |
| --- | --- |
| A token bucket for light budgets | It allows bursts, and bursts choke Zigbee meshes and Hue bridges. |
| Delaying accents that do not fit | A flash off the beat looks worse than no flash. |
| Applying the brightness track to every frame of an animated look | The engine sends a full picture whenever the brightness changes, so every frame of a fade would take 1–1.3 s. |
| One flash cap for the whole show | The fixtures may be in different rooms (house and garage). The README describes the remaining risk: two lights in one room that flash on alternate beats add up. |
| Restoring the curtains after a show | Nothing records what a curtain showed before. The schedule or the owner decides what comes next; `resume_schedule` does it at once. |
| Patching the event loop's clock in tests, or testing in real time | A patched loop clock misbehaves with Home Assistant's executor jobs and timers. Real-time tests are slow and flaky on a busy machine. |
