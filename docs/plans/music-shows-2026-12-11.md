# Music shows, several curtains and room lights (2026-12-11)

Status: phases 1 and 2 done (2026-12-11). Phase 3 is done in code and tests (2026-12-12). It waits for the owner's hardware check and for captures from the owner's Music Assistant (see *Phase 3 as built*). Phases 4–5 planned. Since 2026-12-13, the proposed plan `docs/plans/custom-shows-2026-12-13.md` would replace the editor and the AI drafts of phases 4 and 5 with shows designed automatically from a song dossier (`docs/adr/008`, proposed). Decisions behind this plan: `docs/adr/001`–`006`.

## Goal

1. Several curtains in one Home Assistant: one at home, one in the garage.
2. Light shows planned for specific songs. A show is a timeline: at chosen moments of the song, the curtains and the room lights change what they show, and accents flash on the beat.
3. Songs play from Home Assistant, mainly through Music Assistant (including Spotify playlists). The show follows the playback position.
4. An AI drafts the show for a song or a whole playlist. The owner can edit every draft.
5. Room lights take part in shows: the LED strips on the cabinets and the main lights (strobe, flashes, colours once they are RGB).

The goal is not a plain equalizer. The curtain's own microphone mode stays available as one of the looks a show can use.

## Terms

- **Fixture:** anything a show drives: a curtain, a Home Assistant light, later a WLED strip.
- **Look:** what a fixture shows for a while: an effect, a picture, a scene, a colour, off.
- **Cue:** a moment in the song when a lane switches to another look.
- **Accent:** short changes on the beat (pulse, flash, strobe) over a stretch of the song.
- **Lane:** one row of the timeline. It drives one fixture, or several fixtures with the same looks ("Both curtains").
- **Budget:** how many commands, or how much Bluetooth airtime, a fixture can take per second.

## What exists today

- Each curtain has one config entry, keyed by its Bluetooth address. `hass.data[DOMAIN]["engines"]` holds a `CurtainEngine` per curtain. Services and websocket commands take an optional `curtain`.
- With more than one curtain, the panel shows a curtain picker.
- What does not yet work with two curtains:
  - Every curtain's device is named "Curtain Studio", so entity ids become `light.curtain_studio` and `light.curtain_studio_2`.
  - Each curtain has a *Schedule* switch, but every switch toggles the same global schedule.
  - Schedule rules store a `curtain`, but the rule editor cannot set it. The fallback and the schedule status are global.
  - A service call without `curtain` goes to the curtain that was set up first.

## Constraints that shape the design

- **Bluetooth airtime.** Uploading a busy full picture takes about 1–1.3 s. A picture where only a few pixels change takes a fraction of that. Single-packet commands (brightness and movement of the shown picture, a built-in scene, a solid colour) take one write. So the curtain cannot react to audio frame by frame. Shows are planned in advance instead, so every picture can be uploaded *before* its moment.
- **Playback position.** Home Assistant media players report `media_position` with `media_position_updated_at`. Between updates, the position is extrapolated. Speakers add their own output delay (AirPlay buffers about 2 s) and the curtain adds Bluetooth delay. Each player and each fixture therefore gets a calibrated offset.
- **Music analysis for streamed songs.** Spotify's audio-analysis endpoints are closed to new apps (November 2024). Music Assistant 2.7+ analyses every track it plays (Smart Fades: beats, downbeats, key, energy; Sonic Analysis: energy, danceability, mood). Checked in the Music Assistant server source on 2026-12-11:
  - Its API returns `audio_analysis/wave_form` (1800 RMS bins over the track) and, on track objects, `audio_metadata` (BPM, key, energy).
  - Beat and downbeat positions, the four band envelopes and vocal activity are stored, but the API does not expose them.
  - A streamed track is analysed while it plays through Music Assistant, so its data exists after its first play. Local files (SMB, NFS, WebDAV) are also scanned in the background.
  - Track metadata can include synced lyrics (`lrc_lyrics`) when a lyrics provider is enabled.
  - **Found 2026-12-12:** The MilkDrop Visualizer plugin streams every remaining beat of the playing track over a WebSocket on the Music Assistant server, including downbeats and their audible times. It is experimental and off by default. ADR 002 makes it the first beat source.
- **Room lights.** Each technology has its own speed limit:
  - Zigbee meshes choke on rapid commands.
  - Philips Hue bridges limit the command rate.
  - WLED and ESPHome lights are fast.
  - Lights switched by a relay wear out when toggled quickly.
- **Photosensitivity.** More than three flashes per second can trigger seizures (WCAG 2.3.1). By default, strobe accents are capped at 3 flashes/s. Raising the cap is a deliberate setting with a warning.

## Architecture

### Brightness as an animation channel

The owner wants to use brightness creatively in shows and animations: fades, pulses on the beat, dimming during a quiet verse.

