# 007: Music sync uses a click track, with the screen as the reference

Date: 2026-12-12. Status: accepted. Terms (fixture, offset): `docs/plans/music-shows-2026-12-11.md`.

## Context

A show needs two kinds of delay (docs/adr/001): a speaker delay for each media player, and a reaction time for each fixture.

The first guided sync (2.8.0 development, not released) played a song and used the curtain as the reference. The owner tapped along with the curtain's flashes, so the curtain's own Bluetooth delay ended up in the speaker delay. Each light was then set against the curtain. This causes three problems:

- With several curtains, only one can be the reference. The others inherit its delay as an error.
- A song's beats are only as exact as the beat source (MilkDrop relay or fitted grid). If the analysis gets a song wrong, the delay is wrong.
- The speaker delay changes whenever the reference curtain's delay changes.

## Decisions

- **Click track.** Curtain Studio generates a WAV file: 60 seconds, 120 clicks a minute, mono, 22.05 kHz, 16 bit. Beat 1 of each bar has a higher, louder click. On first use, Curtain Studio writes the file to Home Assistant's cache folder (`.cache/curtain_studio` in the config folder) through a temp file and a rename. `ClickTrackView` serves only that file name and needs no login, because the player fetches it without Home Assistant credentials. The panel starts it with `media_player.play_media` and a URL from `get_url(prefer_external=False, allow_cloud=False)`. Music Assistant 2.10.16 treats a plain http(s) URL as a builtin item (`helpers/uri.py`), so it needs no provider. This was checked in the source only, not against a live server.
- **The screen is the reference.** The panel syncs its clock to Home Assistant's monotonic clock and uses the fastest of five round trips. It flashes a big box at `click time + speaker delay`, so the box should light up exactly when the click is heard.
- **Step 1 sets the speaker delay** from taps on the clicks: the median of `tap − nearest click`. A tap more than three scaled median absolute deviations (and at least 50 ms) from the median is dropped. Step 1 rejects the result if there are fewer than 8 taps, more than 30 % are dropped, the standard deviation of the kept taps is above 50 ms, or the result is above 0.4 of a beat. Fine-tuning by ear then adjusts it in 10 ms steps.
- **Step 2 sets each fixture's own reaction time,** curtains included. The box and one fixture flash together on the clicks, and the owner adjusts that fixture's `offset_ms` in 10 ms steps. A curtain's delay does not go into the speaker delay.

## Rejected

- **The curtain as the reference** (the first guided sync): see Context.
- **A song instead of the click track:** its beats depend on the analysis, and it has no clear sound to tap on.
- **Taps only, without a check by ear:** taps by hand scatter. Seeing the box and hearing the click together lets the owner settle the last 10 ms.

## Consequences

- Taps match the nearest click, and a result above 0.4 of a beat is rejected, so taps move the speaker delay by at most 200 ms at 120 clicks a minute. If a speaker lags more, set a rough delay by hand first.
- Home Assistant needs a local URL that Music Assistant can reach (*Settings → System → Network*). Without one, the click track does not start, and the panel shows the reason.
- `calibration/start` (a calibration show on the playing song) shipped in 2.6.0, so it remains as a websocket command, and taps still work against it. The panel no longer uses it.
