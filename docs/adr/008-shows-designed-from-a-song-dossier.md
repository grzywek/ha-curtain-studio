# 008: Shows are designed automatically from a song dossier, and the owner corrects them

Date: 2026-12-13. Status: accepted (the owner approved the plan on 2026-12-13).
Plan: `docs/plans/custom-shows-2026-12-13.md`.
Terms (look, lane, cue, accent, budget): `docs/plans/music-shows-2026-12-11.md`. Scene, moment, transition and anchor: the plan's *Show plan* section.

## Context

The owner wants a show designed for each song. It should be timed to the lyrics word by word, to the beats, to the tempo and to the changes in the music, and its colours should follow the album cover. He wants this without doing anything himself, and to correct only what he does not like (2026-12-13). The first song is a live orchestral recording on Spotify. Its tempo drifts, and Music Assistant 2.10.16 saves no analysis for it.

Music Assistant's API offers lyrics only line by line, and it exposes neither beats, stems nor chords. Its MilkDrop Visualizer relay, however, sends the beats, the cover's palette and every sample of the playing song (mono, 8 bits). Home Assistant cannot run the heavy analysis. The owner's Wokal project already times lyrics to the word. On one studio song at full quality, its median error was 40 ms. Nobody has measured it yet on a live orchestral recording or on 8-bit mono audio.

## Decision

- On a song's first play, Curtain Studio records the relay. A worker outside Home Assistant turns the recording into a **song dossier**: tempo, structure, instruments, lyrics with word times (Wokal's method), harmony and notes, and colours. Audio is kept only until the analysis has finished.
- An AI designer, through Home Assistant's AI Task (ADR 003), receives the whole dossier, including the lyrics. It returns a **show plan**: scenes for each part and lane, transitions between them, and moments. Scenes and moments are tied to anchors in the dossier, such as a word, a beat, a hit or a section, rather than to bare seconds.
- A deterministic compiler turns the plan into the lanes the runner already plays. It applies the lead times, the budgets and the strobe cap, and its report lists every change it made.
- The show is saved for the song and plays from the song's second play on. The owner corrects scenes in the panel. A corrected scene is marked as his, and the next design keeps it. A new design starts only when the owner asks for one, for a scene or for the whole show.
- This changes one point of ADR 003: the AI receives the lyrics by default, because the owner asked for scenes timed to the words. A setting in *Settings → Auto shows* turns this off.

## Rejected options

- **The owner marks the song's parts by ear first.** Rejected by the owner (2026-12-13): the process must be automatic, and he only corrects.
- **Only Music Assistant's analysis.** It has no word times, stems, chords or notes. For Spotify tracks, 2.10.16 saves no analysis at all. The fix is due in 2.11.0 (music-assistant/support#7341).
- **Analysis inside Home Assistant.** Home Assistant ships no numpy, and the owner's Home Assistant runs on a 2-core NAS processor.
- **Downloading the song from Spotify or YouTube.** It breaks their terms, and the relay already provides the audio while the song plays.
- **The AI writes the final timeline with exact times.** Already rejected in ADR 003. Anchors and the compiler keep the timing and the budgets in code.
- **A free-form timeline editor.** The owner corrects. He does not build shows. A list of scenes next to the lyrics is enough for that.

## Consequences

- A song gets its designed show only from its second play.
- The worker is a second program, with its own machine and updates: the Mac first, then an always-on machine chosen with the owner. Without it, shows fall back to Music Assistant's analysis and the rule-based draft of ADR 006.
- The relay's audio is 8-bit mono. The spike (slice 0 of the plan, `docs/plans/song-analysis-spike-2026-12-13.md`) found it good enough for every item of the dossier.
- Designing a show costs one call to the owner's AI provider per song. Each new design costs another.