What we know (checked 2026-12-11 in this code and in `PROTOCOL_CURTAIN.md`, the protocol notes of `nzrutman/hello_fairy_ble`):

- A pixel's colour byte holds a hue (0–180, half the hue in degrees), white (255) or off (254). Pixels have no brightness of their own.
- The whole curtain has one brightness:
  - For pictures, it is sent in the final `D0` packet, together with direction, speed and action. The picture sliders in the Hello Fairy app send this packet with values 0–100.
  - In scene, colour and microphone modes, it is part of the mode command (`03`).
- To change a picture's brightness, Curtain Studio currently uploads the whole picture again (`CurtainEngine.send` forces a full upload when the brightness changes). Each change takes 1–3 s.
- The `blink` and `breathe` movements make the curtain itself blink or pulse the shown picture.

Design:

- Each lane gets a brightness track next to its looks, with keyframes, fades (start, end, duration), pulses on beats or bars, and strobe.
- Curtains: one `D0` packet changes the brightness of the picture on the curtain (hardware check 3 below passed on the owner's curtain on 2026-12-11). Each step of a fade or pulse costs one write. The budget checker allows the curtain's packet budget (default 4 a second, ADR 005; check 4 has not measured the real limit yet), so fades become stepped ramps. The test result is stored per curtain. A curtain that has not passed the test changes brightness only with a picture upload.
- `breathe` and `blink` can serve as slow pulses that cost nothing after the first packet. They run on the curtain's own clock, so they drift off the beat.
- Animation frames and effect frames can carry their own brightness. Every upload already ends with a `D0` packet that carries one, so this costs no extra airtime.
- Room lights use `light.turn_on` with `brightness` and `transition`, within each light's budget.

### Fixtures

A fixture is anything a show can drive:

| Fixture | Looks | Accents | Speed |
| --- | --- | --- | --- |
| Curtain (`CurtainEngine`) | any action from `sources.py`: effects, pictures, text, built-in scenes, microphone mode, colour, off | brightness pulses and movement changes via the single show packet | pictures need lead time; accents are cheap |
| Home Assistant light (`light.*`, light groups) | on/off, brightness, colour temperature, colour, effect (by `supported_color_modes`) | flash, strobe, pulse | per-fixture command budget, default 4/s; relay lights get no accents |
| WLED realtime (later, only if the strips run WLED) | streamed pixels over DDP | anything | tens of frames per second |

Each fixture has a name, a kind, a latency offset (ms), a command budget and, for lights, a "switched by a relay" flag. When a show ends or stops, every light returns to the state it had before, from a `scene.create` snapshot taken at the start.

### Show model

Stored in `.storage/curtain_studio.shows`:

- **Song:** title, artist, album, duration, Music Assistant URI(s), and `media_content_id` patterns that recognise the song on a player.
- **Analysis:** its source (`music_assistant`, `file`, `tap`), BPM, beat grid (list of beat times, or BPM + phase), bars, sections (start, end, energy, label), a downsampled energy curve for the editor, and synced lyric lines when available. Audio itself is never stored.
- **Lanes:** one per fixture or fixture group ("Home curtain", "Garage curtain", "Cabinet LEDs", "Main light", "Both curtains" with the same looks on both).
- **Cues:** at time *t* (seconds, snapped to beat or bar when the editor asks), a lane switches to a look. The look lasts until the next cue on that lane.
- **Accents:** a pattern (every beat, half beat, bar, off-beat, strobe) with an intensity, over a time range.

### Clock and sync

- The *media clock* follows one media player. While the player plays, the clock extrapolates the position and re-anchors on every state update. It glides over differences under 80 ms and jumps on seeks. Pause pauses the show. A track change ends the show or starts the next track's show.
- Offsets: one per media player (speaker delay) and one per fixture (Bluetooth or network delay).
  Calibration screen: a test show flashes on every beat of a known song. The owner nudges the offset in 10 ms steps, or taps along to the beat.

### Runner

One runner per show, and one lane worker per fixture.

- Each lane looks ahead (default 4 s).
- For each picture cue, the runner estimates the upload time from the engine's measured upload times and the number of changed pixels. It starts the upload so that the picture lands on its beat.
- The runner sends accents between uploads.
- If the curtain cannot keep up, the cue starts late and the runner reports the delay.
- The show runs as one `CurtainEngine` job, so the schedule and manual shows already respect it.

### Budget checker

The editor runs the same cost model. It marks in red, with the reason ("needs 1.1 s, the gap is 0.6 s"), a cue that cannot be ready in time and an accent pattern denser than a fixture's budget. The AI-draft compiler uses it too.

### Analysis sources (ADR 002)

1. **Music Assistant**, through the client of Home Assistant's own Music Assistant integration (`config_entry.runtime_data.mass`): `audio_metadata` (BPM, key, energy), `wave_form` (energy curve and sections) and synced lyrics. The beat grid (phase and bar start) is fitted from the BPM and the energy curve. This should be good enough for steady-tempo music, but the error must be measured. The owner can nudge the grid in the editor. When Music Assistant exposes beats and downbeats (an upstream pull request for that is a separate task), the exact grid replaces the fitted one. `analysis.py` (added 2026-12-11) contains the beat-grid fit and the section split. On synthetic energy curves with known beats, the grid lands within 20 ms of the true beats, even when the BPM is off by up to 0.8 %. Real songs have not been measured yet.
2. **Own analysis of a local file** (in `/media` or uploaded through the panel): decoded with Home Assistant's ffmpeg and analysed with numpy. Onset envelope, tempo, Ellis dynamic-programming beat tracker, bars, Foote novelty sections, energy. Only the derived data is kept.
3. **Manual:** tap tempo, and a record mode. In record mode, the owner plays the song and presses keys 1–9 to drop prepared looks at the current position. Afterwards, the cues are snapped to the grid.

### AI drafts (ADR 003)

- Called through Home Assistant's `ai_task.generate_data`, so the owner's configured AI provider does the work (Anthropic, OpenAI, Google, Ollama…). The integration holds no API key.
- Input:
  - song metadata, BPM, key, energy;
  - sections with their energy (and vocal presence, once Music Assistant exposes it);
  - synced lyrics (optional, off by default);
  - the catalogue of looks (effect ids with their options, gallery categories, scenes, colours);
  - the fixtures with their capabilities and budgets;
  - a style prompt from the owner ("calm Christmas", "party in the garage").
- Output: a per-section plan, sent as JSON in one text field. For each lane it gives a look, an accent pattern and intensity, and optional text cues.
- A deterministic compiler validates every id, colour and range, places cues on the grid and fits them into the budgets. Anything it replaced or dropped appears in the show's generation report and in the editor.
- Without a configured AI Task entity, the integration offers a rule-based draft (energy → effect intensity, choruses → accents) under its own name.

### Playback and automation

- `curtain_studio.play_show`: show, media player, optional fixtures. It starts the song through Music Assistant (`music_assistant.play_media`) or follows a song that is already playing.
- *Auto shows* per media player: when a song with a show starts, its show runs on its fixtures. For a song without a show, the setting decides: nothing, a chosen fallback look (for example the microphone mode), or "draft with AI when analysis exists".
- Playlists: *Prepare playlist* reads a Music Assistant playlist's tracks and drafts shows for the analysed ones. It lists the tracks that need one play first.

### Editor (panel tab *Shows*)

Once approved, the proposed plan `docs/plans/custom-shows-2026-12-13.md` replaces this timeline editor with a tab for correcting designed shows. The original sketch:

- Show list.
- Timeline with the energy curve, beat and bar grid, sections and lyric lines.
- One lane per fixture, with cues as blocks that use the existing look pickers, and accent ranges.
- Budget warnings.
- Preview on the stage, and play on the speaker and the fixtures.
- Record mode.
- AI draft, and regenerate a section.

## Phases

| Phase | Content | Done when |
| --- | --- | --- |
| 1 | Several curtains: device names, per-curtain schedule (switch, fallback, status), curtain picker in rules, `curtain` = id, list or `all` (missing = all), "All curtains" target in the panel | tests pass, including setting up two fake curtains in Home Assistant's test harness |
| 2 | Show core: model and storage, media clock, curtain and light fixtures, runner with lead time, budget checker, offsets, brightness track, `play_show`/`stop_show`, light snapshot and restore, strobe cap; a *Brightness test* in Settings that answers hardware check 3 | tests with a fake link, a fake light and a fake clock cover sync, seek, pause, lead time, budget, restore |
| 3 | Analysis and auto shows: fetch `audio_metadata`, `wave_form` and lyrics from Music Assistant; fit the beat grid to the BPM and the energy curve; sections from the energy curve; the rule-based draft; *Auto shows* per media player | Grid fit and sections pass tests on synthetic curves and on captured Music Assistant responses. A song played through Music Assistant gets a drafted show on the curtain. |
| 4 | Editor tab, tap tempo, record mode | A show can be built, previewed and played from the panel. |
| 5 | AI drafts, playlist preparation, local-file analyser | A draft compiles without budget violations. The generation report lists every replacement. |

Phases run in order, because each one needs the previous one. Phase 2 onward is large, so each phase gets its own session, started from this plan.

On 2026-12-11 the owner moved auto shows ahead of the editor, so that a song played through Music Assistant shows something as early as possible.

The pure analysis functions (grid fit, sections) do not touch phase 2's files, so they can be written while phase 2 is still running.

### Phase 3 as built (2026-12-12)

Decisions: `docs/adr/006`.

What landed:
- **Music Assistant fetch** (`ma.py`): reads the track, its BPM, the energy curve and the synced lyrics through the integration's client. The curve is stored under the streaming provider's track id, not under Music Assistant's library id. If something is missing, it names the cause: Music Assistant not set up, not a Music Assistant player, nothing playing, not analysed yet, or no tempo.
- **Grid fit** (`analysis.py`): Music Assistant's BPM now sets the time scale when the tempo fitted on the whole-second track duration implies a duration within one second of it (ADR 006).
- **Rule-based draft** (`draft.py`): the budget checker (`budget.py`) checks it. Both the show (`origin`) and the panel label it.
- **Auto shows** per media player (`autoshow.py`, *Settings → Auto shows*): plays the song's saved show, otherwise a draft, otherwise the fallback look (the curtain look chosen for songs without a show).
- **Calibration** (*Settings → Sync with the music*, docs/adr/007): a click track plays on the player and the screen flashes on the clicks. The owner taps to set the speaker delay, then sets each curtain's and light's reaction time against the screen.
- **Capture** (*Capture Music Assistant data*, `curtain_studio/music/capture`): saves the raw responses without lyric words, plus 15 s of the player's position.
- **Bug fix in phase 2's runner:** a curtain's packet budget now counts from the start of each packet.

Open before phase 3 counts as done:
1. **Real captures.** The owner captures a few analysed songs on Music Assistant 2.10.16. Song titles and ids are replaced with fake ones before the captures go into the repo. Contract tests built from these captures replace the fake shapes in `tests/ma_fakes.py`.
2. **Live check.** The owner sets the speaker delay with calibration, then plays an analysed song on the Audio Pro A26 speaker with auto shows on, and checks that the curtain shows the draft on the beat.
3. **Grid accuracy.** The owner checks with calibration that the flashes stay on the beat until the end of a few real songs. So far, grid fit and sections are tested on synthetic curves only.
4. **Clock jumps.** Read the position samples from a capture. If the whole-second `media_position` makes the media clock jump, the clock should read Music Assistant's own elapsed time instead. This is a change to phase 2's `clock.py`.

## Checks on real hardware

These need a real curtain to answer:

1. Does a picture appear before the final show packet (`D0 04` and the show command)? If not, pixels can be sent early and the show packet sent exactly on the beat.
2. How long does one show packet take from the call to the visible change, through a local adapter and through an ESPHome proxy?
3. Does one `D0` packet with another brightness change the shown picture's brightness without an upload? Does it flicker or restart a movement? The panel asks this in *Settings → Brightness test* (phase 2) and keeps the answer per curtain. **Answered 2026-12-11 on the owner's curtain: yes, the brightness went from 100 % to 15 % without an upload.** The panel records with the answer whether the picture flickered.
4. How many show packets per second does the curtain accept?
5. How fast do the room lights react, per technology?

## Worth researching later

- In music modes 5–8 of the Hello Fairy app, the phone listens to the music and drives the curtain's built-in music animations (`NATIVE_EVIDENCE.md` in `nzrutman/hello_fairy_ble`). Nobody has documented what the phone sends. If Home Assistant could send the same data in time with a song, the curtain would animate to the beat on its own, with no uploads. To find out, someone has to read the app's code.

## Answers from the owner (2026-12-11)

1. **Where the code lives:** in the owner's fork `grzywek/ha-curtain-studio`. A pull request to `lucco669/ha-curtain-studio` may follow later.
2. **Room lights:** Curtain Studio sees them only as Home Assistant light entities, so the technology behind them does not matter. The technology only affects how fast a light reacts. Each light therefore gets a default command budget (see *Terms*) that the owner can change. The calibration screen flashes the light so the owner can see whether it keeps up.
3. **Speakers:** Audio Pro A26, played through Music Assistant. The A26 supports AirPlay 2 and Chromecast. The owner calibrates each player's offset on the calibration screen (see *Clock and sync*).
   The owner runs Music Assistant 2.10.16. Its source code shows:
   - **Exposed through the API:** `audio_analysis/wave_form` and `audio_metadata` on tracks.
   - **Stored, not exposed:** beats, downbeats, key, the energy curve and the sonic scores. The four band envelopes (low, low-mid, mid, high) and vocal activity are stored too, in the untyped `extra_data` (keys `band_rms` and `vocal_activity`). Music Assistant 2.11 (release candidates in December 2026) turns them into typed fields. Neither 2.10 nor 2.11 exposes any of the stored data through the API.
4. **AI provider:** none is set up in Home Assistant yet. AI drafts (phase 5) need one, such as the Anthropic, OpenAI, Google or Ollama integration. Until then, the rule-based draft is available.
5. **Curtains:** one curtain is installed and working. Once a build with the *Brightness test* is installed, the checks in *Checks on real hardware* can run on it.
