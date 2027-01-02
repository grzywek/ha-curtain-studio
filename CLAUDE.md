# Curtain Studio for Hello Fairy

Home Assistant custom integration (HACS) that drives Hello Fairy 20×20 LED curtains over Bluetooth or by wire (an ESP32 with ESPHome): effects,
gallery, text, drawing, GIFs, a library with playlists, a weekly schedule, and a sidebar panel.
Upstream: `lucco669/ha-curtain-studio` (MIT). This checkout extends it with several curtains and music
shows; the binding plan is `docs/plans/music-shows-2026-12-11.md`, decisions are in `docs/adr/`.

## Stack

- Python integration in `custom_components/curtain_studio/`, no runtime requirements beyond Home Assistant
  (2025.1+). Bluetooth through Home Assistant's `bluetooth` (local adapter or ESPHome proxy).
- Panel: plain ES modules in `frontend/` (no build step). `panel.js` loads `ui.js`, `tabs_create.js` (which
  loads `tabs_home.js`) and `tabs_manage.js`; the module URL carries a hash of the files, so browsers load
  the new copy after an update.
- Storage: Home Assistant `.storage` (`curtain_studio.library`, `curtain_studio.schedule`, `curtain_studio.shows`,
  `curtain_studio.worker_jobs`, `curtain_studio.backdrop` (the singing app's key), `curtain_studio.choreographies`,
  `curtain_studio.plays`, `curtain_studio.lighting`, `curtain_studio.television`, `curtain_studio.ambience`, `curtain_studio.room`, `curtain_studio.room_assets` (its images and models), `curtain_studio.dossiers` and one `curtain_studio.dossier.<key>` per song). Song recordings and covers for the worker:
  `.cache/curtain_studio/capture/`, copies of songs' measurements: `.cache/curtain_studio/measurements/`. Finished choreographies: `curtain_studio/choreographies/<key>.csch` in the config folder.

## Commands

```bash
uv venv --python 3.14 .venv && VIRTUAL_ENV=.venv uv pip install -r requirements_test.txt
.venv/bin/python -m pytest -q        # tests with Home Assistant's test harness
node --check custom_components/curtain_studio/frontend/*.js
PYTHONPATH=. .venv/bin/python tools/panel-harness/make_data.py   # then: python3 -m http.server 8781 --bind 127.0.0.1
# open http://127.0.0.1:8781/tools/panel-harness/index.html: the real panel against a fake Home Assistant
python3 tools/room-preview/serve.py   # the 3D room with real songs, http://127.0.0.1:8782/; the owner's room is in its local/, outside git
node tools/room-preview/publish.mjs   # the same as a folder for friends, locked with a password that the owner types himself
python3 tools/try_on_curtain.py --home <Home Assistant's address> <song file>   # colours of a song on the real curtain
PYTHONPATH=. .venv/bin/python tools/beat_preview/build.py songs.json page.html   # movements in time with a song, to compare with its sound
python3 tools/try_by_wire.py --curtain <address> --check   # test pictures on a curtain by wire; --songs for a song
python3 tools/try_wled.py --host <address> --pixels <length>   # a new LED strip on WLED: its settings, length, colour order and timing
PYTHONPATH=. .venv/bin/python tools/light_meter.py room.json songs/*/lights.cslt   # how much light songs give a room, and how often it is dark
uv run --no-project --with numpy tools/ambience/make.py   # the moods of the ambience, after a change of their drawing
uv run --no-project --with numpy tools/light_test/render.py   # the sound of the light test, after a change of its score (light_test_score.py); needs Logic Pro and ffmpeg
.venv/bin/python tools/sync_from_film.py film.mov        # how much later the light comes than the sound, from a phone's film
```

CI (`.github/workflows/validate.yml`) runs HACS validation and hassfest. There is no deploy: owners install
through HACS. A release is
the version in `__init__.py` and `manifest.json`, an annotated tag `vX.Y.Z` and a GitHub release with notes; without the GitHub release, HACS
shows commit hashes in place of versions (2026-12-27).

## Layout

- `__init__.py` setup, services, `resolve_engines`/`on_each` (which curtains a call reaches), websocket
  commands for frames; `ws.py` the rest of the panel's websocket API.
- `player.py` `CurtainEngine`: one job at a time per curtain, delta uploads, native modes.
- `view.py` a curtain's visible area and mirror (docs/adr/009). `CurtainView` is stored in the entry's options.
  `to_curtain` scales, positions, crops and mirrors a frame onto the LEDs. Actions and playlist steps carry a `place`
  (size, x, y, mirror).
- `ble.py` `CurtainLink` (one Bluetooth connection), `protocol.py` wire format, `transport.py` upload pacing.
- `sources.py` action types and their frame sources; `effects.py`, `gallery.py`, `render.py`, `home.py`.
- `scheduler.py` weekly rules, per-curtain on/off and fallback; `library.py` items and playlists.
- `analysis.py` beat grid and sections from Music Assistant's BPM and 1800-bin energy curve (pure Python;
  Home Assistant ships no numpy). Run it in an executor.
