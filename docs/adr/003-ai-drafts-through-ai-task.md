# 003: AI drafts go through Home Assistant's AI Task, and code compiles them

Date: 2026-12-11. Status: accepted. Terms (look, lane, budget, grid): `docs/plans/music-shows-2026-12-11.md`.

## Context

The owner wants an AI to design shows for songs and whole playlists. Home Assistant 2025.8 added
`ai_task.generate_data`, which runs a task on whichever AI provider the owner has configured (Anthropic,
OpenAI, Google, Ollama and others).

## Decision

- Curtain Studio calls `ai_task.generate_data`. It stores no API key.
- **The model receives:** the song's metadata and analysis, the catalogue of looks, the fixtures with their
  limits, and the owner's style prompt.
- **The model returns:** a plan for each section, as JSON in one text field.
- A deterministic compiler checks every id, colour and range against the catalogue. It snaps cues to the
  grid and fits them into each fixture's budget. It lists everything it replaced or dropped in a generation
  report, which the Shows tab of the panel shows.
- The model receives synced lyrics only if the owner turns that on. Changed by ADR 008 (2026-12-13): the lyrics now go to the model by default. A setting in *Settings → Auto shows* turns this off.

## Rejected options

- **Call the Anthropic or OpenAI SDK directly.** The integration would have to store keys and would be tied
  to one provider. It could not use local models through Ollama.
- **Let the model produce the final timeline with exact times.** Models are unreliable at arithmetic, and
  the Bluetooth budget is a rule that belongs in code.
- **Use AI Task's `structure` for structured output.** Its fields are described by selectors, and we found no clean
  way to describe a nested list of sections and lanes with them. One JSON text field that the compiler checks is
  easier to validate.
