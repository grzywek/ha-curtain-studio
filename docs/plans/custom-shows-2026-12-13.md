# Custom shows per song (2026-12-13)

Status: proposed, waiting for the owner's OK. This plan builds on phases 4 and 5 of `docs/plans/music-shows-2026-12-11.md`. It replaces that plan's free-form timeline editor with a section editor (`docs/adr/008`).

## Goal

The owner makes a show for one song his own. He decides what each part of the song looks like on each curtain and light, and which single moments stand out. A saved show already plays by itself when its song starts (auto shows). This plan adds a way to make one.

The first song is *Miasto Szczęścia (Live)* by Miuosh, Smolik, NOSPR and Natalia Grosiak, from the album *MIUOSH | SMOLIK | NOSPR*. It is in the owner's Music Assistant library as `library://track/594`. With this song, the owner will judge whether per-song shows are worth the work.

## What we know about the first song (2026-12-13)

- It is a live recording with a symphony orchestra, so the tempo is not constant. A beat grid fitted to one BPM would drift. Accents on the beat therefore need Music Assistant's own beats. These come from the MilkDrop Visualizer relay now, or from the analysis once Music Assistant 2.11 is installed.
- Music Assistant 2.10.16 never saves an analysis for Spotify tracks (music-assistant/support#7341, fixed in 2.11.0, due 2026-12-16). Until then, the API has no energy curve and no beat list for this song.
- The owner can mark the song's parts and big moments by ear while it plays. This needs no analysis.

## Design

### Section plan (docs/adr/008)

The show stores what the owner edits as `plan`:

```
"plan": {
  "sections": [{"start", "label",
                "lanes": {lane id: {"look", "accent", "intensity", "brightness": [from, to]}}}],
  "moments":  [{"t", "lanes": [lane id, ...], "kind": "flash" | "blackout" | "strobe", "length"}]
}
```

- A section lasts until the next one starts. The last one lasts until the end of the song.
- If a section leaves out a lane, or one of a lane's settings, the lane keeps its settings from the previous section.
- `look`: any curtain or light look the show model accepts.
- `accent`: one of the show model's accent patterns (beat, half, bar, offbeat, pulse, strobe), or none.
- `brightness`: ramps from `from` to `to` over the section.
- Moments compile into brightness keyframes and short accents. The strobe cap and every budget apply to them.

A new module, `plan.py`, compiles the plan into the lanes' cues, accents and brightness keyframes. `normalize_show` and the budget checker then run on the result. The generation report lists everything the compiler changed or dropped, and why.

A show with a plan gets its lanes only from the compiler. A show without a plan plays as before. This covers older saved shows, the live-beats draft, the fallback and calibration.

The rule-based draft (`draft.py`) also produces a section plan, so every draft opens in the editor. In a long section, the draft changes the look every 16 bars, and each of those stretches becomes its own section.

### Sections of a song

- Sections come from the owner's marks. Without marks, they come from the analysis' energy sections. Without an analysis, the song is one section.
- A mark is the song position the owner heard when he tapped. It is the media clock's position, minus the speaker delay, minus a typical reaction time of 0.2 s (as in the tap calibration).
- When the show has beats, a section start snaps to the nearest downbeat within half a beat. Without beats, it stays where it was marked.
- The synced lyric lines from Music Assistant appear next to the sections, to help find the parts. They stay in Home Assistant's storage. They do not go into the repo.

### Shows tab in the panel

- **Show list:** the song, who made the show (draft or owner), Play, Delete.
- **New show for the playing song:** the song, whatever analysis and lyrics Music Assistant has, and the fixtures from the auto-show settings.
- **Listen and mark:** while the song plays, the panel follows its position. The fixtures keep doing whatever they do. A big button and Space add a section start. A second button adds a moment. Undo removes the last mark.
- **Section list**, one row per section:
  - the start, with nudges of one beat or 0.1 s
  - a label
  - for each lane: a look chip (the existing look pickers), an accent (none or one of the patterns above), an intensity, a brightness ramp, and *Same as above*, which copies that lane's settings from the previous section
  - mood presets that fill the row: Calm, Build, Full, Hit, Blackout
- **Moments list:** time, lanes, kind and length. A strobe stays at 3 flashes/s or slower unless the strobe warning was accepted.
- **Preview** shows a section's look on the stage. **Play from here** seeks the player to the section's start and runs the show.
- Each row shows the budget checker's warnings and the reason.
- **Save.** From then on, the show plays whenever its song starts.

## Slices

| # | Slice | Done when |
| --- | --- | --- |
| 1 | Section plan: model, validation, `plan.py` compiler, websocket commands, and the rule-based draft producing a plan | Tests compile plans into lanes, check budgets and the report, and play an old show without a plan. |
| 2 | Shows tab: list, new show for the playing song, listen and mark, section list, moments, preview, play from here, save | Each new panel command has a round trip through `hass_ws_client`, and the tab is checked on the harness. |
| 3 | First show: *Miasto Szczęścia (Live)*, written with the owner and played on his curtains and lights | The owner says whether per-song shows are worth it. |
| 4 | After Music Assistant 2.11: the song's analysis and beats, accents and section starts on the beat, an energy strip in the section list | The song's show uses Music Assistant's beats, and the flashes stay on the beat to the end. |
| 5 | AI draft into a section plan (docs/adr/003), regenerating one section. Needs an AI provider in Home Assistant. | A draft compiles into a section plan without budget violations, and the report lists every replacement. |

Slices 1 and 2 are large. Each gets its own session, started from this plan. Slice 3 needs the owner at the curtains.
