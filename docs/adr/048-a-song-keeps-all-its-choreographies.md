# 048: A song keeps all choreographies designed for it

Date: 2027-01-01. Status: accepted. Changes docs/adr/016, where a new choreography replaced the previous one.

## Context

The owner can have a song's choreography made again. Until now, the new one replaced the old one for good. The old design could not be recreated, because the same design never comes twice. Each design also uses part of his AI plan's limit.

Two AI programs take turns designing, and the owner compares them. He asked whether he could see both choreographies and switch between them.

## Decision

- **A new choreography sets the previous one aside.** Nothing is deleted. Sending the same file again still replaces that file.
- **One choreography is active.** Its id is the song's key, as before, so playback, previews and lights work without changes.
- **The others are stored beside it**, with their room lighting, as `<key>.own-<when it came>.csch` and `.cslt`, for example `own-20261230200000`. The `own-<when it came>` part is used in place of a universal choreography's id, so the page can preview them with the same commands.
- **Picking another choreography swaps it with the active one.** The page lists each one as a separate choice, named after its model and day, on the playing song's card and in the list. If the song is playing, the curtain changes at the same place in the song.
- **Lighting goes to the choreography it was made for**, even if the owner has since picked another. The lighting file says which one that is.
- **Deleting removes the active choreography.** The latest of the others takes its place. Without another one, the song plays with a universal choreography or its scene, as before.

## Consequences

- Each additional choreography takes about 5 MB in Home Assistant's configuration folder and in its backups.
- A universal choreography's id must not begin with `own-`. If the worker's list contains such an id, the list is refused.
- Choreographies replaced before this version are no longer in Home Assistant.

## Rejected

- **Limiting how many are kept.** They cannot be made again, and they take little space.
- **Playing a song's choreographies in turn.** The owner wants to choose. A look that changes with every play is what the universal choreographies are for.
