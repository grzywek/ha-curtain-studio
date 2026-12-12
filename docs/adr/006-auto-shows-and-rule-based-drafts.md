# 006: Auto shows play a rule-based draft built from Music Assistant's analysis

Date: 2026-12-12. Status: accepted. Terms (cue, accent, look, lane, fixture, budget): `docs/plans/music-shows-2026-12-11.md`.

## Context

On 2026-12-11 the owner put auto shows ahead of the editor: a song played through Music Assistant should get a show on the curtain as early as possible. Findings from the Music Assistant source (tag 2.10.16) and Home Assistant's Music Assistant integration (2026.10 to 2026.12):

- The integration keeps its client in `entry.runtime_data.mass`. The client's `send_command(command, **args)` has the same signature in `music-assistant-client` versions 1.5 to 1.10.
- A Music Assistant player reports the item's URI as `media_content_id`. A library track appears as `library://track/<id>`.
- Analysis is stored under the streaming provider's own id. With a library id, `audio_analysis/wave_form` returns nothing. The id of what is playing is in the queue item's `streamdetails`.
- The 1800 energy bins cover the analysed audio, but its exact length (`analysis.duration`) is not exposed. Track durations are whole seconds.
- Music Assistant's BPM is the mean beat spacing over long stretches of the song (`calculate_overall_bpm`).
- The player's `media_position` is `int(elapsed_time)`, so it can be up to a second short.
- The experimental MilkDrop Visualizer plugin (`providers/milkdrop_visualizer/relay.py`, `tap.py`) serves a WebSocket
  on the Music Assistant webserver. It sends every remaining beat of the analysed track, each with the moment it is
  heard, in the server's monotonic clock. That moment is `anchor + beat`, where the anchor comes from the queue's
  float elapsed time. Without the plugin the route answers 404.

## Decisions

- **Reading Music Assistant.** Curtain Studio uses only the integration's client, through raw `send_command` calls in `ma.py`. It imports nothing from the client package. The player must be a Music Assistant entity. The energy curve is looked up first under the queue item's `streamdetails` id, then under the track's provider mappings.
- **Missing analysis.** Without a BPM and an energy curve there is no grid. The reason goes to the panel and the log, for example: not analysed yet, so the song gets a show from its next play.
- **Beat sources, in this order:** the MilkDrop Visualizer relay's beats, then the grid fitted to the BPM and the
  energy curve. The show stores which source it used (`analysis.beat_source`: `milkdrop` or `fitted`). The panel
  shows why the relay was not used.
  `milkdrop.py` connects with the token from Home Assistant's Music Assistant entry and syncs the clocks with
  `client/time`. It waits up to 4 s for the first beat, collects beats until 0.5 s pass without one, and disconnects.
  An unknown binary tag or a frame of the wrong size ends the connection with an error.
- **Relay beats become song time** through a media clock started on the player when the beats are collected, at the
  song's start. Right after, the runner starts its own clock on the same player state. So the flashes land at the
  relay's moments plus the speaker delay, however far off the whole-second position is when the show starts.
  The relay sends only the beats still ahead. Curtain Studio extends them back to the start of the song at the
  median spacing, and finds the sections again on the relay's bars.
- **Time scale.** Curtain Studio fits a tempo on the whole-second duration and compares it with Music Assistant's BPM. If the duration that Music Assistant's BPM implies lies within one second of the track's duration, the gap counts as a duration error: Music Assistant's BPM sets the time scale, and the duration is corrected. If it lies further away, the BPM is taken to be wrong, and the fitted tempo stays.
- **Rule-based draft.** `draft.py` maps section energy to looks, brightness and accents. The README lists the rules. Curtain looks are smooth effects and built-in scenes. The draft goes through the budget checker, and whatever the checker leaves out is kept in the show's `origin.notes`.
- **Order for each song:**
  1. A show already following the song stays.
  2. Otherwise a saved show for the song plays.
  3. Otherwise a draft plays, if Music Assistant has analysed the song.
  4. Otherwise the fallback look shows.

  A saved show without a song (no title, URI or match pattern) does not start on its own.
- **A song's first play gets a live-beats show.** On a first play, the API has no BPM or energy curve yet, because
  Smart Fades analyses the song while it plays. The MilkDrop Visualizer relay sends the beats about 5-10 s in.
  Curtain Studio shows the fallback look while it waits for them (up to 45 s). It then plays a show built from the
  beats alone, from the current position:
  - a look every 8 bars, on a downbeat
  - colours from the album palette, where a curtain can show them
  - `pulse` accents on every beat, strongest on downbeats, within each fixture's command budget

  The show is labelled *Live beats (first play)*. If the API's analysis has landed by then, the full draft plays
  instead. When no beats come within 45 s, the fallback look stays for the rest of the song. The next play gets
  the full draft.
- **One status line.** Each player's status is one short line. When the owner can do something, a second line
  gives one action: turn the MilkDrop Visualizer plugin on, add Music Assistant, or pick the speaker's Music
  Assistant entity. The details sit behind a toggle.
  Reason: in the owner's first try of 2.6.0, the status was a paragraph that did not say what to do.
