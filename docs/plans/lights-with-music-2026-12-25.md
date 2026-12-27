# Lights with music: one plan for Curtain Studio, the worker and Wokal (2026-12-25)

Status: in progress; *State on 2026-12-25* below says what is done. It answers the 11 points of his message of 2026-12-25 and sets the build order. The table of slices says which point each slice serves.

Three of his points have no slice of their own:

- **Point 1, a 5 V supply and diodes:** he has the shopping list in the chat. The curtain works without them.
- **Point 2, where the project lives:** see *Three places for the code*.
- **Point 4, the work prepared in Codex:** see *Rules*. Slices 2 and 5 build on it.

This plan continues two earlier ones and replaces parts of them:

- `curtain-by-wire-2026-12-25.md`: the slices below replace its steps 2 to 5.
- `custom-shows-2026-12-13.md`: slices 4 to 7 below replace its slices 4 to 6.

## Goal

When a song starts in Music Assistant or Wokal, the curtain moves with it at once. If the song has its own choreography, that plays. Otherwise, one of eight ready abstract animations plays in the cover's colours and follows the beat as soon as the beats are known. Sound and light arrive together.

## Decisions

### Three places for the code

| Where | What lives there |
|---|---|
| `ha-curtain-studio` (public, installed in Home Assistant) | the integration, the panel, the player, the ESP32 firmware and the formats the other two use |
| `curtain-studio-worker` (private) | everything about particular songs: analysis, the programs that draw choreographies, the comparison of AI models, the preview of choreographies |
| `wokal` (private) | the singing app, which uses the same formats |

- **Why not everything here:** this repository is public and people install it. Lyrics, recordings, code from Wokal and models with non-commercial licences do not belong in it.
- **Why no fourth repository:** the worker already exists for this purpose, and a choreography needs its analysis.
- **Why the firmware stays here:** the owner's ESP32 fetches it from this repository, and the garage curtain will too.

### A choreography is a file of pictures

`docs/adr/016` has the decisions in detail and `docs/choreography-format.md` the file.

The worker draws the whole song in advance. Home Assistant only plays the pictures, following the player's position.

- **Any idea is possible.** An AI model writes a drawing program, which runs in a sandbox on the Mac. No library of shapes limits the result. Home Assistant never runs generated code.
- **The preview is exact.** The panel, the curtain and Wokal show the same pictures.
- **The file is small.** Four minutes at 15 pictures a second take 0.2 to 0.8 MB compressed (measured with the 15 choreographies of the second model test).
- **Playing it takes little computing power.** This matters because the owner's Home Assistant runs on two slow cores and has no numpy.

The file holds:

- a header: format version, song, who made it and with which model, what the designer says about it
- the pictures: linear RGB, 20 × 20, from the top left as the audience sees them

Mirroring and the current limit are settings of the curtain, so they are not in the file. The drawing program stays in the worker's repository, so the choreography can be changed later.

Rejected:

- a scene language that Home Assistant would draw itself: it limits designs to what the language knows
- running the generated program in Home Assistant: unsafe and too slow

### What plays, and when

1. The song's own choreography plays, if this recording has one.
2. Otherwise, one of the eight abstract animations plays in the cover's colours, chosen by title and artist. It starts at once from the player's position. When beats arrive from Music Assistant or Wokal, accents join in and the movement continues without a restart. This needs no Mac.
3. If a choreography becomes ready during the song, the picture blends into it at the same position.

Four more animations (butterfly, Saturn, night road and ribbons) show recognisable things, so they play only when the owner chooses them. That makes twelve. A Bluetooth curtain keeps its own versions of all twelve, drawn for its colours and speed.

### Sound and light together

The position in the song is the only clock. Everything else is a measured delay on top of it.

