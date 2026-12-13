# 008: Shows are edited as a section plan

Date: 2026-12-13. Status: proposed.
Plan: `docs/plans/custom-shows-2026-12-13.md`.
Terms (look, lane, cue, accent, budget): `docs/plans/music-shows-2026-12-11.md`.

## Context

The music-shows plan describes the editor as a free-form timeline: one lane per fixture, with cues as blocks and accent ranges placed at any time. The owner has said several times that the flows are too complicated.

Also relevant:
- The panel has no build step.
- ADR 003 already has the AI return a plan for each section, and the rule-based draft already works in sections.
- The first song the owner wants to shape is a live orchestral recording with no analysis yet. Beats therefore cannot be the only way to place things.

## Decision

- The owner edits a **section plan**. For each section of the song, the plan sets what each lane does: a look, an accent and its intensity, and a brightness ramp. Single **moments** (a flash, a blackout, a short strobe) sit on top of the sections.
- A deterministic compiler turns the plan into the lanes the runner already plays. The budget checker runs on the compiled lanes. The generation report lists every change the compiler made, such as a look it replaced or accents it thinned out to fit a budget.
- The editor, the rule-based draft and the AI draft all produce section plans. Every show, drafted or not, opens and changes the same way.
- When a song has no analysis, the owner sets the sections by ear. While the song plays, he taps a button in the panel, or Space, at each new part.

## Rejected options

- **A free-form timeline first.** Its main freedom is placing cues at any time on any lane. Few shows need that, because a song's parts mostly change on all lanes at once. Drag and drop on a timeline is also a large job in a panel without a build step. A timeline can still come later, built on the same compiled lanes.
- **Editing the compiled lanes directly.** This would create two sources of truth, and the next compile would overwrite the owner's edits.
- **Waiting for Music Assistant's beats before building anything.** The first song gets no analysis before Music Assistant 2.11, which is due to fix the analysis of Spotify tracks. Its tempo also drifts. Sections set by ear work without beats.

## Consequences

Within one section, a lane changes its look only through a moment or a new section. For a few shows that may feel coarse. If it does, a free timeline can be added later.