- **Smart Fades is checked.** Smart Fades is optional in Music Assistant 2.10 (`"builtin": false`). It is the only
  analysis that stores the energy curve and the beats, and the relay also gets its beats from it. When a song has
  no curve, Curtain Studio queries `providers` (scope `PROVIDERS_READ`, which Home Assistant's client already uses
  when it connects). If Smart Fades is missing or not running, the status asks the owner to turn it on, and nothing
  waits for relay beats.
- **If a fully played song is still not analysed, the status asks for a capture.** Curtain Studio notes each song it
  sees play to within 10 s of its end. It has to track this itself: in the owner's capture, Music Assistant's
  `last_played` stayed 0 after a full play. If such a song plays again without analysis, the status says so and
  points to the capture.
- **The relay's token also goes in a Bearer header.** When Music Assistant runs as an add-on, Home Assistant's
  integration connects to its internal ingress site. There the relay does not read an auth message. Instead, Music
  Assistant's auth middleware takes the token from an `Authorization: Bearer` header, also for Home Assistant's
  system user. Without the header, the owner's capture showed "Ingress authentication failed".
- **Drafts are not saved.** Each song start creates a new draft, which takes about a second. The panel saves a draft when the owner asks.
- **Fallback look as a one-cue show.** This way it ends with the song, and the schedule waits for it as for any show (docs/adr/005).
- **Captures.** A capture (*Settings → Capture Music Assistant data*) saves Music Assistant's raw answers about the playing song. It replaces lyric words with "line N" and keeps the timestamps. It also samples the player's position for a while, so the whole-second position can be measured against Music Assistant's own elapsed time.
- **Packet budget.** A curtain's budget counts from the start of each packet, as a light's does (docs/adr/005). Counting from the end of the write made pulses at full budget drift one write later each beat. The calibration test caught it.

## Rejected options

| Option | Why rejected |
| --- | --- |
| Trust the whole-second duration | On a 4-minute song, a 0.5 s rounding error moves the middle of the song by 0.25 s, and more towards the end. |
| Live effects in drafts | They upload a picture every few hundred milliseconds, which leaves the Bluetooth link no room for beat pulses. |
| Save every draft | The store would gain a show for every song played, up to its limit of 200. |
| Put the fallback look straight on the curtain | Nothing would end it when the song ends, and the schedule could not tell that a song was playing. |
| Ask the lyrics providers at every song start | The lookup is slow, and the rule-based draft does not use lyrics. Auto shows read only the lyrics the track already has. Only the panel's draft and the capture ask the providers, because there the owner asked and is waiting for a full answer. |
| Keep the relay connection open for the whole song | A connection at the song's start already brings every remaining beat. Seeks still work because the show is planned in song time. One short connection per song is less to keep alive. |
| Reach the relay on Music Assistant's regular webserver (`base_url`) with Home Assistant's token | Music Assistant denies Home Assistant's system user there on purpose (`auth_middleware.py`, `websocket_client.py`). Only the relay's own handshake lacks that check. Using this gap would bypass an access rule, and the route would close once upstream adds the check. |
| Fake Supervisor ingress headers (`X-Remote-User-*`) | Music Assistant trusts them only from the Supervisor's address. Curtain Studio should not pretend to be the Supervisor. |
| Import `music_assistant_client` models | It would tie Curtain Studio to one client version. Raw JSON is also exactly what a capture records. |

## Open

- `tests/test_contract_ma_2_10_16.py` runs on the owner's first capture (sanitized). Captures of analysed songs and of
  the relay's frames are still to come. Until then, `tests/ma_fakes.py` fills the gaps based on the source code.
- It is not known why the owner's song had no analysis, although Smart Fades was on (`smart_fades_active` in the
  queue) and the song played fully. The queue ran in flow mode. Music Assistant's logs or a capture with the
  providers list may explain it.
- Nobody has measured whether Music Assistant's BPM is precise enough to set the time scale. A BPM error smaller than the duration tolerance would be absorbed as a duration error.
- The whole-second position may make the media clock jump on every update. The capture measures how often the position arrives and how far off it is. If it is off, the clock should read Music Assistant's own elapsed time (a follow-up to phase 2's media clock).
- When Music Assistant exposes beats and downbeats (`audio_analysis/track_analysis`, prepared upstream), they will replace the fitted grid, and the time-scale correction will go away.
- The relay's wire format is an experimental contract. Tests run against a fake that follows the relay's source code
  in Music Assistant 2.10.16. The capture records the relay's frames, so contract tests can come from a real server.
- If Home Assistant re-anchors its media clock during a song (a new whole-second position), relay beats shift with
  it, as cues do. This is part of the whole-second position item above.
- Whether a real first play sends the relay's beats 5-10 s in, as Music Assistant's source says (`BEAT_RETRY_SECONDS`,
  the neural tracker's lead), has not been measured.
