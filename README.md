# Curtain Studio for Hello Fairy

A standalone Home Assistant integration and page for the **Hello Fairy 20×20 LED curtain** (400 pixels, Bluetooth).
It gives you a light entity, 54 animated effects, a picture gallery, text, eight clock styles, Home Assistant
sensors as little screens, drawing, image/GIF upload, a library with playlists, and a weekly scheduler.
Everything runs locally in Home Assistant, with no cloud and no phone app.

![Effects](docs/effects-nature.gif)

Curtain Studio talks to the curtain itself, through Home Assistant's Bluetooth (a local adapter or an ESPHome Bluetooth proxy).
No other integration is needed.

### Which curtain is it?

The 2×2 m, 400-LED Bluetooth curtain sold by Action as *Zasłona świetlna / LED curtain light*, article **3217804**
(9 W, 2 × 2 m, 5 m cable, controlled by the Hello Fairy app and a remote).
Action has no English shop; the same article in a few countries:
[Poland](https://www.action.com/pl-pl/p/3217804/zaslona-swietlna/) ·
[Germany](https://www.action.com/de-de/p/3217804/led-lichterkettenvorhang/) ·
[Netherlands](https://www.action.com/nl-nl/p/3217804/led-gordijnverlichting/) ·
[France](https://www.action.com/fr-fr/p/3217804/eclairage-rideau-led/).
Other shops sell the same curtain under other names; if the Hello Fairy app shows it as a 20×20 curtain, it should work.

## What you get

- **A light entity.** On/off, colour, brightness, and every effect and built-in scene in its effect list. It works in dashboards, voice assistants and scenes.
- **Automatic discovery.** Home Assistant finds the curtain over Bluetooth and offers to set it up.
- **A sidebar page, "Curtain Studio".** A live preview of the curtain, with tabs for everything below. It works on a phone too.
- **54 effects,** each with its own settings: click an effect and its settings open right under it. The preview animates in the browser before anything is sent. [All of them are shown below.](#effects)
- **69 gallery pictures and small animations.** Christmas, hearts, weather, food, animals, icons, flags.
- **Text.** Static pages, scrolling text, or a short word the curtain scrolls by itself. Two fonts, Polish letters included.
- **Clocks.** Big, small, analog, binary, date, time + date, a countdown, and time with the weather. Seconds can run around the border.
- **Home.** Any Home Assistant entity as a small screen: a big value with an icon, a 24-hour graph from the history, or a state icon. Redraws when the entity changes; several screens take turns.
- **Live text.** Any template, for example the outdoor temperature or PV power, refreshed on an interval.
- **Draw.** Pen, line, rectangle, fill and picker tools, undo/redo, and several frames with onion skin. Live mode sends each stroke to the curtain.
- **Image / GIF.** Paste, drop or give a URL. You get fit, zoom, pan, rotate, mirror, saturation, black/white points and hue, with a live preview. Animated GIFs keep their frames.
- **The curtain's own 106 built-in scenes and its music mode,** one click each.
- **Library.** Save anything you made, mark favourites, rename, and edit again later.
- **Playlists.** Play library items one after another, each for its own time, in a loop or shuffled. Each step can have its own size, position and mirror. *Duplicate* copies a playlist.
- **Visible area and mirror** for a curtain that is partly hidden or seen through a window. See [A curtain in a window](#a-curtain-in-a-window).
- **Scheduler.** Weekly rules: days of the week, from/until a time or sunrise/sunset ± minutes, what to show, and the brightness.
  - The first matching rule wins. A fallback runs when nothing matches.
  - A timeline shows the week. Showing something by hand pauses the schedule until the next rule change, or until you press *Resume*.
- **Entities and services** for automations: show text, an effect, a clock, a Home screen or a library item from any automation, script or voice assistant.

## Requirements

- Home Assistant 2025.1 or newer. Tested on 2026.12.
- Bluetooth in Home Assistant: a local adapter or an ESPHome Bluetooth proxy near the curtain. The curtain can also be connected [by wire](#a-curtain-by-wire).
  - Pictures go out in 242-byte messages, so the link needs an MTU of at least 245. ESPHome proxies negotiate 512.
  - Curtain Studio checks this and tells you if the link is too small.
- A **Hello Fairy 20×20** curtain. Tested with firmware 4.7.2. Other sizes and string lights are not supported.
- The Hello Fairy phone app must not be connected at the same time: the curtain takes one connection.
- For Home graphs: the Recorder (on by default).

## Install

### HACS (custom repository)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/lucco669/ha-curtain-studio`, type **Integration**.
2. Find **Curtain Studio for Hello Fairy**, then **Download**.
3. Restart Home Assistant.

### Manual

Copy `custom_components/curtain_studio` into your `config/custom_components/` folder, then restart Home Assistant.

## Set up

1. Home Assistant usually discovers the curtain by itself: Settings → Devices & services shows it under *Discovered*.
   - Otherwise: **Add integration** → *Curtain Studio for Hello Fairy*, then pick the curtain from the list.
2. Open **Curtain Studio** in the sidebar (admins only), or use the new *Curtain Studio* light.

### Coming from Hello Fairy Bluetooth Lights?

Two integrations can't drive one curtain: each holds its own Bluetooth connection.
Disable or remove the curtain's entry in *Hello Fairy Bluetooth Lights* first. Curtain Studio refuses to start while that entry is active.

### A curtain by wire

An ESP32 can drive the curtain through the curtain's own two wires. It replaces Bluetooth, and the curtain's own controller only supplies the power. Pictures then arrive in 35 to 70 ms. See [firmware/esphome](firmware/esphome/README.md) for what you need and how to build it.

1. Set up the ESP32 in ESPHome and add it to Home Assistant. It appears there as a light with the effect *Curtain Studio*.
2. Connect the curtain in Curtain Studio:
   - **A new curtain:** **Add integration** → *Curtain Studio for Hello Fairy* → *Wired, through an ESPHome light*.
   - **A curtain you already have on Bluetooth:** *Settings → Devices & services → Curtain Studio* → ⋮ next to the curtain → **Reconfigure**. It keeps its schedule, shows, visible area and delays.
3. Pick the light and fill in the settings:
   - **First strand:** look at the curtain from the front and choose the side where its cable starts. If pictures appear mirrored, choose the other side.
   - **Wire pairs** and **LED boost:** use the values of `curtain_feeds` and `curtain_led_boost` from the ESP32's ESPHome configuration.

Good to know:
- **Effects:** they run as fast as on Bluetooth. The movements of a single picture (Loop left, Slide down and the others) are drawn by Home Assistant, and their speed can differ from Bluetooth.
- **Changes are soft.** When a song, show, effect or animation starts, the last picture fades into it in 1.2 s. Within a show, each look fades into the next in 0.65 s. The fade starts exactly on cue, and when one opening scene follows another, both keep moving. Pictures and texts you send appear at once, and switching off is also immediate.
- **Scenes in full colour:** the [opening scenes](#auto-shows-from-music-assistant) mix red, green and blue for each LED, 15 times a second. On Bluetooth, they use the curtain's fixed colours.
- **Choreographies from the board:** the board (ESP32) receives the pictures of a song's choreography about 20 seconds ahead and shows them by its own clock. This way, a busy network or Home Assistant can't delay them. You need firmware 2.29.0 or later; with older firmware, each picture is sent just when it is due. It is on by default. To turn it off for a curtain, use *Settings → Choreographies from the board* or the admin-only websocket command `curtain_studio/curtain_board/save` (`curtain`, `plays`: true or false).
- **Not available by wire:** the built-in scenes and microphone music need the Bluetooth controller. The page hides them for this curtain. Playlists, the schedule and shows skip them, and the message under the preview or the show's status says so.
- **Using the light yourself:** if you switch the ESP32's light off or give it another effect, Curtain Studio stops playing. It uses the light again when you start something.
- **After a power cut:** the ESP32 starts with its light off. Curtain Studio switches it on again and puts the last picture back. If an effect stopped, the schedule restarts it after about two minutes. An effect you started yourself has to be started again. If the ESP32 restarts twice within a minute, the light stays off, because the curtain may be drawing too much current. The page then shows the reason. Check the power supply and `curtain_max_current`, then start something again.
- **Restarting Home Assistant:** the curtain keeps its picture, but anything moving freezes until you start it again.
- **Going back to Bluetooth:** connect the curtain to its own controller and choose **Reconfigure** → *Go back to Bluetooth*. If you first added the curtain by wire, delete it and add it again on Bluetooth. Its settings are lost.

### Several curtains

Add each curtain as a separate entry. Each entry gets its own device, named after the curtain (for example *Hello Fairy-1A2B*). Rename the devices to something like *Home* and *Garage*, because the page shows these names.

- **The page** (*Curtain Studio* in the sidebar): pick a curtain above the preview. *All curtains* sends to every curtain. The preview still shows the curtain you picked before.
- **Library and playlists:** shared by all curtains.
- **Schedule:**
  - You can limit a rule to some curtains. If you pick none, the rule applies to every curtain.
  - Each curtain has its own *Schedule* switch.
  - Each curtain can have its own fallback. For example, the garage switches off while the house shows a clock.
- **Actions:** see [Automations](#automations).
- **Bluetooth:** each curtain needs a local adapter or an ESPHome Bluetooth proxy within range. A curtain in the garage usually needs its own proxy.

### A curtain in a window

Seen from outside, a curtain in a window is often only partly visible, and everything on it appears mirrored. To fix this, click *Set a visible area* under the preview (Home Assistant admins only). It opens the view for that curtain. Each curtain has its own view.

- **Visible area.** Drag across the grid to mark the part people can see. Everything the curtain shows is fitted to that part, and the rest stays dark.
- **Mirror left and right.** Pictures and text read correctly from outside. The curtain's built-in movements are mirrored too, so Loop left still scrolls left as seen from outside.
- **Upside down,** for a curtain hung the other way up.
- **Pictures in the area.** *Shrink to fit the area* scales 20×20 pictures down. Down to 10×10 it keeps single lit pixels and thin lines, but dark details inside a lit shape, such as a snowman's buttons, can disappear. *Keep one LED per pixel* cuts off the edges instead. Text is always drawn at the size of the area.

Good to know:

- The preview shows the curtain as seen from outside, with the hidden part dimmed. *Show from the room* flips it.
- In a playlist, a step's crop button sets the step's size (fit the area, one LED per pixel, or a size in LEDs), the position of its top-left corner and its mirror. Options set to *Curtain* use the curtain's settings.
- A drawing is not moved or scaled: it shows where you drew it, mirrored like everything else. The Draw tab dims the part outside the visible area.
- The curtain's built-in movements (Loop left, Slide down and the others) move the whole 20×20 picture, so a moving picture also passes through the hidden part.

### Switching off by itself

If nothing on a curtain has changed for 5 minutes, it switches itself off, for example when the music has ended but the last picture is still showing. You can choose another time for each curtain, or *never*, in *Settings → Switch off when nothing changes*.

These stay on:
- moving pictures
- the curtain's own scenes and microphone music
- a show while its song plays
- pictures with a set duration (from the schedule, a playlist or a command with `duration`)

If you pause a song and the curtain switches off, it lights up again when you play on. The curtain and the lamps that you switch off yourself during the pause come back on, too.

After Home Assistant restarts, a Bluetooth curtain keeps its picture until Curtain Studio shows something on it, because the curtain cannot say what it shows. A curtain by wire switches off as usual, because its board reports that the light is on.

The websocket command `curtain_studio/curtain_rest/save` (`curtain`, `minutes`: 0 to 1440, 0 means never) saves the time. Admins only.

## The page

![Curtain Studio page](docs/page.jpg)

| Tab | What it does |
| --- | --- |
| Music | Preview eight abstract openings and four other scenes at different tempos. Choose a Music Assistant playlist for the songs you play often, and let its songs get their own choreography. Inspect saved curtain cues, the analysis queue and the last 100 distinct songs opened in Wokal (artist, title and duration). |
| Effects | 54 animated effects with their settings and a live preview |
| Gallery | Pictures and small animations, by category, with search |
| Text | Static / scrolling / native text, colours, fonts |
| Image | Upload, paste or link a picture or GIF and adjust it |
| Draw | Pixel editor with frames; *Live* sends while you draw |
| Clock | Eight clock styles, seconds on the border, countdowns, weather; plus live templates |
| Home | Home Assistant entities as screens: value, graph or icon, with presets |
| Built-in | The curtain's 106 own scenes and the music mode |
| Room | Your room in 3D with its lights. Preview your songs with the light designed for them, try other ideas for lamps and LED strips, or see live what the curtain and the lamps show now |
| Library | Saved items, favourites, playlists |
| Schedule | Weekly rules, sunrise/sunset, fallback, timeline |
| Settings | Speed profile, real-speed preview, speed test, brightness test, auto shows from Music Assistant, sync with the music (speaker and light delays), colours from Wokal, automation examples |

**During a music show**, the stage shows what the curtain shows:
- Pictures and effects appear as the curtain received them, dimmed to its current brightness, so you can see pulses and fades.
- Previews from the tabs wait until the show ends.
- When the curtain shows a colour, that colour fills the stage. When the curtain is off, the stage is dark.
- A built-in scene or the microphone music mode shows a label instead, for example *Built-in scene 18 · Xmas · the curtain animates it itself*. The page does not imitate these animations.
- When the curtain moves a picture by itself (Loop left, Slide down and the other movements), the stage shows it moving too. This happens during a show and whenever else the stage shows the curtain, for example while a playlist plays. A label names the movement and the speed sent to the curtain, for example *Loop left, speed 100 · moved by the curtain*. The stage always moves the picture at the same pace, whatever the speed, so the real curtain may run faster or slower.

Under the stage, there is a chip for each light in the show. Each chip gives the light's name, colour and brightness, live from Home Assistant. When no show is running, the chips show the lights chosen for auto shows.

A card shows:
- the song and its current part (quiet, medium or loud)
- the beat source: exact MilkDrop beats, live beats, or beats estimated from the tempo
- when the next cue comes
- how many cues came late

The card's *Stop* button stops the show.

### Lighting modes

Under the stage (the picture of your curtain), choose how the lights follow the music. The mode is Normal until you change it.

| Mode | What it does |
| --- | --- |
| Calm | Stays in the background while people sit and talk. Pictures move slowly and softly, and nothing goes dark suddenly |
| Normal | Shows songs as they were designed. In the weaker parts of a song, the lamps go down: the curtain plays, and the strips show only the end of its picture |
| Party | The beat shows as brightness: in some parts on the curtain, in others on the lamps, and in the strongest part on both. The room is dark for more than half of a song. In the strong parts, such as the refrain, light spreads from the curtain through the room. The room can flash |

The mode applies to all curtains and lamps in the room. If you change it during a song, the lights switch over within about a second.

The sliders under the modes adjust the mode that is on. Each mode remembers its own values.

- **Curtain:** how bright the wired curtains are. At 100 %, they have the brightness that you set for each curtain.
- **LED strips** and **Lamps:** how bright these are. At 50 %, the brightness that you set for each of them in the tab **Room** applies. At 100 %, they give all their light. For an evening that is almost dark, turn them down to about 15 %.
- **Darkness** (Normal and Party): how dark the room is during a song.
  - **Party:** at 50 %, the light plays as designed. The further you go above 50 %, the more steady light disappears, until only short, strong flashes are left. At 100 %, the room is as dark as a club, and every song is equally dark. Below 50 %, dim light gets brighter.
  - **Normal:** the higher the value, the longer the strips and lamps stay dark during a song. If a song has its own design for Calm, Normal and Party, the slider sets the contrast instead: at 50 % the light plays as designed, above that dim light gets darker, and below it dim light gets brighter.
- **White** (Calm): how much white is mixed into the colours of the strips and lamps. At 0 %, the room stays in clear colours, however bright it is.

You can also use the entities *Lighting mode*, *Curtain brightness*, *LED strip brightness*, *Lamp brightness*, *Lighting darkness* and *White light*. The action `curtain_studio.set_lighting_mode` sets a mode together with these values, for example from a wall button. Its field `brightness` changes the curtains, strips and lamps together:

```yaml
action: curtain_studio.set_lighting_mode
data:
  mode: calm
  brightness: 15
```

Other lights in the room stay as they are. For a dark room, switch them off.

**Warning:** Party can flash up to 10 times a second for a moment. This can trigger seizures in people with photosensitive epilepsy. Curtain Studio asks you to confirm this once for your home, before Party is used for the first time. Think of guests who come later, too.

A curtain on Bluetooth shows the same pictures in all modes. The lamps of its room still follow the mode.

### Ambience: light without music

Ambience shows one mood across your curtain, strips and lamps, without music. Choose from Embers, Candles, Golden hour, Velvet, Lagoon, Meadow, City after rain, Northern lights, Shooting stars, Rainbow, Dusk or Dawn. The curtain takes part only if an ESP32 drives it by wire. Strips and lamps also work without a curtain.

Open the tab **Room** and choose a mood under **Ambience**. On the same card, you can set the brightness for all moods.

- **Music and the television come first.** The mood gives them the lights and comes back when they end.
- **Dusk is for falling asleep.** It is a half-hour sunset. At the end, the curtain, strips and lamps are off. If music interrupts it, it still ends at the same time.
- **Dawn is for waking up.** It goes from darkness to a bright morning in half an hour, then stays bright. To wake up with it, start it from an automation half an hour before you get up.
- **All moods except Dusk stay on** until you choose *Off*. The curtain then goes dark, and your lamps and strips go back to what they showed before.
- **To use a lamp as normal light,** switch it on. When you switch it off, it joins the mood again.

For a dashboard, an automation or a wall button, use the entities *Ambience* and *Ambience brightness*.

### Light with television

The curtain, strips and lamps can glow in the colours of the picture while you watch television. You need a projector, television or box with Android TV or Google TV. The curtain takes part if it is connected by wire. Strips and lamps also work without a curtain.

1. Open the tab **Room** and switch on **Light with television**.
2. On the projector, install *Universal Ambient Light* from Google Play.
3. In the app, choose *Hyperion* as the output. The app usually finds Curtain Studio by itself. If not, enter the address and port shown in the tab Room.
4. Start the light in the app and allow it to record the screen.

The lights follow the picture as soon as something is on.

To make each light match the part of the picture nearest to it, add the screen to your room file (`kind: "screen"`, see [docs/room-file.md](docs/room-file.md)). Without it, the strips and lamps show the colours of the whole picture.

- **Brightness:** the sliders below the switch set the curtain, the strips and the lamps. They apply only while you watch. If the picture looks pale, turn down the curtain and the lamps. At 0 %, the curtain stays off.
- **Music:** songs come first. The lights return to the picture about ten seconds after the music ends, or after a 15-second pause.
- **Which lamps:** if a lamp shines on the screen, clear its *Follows the television* box under *Connect your lamps* and save. The lamp still plays along with music.
- **Normal light:** a strip or lamp that is already on stays as it is. Switch it off, and it joins in.
- **Black picture:** apps with copy protection, such as Netflix, hide their picture from other apps. The lights go dark, and after a minute they return to what they were before.
- **White:** where the picture is mostly white, the lights turn soft white. Everywhere else they show clear colours. With some HDR videos, the lights stay white, because some devices don't share the video's colours with the app. If this happens, choose a lower quality in the video app, for example 1080p.

Only one device can send its picture. If you get another projector, the tab Room asks whether to use it.

If the app also controls the same strips and lamps directly, they flicker. Remove its other outputs and keep only *Hyperion*.

For a button on the wall, use the entity *Light with television*.

### New Year countdown

A curtain connected by wire can count down to midnight on December 31. The countdown appears over whatever the curtain shows. Music, television and lamps continue below it, with the lamps dimmed.

1. On a dashboard, add the card *Curtain Studio: New Year countdown* (`type: custom:curtain-studio-countdown`).
2. Match its clock to your TV. When the TV's clock reaches a whole minute, tap *The TV shows a whole minute: now!*. The other four buttons move the clock by 1 or 0.2 seconds.
3. Switch the countdown on and off with the button at the top or the entity *New Year countdown*. It can also appear for 20 seconds every half hour.

Around midnight:

| Time | What happens |
|---|---|
| **23:55** | The countdown switches itself on. You can turn this off in the card. |
| **23:58** | The show uses all lamps in the room, which pulse every second. The other lights you have named go out. |
| **Last ten seconds** | Everything is dark except the number on the curtain. |
| **Midnight** | Everything flashes at once for a minute. Fireworks follow until 00:05, then every light returns to its earlier state. |

**A light that you switch on during the show stays on.**

You can also have other Home Assistant lights dimmed during the countdown and switched off for the show. Name them in the card's settings:

```yaml
type: custom:curtain-studio-countdown
lights:
  - light.kitchen
  - light.hall
```

**Warning:** the flashing lights in the first minute after midnight can trigger seizures in people with photosensitive epilepsy. If you have confirmed the warning of the *Party* mode, they flash up to 10 times a second. If you haven't, they flash fewer than 3 times a second.

**Ticking.** In the card, choose a Music Assistant speaker and switch *Ticking* on. The sound plays all day at volume 0, so the speaker is ready when the countdown starts and the volume goes up. Ticking stops at midnight.

- **Music:** a speaker can't tick and play music at the same time. Music on other speakers is fine.
- **Timing:** if the ticks don't match the seconds, adjust them with the two buttons.

The evening and the last minute each have their own sound and volume. To use your own sounds, upload these files to *My media*:

- `curtain-studio-evening.wav` (until 23:59)
- `curtain-studio-last.wav` (last minute)

Each file needs 44,100 samples a second, 16 bits, a length in whole seconds and a tick at the start of each second.

**A second curtain on Bluetooth.** The card has a checkbox for each of your Bluetooth curtains. A selected curtain shows the countdown all the time, without lamps or sound. From midnight, it shows fireworks for 12 hours. The pictures move less there, because Bluetooth is slower.

**Tests.** Five buttons each play part of the show:

- 20 seconds of the countdown
- the last minute
- the last ten seconds
- midnight
- the fireworks

Each test starts at once. With ticking on, the countdown begins nine seconds before the part you chose, so the sound is in time when that part comes. The fireworks have no ticking.

### Normal light

You can use the strips and lamps as normal light at any time, even in the middle of a song:

- **To use a lamp or strip as normal light,** switch it on in Home Assistant. It leaves the show and stays normal light, also during the next songs and films, until you switch it off. Then it rejoins the show at once.
- **To keep a lamp or strip dark for the rest of a song,** switch it off while it is in the show. It rejoins with the next song.
- **To have only normal light,** switch off *Light with music* and *Light with television* in Home Assistant. Songs get no lights until you switch *Light with music* on again.

If you set up a button for normal light, have it call *Use lamps as normal light* (`curtain_studio.release_lamps`) right before it switches the lamps on. Without this, a strip that was already on before the song may stay in the show. For the way back, call *Return lamps to the show* (`curtain_studio.rejoin_lamps`): the lamps pass from white straight into the show, without going dark first. For a strip, switch off its light right after this call.

To see which lamps are in the show right now, check the `playing` attribute of *Light with music*.

### The room in 3D

The tab **Room** shows a room with its curtain, LED strips and lamps, and the light they cast on walls and furniture. You see an invented room until an administrator opens and saves your own room file under *Files*.

- **Preview** plays one of your songs that has a choreography. The song is silent unless you open its recording under *Files*. The room's normal lights are on until the song starts. If the song has several choreographies, choose one beside its name. The other lights play the light that was made for that choreography. For a song's own choreography, it is called *Designed for this song*. Below the picture, switch between calm, normal and party. You can also try one of these ideas instead:
  - the curtain's picture flowing out over the lights (the first choice if the choreography has no light for the room)
  - a rhythm that moves round the room
  - quiet colours
  - the beat
  - a wave that starts at the curtain
- **Live** shows what the curtain shows now, and the lamps as Home Assistant reports them. Choose each lamp's entity in the list of lights. A lamp without an entity plays the idea you chose, so you can try a lamp before you buy it.
- **Walking**: click where you want to stand.
  - **Mouse**: drag to look around.
  - **Touchpad**: slide two fingers to walk forward or back, or to turn left or right. Pinch to zoom.
  - **Buttons on the picture**: walk, turn or change your height.
  - **Keyboard**: the up and down arrows walk, and the left and right ones turn. A and D step sideways. E moves you up and Q down.
  - **Plan in the corner**: shows where you are. Click a place on it to go there.
- **List of lights**: switch each light on or off, move it, turn it or change its brightness. An administrator's changes are saved. Other people's last until they leave the page.

**Light test**, at the top of the tab, shows whether every light works and keeps time with the music:

1. If you have more than one speaker, choose one. Press *Start the test*, and Curtain Studio plays a short piano piece on it.
2. First, all lights go off. Then they take turns while the rest of the room stays dark. Each one shows red, green, blue, white, a slow wave and four fast flashes. The page names the current light.
3. Then all lights play in time with the piece. The curtain shows the notes like piano keys, and the ceiling lamps flash with the drum.

The test repeats until you press *Stop the test*. Every light then goes back to what it was before. The test looks the same in every mode and at every brightness. A lamp that Home Assistant switches shows only every other fast flash, because it can't keep up.

You need a curtain connected by wire and a Music Assistant player with auto shows. Because of the flashes, confirm the warning for Party first.

**Connect your lamps**, below the room, makes your real lamps play along with the music. An administrator chooses how each lamp or strip is connected:

- *Light in Home Assistant*: works with any light that can be dimmed.
- *LED strip on WLED*: enter the address of the strip's controller and check the pixel count. It is filled in from the strip's length, at 70 pixels per metre. If several strips share a controller, also enter the first pixel of each, counted from 0. [This guide](docs/wled-strips.md) shows how to set up the strip on WLED, or on an ESP32 that already runs ESPHome.

Then press **Save lamps**. The list also shows what each lamp is doing now.

If some of your lamps are on a Hue bridge, *Hue bridge* appears below the list. Press the large round button on the bridge and click *Connect* within 30 seconds. From then on, these lamps react to the music faster and all at the same moment.

Names, places and brightness come from the room, so the real lamps match the preview. If you move a lamp or change its brightness in the room, save the lamps again.

The preview itself does not send anything to your lamps. To describe your own room, with 3D models of your furniture if you have them, see [docs/room-file.md](docs/room-file.md).

The bar at the bottom always shows what is ready to send. Choose a duration ("until stopped", 5 min, 1 h…),
then **Save** it to the library or **Show** it on the curtain.

## Effects

Every effect, with every setting. *Italics* are the defaults. Palettes: rainbow, christmas, classic, golden, warm, cool, aurora,
party, ice, fire, polska, love; colours: white, red, orange, amber, gold, yellow, lime, green, mint, cyan, sky, blue,
indigo, purple, violet, magenta, pink, rose. The animations below are rendered by the integration's own code.

### Nature

Fire, northern lights, a whole day in the sky, sea, storm, snow and fireflies.

![Nature](docs/effects-nature.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Fire** `fire` | Flickering flames rising from the bottom. | Colours: fire / blue / green / purple / rainbow (*fire*)<br>Flame height 1–3 (*2*) |
| **Aurora** `aurora` | Northern lights: soft bands of green, cyan and violet drifting across the sky. | Colours: aurora / cool / warm / rainbow (*aurora*)<br>Stars on/off (*on*) |
| **Aurora over the forest** `aurora_forest` | Northern-light curtains of rays ripple above snowy pines under the stars. | Colours: aurora / cool / warm / rainbow (*aurora*)<br>Trees on/off (*on*) |
| **Sunrise** `sunrise` | Night fades into dawn and the sun climbs over the hills – or sets again. | Show: sunrise / sunset / day_cycle (*sunrise*)<br>Pace 1–5 (*2*) |
| **Ocean waves** `ocean` | Rolling sea with white crests under a sky – or a sunset. | Sky: sunset / night / off (*sunset*)<br>Waves 1–3 (*2*) |
| **Rain storm** `storm` | Slanted rain with the odd lightning bolt. | Rain 1–5 (*3*)<br>Lightning on/off (*on*) |
| **Snowfall** `snowfall` | Snowflakes drift down and pile up; when the drift gets deep it melts and starts again. | Snow 1–5 (*3*)<br>Snow colour: any colour (*white*)<br>Sky: off / blue / indigo (*off*) |
| **Fireflies** `fireflies` | Fireflies drift over the grass on a summer night, blinking on and off. | Fireflies 3–12 (*7*)<br>Glow: any colour (*lime*)<br>Grass on/off (*on*) |

### Space

Galaxies, a night sky with shooting stars, warp speed, planets and a rotating cube.

![Space](docs/effects-space.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Spiral galaxy** `galaxy` | A two-armed galaxy slowly turning around its bright core. | Colours: any palette or colour (*cool*) |
| **Starry night** `starry_night` | A calm night sky: stars twinkle one by one, now and then a shooting star, and the moon. | Stars: any palette or colour (*ice*)<br>How many 1–5 (*3*)<br>Shooting stars 0–5 (*3*)<br>Moon on/off (*on*) |
| **Meteor shower** `meteors` | Shooting stars streak diagonally across a starry sky. | Colours: any palette or colour (*ice*)<br>Meteors 1–6 (*3*)<br>Stars on/off (*on*) |
| **Warp stars** `warp` | Flying through space – stars stream out from the centre. | Colours: any palette or colour (*ice*)<br>Stars 1–5 (*3*) |
| **Solar system** `orbits` | Planets circling the sun on their own orbits. | Show orbits on/off (*off*) |
| **Spinning cube** `cube` | A glowing 3D wireframe cube tumbling in space. | Colours: any palette or colour (*cool*)<br>Size 1–3 (*2*) |
| **Radar** `radar` | A sweeping radar beam with blips. | Colour: any colour (*green*) |
| **DNA helix** `helix` | A double helix twisting upward, with rungs between the strands. | Colours: classic / rainbow / ice (*classic*) |

### Games

Little games that play themselves: a chomper chase, falling blocks, snake, table tennis, Game of Life.

![Games](docs/effects-games.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Chomper chase** `chase` | A hungry chomper eats its way through three rows of dots, with little bugs on its tail. | Chomper: any colour (*yellow*)<br>Bugs 0–3 (*2*)<br>Dots: any colour (*white*) |
| **Falling blocks** `blocks` | Blocks fall, slide into place and full rows flash away – the curtain plays by itself. | Colours: classic / rainbow / ice / fire (*classic*)<br>Block size 1–2 (*2*) |
| **Snake** `snake` | A snake hunts apples and grows longer – it steers itself and starts over when stuck. | Snake: any palette or colour (*green*)<br>Apple: any colour (*red*)<br>Cell size 1–2 (*2*) |
| **Table tennis** `pong` | Two paddles rally a ball across the net and keep score. | Left player: any colour (*cyan*)<br>Right player: any colour (*pink*) |
| **Game of Life** `life` | Conway's cellular automaton; colour shows how old each cell is. Restarts when it settles. | Colours: cool / warm / rainbow / aurora (*cool*) |
| **Bouncing balls** `bounce` | Little balls bounce around and leave a short trail. | Colours: any palette or colour (*party*)<br>Balls 1–8 (*4*)<br>Trails on/off (*on*) |
| **Equalizer** `equalizer` | Dancing music bars, green to red. | Colours: classic / rainbow / ice (*classic*) |
| **Code rain** `matrix` | Falling streams of code with bright heads. | Colour: any colour (*green*)<br>Streams 1–5 (*3*) |

### Christmas

A tree, baubles, an Advent wreath, icicle lights and Santa's sleigh in classic colours, plus two in warm orange
only: a glowing paper star and an old town of gabled houses like Gdańsk or Amsterdam. Any effect with a palette
can go warm too: pick *golden* (last tile).

![Christmas](docs/effects-christmas.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Christmas tree** `xmas_tree` | A tree with twinkling baubles and a shining star on top, snow falling around it. | Lights: any palette or colour (*classic*)<br>Twinkle 1–3 (*2*)<br>Snow on/off (*on*) |
| **Swinging baubles** `baubles` | Shiny baubles hanging on golden threads, swinging gently. | Baubles: any palette or colour (*classic*)<br>Baubles 2–4 (*3*)<br>Swing 1–3 (*2*) |
| **Advent wreath** `advent` | A green wreath with four candles – one more is lit each Sunday of Advent. | Lit: auto / 1 / 2 / 3 / 4 (*auto*: counts the Sundays of Advent so far)<br>Candles: purple / red / white / gold (*purple*)<br>Berries on/off (*on*) |
| **Icicle lights** `icicles` | Strings of icicle lights hanging from the top, with drops of light running down them. | Colours: any palette or colour (*ice*)<br>Drops 1–5 (*3*) |
| **Santa's sleigh** `sleigh` | Santa and his reindeer fly across the starry sky, leaving a trail of golden sparkles. | Moon on/off (*on*)<br>Sparkle trail on/off (*on*) |
| **Glowing star** `warm_star` | A big paper star glowing in warm orange, its light pulsing out to the tips. | Colours: any palette or colour (*golden*)<br>Sparkle 0–4 (*2*) |
| **Old town** `old_town` | Narrow gabled town houses in warm orange, like Gdańsk or Amsterdam: windows light up and go dark while snow drifts down. | Window life 1–3 (*2*)<br>Snow on/off (*on*) |

### Cosy & festive

Christmas lights, candles, fireworks and hearts.

![Cosy & festive](docs/effects-cosy.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Christmas lights** `xmas_lights` | Strings of bulbs draped across the curtain – chasing, running or twinkling. | Colours: any palette or colour (*christmas*)<br>Pattern: chase / running / alternate / twinkle (*chase*)<br>Strings 2–4 (*3*) |
| **Candlelight** `candles` | Candles with softly flickering, swaying flames. | Candles 1–3 (*1*)<br>Wax: any colour (*white*)<br>Flicker 1–3 (*2*) |
| **Twinkle** `twinkle` | Lights sparkle on and off at random, like fairy lights. | Colours: any palette or colour (*christmas*)<br>How many 1–6 (*3*)<br>Background: off / red / green / blue / purple / white (*off*) |
| **Fireworks** `fireworks` | Rockets climb and burst into colourful sparks. | Colours: any palette or colour (*rainbow*)<br>Rockets at once 1–4 (*2*) |
| **New Year** `new_year` | A silent three-minute film that loops. A sparkler writes the year, which crumbles into snow over a small town. Then come fireworks, a toast, wishes in Polish and the first sunrise. In December it shows the next year. Made for a curtain connected by wire, in full colour; Bluetooth shows only rough outlines. | none |
| **Floating hearts** `hearts` | Little hearts float up the curtain. | Colours: any palette or colour (*warm*)<br>Hearts 1–5 (*3*) |
| **Raining hearts** `heart_rain` | Hearts big and small drift down the curtain. | Colours: any palette or colour (*love*)<br>Hearts 2–9 (*5*) |
| **Heartbeat monitor** `heartbeat` | A hospital-monitor line drawing heartbeats across the curtain. | Colour: any colour (*lime*)<br>Beating heart on/off (*on*) |
| **Aquarium** `aquarium` | Little fish swim past swaying seaweed while bubbles rise. | Fish 1–5 (*3*)<br>Water: off / blue / indigo (*off*) |

### Patterns & flags

Colour patterns, a loading spinner and waving flags (all flags are below).

![Patterns & flags](docs/effects-patterns.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Plasma** `plasma` | Slowly flowing waves of colour over the whole curtain. | Colours: rainbow / warm / cool / aurora / party (*rainbow*)<br>Wave size 1–4 (*2*)<br>Flow speed 1–5 (*2*) |
| **Lava lamp** `lava` | Blobs of colour slowly merge and split. | Colours: warm / cool / party / aurora (*warm*)<br>Blobs 2–6 (*4*) |
| **Kaleidoscope** `kaleidoscope` | Mirror-symmetric patterns that keep folding into new shapes. | Colours: any palette or colour (*party*)<br>Pieces 3–8 (*5*) |
| **Ripples** `ripple` | Rings spread out like drops falling into water. | Colours: any palette or colour (*cool*)<br>Drops 1–4 (*2*) |
| **Rainbow** `rainbow` | A rainbow that keeps shifting – every LED changes, so it updates about once a second. | Shape: diagonal / horizontal / vertical / circle / spiral (*diagonal*)<br>Flow speed 1–5 (*2*) |
| **Loading ring** `loading` | A spinner: a glowing tail chases round a ring – or eight dots take turns. | Colours: any palette or colour (*cool*)<br>Style: ring / double / dots (*ring*)<br>Size 3–9 (*7*)<br>Tail 2–20 (*8*)<br>Show track on/off (*off*) |
| **Waving flag** `flag` | A flag rippling in the wind. The EU flag's ring of stars slowly turns. | Flag: 11 flags (*eu*)<br>Wind 0–3 (*2*) |

### Smooth

These are moved by the curtain's own scrolling, so they glide instead of stepping.

![Smooth](docs/effects-smooth.gif)

| Effect | What it shows | Settings |
| --- | --- | --- |
| **Gentle snow** `snow_drift` | Snowflakes glide down smoothly – the curtain moves them itself. Moved by the curtain itself, so it runs smoothly. | Colour: any palette or colour (*white*)<br>Snow 1–6 (*3*)<br>Curtain speed 0–100 (*40*) |
| **Gentle rain** `rain_drift` | Streaks of rain falling smoothly. Moved by the curtain itself, so it runs smoothly. | Colour: any palette or colour (*ice*)<br>Rain 1–6 (*3*)<br>Curtain speed 0–100 (*40*) |
| **Passing stars** `star_drift` | A starry sky sliding slowly sideways. Moved by the curtain itself, so it runs smoothly. | Colours: any palette or colour (*ice*)<br>Stars 1–6 (*3*)<br>Curtain speed 0–100 (*40*) |
| **Rainbow river** `rainbow_scroll` | Rainbow stripes flowing smoothly. Moved by the curtain itself, so it runs smoothly. | Direction: left / right / up / down (*left*)<br>Curtain speed 0–100 (*40*) |
| **Bubbles** `bubbles` | Bubbles rising smoothly. Moved by the curtain itself, so it runs smoothly. | Colours: any palette or colour (*cool*)<br>Bubbles 2–7 (*4*)<br>Curtain speed 0–100 (*40*) |
| **Party blink** `confetti` | Colourful confetti blinking – the curtain does the blinking. Moved by the curtain itself, so it runs smoothly. | Colours: any palette or colour (*party*)<br>Confetti 1–6 (*3*)<br>Curtain speed 0–100 (*40*) |
| **Breathing glow** `glow` | The whole curtain in one colour (or a gradient), gently breathing. Moved by the curtain itself, so it runs smoothly. | Colours: any palette or colour (*warm*)<br>Pattern: solid / gradient / stripes / dots (*gradient*)<br>Curtain speed 0–100 (*40*) |

### All flags

EU (with rotating stars), Poland, Ukraine, Germany, France, Italy, Sweden, Norway, UK, USA and a rainbow flag, all waving.

![Flags](docs/effects-flags.gif)

### The same effects, other settings

![Settings variants](docs/effects-options.gif)

## Clocks

![Clocks](docs/clocks.gif)

| Style | What it shows |
| --- | --- |
| Big | Hours above minutes, large digits |
| Small | HH:MM on one line |
| Analog | A clock face with hour, minute (and seconds) hands |
| Binary | Hours, minutes and seconds as columns of bits |
| Date | Weekday, day and month (English or Polish) |
| Time + date | HH:MM, weekday and DD.MM |
| Countdown | Days, hours:minutes or minutes:seconds to a date or time, with a short label |
| Weather | HH:MM with the weather icon and the temperature from a weather or temperature entity |

- **Seconds:** off, a dot running around the border, or the border filling up over the minute.
- **Colours:** hours, minutes, an accent colour and the background.
- **Countdown targets:** `2026-12-24`, `2026-12-24 18:00`, `24.12`, `12-24` (every year) or `18:30` (every day).
- Only the LEDs that change are sent. Without seconds the clock sends once a minute.

## Home

Turn any Home Assistant entity into a little screen. The picker searches all your entities, and *Quick start* presets
find the usual ones for you: outdoor temperature, PV power now, energy today, indoor climate, doors and windows.

![Home screens](docs/home-screens.png)

- **Value:** a big number with an icon, the label and unit. Watts become kW, decimals are chosen for you. An optional level bar along the bottom.
- **Graph:** the last hours from the Recorder as a small area chart, with the current value on top.
- **Icon:** a large icon for the state: weather, battery level, door/window open or shut, motion and presence, smoke, leaks, lights.
- **Colours:** automatic (picked from the kind of sensor), fixed, by temperature (blue → green → red), humidity, CO₂, battery, or a min–max scale.
- Several screens take turns. A screen redraws as soon as its entity changes, and only the changed LEDs are sent.
- Weather and climate entities work too (temperature, condition, current/target temperature, heating or cooling).

![Home rotation](docs/home-rotation.gif)

## Gallery

All 69 pictures and small animations:

![Gallery](docs/gallery-all.gif)

## Automations

Every action takes an optional `curtain` field. It accepts:
- a curtain device
- its Bluetooth address
- any of its entities
- a list of these
- `all`

Without `curtain`, the action goes to every curtain. The exception is `speed_test`: if you have several curtains, name one, or it refuses with "Pick one curtain".

```yaml
# Only the garage
action: curtain_studio.show_effect
data:
  curtain: light.garage_curtain
  effect: fire
```

```yaml
# Show a library item (or a playlist) for an hour
action: curtain_studio.play
data:
  item: "Evening aurora"
  duration: 3600
```

```yaml
# An effect with settings
action: curtain_studio.show_effect
data:
  effect: flag
  params: { flag: eu, wave: 2 }
  duration: 600
```

```yaml
# A slow sunset
action: curtain_studio.show_effect
data:
  effect: sunrise
  params: { mode: sunset, pace: 1 }
```

```yaml
# Text with a colour
action: curtain_studio.show_text
data:
  text: "Dinner! 🍝"
  mode: scroll
  color: orange
```

```yaml
# Analog clock with a seconds dot on the border
action: curtain_studio.show_clock
data:
  style: analog
  seconds: dot
```

```yaml
# Countdown to Christmas Eve
action: curtain_studio.show_clock
data:
  style: countdown
  target: "12-24"
  label: XMAS
```

```yaml
# Time and weather
action: curtain_studio.show_clock
data:
  style: weather
  weather_entity: weather.home
```

```yaml
# PV power and the outdoor temperature, 10 s each
action: curtain_studio.show_home
data:
  entity:
    - sensor.pv_power
    - sensor.outdoor_temperature
  style: value
  seconds: 10
```

```yaml
# Outdoor temperature over the last 24 hours
action: curtain_studio.show_home
data:
  entity: sensor.outdoor_temperature
  style: graph
  color: temperature
  hours: 24
```

```yaml
# Live value, refreshed every minute
action: curtain_studio.show_live
data:
  template: "{{ states('sensor.outdoor_temperature') | round(0) }}°"
  interval: 60
```

Other services:
- `show_picture`, `show_image` (URL or file path), `show_pixels`
- `scene` (built-in 1–106), `music`
- `stop`, `resume_schedule`, `settings`, `speed_test`
- `color_test` shows what a curtain does with the colour values 181 to 253. Album colours use 253 as warm white.
- `play_show`, `stop_show`: see [Music shows](#music-shows)
- `set_lighting_mode`: see [Lighting modes](#lighting-modes)

The full field list is in *Developer tools → Actions*. For several Home screens with different styles,
build them in the Home tab and save them to the library, then `play` the library item.

Entities (one device per curtain):
- *Curtain Studio* light: on/off, colour, brightness, effects and (on Bluetooth) built-in scenes
- *Schedule* switch: whether this curtain follows the schedule
- *Now showing* and *Status* sensors. During a show, the attributes of *Now showing* say what kind it is (`kind`, for example `own` for a choreography made for the song and `default` for one of the default choreographies), which default choreography it is (`choreography`), the song (`title`, `artist`), and whether the light of the lamps was designed for the song (`room_light`).
- *Brightness* number
- *Message* text, *Text mode* and *Text colour* selects. Typing into *Message* shows it.
- *Stop* and *Show clock* buttons
- *Speed profile* select (Bluetooth only)

## Music shows

A music show is a timeline for one song. At set moments (cues), each curtain and each Home Assistant light changes to a new look, and accents flash or pulse on the beat. The show follows the position the media player reports, so it stays in time when you pause or skip within the song.

Shows come from three places today:
- **Auto shows** draft a show for each song that plays through Music Assistant (below).
- **Your own shows**, saved with the websocket command `curtain_studio/shows/save`. The format is described in `custom_components/curtain_studio/showmodel.py`. The *Shows* tab for building them comes in a later release.
- **Colours from Wokal**: a singing app sends the background it shows on a projector (below).

Instead of exact times, a show can have a **plan**. A plan lists scenes, which set each lane's look, accents and brightness until the next scene, and moments: a flash, a strobe or a blackout. Each scene and moment is tied to a section, bar, beat, lyric line, word, hit or time in seconds.

When you save a show with a plan through `curtain_studio/shows/save`, Curtain Studio compiles the plan into cues, accents and brightness changes. The compiler:

- moves a time given in seconds onto the nearest downbeat, when one is within half a beat
- changes looks using the transition each scene names: a plain cut, a glide (falling brightness eases down over two bars, at most 4 s; rising brightness jumps), a fade through dark, or a slide that moves a new still picture in
- keeps every fixture within its command budget and the cap of 3 flashes a second (see *Limits per light* and *Flashing* below)
- lists every change it made, in the `report` of the reply

The websocket command `curtain_studio/shows/compile` returns the same result without saving the show. The rules are in `custom_components/curtain_studio/plan.py`.

Lyric lines, words and hits need the song's analysis from a separate analysis program (the worker), which comes in a later release. Until then, the compiler leaves out the scenes and moments tied to them and says so in the report.

```yaml
# Start the song through Music Assistant and play its show
action: curtain_studio.play_show
data:
  show: "Last Christmas"
  media_player: media_player.kitchen
```

```yaml
# The song already plays: follow it, only in the garage
action: curtain_studio.play_show
data:
  show: "Last Christmas"
  media_player: media_player.garage
  fixtures: [light.garage_curtain]
  start: follow
```

```yaml
# Stop it; the lights go back to how they were before the show
action: curtain_studio.stop_show
data:
  media_player: media_player.kitchen
```

`play_show` takes:

| Field | What it does |
|---|---|
| `show` | The show's name or id. |
| `media_player` | The player the show follows. |
| `fixtures` (optional) | Limits the show to these curtains and lights. Name a curtain by its device, its Bluetooth address or any of its entities, such as `light.garage_curtain`. |
| `start` | `auto` (default): follows the song if the player already plays it, otherwise starts it.<br>`play`: always starts it through `music_assistant.play_media`.<br>`follow`: only follows. |

With `start: play`, the show waits up to 30 s for the player to report the song. If the player does not report it, the show stops and restores the lights.

`play_show` can return a response. It lists the fixtures the show uses, the fixtures it could not find, and the budget checker's warnings: cues that cannot be ready in time, and accents dropped by a light's budget or by the flash cap (both below).

`stop_show` stops the show that follows `media_player`, or the show named in `show`. With neither, it stops every show. A show also ends by itself when the song ends, another song starts or the player stops.

How a show behaves:
- **One show per player and per fixture.** Starting a show stops any other show on the same player or with the same curtain or light.
- **Curtains.** For each curtain, the whole show counts as one job, like anything you start on the page or from an automation. A manual action or another show can take over the curtain, and the rest of the show carries on. The schedule does not interrupt a show. If its rule changes during the show, the new rule applies within 15 s after the show ends. Otherwise each curtain keeps its last look; `resume_schedule` brings the schedule back at once.
- **Pictures are sent early.** On the *fast* profile, a full picture takes about 1–1.3 s to send over Bluetooth. The show estimates each upload from the curtain's past uploads and the number of changed pixels, then starts it early enough to land on time. If a picture cannot be ready in time, it arrives late. The show reports how late and why, for example "needs 1.5 s, the gap is 0.5 s".
- **Lights.** Before it starts, the show saves the lights' state as a temporary scene (`scene.create`). It restores that scene when the show ends or stops. Shows with lights therefore need the scene integration, which is part of `default_config`. If Home Assistant restarts during a show, the scene is lost and the lights stay as the show left them.
- **Limits per light.** Each light takes at most 4 commands a second unless you change its budget. An accent uses 2 commands. Accents that do not fit are dropped. Cues always play, though one may come a little late. A light marked *switched by a relay* gets cues but no accents or fades, to spare the relay.
- **Flashing.** Each fixture flashes at most 3 times a second, because faster flashing can trigger seizures (WCAG 2.3.1). You can raise this cap per fixture with `strobe_max_hz`, but only together with `strobe_warning_accepted: true` in the same fixture settings (see offsets below). The cap counts each fixture separately. Two lights in one room that flash on alternate beats add up.
- **Brightness.** A light dims with `light.turn_on` and a transition. A curtain can dim a picture between uploads only after it passes the *Brightness test* (below). Until then, its brightness changes only when a new picture or look goes up. Built-in scenes, music mode and colours change brightness with their own command, which works without the Brightness test.

Open *Settings → Lights and speakers in shows* to set these values for each light and each media player:

| Setting | For | What it does | Websocket key |
|---|---|---|---|
| **Commands/s** | Light | The most commands a second the light gets (its budget). | `budget` |
| **Reacts after** | Light | How long the light takes to react. Its commands are sent that much earlier. | `offset_ms` under `fixtures` |
| **Switched by a relay** | Light | Shows only switch it on and off: no accents or fades, to spare the relay. | `relay` |
| **Speaker delay** | Media player | How much later the speaker plays than the player reports. AirPlay, for example, buffers about 2 s. The show runs that much later, so the lights change when you hear the moment. | `offset_ms` under `players` |
| **Speaker delay for the Spotify app** | Media player | The speaker delay for songs you play from the Spotify app through Spotify Connect. You hear these songs later. If you leave this empty and have a listener, Curtain Studio uses the delay it measured, or 1.93 s until it has measured one. Without a listener, it uses the normal speaker delay. | `live_delay_ms` under `players` |

**Flash test.** *Flash test* flashes the chosen light as fast as show accents would, within its budget and its flash cap. It then puts the light back as it was. If the light misses flashes or lags, lower its budget.

**Websocket.** The command `curtain_studio/shows/settings/save` sets the same values. It also sets each fixture's flash cap (`strobe_max_hz`, see *Flashing* above), and a curtain's reaction offset and packet budget, which the page does not show. Name a fixture by the light's entity id or by the curtain's Bluetooth address.
- `players: {media_player.kitchen: {offset_ms: 1800, live_delay_ms: 2700}}`
- `fixtures: {light.cabinet: {offset_ms: 120, budget: 4, relay: false, strobe_max_hz: 3}}`

**Brightness test.** *Settings → Brightness test* checks whether a curtain can change the brightness of the picture it shows after one brightness packet, without the picture being sent again.
1. Put a picture on the curtain.
2. Press *Send brightness packet*.
3. Say whether the curtain changed.

The answer is saved for each curtain. In shows, a curtain that passes can dim pictures between uploads.

### Auto shows from Music Assistant

To turn them on, open *Settings → Auto shows*, pick the speaker, then choose the curtains and lights the shows use.

**Speakers in a group.** Pick the speaker itself, not the group, because the delay and the listener are set for the speaker. If auto shows are on for both, only one of them runs the lights while they play the same music: the one with a listener, or else the speaker. Under *Auto shows*, the other one then shows, for example, *Kitchen runs these lights. Both play the same music.*

For immediate motion, open *Song without a show → Scenes*. **Auto** uses the artist and title to choose from **Tunnel**, **Drift**, **Vortex**, **Resonance**, **Offset**, **Spectrum**, **Kaleidoscope** and **Cascade**. Press **Save**. Saved shows still take priority.

An opening scene starts as soon as the player reports the song and its position, without waiting for a cover or analysis. On Bluetooth, LEDs cannot fade, so a new scene replaces the old one LED by LED in a scattered order. This takes about 1.5 s with the *Max* speed profile and longer with the others. With *Draft from Music Assistant* on, the same motion picks up accents as beat times become available. Lights still use the draft. The curtain keeps its brightness. Without beat times the scene continues to move for the whole song.

**Scene colours.** *Settings → Auto shows → Scene colours* sets how much the opening scenes use the colours of the album cover. The setting applies to both Music Assistant and Wokal. A change takes effect from the next song.

| Choice | What comes from the cover |
|---|---|
| **Colourful** (default) | nothing: each scene has its own colours |
| **Cover, light** | contrast and highlights |
| **Cover, medium** | contrast, highlights and main movement |
| **Cover, strong** | all five colours of the scene, including both background colours |

The scene starts without waiting for the cover. When the cover arrives, the colours change within a second and the movement continues. If the cover is missing or grey, the scene keeps its own colours, and *Details* under the player's status says why.

**Beat light.** Use this to check that the light matches the sound. Turn it on in *Settings → Sync with the music → Beat light*. One white LED in the top left corner of the visible area then lights for 0.13 s on the first beat of every bar.

- It uses the delays you set for the speaker and the curtain.
- It works in every show that knows its beats.
- You can switch it at any time, and it takes effect at once, even during a show.
- The picture on the Curtain Studio page shows the same dot.
- On Bluetooth, the LED lights only while the picture stands still. A moving scene leaves no time to switch it on and off.

The list shows only the speakers of the Music Assistant integration. Home Assistant often has the same speaker several times, once per integration (Cast, LinkPlay, Android TV), and those entities don't report which song is playing.

When a song starts on that player, Curtain Studio checks these cases in order:

1. **A show already follows the song** (one you started with `play_show`): it keeps playing.
2. **You saved a show for the song**: that show plays. A show belongs to a song when its `match` patterns, its URIs or its title and artist match what the player reports.
3. **Otherwise**: the curtains take the album cover's colours at once, and the colours drift slowly. They grow out of what the curtain showed for the last song, unless that was something the curtain draws or moves itself. Meanwhile, Curtain Studio drafts a show from Music Assistant's analysis of the song and plays it once it is ready. The panel labels it a **rule-based draft**. Drafts are not saved. To view and save one, use *Draft for the playing song*.
4. **The song plays for the first time**: Music Assistant analyses a song while it plays, so the first play has no analysis yet. The curtains show the album's colours, or the look you chose under *Song without a show* (for example *Music (microphone)*). If the MilkDrop Visualizer plugin is on (see *Exact beats* below), beats arrive about 5–10 s into the song. Curtain Studio then builds a show from the beats alone and starts it at the song's current position. The status says *Playing a show from live beats*. On the next play, the song gets the full rule-based draft.
5. **No beats either**: the album's colours or the look under *Song without a show* stay until the song ends. With *Keep whatever is showing*, nothing changes.

The status under the player is one line, such as *Waiting for beats (first play)…*. If you can do something about it, a second line tells you what, for example *Turn on the MilkDrop Visualizer plugin in Music Assistant*. *Details* shows the reasons. The drafts and the capture are under *Advanced*.

The show ends when the song ends, another song starts or the player stops. The lights then return to how they were, the curtains keep their last look, and the schedule takes over again. An opening scene or the album's colours keep moving for up to 10 seconds before that, until the next show starts. Pausing the song pauses the show. Settings you change during a song apply from the next song, except the beat light.

**Songs from the Spotify app.** With Music Assistant's *Spotify Connect* plugin, its players appear as speakers in the Spotify app. Shows, scenes, cover colours and choreographies follow these songs too. Their plays also count towards the playlist of songs that you play often. Two things differ from songs you start in Music Assistant:

- **Beats and new choreographies.** Music Assistant doesn't analyse songs from the Spotify app or share their sound. How a song can get its beats and a choreography depends on your setup:
  - **With a listener that keeps the sound:** play the song from start to end in the Spotify app, and Curtain Studio records it. See *Songs you play for the first time*. You can leave crossfade on: the recording fades out where the next song comes in.
  - **Without one:** play the song once to the end from Music Assistant. After that, the beats and the choreography also work from the Spotify app.
- **The sound comes later.** Music Assistant reports where Spotify is in the song, and the speaker can be up to a few seconds behind. While such a song plays, tap along with it once (see *Sync with the music*).

If the speaker repeats a few seconds of a song, it ran out of audio to play. From then on, the lights will be ahead of the music. To help prevent this, try one of these speaker settings in Music Assistant:

- *Playback quality for live sources: Lossless, compressed* keeps the full quality.
- *Preferred output protocol: AirPlay* is also lossless, if your speaker has it. Speakers with AirPlay 1 play 16-bit audio, so 24-bit songs drop to CD quality.

Then start the song again.

**What Music Assistant provides.** Music Assistant 2.10 gives each analysed track a tempo (BPM) and an energy curve of 1800 points. Both come from its *Smart Fades* analysis, which is optional in 2.10. To turn it on in Music Assistant, go to *Settings → Providers → Smart Fades*. While it is off, no song gets analysed, and the status tells you so.

If you play from Spotify, update Music Assistant to 2.11.0 or later. In 2.10.16, the Spotify stream could break off at the end of a song. Music Assistant then saved no analysis, so every play of the song counted as its first.

Music Assistant analyses a song during its first play, so Curtain Studio can make a draft for a new song from its second play onwards. It splits the song into quiet and loud parts where the energy changes. If Music Assistant has synced lyrics, Curtain Studio stores them with the draft. The rule-based draft doesn't use them yet.

**Exact beats.** Music Assistant knows where each beat falls, but its API does not share the beats. Its **MilkDrop Visualizer** plugin does: it sends the moment each remaining beat of the song will be heard.

To use it, turn on the plugin in Music Assistant under *Settings → Plugins*. The plugin is experimental. From the next song on, Curtain Studio asks the plugin for the beats when a song starts and builds the show on them. You don't need to set up a separate connection: Curtain Studio uses the token that Home Assistant's Music Assistant integration already holds.

If the plugin is off or sends no beats, Curtain Studio estimates a beat grid from the tempo and the energy curve instead. The *Auto shows* section of Settings shows which source a draft used and why, for example *The MilkDrop Visualizer plugin is off in Music Assistant*.

**What a rule-based draft looks like:**
- **Looks:** each part of the song gets a look that starts on its first bar. Quiet parts get calm looks and loud parts lively ones. Loud parts longer than 24 bars change look every 16 bars.
- **Curtain:** the looks are smooth effects and built-in scenes. After one upload, the curtain runs these by itself, which keeps the Bluetooth link free for pulses.
- **Brightness:** follows the energy. When the song gets quieter, brightness fades down over two bars. When it gets louder, brightness jumps up on the downbeat.
- **Pulses:** loud parts pulse on every beat if the fixture's budget and flash cap allow it (see *Limits per light* and *Flashing* above), and on every bar if they don't. Medium parts pulse on every bar. Quiet parts don't pulse.
- **Pictures:** a curtain pulses a picture (an effect or a gallery picture, as opposed to a built-in scene) only after it passes the *Brightness test*, and only if the test saw no flicker. Built-in scenes pulse either way.
- **Lights:** each part gets a colour or a colour temperature. A light that can't dim, or one switched by a relay, is on in loud parts and off in the rest.
- **Budget:** the draft goes through the same budget checker as every show. The draft lists what it left out, and the panel shows that list.

**How a live-beats show looks** (a song's first play, labelled *Live beats (first play)*):
- The look changes every 8 bars, on a downbeat. The looks are smooth effects in the album art's colours, as far as a curtain can show them (it shows saturated colours and white).
- The brightness pulses on every beat, most strongly on downbeats. If a fixture's budget (see *Limits per light*) does not allow two commands per beat, only downbeats pulse. On a curtain, the pulses pause for the bar before the next look while that look uploads.
- Lights take the album art's colours and pulse the same way.

**Songs you play for the first time.** Curtain Studio doesn't know the beats of a new song, so its scene moves without them. An optional program, the listener, can find the beats while the song plays. A few seconds into the song, the scene starts to follow the music, and after about 7 seconds the beat light does too. This also works from the Spotify app, and you don't need to tap along.

The listener runs on another computer in your home. It joins your speaker's group as a silent AirPlay speaker, and that is how it gets the music.

1. Start the listener. It isn't part of Curtain Studio. You can use any program that answers `GET /state` as [`listening.py`](custom_components/curtain_studio/listening.py) describes.
2. In *Settings*, pick your speaker under *Auto shows*. Under *Follow songs you play for the first time*, enter the listener's address, for example `http://192.0.2.10:8791`.
3. Pick the listener's silent speaker. Curtain Studio then adds it to your speaker's group when the music starts. To group them yourself in Music Assistant, leave *I'll group it myself* selected.
4. Press *Save*. Curtain Studio saves the address only if the listener answers.

**Choreographies while you listen.** Even when a song plays for the first time, a listener can draw a universal choreography for it (see *Universal choreographies*). How it starts depends on the choreography:

- **Choreographies that don't need to know the song** start together with it. They move calmly at first and follow the loudness. Once the listener has found the beat, the light follows the beat too.
- **Choreographies that need the beat first** start about 8 seconds into the song.

Until the first picture is ready, the curtain stays dark for up to 4 seconds. After that, a scene plays until the choreography starts.

While the song plays, *Music → Playing* shows what is heard, how the choreography responds, and a diary of the changes so far. You can also choose another choreography or the scene there. This choreography is less precise than on later plays, because the listener doesn't know yet what comes next in the song.

It happens by itself when you have a curtain connected by wire, the worker with its universal choreographies, and a listener that answers `POST /pictures` as described in [`live_drawing.py`](custom_components/curtain_studio/live_drawing.py). Otherwise, the scene stays for the whole song.

**Choreographies for later plays.** They also use the song's parts, chords and voice, so they need the analysis that follows a full play. If the listener also answers `GET /sound`, Curtain Studio records songs from the Spotify app for this too:

- Play the song from start to end. You can pause it. If you jump within the song, Curtain Studio can't use the recording and tries again the next time.
- The listener keeps the last minutes of sound in memory. Curtain Studio takes each song from there, sends it to the worker and deletes it after the analysis. Songs longer than 15 minutes are not recorded.
- The lights match the sound on their own, so you don't need to tap along. They start with the usual delay for songs from the Spotify app. When there is a moment of silence between songs, Curtain Studio measures the exact delay. After you pause or skip to another song, the lights are back in time within a few seconds.

If a song already has beats from an analysis or a choreography, Curtain Studio uses those.

If the status in *Settings* says that the listener hears silence, check the volume in the Spotify app. When *Sync Spotify app volume* is on in Music Assistant, the app sends silence at volume 0.

**Sync with the music.** A speaker plays a little later than its player reports, so the lights have to wait for it. To set this delay:

1. Play a song on the speaker, from Music Assistant or the Spotify app. Curtain Studio must know its beats, so choose a song that has its own choreography or has been analysed.
2. On the song's card under *Music → Playing*, press *Tap along to fix it*. You can also open *Settings → Sync with the music*.
3. Tap the big button on every strong beat, the first of each bar, about once every 2 seconds. On a computer, you can press Space instead. After 6 even taps, the delay is set and saved. If your taps are uneven, keep going until they fit.
4. To check the result, turn on *Beat light*. One white LED in the top left corner of the curtain lights up on every strong beat.

For small corrections, move the slider. The lights follow at once.

Tapping can't show whether the speaker is a whole bar later still. If the pictures of a choreography change too early, press *One beat later* four times.

Curtain Studio keeps one delay for Music Assistant and another for the Spotify app, and adjusts the one for the app you are playing from. With a listener, it measures the Spotify app delay by itself. If you set that delay, Curtain Studio uses yours instead.

**Do the lights feel out of step?** Open *Music → Sync* while the song plays:

- **At the top**, you see how many milliseconds the lights are late or early, now and over the last 30 minutes. Up to 50 ms is in step. This needs a listener and a song whose beats are known.
- **Check this first** lists the problems found, most serious first. A button opens the right setting.
- **What each part follows** shows what keeps the player, the listener, the beats and each curtain and light in time, for example the song's position or the sound itself. It also shows which delay is used and where it comes from.
- **Devices and network** shows how fast each device answers, how many pings got lost and how strong its signal is. To show the signal, the device needs a Wi-Fi signal sensor in Home Assistant. While a show plays or this page is open, Curtain Studio pings Music Assistant's server, the speakers, the listener and the curtains' boards every 2 seconds.
- **What happened** lists jumps in the song, pauses, late pictures and lost devices, with their times. If something goes wrong, press *Something is off now* to save what is known at that moment and look at it later. Restarting Home Assistant clears the list, including what you saved.

The page only checks whether the lights flash on a beat, not whether it is the right one. If they are exactly one beat late or early, it still says that they are in step. If the pictures change a whole beat too early, press *One beat later* in *Settings → Sync with the music*. If they change too late, press *One beat earlier*.

**No song with known beats?** Choose *Use a click track instead*:

1. Press *Play click track*. The music stops. After 3 seconds of silence, you hear 120 clicks a minute for 3 minutes. The first click of each bar is higher and louder, and the box on the screen flashes with it.
2. Tap on the first click you hear, then on every high click. The first tap shows how many whole clicks the speaker lags. If you miss the first click, press *Play click track* again.

*Play click track* also unmutes the player and leaves it unmuted. Use the *Volume* slider to set the player's volume. If there may be no sound, the panel says why: the player is still muted, its volume is 0 %, or it is not playing.

**Only one device out of time?** Use *One curtain or light is out of time* to set how long it needs to react:

1. Pick the device and press *Flash with the box*. The device and the box flash together once every 2 seconds.
2. Hold the laptop next to the device and say which lit up first: *Device first* (named after the device), *Together* or *Box first*. *Together* ends the questions. The other answers move the device's timing and save it.

You can also move the *Reacts after* slider. Below it are the limits for each light and the flash test.

During these flashes, a light that cannot dim switches on briefly once a bar. A light switched by a relay is left out, because the flashing would wear the relay out.

**Click track file.** Music Assistant fetches the click track from Home Assistant's local URL. In Home Assistant, under *Settings → System → Network*, set a local URL that Music Assistant can reach.

The click track is a WAV file of about 7.9 MB. Curtain Studio saves it in Home Assistant's cache folder the first time it is needed. The file is available without a login at `/curtain_studio_click/click-120bpm-180s-lead3s.wav`, so the player can fetch it. No other file is served there.

**A song that played to the end and still has no analysis.** Curtain Studio notices when a song played to its end but still has no analysis on its next play. Music Assistant should have analysed it, so the status tells you and asks for a capture. The capture helps find out why the analysis is missing.

**Capture.** *Capture Music Assistant data* downloads a JSON file with Music Assistant's answers about the playing song. The file keeps the lyrics' timestamps and leaves out the words. It also records the player's reported position for 15 seconds. Attach it to a bug report: it lets Curtain Studio be tested against your Music Assistant version, and it shows how often the player reports its position.

**A song's own choreography.** A curtain connected by wire can play a choreography made for one song: finished pictures, 15 a second, from start to end. An AI model designs it, and Curtain Studio plays it instead of the song's scene. You need the analysis worker, a separate program for your computer that is not published yet.

1. Open *Music → Custom* and press *Ask for the playing song*. If the song is already analysed, you can also find it under *Music → Default → Songs without their own choreography* and press *Ask for choreography*. You can add a wish, for example "calmer, more blue".
2. Play the whole song so that Curtain Studio can record it for the worker. Skip this step if the song is already analysed.
3. The worker analyses the song and designs the choreography in about 10 minutes. If the song is playing again when the choreography arrives, the curtain fades into it.

From then on, the choreography plays whenever you play this recording of the song, even when your computer is off. The page *Music → Custom* shows the progress of each song you asked for. It has four parts:

- *In progress*: what is being designed, what waits for the worker, and the songs that you still have to play once in full
- *Done*: the songs with their own choreography
- *Not made*: the requests that failed, with the reason
- *Playlist*: the songs on your playlist, in its order, and the playlist's settings

Under *Done* and *Playlist*, you can show only the songs designed by one AI model. On this page, you can also:

- **Preview** the whole choreography without sound. This shows only the curtain. *Show it in the 3D room, with the lights* opens the same place in the song in the tab Room.
- **Switch it off.**
- **Delete it.** You can't undo this. If the song has another choreography of its own, that one plays instead.
- **Make it again.** Say what you want changed. This uses part of your AI plan's limit again. The new choreography plays once it arrives, and the old one is kept.
- **Switch between several.** If a song has more than one choreography of its own, you can choose one in the song's menu, here and under *Music → Playing*. Each is named after the AI model and the day it was made.

Good to know:

- The worker starts the AI program you use on your computer, such as Claude Code or Codex. That program sends its provider a description of the song (beats, parts, chords, lyrics) and the album cover. The recording stays with you.
- Each design uses part of your AI plan's limit. The worker makes only what you ask for, song by song or with a playlist (below), and tries each request once. If a design fails, the list says why, and you decide whether to try again.
- If you have saved a show for the song, the show plays instead of the choreography. Lights in the room keep the show that Curtain Studio drafts from the beats.
- A curtain on Bluetooth shows the song's scene instead.
- The files are in `curtain_studio/choreographies/` in your config folder (`docs/choreography-format.md`).

**Universal choreographies.** These work with any song. If a song has no choreography of its own, one of them plays instead of the song's scene.

*Music → Default* lists them, each with a moving picture and the idea behind it. You can preview them there and switch each one on or off.

For each analysed song, the worker draws the pictures for these choreographies on your computer and sends them to Home Assistant. This does not use your AI plan's limit.

A song is not analysed yet when it plays for the first time, so only a listener can draw its choreography then. To have a song analysed, play it from start to end. For songs from the Spotify app, you also need a listener (see *Songs you play for the first time*).

The colours come from the album cover. Set how strong they are in *Settings → Auto shows → Colours*. If you change this setting, the worker draws the pictures again.

*Music → Playing* starts with the song that is playing. Choose what plays with it:

- *Automatic*: the song's own choreography. If it has none, a universal one, always the same for that song. If that is not possible either, the scene.
- *The song's own*, or a universal choreography by its name.
- *Scene*: the scene, even if the song has a choreography.

The curtain fades to your choice at the same place in the song, and Curtain Studio remembers it for this song. If your choice cannot play, for example because the worker has not drawn it yet, Automatic plays and the page says why.

You can make the same choice for other songs. Songs with their own choreography, or with a request for one, are under *Music → Custom*. All other analysed songs are under *Music → Default → Songs without their own choreography*.

- **Storage:** all drawings of a song together take about 4 MB in Home Assistant's config folder, so they are included in its backups. Curtain Studio keeps drawings for the 40 most recently played songs, about 170 MB. If you play an older song again, the worker redraws it. Until the drawings are ready, the scene plays.
- **Deletion:** a song's own choreography stays until you delete it.
- **Bluetooth:** a curtain on Bluetooth always shows the scene, because it is too slow for a choreography.

**The beat light during a choreography.** The beat light needs to know the song's beats. They come from the choreography's file, the worker's analysis or Music Assistant. If none of these has them, *Settings → Sync with the music* says so next to the switch.

**A playlist for songs you play often.** Curtain Studio can add the songs you play often to a playlist, for example one called *Curtain Studio*. It can also ask for a choreography for each song on that playlist. Both are off until you turn them on in *Music → Custom*.

1. Choose the player and the playlist, and press *Use this playlist*. The list shows only playlists that Music Assistant can change.
2. Turn on *Add songs that are played often*. Set the number of plays (2 to 20) and the period (the last 7 or 30 days). The default is 3 plays in 30 days.
3. If you want choreographies, turn on *Create choreographies for songs on this playlist*. Then set how many the worker may design in a day (1 to 100, 2 by default). Each one uses part of your AI plan's limit.
4. A new song has to play once from start to end before it can be analysed. If some of the playlist is ready, turn on *Skip songs that are ready* and play the playlist: Curtain Studio skips every song it has already heard. This also works from the Spotify app. The setting switches itself off when nothing new is left.

To add a song at once, press *Add the playing song* while it plays. The page also shows which songs were added, which are close to the number of plays, and why a song could not be added.

- **What counts as a play:** half of the song or 4 minutes of listening, whichever comes first. Skipped parts do not count. Plays count only on players with auto shows, and only while *Add songs that are played often* is on. Different recordings count together if title and artist match.
- **Your music service:** Music Assistant adds the song, so it appears on the playlist there too. If the song is already there, nothing changes. If you remove it, Curtain Studio does not add it again, unless you press *Add the playing song*.
- **If adding fails:** Curtain Studio tries again the next time the song plays. It checks the playlist before each try, so a song is not added twice.
- **New songs on the playlist:** Curtain Studio checks the playlist after each song, when Home Assistant starts, and when you open *Custom* or press *Refresh* there.
- **The daily limit:** this is how many designs the worker may start in a day for songs on the playlist. The day follows Home Assistant's local time. Songs over the limit wait for another day, and the list shows this. Choreographies you ask for yourself do not wait for the limit or count towards it, even if the song was already waiting. A design that fails counts.
- **When choreographies are requested:** Curtain Studio looks for songs without a choreography when Home Assistant starts, after each song, and when you turn the setting on. It requests no more in a day than the limit allows. Songs the worker has already analysed come first. For other songs, the request waits until you play the song from start to end.
- **If you turn the setting off:** the worker finishes any design it has started. The other requests made for the playlist wait until you turn the setting on again.
- **One automatic request per song:** if the design fails, or you cancel or delete it, only you can ask again.
- **What is stored:** Curtain Studio keeps the times of your plays for 30 days in Home Assistant's `.storage`, with the song's title, artist and URI. It keeps the list of songs it added or asked for without a time limit, so that it does not repeat them.

**Recordings for the analysis worker.** You need this part only if you use the analysis worker, which is not published yet (`docs/plans/custom-shows-2026-12-13.md`).

When a song plays for the first time on an auto-show player, Curtain Studio records it from the MilkDrop Visualizer plugin. It saves the audio as the plugin sends it (mono, 8 bits), the beats and the album palette. Curtain Studio keeps its connection to the plugin open while the player plays, so the first seconds of the next song are not missed.

- The recording must start within the first 2 seconds of the song and continue to within 2 seconds of its end. Pausing is fine.
- A seek discards the recording. So does a gap of more than a second, when audio is missing while the song plays on. The song is recorded again the next time it plays.
- Songs that are already analysed are recorded again only if you asked for a choreography and the worker no longer has the song's data.
- Curtain Studio records songs and writes audio files only if an analysis worker has called Home Assistant in the last 7 days, so an installation without a worker does not fill up with recordings nothing analyses. As soon as a worker calls, for the first time or after a longer break, recording starts with the next song. *Settings → Auto shows → Worker* tells you when songs are not recorded for this reason.

Each recording becomes a job for the analysis worker, a separate program on your network. The worker fetches jobs from Home Assistant. Home Assistant does not contact the worker.

A job contains the song, its lyrics, the album cover, the beats and the palette. If Music Assistant has no lyrics for the song, Curtain Studio asks it to look them up. The audio is a WAV file in `.cache/curtain_studio/capture/` in your config folder. The cover is next to it. Curtain Studio deletes both when the worker returns a result or reports a failure. If no worker finishes the job, they are deleted 7 days after the recording.

Each song gets three attempts. The worker uses up an attempt when it:
- reports a failure for the song, or
- takes the job and sends no valid result within 30 minutes (4 hours for a stand-in, see below).

After the third attempt, Curtain Studio stops trying and shows the reason in *Settings → Auto shows → Worker*. That page also shows the worker's token, the waiting jobs, and the last calls of the worker, the stand-in and the analyst.

**A stand-in for the worker.** A stand-in is a second worker that takes over while the main one is away. Run it on another computer, such as a home server that is always on. It uses the same token and sends the header `X-Worker-Role: stand-in`. A worker without this header is the main one.

- The stand-in gets new work only when the main worker has not called Home Assistant for an hour. If the main worker comes back, the stand-in still finishes what it has started.
- It has 4 hours to analyse a song, because a computer without a graphics card needs more time. The main worker has 30 minutes.
- The main worker's list decides which universal choreographies exist. The stand-in draws only those that both workers have in the same version.
- If it cannot design a choreography now, for example because its credits have run out, it can give the request back (`give_back` in `docs/choreography-format.md`). The request then waits for a worker again and does not count towards the daily limit.
- Curtain Studio keeps a copy of each song's measurements, so that both computers can work on the song:
  - **Where:** ZIP files in `.cache/curtain_studio/measurements/` in your config folder.
  - **What:** the measurements, lyrics and album cover, but no sound.
  - **Which songs:** every analysed song. Curtain Studio never deletes these copies, because it also needs them to sync the lights with the song.

**An analyst.** An analyst is a worker that only analyses songs. Run it on a computer with an NVIDIA graphics card to take this work off your own computer. It uses the same token and sends the header `X-Worker-Role: analyst`.

- As long as an analyst keeps calling Home Assistant, it gets all recordings. The main worker and the stand-in only make choreographies.
- If the analyst has not called for a day, the other workers analyse songs again. Until then the recordings wait; Curtain Studio keeps them for 7 days.
- Like the main worker, it has 30 minutes to analyse a song.

The worker has its own API under `/api/curtain_studio/worker/v1/`. Every request needs the first two headers:
- `Authorization: Bearer <token>`, with the token from *Settings → Auto shows → Worker*
- `X-Worker: <name> <version>+<commit>`
- `X-Worker-Role: stand-in` for a stand-in or `X-Worker-Role: analyst` for an analyst. The main worker leaves this header out. Any other value returns 400.

The token works only for this API. It gives no access to the rest of Home Assistant.

| Request | Response |
|---|---|
| `GET jobs/next` | 200 with the job, leased to the worker for `lease_s` seconds: 30 minutes, or 4 hours for a stand-in. `audio.url` is a path on this server. `text_sources` lists the values that a dossier may give as the source of its lyrics. 204 if no job is waiting, if a stand-in asks and the main worker has called in the last hour, or if an analyst has called in the last day and another worker asks. |
| `GET jobs/<job_id>/audio` | The recording as 8-bit unsigned mono WAV. |
| `POST jobs/<job_id>/result` | Accepts the song dossier (`docs/dossier.schema.json`). 200 when it is stored. 400 with `errors` when it is invalid; the worker may send a corrected dossier until its lease ends. 409 when the lease has expired. |
| `POST jobs/<job_id>/fail` | Accepts `{"reason": "…"}`. The reason appears in *Settings → Auto shows → Worker*. |
| `PUT songs/<key>` | Saves a copy of a song's measurements, a ZIP file of up to 3 MB. 200 with `{"stored": key}`. 400 if the body is not a ZIP file or the key has the wrong form. 404 if the song has no dossier. 413 if the file is too large. |
| `GET songs/<key>` | Returns the copy as a ZIP file, or 404 if there is none. |

The requests for choreographies and covers are in `docs/choreography-format.md`, and those for the light of the room in `docs/lights-format.md`.

| Websocket command | What it does |
|---|---|
| `curtain_studio/shows/settings/save` with `auto: {media_player.x: {enabled, fixtures, draft, fallback}}` | Saves the auto-show settings for a player. `draft` turns rule-based drafts on or off; `fallback` is a curtain look or `null`. |
| `curtain_studio/shows/status` | Lists the running shows, and what the auto shows did for each player and why. |
| `curtain_studio/shows/draft` (`media_player`, optional `fixtures`, `save`) | Makes a rule-based draft for the playing song. |
| `curtain_studio/music/capture` (`media_player`, `sample_s`, `redact_lyrics`) | Returns the raw Music Assistant responses for the playing song, the MilkDrop Visualizer plugin's frames when it is on, and `sample_s` seconds of position reports (the panel uses 15). |
| `curtain_studio/worker/token`, `curtain_studio/worker/renew_token` | Returns the worker token, or replaces it with a new one first. Admins only. |
| `curtain_studio/worker/status` | Returns the last call of the worker (`worker`) and of the stand-in (`stand_in`, `null` if there is none), whether the stand-in is taking the main worker's place now (`stand_in_working`), the last call of the analyst (`analyst`, `null` if there is none) and whether it does all analyses now (`analyst_working`), the jobs waiting or leased, attempts per song, the last problem, and what each player's recording is doing. |
| `curtain_studio/choreographies` (optional `media_player`) | Lists universal choreographies, and songs that are analysed, requested or have a choreography. For each song, shows its progress and what plays with it. With `media_player`, also describes the song playing on that player. |
| `curtain_studio/playing` (`media_player`, `known`) | Describes the song that plays for the page *Playing*: what plays with it and why, what is heard, the diary, and what the analysis found. Leaves out the analysis if `known` is this song's key. |
| `curtain_studio/sync/report` (`media_player`) | Returns everything on the page *Sync*: how far the lights are from the sound, what to check first, what each part follows, the devices with their pings, and what has happened. |
| `curtain_studio/sync/mark` (`media_player`) | Adds what is known at this moment to the list of what has happened. |
| `curtain_studio/choreographies/request` (`song_key` or `media_player`, `note`) | Asks for a choreography for a song from the list or for the song a player is playing now. Admins only. |
| `curtain_studio/choreographies/cancel` (`song_key`), `curtain_studio/choreographies/switch` (`song_key`, `on`) | The first cancels a request. The second switches a choreography on or off. Admins only. |
| `curtain_studio/choreographies/delete` (`song_key`) | Deletes a song's own choreography. Admins only. |
| `curtain_studio/choreographies/pick` (`song_key` or `media_player`, `pick`) | Sets what plays with a song: `null` for Automatic, `"own"`, `"scene"` or the id of a universal choreography. Admins only. |
| `curtain_studio/choreographies/universal/switch` (`universal_id`, `on`) | Turns a universal choreography on or off for all songs. Admins only. |
| `curtain_studio/choreographies/pictures` (`song_key`, optional `universal_id`, `start` (picture number), `count` (up to 450)) | Returns pictures for a choreography preview: red, green and blue values as a screen shows them, compressed with zlib and encoded as base64. |
| `curtain_studio/plays` | Returns the settings for often-played songs, the songs added or close to the required number of plays, how many designs the worker started today for songs on the playlist, and the last error. |
| `curtain_studio/plays/settings` (`add`, `plays`, `days`, `choreographies`, `per_day`, `skip`) | Changes only the settings you send. Admins only. |
| `curtain_studio/plays/add` (`media_player`) | Adds the song now playing on a player to the playlist. Admins only. |
| `curtain_studio/music/list` (`media_player`, optional `playlist`, `offset`, `remember`) | Lists the library's playlists and whether Music Assistant can change them, or the songs on one playlist. With `remember`, it saves the playlist as the one to add songs to, or clears that choice if `playlist` is empty. Admins only for `remember`. |
| `curtain_studio/calibration/click/start`, `curtain_studio/calibration/click/stop` (`media_player`) | Plays or stops the click track on a player. If the player is muted, `start` unmutes it first. It returns `unmuted`, and `unmute_error`, which is `null` unless the player refused. |
| `curtain_studio/calibration/click/volume` (`media_player`, `volume` 0–100) | Unmutes the player and sets its volume in per cent. Returns `volume` and `unmuted`. |
| `curtain_studio/calibration/click/state` (`media_player`) | Returns the click track's position on the show clock, the speaker delay, the click grid, and the player's state, volume and mute, so the page can flash on the high clicks and say why nothing is heard. |
| `curtain_studio/calibration/click/fixture` (`media_player`, `fixture`) | Flashes one curtain or light on the high click of each bar and starts the questions for it. |
| `curtain_studio/calibration/click/answer` (`media_player`, `fixture`, `answer`: `device_first`, `together` or `screen_first`) | Moves the device's reaction time after one answer and saves it. Returns `offset_ms`, `step_ms`, `answers` and `done`. |
| `curtain_studio/lighting`, `curtain_studio/lighting/subscribe` | Returns the home's lighting mode, the settings of each mode (`levels`), and the room's lamps with their settings and current state. `subscribe` also sends them after every change. |
| `curtain_studio/lighting/mode` (`mode`, `accept_warning`) | Changes the lighting mode to `calm`, `normal` or `party`. Because Party can flash fast, the first `party` in this home is refused with the code `warning` and a text to display. To proceed, resend it with `accept_warning: true`. |
| `curtain_studio/lighting/levels` (`mode`, `curtain`, `strips`, `lamps`, `brightness`, `darkness`, `white`) | Changes settings of a mode, all from 0 to 100. `brightness` stands for the first three together. Without `mode`, it changes the mode that is on. Calm has no `darkness`, and only Calm has `white`. |
| `curtain_studio/lighting/lamps` (`lamps`, `curtain`) | Replaces the list of the room's lamps and saves which curtain hangs there (its address, as in `curtain_studio/info`). Admins only. |
| `curtain_studio/room`, `curtain_studio/room/save` (`room`) | Returns and saves the room file for the tab Room. Only an administrator can save. If the room has no `images` or `models` key, the stored ones are kept. |
| `curtain_studio/choreographies/beats` (`song_key`, optional `universal_id`) | Returns the beats in the file of a song's own choreography, or of a default one drawn for it (`universal_id`): `times` in seconds, and `bars`, the numbers of the beats that start a bar, counted from 0. |
| `curtain_studio/choreographies/lights` (`song_key`, optional `universal_id`, `start` (byte number)) | Returns a piece of the lights file (`docs/lights-format.md`) of a song's own choreography, or of a default one drawn for it (`universal_id`): `data` (base64), `piece` (the size of a full piece in bytes) and `total` (the size of the file). In the answer of `curtain_studio/choreographies`, `lit` lists the song's choreographies that have a lights file. |
| `curtain_studio/sync/state` (`media_player`) | Returns the song on a player, whether it comes from a live source such as Spotify Connect (`live`), whether its beats are known, and the delay in use. |
| `curtain_studio/sync/taps` (`media_player`, `live`, `taps` in show-clock seconds) | Sets the delay from taps on the strong beats of the song that plays. If it returns `more`, further taps can still help. |
| `curtain_studio/sync/delay` (`media_player`, `live`, `delay_ms`, optional `save`) | Sets the delay for songs from a live source or for all others. With `save: false`, it only moves the running show. |
| `curtain_studio/calibration/clock`, `curtain_studio/calibration/taps` (`media_player`, `taps` in show-clock seconds) | Returns the show clock, and sets the speaker delay from taps on the click track: the first on the first click heard, then on every click or every high click. |
| `curtain_studio/calibration/offset` (`media_player`, `step_ms` or `offset_ms`) | Sets the speaker delay. |
| `curtain_studio/calibration/fixture_offset` (`fixture`, `step_ms` or `offset_ms`) | Sets a curtain's or a light's reaction time. A running show picks up the change at once. |
| `curtain_studio/calibration/start` (`media_player`, optional `fixtures`) | Plays a calibration show on the song that is playing. The panel no longer uses it, and taps no longer work with it. |

**Not yet tested on real hardware or real songs:**
- whether shows land on the beat with a real curtain and real speakers
- the click track on a real Music Assistant player: that Music Assistant accepts a plain URL was checked only in its 2.10.16 source
- how steadily the box flashes in a real browser, against a real speaker
- how close the fitted beat grid comes to a real song's beats (it has only been tested on synthetic energy curves)
- the MilkDrop Visualizer plugin's beats with a real Music Assistant (tested against a fake that follows its source code)
- how often a Music Assistant player reports its position, and how far that position (in whole seconds) is from Music Assistant's own elapsed time (the capture measures both)
- how many brightness packets per second the curtain accepts
- how quickly each kind of light reacts

### Colours from Wokal

Wokal is a singing app. It projects lyrics over a background in the colours of the song's cover. While a song is open in Wokal, your curtains can show the same colours, flowing slowly across them.

1. On the Curtain Studio page, open *Settings → Wokal*. It shows the address for Wokal. Press **Show** to see the key.
2. In Wokal's settings, enter the address and the key, then choose the curtain.
3. For an animated scene, open *Settings → Wokal → Curtain look* in Curtain Studio. Select **Auto · abstract only** or a named scene and press **Save**. **Projector colours** restores the original look.

*Settings → Auto shows → Scene colours* can give a scene the colours of Wokal's background. All opening scenes follow the song position and playback rate. Wokal can send sudden rises in volume or beat times. Each mark adds a short movement, and the scene continues between marks. This setting is independent of the Music Assistant player. A Wokal session doesn't look up saved Music Assistant shows.

If a song has a choreography, curtains connected by wire play it instead of that look, following Wokal's position and tempo. Curtain Studio recognises the song by its title, artist and length, so each recording gets the choreography made for it. To keep the look from *Settings → Wokal* for a song, choose its scene in Curtain Studio's *Music* tab.

An app can also ask which colours the choreography shows and when they change (`GET colours`). It can then use them for its own background, so the screen behind the lyrics matches the curtain. Wokal doesn't do this yet.

Good to know:
- **Brightness:** the curtain keeps the brightness you set. If it is too bright behind you, turn it down.
- **Smoothness:** the faster the *Speed profile* in *Settings*, the smoother the colours flow. *Max* reaches up to 10 pictures per second, *Fast* only 1 or 2.
- **The next song:** its colours grow out of the last song's within about 5 seconds.
- **During a song:** if you stop the show or start something else on the curtain, the curtain keeps doing that. Wokal's colours return with the next song.
- **After a song:** the colours or the scene keep moving for up to 10 seconds, then the last picture stays. If the curtain was off before, it switches off 20 seconds after you close the song.
- **Lost connection:** if Curtain Studio hears nothing from Wokal for 45 seconds, for example because the device running Wokal lost the network, it treats the song as closed.
- **The key:** it only lets an app show colours on the curtains. **Renew** creates a new key and turns the old one off.

Other apps can use the same API at `/api/curtain_studio/backdrop/v1`. The requests are described at the top of `backdrop.py`, and the reasons in `docs/adr/010-colours-from-the-singing-app.md`.

The colours have reached a real curtain from a test script and from a preview version of Wokal. The way they flow now has only been tested with a simulated curtain.

## How fast is it?

This is about a curtain on Bluetooth, where every changed pixel costs airtime. [By wire](#a-curtain-by-wire), any picture takes 35 to 70 ms.

- A full repaint of a busy frame takes about 1–1.3 s.
- A frame where only a few pixels change takes a fraction of that.

That is why the effects are made to change only part of the picture each frame. It is also why some motion (scrolling, waves) is done by the curtain itself.

- *Settings → Speed test* measures your own setup. Results depend on the distance to the adapter or proxy.
- *Real-speed preview* makes the browser preview run at the speed the curtain actually reaches.

Limits of the hardware:
- No per-pixel brightness. Each LED shows a fully saturated colour, white or warm white, or is off. In album colours and Wokal's colours, beige and cream become warm white, and other pale colours become a mix of coloured and white LEDs. The white LEDs do not change during a song, so a cover without strong colours looks still.
- One brightness for the whole curtain.
- The curtain doesn't report its pixels back, so the preview shows what Curtain Studio sent.

## Notes

- The library, playlists, schedule and music shows (with their offsets and the brightness test's answers) are stored in Home Assistant's `.storage` and are part of your backups.
- *Settings → Devices & services → Curtain Studio → Download diagnostics* shows the Bluetooth link (adapter, MTU, signal) or the state of the wired curtain's ESP32, the curtain's firmware and what it reports. Attach it to bug reports.

## Credits

- [nzrutman/hello_fairy_ble](https://github.com/nzrutman/hello_fairy_ble): its published protocol notes made the picture upload possible. Curtain Studio uses its own code.
- Built by @lucco669 with Claude.

Issues and pull requests are welcome.

## Licence

MIT. See [LICENSE](LICENSE).
