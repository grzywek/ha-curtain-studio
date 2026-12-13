# Automatic shows designed for each song (2026-12-13)

Status: approved by the owner on 2026-12-13. Work on slice 0 has started. Revised the same day after his feedback: the whole process must be automatic, and the owner only corrects. This plan builds on phases 4 and 5 of `docs/plans/music-shows-2026-12-11.md` and replaces their editor and AI draft. Decisions: `docs/adr/008`. ADR 003 still applies, except that the AI now receives the lyrics by default.

## Goal

When a song plays through Music Assistant, Curtain Studio builds a show designed for that song without any help. An AI designer receives everything that can be learned about the song and plans every scene. Each scene is timed to the words, the beats, the tempo and the changes in the music. The album cover sets the colours, as a hint rather than a rule, so the shows feel consistent. Scenes may pass into each other with smooth transitions. The owner only corrects what he does not like.

The first song is *Miasto Szczęścia (Live)* by Miuosh, Smolik, NOSPR and Natalia Grosiak, from the album *MIUOSH | SMOLIK | NOSPR* (`library://track/594` in the owner's Music Assistant library). It is a Spotify track and a live recording with a symphony orchestra, so its tempo drifts. The plan does not wait for Music Assistant 2.11: the relay and the worker supply everything the show needs. With this song, the owner will judge whether designed shows are worth the work.

## What the sources give (checked 2026-12-13)

- **Music Assistant's API:** the track's metadata, the cover, the BPM, an energy curve (1800 bins), and synced lyrics only line by line (`lrc_lyrics`, when a lyrics provider finds them). Version 2.10.16 saves no analysis for Spotify tracks (music-assistant/support#7341, fixed in 2.11.0, due 2026-12-16). Beats, band envelopes and vocal activity are stored, but no version exposes them.
- **The MilkDrop Visualizer relay** (`tap.py` at tag 2.10.16) sends:
  - every beat and downbeat
  - the cover's palette
  - the decoded audio of the song being played: every sample, in mono, at 8 bits, in consecutive windows of 1024 samples, each stamped with the moment it is heard

  The relay does this for any player that Music Assistant streams to.
- **Wokal** (the owner's own project, `~/Code/wokal`, `lyrics_sync.py`) times lyrics to the word. It separates the voice (BS-RoFormer) and runs CTC forced alignment of the text on it (torchaudio's MMS aligner). On one song, measured against line starts read from the voice's spectrogram, its median error was 40 ms. LRCLIB's synced lines were 250 ms off at the median, and once 3.2 s off (Wokal's `docs/plans/lyrics-sync-spike-2026-11-07.md`). Wokal also separates stems (HTDemucs) and transcribes piano notes (Transkun).
- **Home Assistant** cannot do the heavy analysis. It ships no numpy, and the owner's Home Assistant runs in a VM on a 2-core NAS processor (Ryzen R1600).

## Pipeline

1. **Capture (in Home Assistant).** On a song's first play through Music Assistant, Curtain Studio records the relay for the whole song: the audio, the beats and the palette. A pause continues the recording. A seek, or a gap longer than a second, leaves the recording incomplete: Curtain Studio discards it, says so in the status, and records again on the song's next play. It adds the metadata, the cover and the lyrics from Music Assistant. The audio stays in memory, or in a temporary file, until the analysis has finished, and is then deleted. Only derived data is kept, the same way Music Assistant's own analysis and visualizer work. Audio never leaves the home network. A song in a local library can later be read from its file at full quality.
2. **Analysis (a worker outside Home Assistant).** A Python service, like Wokal's worker, takes jobs from Curtain Studio over HTTP and returns a **song dossier**. It runs on the Mac first. Later it moves to an always-on machine: the dev VM or a container on the NAS, decided at deploy time with the owner. The dossier contains:
   - **tempo:** every beat and downbeat, the metre, and how the tempo drifts
   - **structure:** sections with their function (intro, verse, chorus, bridge, instrumental, outro)
   - **instruments:** loudness of the voice, drums, bass and the rest (here the orchestra) for every beat; the strongest hits; where the voice sings
   - **lyrics:** every line and every word with its start and end, from Wokal's method on the voice stem. Music Assistant's synced lines serve as a check.
   - **harmony and notes:** the key, the chords on each beat, the sung melody, and the notes of the bass and the rest (transcribed to notes). Per bar, it summarises the range, the density and the direction of the melody.
   - **colours:** the cover's palette

   Each item states its source and confidence. A missing item is named, with the reason. Nothing is guessed (the rule of `CLAUDE.md`).
3. **Design (AI, through Home Assistant's AI Task, ADR 003).** The AI designer receives:
   - the dossier, including the full lyrics with word times
   - the catalogue of looks, with what each look costs in Bluetooth time
   - the fixtures, with their budgets and lead times
   - the palette, as a hint

   Everything in the dossier, including the lyrics, goes to the owner's AI provider in Home Assistant: the Anthropic integration (entry "Claude") with the AI Task entity `ai_task.claude_ai_task`. Both were checked in his Home Assistant on 2026-12-13. Ollama is not set up. It would be the option for keeping everything at home.

   It returns a **show plan** (ADR 008): scenes for each part of the song and each lane, the transitions between them, and moments tied to a word, a beat, a hit or a section.
4. **Compile (code).** `plan.py` turns the anchors into times. It moves scene changes onto downbeats, plans each upload's lead time, and enforces the budgets and the strobe cap. The palette is not enforced. A generation report lists every change the compiler made.
5. **Play.** The designed show is saved for the song and plays whenever the song starts, from its second play on. The first play uses the live-beats draft, as today.
6. **Correct (the panel's Shows tab).** The owner sees the scenes next to the lyrics. He can:
   - move a scene's start to another beat or word
   - swap a look
   - change the brightness or a transition
   - have one scene, or the whole show, designed again with a hint ("calmer here")

   A scene he corrected is marked as his. The next design keeps it.

## Show plan

```
"plan": {
  "palette": [colour, ...],
  "scenes":  [{"at": anchor, "label", "by": "ai" | "owner",
               "lanes": {lane id: {"look", "accent", "intensity", "brightness": [from, to], "transition"}}}],
  "moments": [{"at": anchor, "lanes": [lane id, ...], "kind": "flash" | "blackout" | "strobe", "length", "by"}]
}
anchor: {"section": n} | {"bar": n} | {"beat": n} | {"line": n} | {"word": n} | {"hit": n} | {"t": seconds}
```

- A scene lasts until the next one. If a scene leaves out a lane, or one of a lane's settings, the lane keeps it from the scene before.
- Anchors refer to the dossier. If the owner moves a beat or a word, every anchor on it moves with it.
- `transition`:
  - `cut`, on the downbeat
  - `fade`: the brightness goes down before the change and comes back after it
  - `slide`: the new picture moves in with one of the curtain's own movements (for example Slide down or Loop left), sent in its show packet

  A curtain shows one picture at a time, so a fade is made with brightness.
- Moments compile into brightness keyframes and short accents, within the strobe cap and the budgets.

## Slices

| # | Slice | Done when |
| --- | --- | --- |
| 0 | **Spike on the Mac**, using the owner's Wokal songs already on this Mac (the originals in iCloud Drive/Wokal, their aligned lyrics in `~/Code/wokal/data/lyrics`), each at full quality and in its 8-bit relay form. It measures which tools run on Apple Silicon and on Linux CPU, how long each takes (and, from the Linux numbers, how long on the NAS's 2 cores), and how much 8-bit mono degrades each part of the dossier, especially the word timing. | `docs/plans/song-analysis-spike-<date>.md` records the measurements and the chosen tools. |
| 1 | **Capture** in Home Assistant: record the relay for a whole song, a job queue, the worker's HTTP API with a token, and storing the dossier with the show | Tests with a fake relay and a fake worker cover a whole song, a seek, a pause and a worker that is offline. |
| 2 | **Worker:** the dossier from audio with the tools chosen in slice 0, runnable on the Mac | Contract tests on fixtures pass, and the dossier of one Wokal song matches its known lyric times. |
| 3 | **Show plan and compiler**, with anchors and transitions. The rule-based draft also produces a plan. | Tests compile plans, check budgets and the report, and play an old show without a plan. |
| 4 | **AI designer** through AI Task, and the first designed show: *Miasto Szczęścia (Live)* on the owner's curtains and lights | The owner says whether designed shows are worth it. |
| 5 | **Shows tab** for corrections | Each new panel command has a round trip through `hass_ws_client`, and the tab is checked on the harness. |
| 6 | **Always-on host** for the worker | It runs there, and a new song gets its show without the Mac. Deployed only on the owner's word. |

Slices 0 and 3 do not depend on each other, so they can run at the same time. Slice 4 needs slices 1–3. Each slice gets its own session, started from this plan.

## Rules

- Audio goes only from Home Assistant to the worker, inside the home network. It is deleted once the analysis has finished, and is never committed or sent anywhere else. Only derived data is kept.
- Before code from Wokal (private) or from a model's authors goes into this public repository, check that its licence allows that. Models are downloaded at runtime and never committed.
- Lyrics stay in Home Assistant's storage and in the worker's job. They never go into the repository. Test fixtures use invented text.
