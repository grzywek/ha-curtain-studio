# 026: A first play starts with its choreography, and the page shows what it hears

Date: 2026-12-27. Status: accepted. It changes how 025 starts a drawing. The worker's side is in its docs/adr/009.

## Context

With 025, a song playing for the first time began with a scene. The universal choreography followed 7 to 8 seconds later, once the listener had found the beat. The owner rejected this on 2026-12-27. He wants the choreography to start with the song, then change smoothly as more is known about the song. Its colours must follow his setting for the album cover's colours.

He also asked for a tidier Music page with three tabs:

- the default choreographies, with details about them
- the custom choreographies
- what is known so far about the playing song, and what the choreography did because of it

He wanted the four picture scenes removed and was unsure about the eight abstract ones.

## Decision

**The request for a drawing goes out as soon as a new song's show starts.** It no longer has to wait for the listener's next answer.

1. The curtain stays dark for up to 4 seconds, until the drawing's first picture is due.
2. If no picture arrives by then, the scene starts.
3. If the drawing arrives later, it fades in over the scene, as before.

Since 2026-12-30, when a drawing ends too early, the scene no longer returns at once. The curtain stays dark, and Curtain Studio asks again after 2 seconds. The scene plays only after three failures in a row. For songs without their own choreography, the owner wants to see only the default choreographies.

The older choreographies still need the beat, so they still arrive late.

**The colour setting for scenes now also applies to universal choreographies:**

| Setting | Value |
|---|---|
| own colours | 0 |
| light | 0.33 |
| medium | 0.67 |
| strong | 1 |

Each request to the listener includes this value. A worker gets it too if it says it can use it (`"covers": true`). A drawing made with a different value is made again.

**A choreography reports what it hears and does.** The listener sends this for the running drawings, under a tag from the request. For an analysed song, the diary is in the file's header. Because another program wrote these texts, Curtain Studio accepts only the known fields and shortens the texts.

**The Music page has three tabs:**

- **Playing:** the song, what plays with it and why, what is heard now, what each value changes, and the diary.
- **Default:** the universal choreographies with their ideas and switches, the songs without their own choreography, and the scenes.
- **Custom:** the songs that have their own choreography or a request for one, and the playlist whose songs get them.

Until 2026-12-28, *Custom* also listed songs that were only analysed. The owner had them moved, because an analysis only lets a song play a universal choreography. He can request the song's own choreography from its new place.

**The four picture scenes are gone** (Butterfly, Saturn, Night drive and Ribbons). Where one was saved, "Auto" replaces it.

**The eight abstract scenes stay as a reserve.** They still play:

- on curtains over Bluetooth, which cannot show choreographies
- when neither the listener nor a drawing is available
- for everybody who uses Curtain Studio without a worker

The page shows them folded up below the choreographies.

## Rejected

| Option | Why |
|---|---|
| Keep the scene until the choreography is ready | This is what the owner rejected. |
| Start every song a few seconds late | The music would run ahead of the curtain at every start. |
| Remove the abstract scenes too | Curtains over Bluetooth would show nothing for a song. |
| Keep the retired scenes for those who saved them | Their code and tests would stay for a choice the page no longer offers. |