- Music shows (docs/adr/001, 005): `showmodel.py` show model, validation and `ShowStore` (shows, offsets,
  fixture and auto-show settings); `clock.py` `TimeSource` and `MediaClock`; `budget.py` cost model and budget
  checker; `fixtures.py` curtain and light fixtures, light snapshot; `runner.py` `ShowRunner`, lane workers,
  `ShowManager` (`play_show`/`stop_show`, unsaved shows via `start`); `ws_shows.py` websocket API for shows,
  auto shows, captures, calibration and the Brightness test.
- Show plans (docs/adr/008, `docs/plans/custom-shows-2026-12-13.md`): `showmodel.py` validates a show's `plan`;
  `plan.py` compiles it (`compile_plan`, pure; `compile_show` with the fixtures' facts and budgets) and reports every
  change; the rule-based draft builds a plan and compiles it too. `shows/save` compiles a show with a plan,
  `shows/compile` compiles without saving.
- Auto shows (docs/adr/006): `ma.py` reads the playing track from Music Assistant (and captures raw responses);
  `milkdrop.py` collects Music Assistant's exact beats from its MilkDrop Visualizer plugin's WebSocket relay;
  `draft.py` the rule-based draft, calibration and fallback shows; `autoshow.py` `AutoShows`, which starts a show
  when a song starts on a player. Tests fake Music Assistant 2.10.16 in `tests/ma_fakes.py`.
- Songs from the Spotify app (docs/adr/021): `clock.Track.source` marks a live source; `ma._find` looks its song up by title, artist and length.
- Sync with the music (docs/adr/022, 007): the owner taps the strong beats of the song that plays (`ws_sync.py`, `calibrate.song_tap_delay`; its bars
  from `AutoShows.bars_to_tap`), or moves a slider. A player has one whole delay for queue songs (`offset_ms`) and one for live sources (`live_delay_ms`). With a listener, the sound of an analysed song counts more
  than either (`capture.QueueSong`, `LiveSong`).
  `clicktrack.py` generates the 120 BPM click track into `.cache/curtain_studio` and serves that one file without a login (`ClickTrackView`);
  `calibrate.py` has the tap maths, `OffsetSearch` (a device's reaction time from "which lit up first?" answers) and `ClickSession`.
  The player lists show only Music Assistant players (`mass_player_type`).
- Beats of songs that nobody has analysed (docs/adr/023): `listening.py` `LiveBeats` asks a program on another computer, which hears the same
  sound as the speaker, when the next beats are heard, and gives them to the shows without beats (`ShowRunner.hear`, `PreludeRGB.hear`).
  The setting is a player's `listener` (address, silent speaker). The program itself is `trials/listen` in the worker's repository.
- Universal choreographies on a song's first play (docs/adr/025, 026): `live_drawing.py` `LiveDrawings` has the listener draw one (`POST /pictures`),
  asked for as soon as the show starts. `sources.py` keeps the curtain dark for up to 4 s until the first picture is due, then shows the scene.
  `Choreographies.live_choice` says which one it is; `Drawing.report` is what it says it hears and does.
- Recordings of songs from the Spotify app (docs/adr/024): `recording.py` follows a song, measures how late it is heard and cuts it out of what the
  listener kept (`LiveBeats.sound`, its `GET /sound`); `capture.PlayerCapture` makes it a job. The measured delay is a player's `measured_delay_ms`.
  After a skip or a pause it also finds out where the song is, and `ShowManager.song_began` moves the shows there.
- Choreographies from the board (docs/adr/032): `ahead.py` sends a choreography's pictures about 20 s ahead to the board (`playback.h`, `server.cpp` in
  `firmware/esphome`), which shows them by its own clock. `CurtainWorker._board_plays` decides who shows them. `tests/wire_fakes.py` `FakePlayer`.
- The place in an analysed Spotify song comes from its sound (docs/adr/031): `place.py` has the rules (`Keeper`), `capture._keep_place` asks the listener
  (`LiveBeats.place`) with the song's `bands.npy` (`measurements.bands`), and `ShowManager.song_began` moves the shows.
  A choreography from a recording at another speed gets a `rate` in its look (`place.speed`, set in `AutoShows._choreography_look`).
- The page Sync (docs/adr/030): `sync_watch.py` `SyncWatch` compares each bar of a show with the beats that the listener hears (`Steps`), collects what
  each part follows, and keeps a diary (`ShowManager.note`). `network.py` pings the devices, each in a thread of its own. `frontend/sync.js` draws the page.
- Designed shows, slice 1 (docs/plans/custom-shows-2026-12-13.md, docs/adr/008): `capture.py` `CaptureManager` records an
  auto-show player's song from the relay (`milkdrop.RelaySession`, kept open while the player plays) into a job;
  `worker_api.py` `WorkerQueue` (jobs, attempts, token) and the worker's HTTP API v1 with its websocket commands;
  `dossier.py` the dossier's validation (a voluptuous mirror of `docs/dossier.schema.json`) and `DossierStore`.
- `showing.py` says as attributes of the sensor *Now showing* what plays (own or default choreography, scene, television) and whether the room's light was designed for the song.
- `prelude.py` eight abstract scenes for songs without a show or a choreography; they follow the song's position (action type `prelude`), and "Auto"
  picks one by artist and title. Four others were retired (docs/adr/026): `RETIRED` becomes "auto". Drafts and Wokal sessions keep the scene and add its beats.
- Scenes by wire (docs/adr/015): `prelude_rgb.py` draws the same scenes in full colour (`engine.board()` picks it), checked against
  the approved prototype's pictures in `tests/fixtures/prelude_rgb.json` (`tools/prelude_reference.mjs` makes them). `scene_colors.py`
  puts the cover's colours into a scene's palette. Fades and the beat light by wire live in `WiredLink`; `runner.py` decides when.
- Songs' own choreographies (docs/adr/016, `docs/choreography-format.md`): `choreography.py` reads the file, keeps the files and the
  owner's requests (`Choreographies`) and finds the one for a track; `worker_api.py` hands requests to the worker and takes the files;
  `ws_choreography.py` the panel's commands; `sources.py` plays the action type `choreography`; `autoshow.py` puts it in the scene's place.
- Universal choreographies (docs/adr/017): the worker draws them for each analysed song; `Choreographies.universal_next` says what is missing.
  A drawing's id is `<song's key>:<universal id>`, its file `<song's key>.<universal id>.csch`. `Choreographies.find` alone decides what plays
  with a track. `frontend/songs.js` has the card of the playing song, its facts and diary, the cards of the default
  choreographies and the preview of a whole song. The Music page has the tabs Playing (asks `curtain_studio/playing` every second), Default, Custom and Sync.
- Beats for the beat light in auto shows: a choreography's own (its file's `beats`, else the dossier's bars), else the show's, else
  `AutoShows._find_beats` asks Music Assistant while the light is on. `ShowRunner.beat_note` is the one text that says why it stays off.
- A second worker while the main one is away (docs/adr/020): `worker_api.py` decides who gets work (`main_away`); `measurements.py` keeps
  copies of the songs' measurements, so that either worker can go on with a song.
- An analyst on a computer with a graphics card (docs/adr/027) does all analyses as long as it keeps calling (`analyst_works`). It gets nothing else.
- One lighting mode for the home (docs/adr/033), calm, normal or party: `lighting.py` `Lighting` holds the mode and the room's lamps. `select.py`,
  `ws_lighting.py`, the page's switch and the action `set_lighting_mode` change the mode. `moods.py` makes the curtain's pictures for each mode, and `runner.Reel`
  moves between them during a song. `lights_store.py` keeps the lights files (docs/lights-format.md) beside the choreographies.
- The 3D room (docs/adr/029, `docs/room-file.md`), in `frontend/`: `tabs_room.js` the tab, which gets songs' lights files through `choreographies/lights`; `room_view.js` the component `<curtain-room>`, also used by
  `tools/room-preview`; `room_scene.js` reads the room file; `room_gl.js` calculates the light and draws; `room_light.js` the ideas for the lights; `room_walk.js` where a step or a click leads;
  `room_lamps.js` the section *Connect your lamps*, which makes the lamps' settings from the room file. `room.py`
  checks and stores the file, `ws_room.py` has the panel's commands, `tools/room-preview/model.py` turns OBJ and GLB files into models. `tests/frontend/room*.mjs` run the page's code in Node.
- A lights file with `as_designed` plays exactly as it is, and Darkness is only its contrast (docs/adr/039). Do not add effects to it: the designer makes the beat, the darkness and all three modes.
- Party above Darkness 50 (docs/adr/040) is `struck.py`, for every song: light that stands goes, the strongest hits get all the light, and the light of all connected lamps over the song meets a target, so
  that every song is equally dark. It must not light what the design leaves dark. `frontend/room_dark.js` does the same.
- The settings of each mode for all other songs (docs/adr/034-036, 038): `darkness.py` keeps the room dark in the weaker parts of a song, makes the curtain's pulse in party and is applied in `lights_store.py`. `party.py`
  decides who shows the beat in each part (always as brightness) and gives the strips the end of the curtain's picture while the room is dark. `live_light.py` does the
  same for songs without a file, and `frontend/room_dark.js` does it in the preview. Change them together, then run `python -m tests.test_darkness` to write
  `tests/fixtures/darkness.json` again.
- The room's lamps (docs/adr/033): `lights_file.py` reads a lights file (docs/lights-format.md), `lamps.py` checks the lamps' settings and puts a file's
  cells onto a strip's pixels, `live_light.py` makes the light from the curtain's pictures for songs without a file. `room_lamps.py` `RoomLamps` plays
  either from song to song: strips through `wled.py` (`WledStream`; `wled_protocol.py` has the packets and WLED's settings, `docs/wled-strips.md` the guide
  for owners), lamps in Home Assistant through `bulbs.py` with the few commands that `lamp_plan.py` chooses. Tests: `tests/lamp_fakes.py`.
- Lamps in other rooms (docs/adr/047): `elsewhere.py` `Elsewhere` has its own list and its own `RoomLamps`, and always plays calm. A show never switches these lamps on or off.
- The light test (docs/adr/041), in the tab Room: `light_test_score.py` is the score of its piano piece, the only place where it is written. `tools/light_test/render.py` makes the sound from it (`sounds/`, `light_test_sound.py`
  serves it) and `light_test_light.py` the light. `light_test.py` `LightTest` plays it as the choreography `KEY` in `Choreographies.builtin`; `ShowManager.testing` keeps other shows away meanwhile.
- Hue lamps (docs/adr/043) play through the fast mode of their bridge once it is connected: `hue.py` has the key, our entertainment area and `HueStream`, `dtls.py` the encrypted
  connection (`tests/test_dtls.py` runs it against OpenSSL). `Bulb._go_fast` joins the stream; without it, `bulbs.py` sends commands as for any other lamp.
- A strip on a board with ESPHome (docs/adr/042): `firmware/esphome/components/curtain_studio_strip` answers like WLED. `stream.h` and `pages.h` must fit `wled_protocol.py` and `wled.py`;
  `tests/test_strip_firmware.py` runs them against each other.
- Light with television (docs/adr/044): an app on the projector sends small pictures to `tv_pictures.py` (Hyperion's FlatBuffers protocol, port 19400, open only while the feature
  is on). `tv_light.py` makes the light from them and from the room file: `TvLight` (a `LiveLight`) for `RoomLamps`, `TvCurtain` for a curtain by wire. `tv.py` `Television` decides
  who has the lights. It is no show: `TvShow` stands in for a `ShowRunner`, and the lamps go on without the curtain. The page's card is `frontend/room_tv.js`.
- The ambience (docs/adr/050), light without music in one of twelve moods: `ambience.py` `Ambience` keeps the chosen mood, `ambience_light.py` reads the files in `ambience/` and makes the light for the curtain, the strips and the lamps.
  `tools/ambience/make.py` draws the files, `tools/ambience/preview.py` shows them in the room preview. `background.py` is the base of `Ambience` and `Television`: who has the lights, and the curtain's job. The page's card is `frontend/room_ambience.js`.
- The countdown to the New Year (docs/adr/046): `countdown.py` decides when it shows and by which clock, `countdown_art.py` draws it and makes the lamps' light, `countdown_sound.py` ticks on a speaker,
  `countdown_others.py` dims other lights, `countdown_bluetooth.py` draws it for a curtain on Bluetooth, `ws_countdown.py` and `frontend/countdown_card.js` are its card for dashboards. On the curtain it is a cover (`WiredLink.cover`): jobs below it go on.
- The New Year's film (docs/adr/049): `new_year.py` calculates a three-minute loop, and the effect `new_year` plays it. An effect with `full_colour` gives a curtain by wire separate pictures in full colour (`Effect.light`).
- `wled_protocol.py` imports only the standard library: `tools/try_wled.py` loads it without Home Assistant.
- Songs played often (docs/adr/018): `plays.py` counts plays on the players that `autoshow.py` names, adds songs to the playlist in
  `music_list` and asks for the choreographies of its songs; `ws_plays.py` the panel's commands.
- `collect.py` (docs/adr/037) presses "next" for songs that are ready while the setting `skip` of `plays.py` is on, so that a playlist plays only what is still missing.
- `cover.py` (docs/adr/011) puts the album cover's colours on the curtains when a song starts, until its show is ready; a
  chosen fallback look replaces them.
- Colours from a singing app (docs/adr/010): `backdrop.py` its HTTP API v1, `BackdropManager` (one session, one open
  song) and the show it builds; `ground.py` turns a small picture into colours that flow over the curtain and grow out of
  the picture before (the action type `ground`); `clock.PushedClock` follows the position the app reports;
  `ShowManager.start_pushed` runs the show; `api_token.py` the bearer keys of both HTTP APIs. A song with a choreography plays it there too. `choreography_colours.py` tells the app which colours it shows and when (`GET colours`).

- A curtain by wire (docs/adr/013, in progress: `docs/plans/curtain-by-wire-2026-12-25.md`): `firmware/esphome/` has the ESPHome
  component and settings for its ESP32 (devices fetch them from the fork's `main`); `tools/try_by_wire.py` sends
  pictures to it without Curtain Studio.
  Limits and advice for animations on it (values, rate, total light, timing): `docs/curtain-by-wire-pictures.md`.
- Two kinds of connection (docs/adr/014): the entry's `connection` says which (missing: Bluetooth). `wire.py` `WiredLink`
  (the board's light, the packets, the once-a-second repeat, the movements), `wired_player.py` `WiredEngine` (pace, whole
  pictures, what is refused), `config_flow.py` *Reconfigure*. `color.frame_light` turns colour bytes into light;
  `CurtainEngine.capabilities` tells the page and shows what a curtain can do. Tests: `tests/wire_fakes.py` `FakeBoard`.

## Invariants

- One Bluetooth connection per curtain: Curtain Studio refuses to start while the same curtain is set up in
  Hello Fairy Bluetooth Lights.
- A call without `curtain` reaches every curtain; `speed_test` needs exactly one (docs/adr/004).
- The curtain, the strips and the lamps are one light system (the owner, 2026-12-29). Everything that plays must look right on all of them, in calm, normal and
  party. A new effect that works only on the curtain, or in only one mode, is not finished. In calm, nothing goes dark suddenly.
- A curtain by wire always gets a signal (`firmware/esphome`, `signal.h`): without one it takes twice the current;
  it flickered with every change and broke down at 10 % brightness (2026-12-25). A 1 and a 0 must give
  the same light in the same time (`one_break_at_`). Otherwise, a picture with one bright side flickers.
- A curtain by wire gets at most 15 pictures a second, and `WiredLink` does the waiting inside `send`: effects ask for the
  next picture without a pause and `wait(0)` does not yield, so without it a job stops Home Assistant (docs/adr/014).
- Pictures by wire leave in even slots (`WiredLink._slot`). Do not count from the last send, and do not hold a moving picture back for a beat or anything
  else: both made the owner's curtain stutter (2026-12-28).
- While the board shows pictures by itself (`WiredLink.plays_itself`), nothing else may send one: the curtain would jump between the two. Whatever changes
  what comes next ends that first (`CurtainWorker._from_here`), or has the pictures drawn again (`Ahead.again`). `playback.h` and `ahead.py` change
  together; `test_the_real_board_shows_the_same_as_the_one_in_these_tests` gives the board's own code what Home Assistant sent.
- Whoever switches the board's light off or changes its effect ends the running job. Nothing but a new command takes the
  light again; a retry or a waiting picture must not (`TakenOver`). A board restart is the exception: the light is off, but
  it was unavailable before, so Curtain Studio sends the last picture again (at most once a minute).
- Scenes by wire keep dark LEDs beside every line, without glow, copies of a line or blending with the picture before: the owner
  approved exactly this sharpness on the curtain (2026-12-25). Change `reach`, `bell` or `draw` only with new reference pictures.
- Schedule on/off is saved by the switches at once; the panel's schedule draft never overwrites it.
- Device lookups go through `player.curtain_device` (the identifier-only lookup breaks in HA 2027.8).
- An LED's colour is one byte: 0-180 hues, 253 warm white, 254 off, 255 white; there is no pale or dark colour (docs/adr/012).
- Sources draw the picture the audience sees. `CurtainEngine.send` runs every frame through `view.to_curtain`; only a
  re-send of the LEDs' own picture and the speed test skip it (`raw=True`). The panel asks `preview_action` with its
  `curtain` argument for placed frames: do not copy the placing rule into the frontend.
- Shows are planned timelines that follow the media player's position (docs/adr/001); real-time audio
  reaction was rejected there. AI drafts go through `ai_task` and a deterministic compiler (docs/adr/003).
- A live source (`…://audio_source/…`, Spotify Connect) has one address for all its songs. Tell songs apart through `Track`, which leaves
  `content_id` empty for them, and not by `media_content_id` (2026-12-27: the curtain took every song for the same one).
- With a crossfade, a live source can report a song as up to 12 s shorter than it is (2026-12-27: ten songs in a row were not found). Always compare
  lengths through `Track.lasts`.
- Beats from the listener are timed by the sound (monotonic seconds) and are placed again in song time whenever the clock or the delay changes. No
  speaker delay is added to them, and a song's own beats always win (`ShowRunner.knows_beats`).
- To check whether music is playing, use `MediaClock.playing`, which also looks at the group's speakers. Do not rely on the Music Assistant group's state: after a pause in the Spotify
  app, it can say "playing" for two minutes. This made the lights blink in silence (2027-01-01).
- A Music Assistant group reports a new song up to 2 seconds after its speaker plays it. Code that starts or follows a show must use `clock.player_state`, which looks at the speakers.
  Using `hass.states.get` would make the lights start late again (2027-01-01).
- A speaker often has several players: Music Assistant's, those of other integrations and its groups. Auto shows follow only Music Assistant's, and one of
  a group runs the lights (`AutoShows._leader`): the one with a listener, else the speaker. On 2026-12-28 three of them took the curtain from each other.
- When a song repeats, or continues after a pause in its last seconds, there is no new track. Anything that ends with a song must therefore restart by itself
  (`PlayerCapture._live_event`, `CaptureManager.goes_on`). On 2026-12-29, the lights followed the sound only the first of eight times.
- Spotify's delay is different in every song. Never treat one value as measured for all; only the sound says it (`song_began`). A new song has the
  length of the one before it for a moment, so whatever looks a song up must look again when the length changes (`AutoShows._heard_length`).
- Songs from the Spotify app are recorded as the owner listens to them, with a crossfade and with pauses (2026-12-27: a whole evening gave no recording).
  Do not make a recording wait for a setting, a second play or a measurement. What does have to be right is where each part of the sound belongs,
  or every beat of that song would be wrong for good (docs/adr/024).
- A curtain switches itself off after `rest_after` minutes without a change (`CurtainEngine.rest`, docs/adr/028). All code that changes what it shows
  calls `_touch()`. A show goes on meanwhile: `CurtainWorker._loop` sends its look again when `engine.resting` is set and the song plays.
- Show code reads time only through a `TimeSource` (`engine.time`, `upload_frame(time_source=)`), so tests play
  whole shows on virtual time (`tests/fakes.py`). `send()` and the runner's estimates share `upload_plan()`.
- A curtain gets a brightness packet without an upload only after its Brightness test passed
  (`ShowStore.brightness_packet`); until then brightness rides on uploads (docs/adr/005).
- Accents are capped at 3 flashes/s per fixture; a higher cap needs `strobe_warning_accepted` (WCAG 2.3.1).
- Every way a show ends restores its lights from the `scene.create` snapshot; the scheduler skips a curtain
  while a show runs on it.
- Music Assistant is read only in `ma.py`, through `entry.runtime_data.mass.send_command` with raw JSON.
  Analysis is looked up under provider-native ids (a `library` id has none). Missing analysis raises
  `MusicAssistantMissing` with the reason; no grid is ever guessed. Beat sources, in order: the MilkDrop relay's
  beats, then the fitted grid; the show stores `beat_source`. Unknown relay frames fail loudly. A first play (no
  analysis in the API yet) shows the album's colours or the fallback look, waits for the relay's beats and plays a
  live-beats draft. The relay
  token goes as a Bearer header (the add-on's ingress site) and an auth message; never via Music Assistant's
  regular webserver with Home Assistant's system token. Captures become fixtures only through
  `tests/fixtures/sanitize_capture.py`.
- The compiler drops and reports a plan anchor it cannot place: `line`, `word` and `hit` need a dossier, and nothing is
  tied to a line under 0.2 confidence or with a first word under 0.05. Only `t` anchors snap (to a downbeat within half a beat).
- A budget is a minimum gap between the starts of commands, for curtain packets as for lights (docs/adr/006).
- A lamp that somebody switches on during a show is normal light until he switches it off, also in the next songs; one that he switches off is his until the next song (`TAKEN` in `lamps.py`,
  docs/adr/045): no command, no restore. While a Hue bridge streams, it ignores commands for all lamps of the area, so `HueStream` shows for the others what Home Assistant says. A second show for the same song
  is not a new song (`RoomLamps._goes_on`). After a song, the lamps wait a few seconds for the next show before they return to their everyday light.
- Pass `eager_start=False` to `hass.async_create_background_task` if the coroutine clears the attribute that stores its task. By default, the coroutine runs
  at once, up to its first pause, so it can finish before the attribute is set. A loop that waits for the finished task then never pauses. This froze the
  owner's Home Assistant (2026-12-29).
- While the countdown holds the lamps (`Lighting.held`, two minutes before midnight to five after), nothing else may take them. A light that somebody switches on then is his.
- To dim lamps for a while, take a share of their light (`RoomLamps.dim`). A share of the setting Brightness is something else: at 100 %, that setting means all the light a strip has, and 30 % of it is almost
  dark. The strip over the owner's sofa jumped because of that (2026-12-31).
- White that flashes on all lamps at once looks like white light that stays on. Let it jump from lamp to lamp (`countdown_art.score`).
- Before a sound runs that nobody should hear, the speaker must have reported volume 0: one that plays nothing may ignore the command (`Ticks._be_quiet`, 2026-12-31).
- Music comes before the television. `Television` starts only when no show has these lights, and a show takes them from it without asking (`Television._music`). A lamp that is on as normal
  light when the television starts stays as it is: the strip under the cupboards is the owner's kitchen light, too.
- The ambience comes last: after music and after the television. Its moods never flash, and the lamps on the curtain's left side stay warm in all of them (people sit in their light).
- Apps with copy protection send a black picture. Do not add or recommend a way around that.
- Send light to WLED as linear values. Do not apply gamma at any step.
- Curtain Studio adds no movement of its own to a design, and nothing changes at a moment that nobody hears in the music (docs/adr/036). Movements that changed every
  16 beats made every refrain look different, and the owner said that it felt random and machine-made (2026-12-30).
- No light runs along the strips because of a beat (docs/adr/038): the owner could not bear it by the middle of one song (2026-12-30).
- A strip must not stay dark for more than a few seconds while a song plays, and in party the curtain must show the beat (docs/adr/035). On 2026-12-30, the owner
  thought that his strips had stopped, and that the curtain was a still picture.
- Send white as a separate value (`wled_protocol.with_white`). If WLED calculates the white itself (its setting *Accurate* in place of *Dual*), the white
  slider disappears from WLED and Home Assistant, and the strip no longer works as a white light.
- Auto-show drafts are not saved; a saved show without a song (title, URI or match) never starts by itself.
- The worker API (`/api/curtain_studio/worker/v1/`) uses `requires_auth = False` and accepts only the worker token,
  compared in constant time; that token opens nothing else. Recorded audio stays in `.cache/curtain_studio/capture/`
  and is deleted after a result, a failure or 7 days. `docs/dossier.schema.json` and `dossier.DOSSIER_SCHEMA` change
  together; `tests/test_dossier.py` checks the example and its mutations. Test lyrics are invented.
- A choreography is requested by the owner, song by song, and designed once per request: each design uses up his paid limit. Nothing
  in Home Assistant may ask for one or repeat one by itself (docs/adr/016). The one exception is `plays.py` (docs/adr/018): with its
  switch on, it asks for the songs on his playlist, once for each. It saves the attempt before the request.
  `per_day` limits these requests and, in `Choreographies._ready`, how many of them (`by: "playlist"`) the worker gets on a local day: they
  pile up while their songs wait for a full play. The owner's own requests are never held back.
  Whatever takes a choreography or a request away from a song sends `SIGNAL_REMOVED`, or `plays.py` would ask for it again.
- Never delete songs' measurements (`measurements.py`), however many there are. Without them, nobody finds the place in a song by its sound, and its lights are half a beat off
  (2026-12-31: 124 of 212 songs had lost theirs in one night).
- Pruning (`Choreographies.tidy`) deletes only drawings of universal choreographies, which cost nothing to make again. Only `delete`, on the
  owner's command, removes a song's own one. A file with `universal` in its header is refused at `POST choreographies`: it would replace it.
- Never replace or prune a song's own choreographies (docs/adr/048). Each one uses part of the owner's limit, and the same design never comes twice. When a new one arrives,
  `Choreographies._put_aside` keeps the previous one as `<key>:own-<when it came>`.
- Only the main worker's list may change the universal choreographies (`_register`): drawings of what is missing from it are deleted, and a
  stand-in may have other programs.
- What plays changes during a song only for the owner's choice, his switch or his own choreography. A drawing that arrives replaces a scene only.
- Music Assistant's `add_playlist_tracks` answers before it adds anything, and its task ends with "success" also when it added nothing.
  Only the playlist, read with `force_refresh`, says whether a song is on it. A failed read, or an empty one without the playlist's
  provider, is no answer: adding after it could put a song there twice.
- `tests/fixtures/choreography/example.csch` is written by the worker (`tests/contract/make_choreography_example.py` there). When the
  format changes, take a new one from it: a file made here would only prove that this side agrees with itself.
- The backdrop API (`/api/curtain_studio/backdrop/v1`) has its own key under the same rules as the worker's token. Its
  show is timed in wall-clock seconds (position / rate). A curtain that something else took during a song stays with
  it until the next song; a curtain that was off when the app took it is switched off at the end.
- Keep the owner's room file, photos and furniture models, and any parts of them, out of git (`tools/room-preview/local/`). The repository is public, and this is his home.
- `readRoom` (page) and `room.check` (server) must accept the same room files: change both, with a case in `tests/fixtures/room_files.json`.
- In the tab Room, Live shows only what is known. If the curtain's picture is unknown, the curtain is dark and the page says why.
- A websocket command never takes a top-level `id`: Home Assistant uses it as the message id (2.6.0 "Save and play"
  failed with "expected str at 'id'"). Name things `show_id`, `item_id`, `playlist_id`; `tests/test_websocket_api.py`
  checks every command, and new panel calls get a round trip through `hass_ws_client`.
