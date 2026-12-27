# 007: Music sync uses a click track, with the screen as the reference

Date: 2026-12-12, amended the same day after the owner's first try (2.9.0). Status: accepted. Since docs/adr/022, the owner taps along with the song that plays, and this click track is the second choice. It now takes 6 taps, on every click or on the high ones, without a time limit, and sliders have replaced the 10 ms buttons. Terms (fixture, offset) are defined in `docs/plans/music-shows-2026-12-11.md`.

## Context

A show needs two kinds of delay (docs/adr/001): a speaker delay for each media player, and a reaction time for each fixture.

The first guided sync (2.8.0 development, not released) played a song and used the curtain as the reference. The owner tapped along with the curtain's flashes, so the curtain's own Bluetooth delay ended up in the speaker delay. Each light was then set against the curtain. This causes three problems:

- With several curtains, only one can be the reference. The others inherit its delay as an error.
- A song's beats are only as exact as the beat source (MilkDrop relay or fitted grid). If the analysis gets a song wrong, the delay is wrong.
- The speaker delay changes whenever the reference curtain's delay changes.

## Decisions

### Click track

Curtain Studio generates a WAV file:
- 180 seconds (long enough to set several devices in one go), mono, 22.05 kHz, 16 bit
- 3 seconds of silence, then 120 clicks a minute
- a higher, louder click on beat 1 of each 4-beat bar

On first use, Curtain Studio writes the file to Home Assistant's cache folder (`.cache/curtain_studio` in the config folder) through a temp file and a rename. `ClickTrackView` serves only that file name and needs no login, because the player fetches it without Home Assistant credentials.

The panel starts playback with `media_player.play_media` and a URL from `get_url(prefer_external=False, allow_cloud=False)`. Music Assistant 2.10.16 treats a plain http(s) URL as a builtin item (`helpers/uri.py`), so no provider is needed. On the owner's Music Assistant 2.10.16, the log shows the track streaming to a Cast speaker and to a WiiM-based speaker (2026-12-12). Nobody has confirmed that the clicks were heard.

The panel lists only Music Assistant's players, which are entities with `mass_player_type`. Each other integration lists the same speaker again, and Music Assistant adds a media player entity for its dashboard display. The owner saw his A26 twice and his TV four times under one name. Two Music Assistant players with the same name are told apart by their entity ids.

`click/start` and `click/state` also return the player's state, volume and mute. On the owner's first try, the click track played at volume 0 and he heard nothing (Home Assistant's history showed `volume_level` 0). The panel now tells the owner when this happens, so he does not have to guess.

The next day, the panel told him "A26 is muted. Unmute it to hear the clicks." He found that absurd: Curtain Studio should unmute the speaker itself and let him set the volume. So `click/start` now unmutes a muted player (`media_player.volume_mute`) before it plays the track. If the player refuses, the track still plays, and the panel shows the reason next to the warning. The *Volume* slider in the sync section calls `click/volume`, which unmutes the player and sets its volume (`media_player.volume_set`).

Curtain Studio does not mute the player again when the click track ends. The track can end in three ways: the owner presses *Stop*, the track plays its last click, or the owner stops it in Music Assistant. Only *Stop* passes through Curtain Studio. If Curtain Studio muted the player again on *Stop* alone, the result would depend on how the track ended. Instead, the status line under the box says that Curtain Studio unmuted the player, so the owner can mute it again.

### The screen is the reference

The panel syncs its clock to Home Assistant's monotonic clock, using the fastest of five round trips. It flashes a big box at `click time + speaker delay`, so the box should light up exactly when the click is heard. The box flashes only on the high click that starts each bar, once every 2 seconds, and counts 1-2-3-4 in between.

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

Each round of taps starts with Play, so it starts on the first click. The owner then fine-tunes the delay by ear in 10 ms steps. The high click at the start of each bar shows whether the delay is off by whole beats, because the box must flash on that click. If it flashes on a neighbouring click, the −1 beat / +1 beat buttons fix it.

### Step 2 sets each fixture's own reaction time

This includes curtains. The box and one fixture flash together on the high click of each bar. A curtain's delay does not go into the speaker delay.

The owner answers one question: which lit up first, the device or the box? `OffsetSearch` (`calibrate.py`) turns the answers into the fixture's `offset_ms`:

- *Box first*: the device reacts later than set, so its commands go out one step earlier. *Device first*: they go out one step later.
- The first step is 160 ms. It stays the same while the answers agree. From the third move in a row in the same direction, it doubles each time, up to 640 ms.
- When the answer flips, the step halves, down to 10 ms.
- *Together* ends the search and keeps the value. A flip at 10 ms also ends it. The value then moves half a step back, between the values that were too early and too late.
- Each answer starts from the saved value, so a 10 ms step made by hand in between counts.
- Every answer saves the new value at once, so stopping early keeps the latest one.

In `tests/test_calibrate.py`, a simulated owner calls flashes less than 30 ms apart "together" and sees them repeat every 2 seconds. This owner needs at most 10 answers for devices between −180 ms and 900 ms late. The −10 ms / +10 ms buttons remain for fine-tuning by hand.

## Rejected

- **The curtain as the reference** (the first guided sync): see Context.
- **A song instead of the click track:** its beats depend on the analysis, and it has no clear sound to tap on.
- **Taps only, without a check by ear:** taps by hand scatter. Seeing the box and hearing the click together lets the owner settle the last 10 ms.
- **The box and the device flashing on every click, with only ±10 ms buttons** (2.8.0): at two flashes a second, the owner could not tell whether the device was early or late, or by how much. A flash every 2 seconds and a which-came-first question replace this.
- **A slower click track** (the owner's other suggestion): tapping is steadiest near 120 BPM, and one flash per bar already leaves 2 seconds between flashes.
- **All media players in the list:** one speaker showed up to four times under one name. Only the Music Assistant entity reports the song and plays the click track through Music Assistant.
- **Steady taps only, matched to the nearest click, with a cap of 0.4 beat** (the first version of this ADR): a speaker 1.2 s late read as 0.2 s. Beat flashes still looked aligned, but cues and section changes landed whole beats late. Wireless speakers (WiiM, AirPlay) can lag more than half a beat.

## Consequences

- The whole beats rest on one reaction time:
  - If the first tap comes more than 0.1 s sooner or later than 0.2 s after the click, the estimates disagree and step 1 asks for another round.
  - A reaction slower than about 0.6 s picks the wrong number of whole clicks, and the estimates do not disagree.
  - If the owner misses the first click and joins in later, the first tap is in time with the click instead of a reaction late. The estimates then disagree by about 0.2 s, and step 1 refuses.
  - The taps do not catch a first tap that reacts to a later click.

  The accent check catches the two cases the taps miss, unless they are a whole bar (4 beats) off.
- The speaker delay is set absolutely. A previously saved delay does not matter, and no rough delay is needed first.
- The flashes repeat every 2 seconds. So a device more than 1 s late looks early, and a device more than 1 s early looks late. The search then settles a whole bar off (`tests/test_calibrate.py` shows it). Bluetooth and Wi-Fi lights react well within 1 s. A curtain that has not passed the Brightness test flashes through picture uploads of about 1 to 1.3 s, so check its result by eye.
- Home Assistant needs a local URL that Music Assistant can reach (*Settings → System → Network*). Without one, the click track does not start, and the panel shows the reason.
- `calibration/start` (a calibration show on the playing song) shipped in 2.6.0, so it remains as a websocket command. The panel no longer uses it. Taps no longer work against it, because a song has no start marker.
