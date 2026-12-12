# 007: Music sync uses a click track, with the screen as the reference

Date: 2026-12-12. Status: accepted. Terms (fixture, offset): `docs/plans/music-shows-2026-12-11.md`.

## Context

A show needs two kinds of delay (docs/adr/001): a speaker delay for each media player, and a reaction time for each fixture.

The first guided sync (2.8.0 development, not released) played a song and used the curtain as the reference. The owner tapped along with the curtain's flashes, so the curtain's own Bluetooth delay ended up in the speaker delay. Each light was then set against the curtain. This causes three problems:

- With several curtains, only one can be the reference. The others inherit its delay as an error.
- A song's beats are only as exact as the beat source (MilkDrop relay or fitted grid). If the analysis gets a song wrong, the delay is wrong.
- The speaker delay changes whenever the reference curtain's delay changes.

## Decisions

### Click track

Curtain Studio generates a WAV file:
- 60 seconds, mono, 22.05 kHz, 16 bit
- 3 seconds of silence, then 120 clicks a minute
- a higher, louder click on beat 1 of each 4-beat bar

On first use, Curtain Studio writes the file to Home Assistant's cache folder (`.cache/curtain_studio` in the config folder) through a temp file and a rename. `ClickTrackView` serves only that file name and needs no login, because the player fetches it without Home Assistant credentials.

The panel starts playback with `media_player.play_media` and a URL from `get_url(prefer_external=False, allow_cloud=False)`. Music Assistant 2.10.16 treats a plain http(s) URL as a builtin item (`helpers/uri.py`), so it needs no provider. This was checked in the source only, not against a live server.

### The screen is the reference

The panel syncs its clock to Home Assistant's monotonic clock, using the fastest of five round trips. It flashes a big box at `click time + speaker delay`, so the box should light up exactly when the click is heard.

### Step 1 sets the speaker delay

The owner taps along with the clicks. Steady taps on a regular click give the delay only modulo one beat, so step 1 combines two estimates:

- **Coarse and absolute:** the owner taps as soon as the first click after the silence is heard. First tap − first click − `REACTION_S` (0.2 s, a typical reaction time) picks the whole number of beats.
- **Fine:** for each steady tap, the distance to the click nearest to `tap − coarse`. The median of those distances is the speaker delay. A tap more than three scaled median absolute deviations (and at least 50 ms) from the median is dropped.

Step 1 rejects the result if:
- there are fewer than 8 taps
- the first tap came less than 80 ms after the first click, or more than 5 s (the largest delay the store keeps) plus the reaction time after it
- the steady taps start more than 2.5 beats after the first tap
- more than 30 % of taps are dropped
- the standard deviation of the kept taps is above 50 ms
- the fine estimate is more than 0.2 of a beat from the coarse one

Each round of taps starts with Play, so it starts on the first click. The owner then fine-tunes the delay by ear in 10 ms steps. The bar accent checks the whole beats: the high click must land on the big 1. The −1 beat / +1 beat buttons fix it if it does not.

### Step 2 sets each fixture's own reaction time

This includes curtains. The box and one fixture flash together on the clicks, and the owner adjusts that fixture's `offset_ms` in 10 ms steps. A curtain's delay does not go into the speaker delay.

## Rejected

- **The curtain as the reference** (the first guided sync): see Context.
- **A song instead of the click track:** its beats depend on the analysis, and it has no clear sound to tap on.
- **Taps only, without a check by ear:** taps by hand scatter. Seeing the box and hearing the click together lets the owner settle the last 10 ms.
- **Steady taps only, matched to the nearest click, with a cap of 0.4 beat** (the first version of this ADR): a speaker 1.2 s late read as 0.2 s. Beat flashes still looked aligned, but cues and section changes landed whole beats late. Wireless speakers (WiiM, AirPlay) can lag more than half a beat.

## Consequences

- The whole beats rest on one reaction time:
  - If the first tap comes more than 0.1 s sooner or later than 0.2 s after the click, the estimates disagree and step 1 asks for another round.
  - A reaction slower than about 0.6 s picks the wrong number of whole clicks, and the estimates do not disagree.
  - If the owner misses the first click and joins in later, the first tap is in time with the click instead of a reaction late. The estimates then disagree by about 0.2 s, and step 1 refuses.
  - The taps do not catch a first tap that reacts to a later click.

  The accent check catches the two cases the taps miss, unless they are a whole bar (4 beats) off.
- The speaker delay is set absolutely. A previously saved delay does not matter, and no rough delay is needed first.
- Home Assistant needs a local URL that Music Assistant can reach (*Settings → System → Network*). Without one, the click track does not start, and the panel shows the reason.
- `calibration/start` (a calibration show on the playing song) shipped in 2.6.0, so it remains as a websocket command. The panel no longer uses it. Taps no longer work against it, because a song has no start marker.
