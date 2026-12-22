# 011: The curtain shows the album's colours until the show is ready

Date: 2026-12-22. Status: accepted.

## Context

On 2026-12-22 the owner said the shows from Music Assistant were unusable. It takes ages before anything appears, and
he has to start the same song several times.

There are two causes:

- **Every play was a first play.** The owner runs Music Assistant 2.10.16. Its Spotify stream breaks off at the end of
  a song, and Music Assistant saves an analysis only after a clean end (music-assistant/support#7341). As a result,
  his Spotify songs never get an analysis, however often they play. Music Assistant 2.11.0 (2026-12-16) contains fixes
  for this stream. The owner's server has run 2.11.1 since that day.
- **Curtain Studio showed nothing new while it waited.** On a first play, it waits up to 45 s for the beats from the
  MilkDrop Visualizer plugin. For an analysed song, it waits up to 4 s for the plugin's exact beats. By default, the
  curtain kept its old picture the whole time.

## Decisions

- **The album cover's colours come first.** Home Assistant has the cover as soon as the song starts. Curtain Studio
  blurs it, strengthens its colours and lets them flow, like the background of the singing app (docs/adr/010). The
  show replaces them when it is ready. If there is no show, they stay until the song ends.
- **The colours do not pulse.** There are no beats yet, and Curtain Studio does not guess them. The
  singing app's colours do not pulse either (docs/adr/010).
- **This is the new default under *Song without a show*.** A look the owner has chosen there still takes priority.
  *Keep whatever is showing* is still available, but the owner must choose it again. Until now it was the default, so
  the stored settings do not show whether he had chosen it himself.
- **A cover never delays a show.** If the cover has not arrived within 3 s, Curtain Studio goes on without it.
  *Details* under the player's status then say why there are no colours.

## Rejected options

| Option | Why rejected |
|---|---|
| Wait for less than 45 s | The beats of a first play arrive when Music Assistant has found them. A shorter wait loses the show, and the curtain still shows nothing in the meantime. |
| Use the colours from the MilkDrop Visualizer plugin | They arrive with the beats or not at all, and only when the plugin is on. |
| Analyse the song in Curtain Studio | Home Assistant does not ship numpy, and the song has to play before it can be analysed. |

## Open

- On 2026-12-22 the owner confirmed that his curtain changes its colours as soon as a song starts, with Music Assistant
  2.11.1. He has not yet reported whether a Spotify song gets its full show on the second play.
- The Music Assistant commands and plugin messages that Curtain Studio uses are the same in the source code of 2.10.16
  and 2.11.0. This was checked by comparing the code on 2026-12-22.