| Delay | Where it is stored | How it is measured |
|---|---|---|
| the speaker (the Audio Pro A26 through Music Assistant, or Wokal's output) | per player, as today | from a video |
| the curtain (Wi-Fi and the time a picture takes) | per curtain; the time of a picture is calculated for each picture | from a video |

**Measuring from a video:**

1. The speaker plays clicks and the curtain flashes on each one.
2. The owner films this with a phone for 20 seconds, from where he sits.
3. A program finds the clicks and flashes in the file and gives the difference.

The result does not depend on anyone's reaction time, and the expected error is a few milliseconds. One film sets the whole chain and can be repeated after any change. Today's guided test (docs/adr/007) remains for anyone without a phone at hand.

The owner then films the start and the end of one long song. The two films show whether sound and light drift apart.

## Slices, in order

| # | Slice | The owner's points | Done when |
|---|---|---|---|
| 1 | **The wired curtain in Curtain Studio.** A curtain connects through Bluetooth or ESPHome. The side of the first strand and the values for the current limit are the curtain's settings. Everything that exists works on both. | 3 | Every kind of action was tried on the living-room curtain, and the garage curtain works as before. |
| 2 | **The twelve animations in full colour**, at once when a song starts, with the cover's colours and the beat | 5 | Songs from Music Assistant move the curtain within a second of their start, without a Mac. |
| 3 | **Measuring sound and light from a video** | 11 | The film of the A26 and the curtain shows less than 30 ms between click and flash, at the start and the end of a song. |
| 4 | **Recorded choreographies**: the format, sending one from the worker, playing it, its preview in the panel | 6, 7 | A full choreography from slice 5 plays from Home Assistant while the Mac is off. |
| 5 | **The first full choreographies**: *Co mi Panie dasz* (Bajm), *Tyle słońca w całym mieście* (Anna Jantar), *Piosenka jest dobra na wszystko* (Kabaret Starszych Panów) and *Niby nic* (Kortez, live), designed from the first second to the last | 6 | The owner has seen all four on the curtain and accepts them. Until slice 4, the Mac sends them to the curtain, as in the tests so far. |
| 6 | **The worker designs choreographies**, first with four models on one song | 7, 8 | The owner has chosen a model from previews without seeing the names. |
| 7 | **The playlist**: a song on the owner's playlist gets its choreography automatically | 6 | A song added to the playlist has a choreography the next day. It plays without his approval once the check passes. In the panel he can reject it, which brings back the ready animation, or ask for another one. |
| 8 | **Wokal**: its songs get choreographies the same way and play them with Wokal's own clock | 9, 10 | A song sung in Wokal plays its choreography on the curtain. |

### State on 2026-12-26

| Slice | Done | Still missing |
|---|---|---|
| **1** | Released in 2.16.0. The owner moved the living-room curtain over and says that it works. | Try every kind of action on the curtain. |
| **2** | Released in 2.17.0, tested with a simulated curtain: full colour by wire, the cover's colours in three strengths, soft changes and the beat light. | The owner's look at it on the curtain. |
| **3** | `tools/sync_from_film.py` measures the delay between sound and light. It was tested with made-up films. | Curtain Studio cannot yet flash the curtain at the times of the program's clicks. |
| **5** | All four choreographies are in the worker's repository. The owner has them as films with sound. | He has not seen them on the curtain. |
| **4** | Released in 2.17.0: Home Assistant takes choreographies, keeps them and plays them in place of the scene. The panel lists the songs with their state, a preview and a request button. Tested with a simulated curtain and Music Assistant. | The owner's look at it on the curtain. |
| **6** | The worker fetches the owner's requests, designs from the recording's measurements, checks the result and sends it. Tested with a stand-in for the AI program. | The owner's choice of the model (*Which model designs*), and a first design for a song that Home Assistant recorded. |
| **7, 8** | Not started. | Everything. |

Slice 5 needs nothing from Home Assistant and can run alongside slices 1 to 3. The garage curtain gets its own ESP32 later. Then only the kind of connection in its settings has to change.

## Wokal and this project use the same parts

Wokal has 9 songs with 18 recordings (2026-12-25), and beats for 16 of the recordings.

- **One description of a song.** Both use the format in `docs/dossier.schema.json` in this repository. Wokal already has beats, words with times and covers. The worker adds sections, chords, notes and loudness per instrument.
- **One result per question.** When Wokal has beats or words for a recording, with the owner's corrections, the worker uses them and does not find its own.
- **The same tools:** Python 3.12, Beat This! with Wokal's rules for bars, BS-RoFormer for the voice, and MMS for the times of words. The worker still uses madmom for chords and key. Wokal has only tried a tool for these (SheetSage2); once it chooses one, the worker takes the same.
- **A choreography belongs to a recording.** Live and studio versions of a song have different beats, so each has its own choreography.
- **What the connection still lacks:** Wokal sends the song and the position. Slice 8 adds:
  - the recording id
  - the time at which the position was read
  - the beats
  - the delay of Wokal's sound output, which nothing corrects today
- **Process:** changes in Wokal go through its OpenSpec process.

## Which model designs

On 2026-12-25 the owner set a test to choose the model that will design choreographies for his songs. Every model makes five, and he judges them.

- **Five choreographies:**
  - one each for *Niby nic*, *Tam słońce, gdzie my* and *Lego*
  - two universal ones, which fit any song and follow its parts. The owner sees them on *Tyle słońca w całym mieście*, which the models get, and on *Co mi Panie dasz*, which they do not get.
- **Models:** Claude Sonnet 5.6, Claude Opus 5.6, GPT-6.2 Sol and GPT-6.3 Astra, through the command-line tools the owner already pays for. All get the same brief and one attempt at each task. They may run the rules check and correct their own work; nobody else corrects it.
- **What a model gets:** a folder with the brief, the drawing tools, a program that checks the rules, and the packed songs. A packed song leaves out the recording but holds everything the analysis found:
  - beats, bars and the loudness of the instruments
  - the parts of the song (intro, verse, chorus, bridge, instrumental, outro), with the strongest and the weakest marked
  - the words with their times, the chords, the key and the pitch of the melody
  - the main colours of the album cover
- **The cover:** when designing for one song, the model also sees its cover. It may use the colours or mood, or ignore them, because many covers are dull. The cover of *Niby nic* fits its song well.
- **Universal ones are adjustable:** each has a few parameters, always including the share of the cover's colours.
- **The brief** describes the owner's taste and the sharp lines he approved on the curtain. It includes no finished choreography, so that the models do not copy one.
- **Judging:** a page on the owner's home server plays every model's choreography for a song at once, in step with its sound. It shows numbers instead of model names, so that the owner judges without knowing who made what. The owner gives stars and notes, and can show one version on the real curtain.
- **Second round (2026-12-26):** after the first round, the owner found it hard to choose: the best versions got similar ratings. Many of all versions were too literal, childish or colourful for him.
  - **Models:** three continue; the one with the lowest ratings is out. Their names stay hidden until he has judged this round.
  - **Songs:** each model designs choreographies for five songs.
    - The first two are *Balans* and the piano version of *Tam słońce, gdzie my*.
    - After rating those, the owner added *Home*, *Scarlett* and *Nauka tęsknoty* to check whether his ratings stay consistent.
  - **New brief:** first an idea for the whole song, then the drawing.
  - **Rules check:** it now also measures whether movement follows the beat, how much is blurred, and whether the room ever gets dark, because these numbers matched the owner's ratings.
  - **Curtain:** it now gets corrected light, so that it looks like the judging page (`docs/curtain-by-wire-pictures.md`, *Colour*).
- **Result of the second round (2026-12-26):** no model stands out. Over the five songs, the three models averaged 3.6, 3.6 and 3.8 of 5 stars. Ratings differed more between songs than between models. For *Home* and *Nauka tęsknoty*, the owner could not pick a favourite, because every version had better and worse moments.
- **What the second brief got wrong:** it asked for only two to four colours. As a result, every object had one flat colour, and about two shades were lit at a time. All three models made *Home* and *Nauka tęsknoty* in amber, blue and white. The third brief asks for:
  - a whole palette for each song, with shades that change inside the shapes
  - no scenes in only red and white, because they look like the Polish flag; the rules check refuses them
  - a check of every scene for ugly associations, such as lights that fly between two mouths and look like spitting
  - a second attempt by the model at the two weakest scenes of each song
- **Third round (2026-12-27):** five models work from the third brief: Sonnet, Opus and Astra from the second round, plus GPT-6.1 Terra and GPT-6 Luna. The owner chose two songs, *Total Błękit* and *I Was Made For Lovin' You*. All ten choreographies are on the judging page. If the ratings are close again, the cheapest model becomes the default.
  - **Colours:** 3 to 13 shades are lit at a time, up from about 2 in the second round. The rules check found no scene in only red and white.
  - **Usage per song (average of two):** Sonnet took 9 minutes and 1.95 USD at list price, and Opus 10 minutes and 3.33 USD at list price. Astra took 7 minutes, Luna 5 and Terra 3. Together, the six GPT runs used 30 % of the owner's five-hour limit.
  - **Words in time:** in some songs, the analysis had placed a few lines up to 36 s off. It now looks for such lines again, close to their times in the synced lyrics.
- **Result (2026-12-27):** the owner chose Opus. He rated the third round before learning which model was behind each number. Terra and Luna got 1 star for each song and are out. The averages cover all ten songs from the three rounds:

  | Model | Average stars | Stars in the third round | Usage per song |
  |---|---|---|---|
  | Opus | 4.1 | 4 and 5 | 3.33 USD at list price |
  | Astra | 4.0 | 5 and 3 | 10 to 14 % of the five-hour ChatGPT limit; list price not known |
  | Sonnet | 3.6 | 3 and 4 | 1.95 USD at list price |

  Opus has the best average, and the owner called two of its choreographies gorgeous. The three models in the table run on subscriptions he already pays for.
- **Fourth round (2026-12-27):** Opus designed choreographies for three songs twice, with medium and with high effort. The owner rated them without knowing which was which.

  | | Medium | High |
  |---|---|---|
  | *Lego* | 5 stars | 4 stars |
  | *Balans* | 4 stars | 5 stars |
  | *Co mi Panie dasz* | 5 stars | 4 stars |
  | Time per song, on average | 8 minutes | 11 minutes |
  | List price per song, on average | 2.69 USD | 3.48 USD |

  Medium was rated higher on two of the three songs, and it is faster and cheaper. The worker on the owner's Mac therefore uses Opus with medium effort.
- **Beats (2026-12-27):** the worker now finds beats and bars by the same rules as Wokal, the owner's singing app. Before, *Lego* had 19 extra beats, and its bars began in the wrong place for 20 seconds. On *Lego*, *Balans* and *Scarlett* the beats are now the same as Wokal's.
- **What is recorded:** tokens, time, list price, what the rules check found and the owner's verdict. The cheapest model he accepts becomes the default.
- **Where:** `trials/` in `curtain-studio-worker`. The songs, results and films stay out of git.

## Rules

- Codex's prototypes of 24 and 25 December are the starting point: twelve animations in full colour, and dedicated parts of 55 to 60 seconds for four songs. The owner named *Tunel*, the part for the Bajm song, as the standard for quality. He rejected soft shadows next to the lines, because they blur the picture.
- **Load:** the sum of all 1200 values of a picture, in which strands farther from the cable count for more. Above 68,000 the living-room board dims the picture, so every choreography stays below that (`docs/curtain-by-wire-pictures.md`).
- Large areas may flash at most three times a second, as in all shows.
- Recordings of songs stay on the owner's computers and in his Home Assistant.

## Slice 1 in detail: the wired curtain in Curtain Studio

### Setting it up

- *Add curtain* offers two ways: Bluetooth, as today, and *A light from ESPHome*. For ESPHome, the owner picks the curtain's light. Home Assistant already knows the board's address from its ESPHome entry, so nobody types it.
- An existing curtain can change its connection (*Reconfigure*). It keeps its identity, so its schedule, shows, visible area and delays stay. The living-room curtain moves over this way now, and the garage curtain later.
- Entry data gains two fields:
  - `connection`: `bluetooth` when missing, so old entries read as before
  - `light`, for ESPHome: the entity's registry id
- `address` still identifies the curtain everywhere. A new wired curtain uses the board's MAC address.
- A wired curtain has three settings:
  - the side of the first strand: left or right, seen from the front
  - the pairs of wires: 1 or 2
  - the LED boost

  The last two are needed to calculate the load of a picture and must match the board's file.
- Lights that belong to a wired curtain disappear from the list of lights for shows, so nothing drives the curtain twice.

### Sending pictures

- `wire.py` holds `WiredLink`. It offers the same members as `CurtainLink` where the engine and the entities use them: `available`, `connected`, `state`, `info`, `last_error`, `lock`, listeners, `start`, `stop`, `set_power`, `set_color`, `diagnostics`.
- It sends WLED's DRGB packet with timeout 255, so a still picture stays even while Home Assistant restarts, as on Bluetooth.
- It sends the last picture again once a second, because a lost packet would leave a wrong picture.
- Before the first picture, it switches the light on with the effect *Curtain Studio* at full brightness. If somebody chooses another effect or switches the light off, the running job ends, because the person's choice comes first.
- The board accepts pictures only while that effect runs. If it refuses a packet, the curtain becomes unavailable and the panel shows the reason.

### The engine

- A wired engine derives from `CurtainEngine`. It has no deltas, no clearing and no profiles. `estimate_upload` returns the time on the wire (41 to 58 ms with the living-room curtain's settings).
- **It sends at most 15 pictures a second.** Effects and scrolling text ask for the next picture without a pause and rely on Bluetooth being slow. Without a limit, they would run much too fast and keep Home Assistant's event loop busy.
- **Effects keep today's speed.** They move one step per picture, so they run at the pace Bluetooth reached (about 4 pictures a second), not at 15.
- Home Assistant draws the curtain's own movements (loop, slide, blink, breathe), because the board does not have them.
- Built-in scenes and microphone music belong to the Bluetooth controller, so the panel hides them for a wired curtain. A schedule or playlist step that uses one is skipped and reported.
- Brightness changes the picture that is sent. The Brightness test is not needed and counts as passed.

### Colour

- A frame may be a list of colour bytes, as today, or 1200 bytes of linear RGB. One table translates colour bytes.
- Red, green and blue of one LED add up to 170 for every hue, white and warm white. A fully lit curtain then stays at 68,000, the most the board shows without dimming.
- `view.to_curtain` places both kinds of frame on the curtain. When it shrinks an RGB picture, each new LED gets the average of the light that falls on it.
- The panel shows RGB pictures as they are.
- In this slice, sources still draw colour bytes. Slice 2 adds the first ones that draw RGB.

### Tests

A fake board (a light entity and a receiver of packets) stands in for the ESP32. The tests cover:

- setting up and reconfiguring
- both sides of the first strand, with the letter F
- the pace limit, with an effect that never waits
- a still picture sent again
- a light switched off or given another effect during a job
- a board that refuses packets
- movements and brightness
- a playlist with a built-in scene
- old entries without `connection`

## Slice 2 in detail: the cover's colours, soft changes and the beat light

The owner tried 2.16.0 on the living-room curtain on 2026-12-25 and asked for three things:

- colours inspired by the cover, in three strengths
- soft changes between songs and animations
- one white LED on the strong beat, so that he can compare light and sound

### Full colour

- `prelude_rgb.py` draws the twelve scenes at 15 pictures a second, with red, green and blue for each LED. It is a port of Codex's `prelude_rgb.mjs`, version of 2026-12-25, 21:43. The owner saw that version on the curtain and accepted its sharpness. Shapes stay sharp: no glow, no shifted copies of a line and no blending of consecutive pictures. Only the two scenes that need a trail keep a short, weak one: Cascade, and Saturn's satellite.
- A wired curtain gets these pictures. A Bluetooth curtain keeps the scenes of `prelude.py`. Both use the same action, and the engine chooses the right version.
- Home Assistant has no numpy. Drawing runs in an executor, so a slow computer does not block Home Assistant. If a picture takes too long to draw, the scene shows fewer pictures a second but moves at the same speed.

### Colours from the cover

- Music Assistant and Wokal share one setting in *Settings → Auto shows*: **Scene colours**.

| Choice | What comes from the cover |
|---|---|
| Colourful (default) | nothing; each scene has its own colours |
| Cover, light | the contrast and the highlights |
| Cover, medium | these two and the main movement |
| Cover, strong | all five colours, background included |

- A scene has five colours: two for the background and depth, one for contrast, one for the main movement and one for highlights. The strength decides which of them the cover replaces. Colours are replaced, not mixed, because mixing neon with a cover colour gives a colour that neither has.
- Shapes that cross must stay distinct. If two cover colours are so close that a test picture shows them as one, the second is made lighter or its hue is shifted a little.
- With Music Assistant, the cover arrives after the scene has started. The scene then changes to the cover's colours within a second. If the cover is missing or black and white, the scene keeps its own colours.
- For Wokal, the colours come from the small picture that Wokal already sends.
- On Bluetooth, each of the five colours is matched to the nearest of the 180 hues. Pale colours are matched to the two whites.

### Soft changes

- On a wired curtain, the last picture fades into the new one. `WiredLink` does this for every picture that follows, so still pictures, effects and scenes all fade the same way.

| Change | Length |
|---|---|
| to another song, or when a show or an animation starts | 1.2 s |
| from one look to the next within a show | 0.65 s, starting exactly when the new look is due |

- The owner chose the 0.65 s on 2026-12-25, after two full runs on the curtain. It replaces the 0.35 s this plan had before. If both looks are scenes, both keep moving during the change. Otherwise, the last picture of the old look fades out.
- Bluetooth has no fade, because an LED has only one brightness. Instead, the LEDs change in a scattered order over about 1.5 s, as the album's colours do today.
- Between two songs, the last scene keeps moving until the next one starts, for at most ten seconds. After that, its last picture stays, as today.
- Switching off, texts and pictures sent by hand take effect at once. The caller of the link passes the length of the fade, and these pass none.

### The beat light

- *Settings → Auto shows → Beat light* turns on one white LED in the top left corner of the visible area. It lights for two pictures (0.13 s) on the first beat of every bar and is otherwise dark. The setting is off by default. It can be changed during a show and takes effect at once. The stage of the panel shows what the curtain shows, so it has the same white dot.
- It works in every show that knows its beats, including in Wokal. The picture is sent early enough for the LED to light on the beat, using the same speaker and curtain delays as the show.
- On a wired curtain, `WiredLink` draws the LED over whatever is showing. On Bluetooth, only that one LED changes, and the change is sent only if there is time to switch it on and off again before the next picture.
