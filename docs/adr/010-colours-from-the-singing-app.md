# 010: The curtain takes its colours from the app that plays the song

Date: 2026-12-22. Status: accepted. Changed the same day, after the owner saw the first version on the curtain: the pulse
is gone, and the colours flow instead of jumping.

## Context

The owner sings with Wokal, his own app. It plays the backing track on an iPad, an iPhone or a Mac. It also shows the
lyrics on a projector, over a soft, dark picture made from the song's cover. On 2026-12-22 he asked to see that
background on the curtain, moving slightly and pulsing, perhaps to the music. He wants to enter the Home Assistant
address in Wokal's settings.

So far, shows follow a Home Assistant media player and get their beats from Music Assistant. Wokal is neither of
these, so Home Assistant cannot see what it plays.

Limits of the curtain:

- Each LED shows one pure hue, white or nothing. All LEDs share one brightness.
- An LED cannot fade. It jumps from one colour to the next.
- Uploading a full picture takes 3.2 s on the *safe* speed profile, 1.3 s on *fast* and about 0.2 s on *max*. The owner's
  curtain runs on *max*. There Plasma and Rainbow, which change almost every LED, reach 5 to 6 pictures a second.
- One Bluetooth message carries up to 79 changed LEDs. A picture that needs only one message takes about 0.1 s on *max*,
  0.7 s on *fast* and 1.7 s on *safe*.
- One short packet changes the brightness of the whole picture (docs/adr/005).

## Decisions

- **The app sends what it knows, and Curtain Studio decides how the curtain shows it.** The app sends the background
  as a small picture, plus the song's beats and position. It knows nothing about LEDs, uploads or budgets. The
  background is the picture the projector shows, but in the cover's own colours. The projector's page makes
  them more saturated (docs/adr/012).
- **The API has its own key.** The address is `/api/curtain_studio/backdrop/v1`. The key opens this API only. The
  panel shows the key and can renew it, as it does for the token of the song analysis worker (docs/adr/008). The
  module docstring of `backdrop.py` describes the requests.
- **It is a show.** The runner, the budgets, the flash cap, the visible area and the rule that the schedule waits for
  a show (docs/adr/005) apply unchanged. `PushedClock` replaces the media player's clock. The app reports its position
  at every start, pause, jump and loop, and every few seconds in between.
- **The hue gives the colour, and the number of lit LEDs gives the darkness.** The background is very dark, but its
  hues are clear. A dark area lights about a third of its LEDs, and a bright area lights almost all of them. Grey
  becomes sparse white. This was tested on six covers from the owner's library before it was built. Since 2026-12-23,
  pale colours are mixed from two whites and a hue (docs/adr/012).
- **The colours flow in small steps, as often as the curtain takes them.** The first version changed about 65 LEDs at
  once every 4 seconds, and the owner found that restless. The owner named Plasma as smooth: many LEDs change, but each
  only a little, several times a second. The look `ground` now works the same way. The owner asked for 10 pictures a
  second, which *max* can do when each picture fits one message. So a picture changes at most 79 LEDs, starting with the
  hues that are furthest from where they should be. A slower profile shows fewer pictures, and the colours still flow at
  the same speed.
- **During a song only the hues move.** The middle of the background decides which LEDs are lit and which of those are
  white. That stays the same for the whole song. In 2.12.0, a few LEDs kept going on and off to follow the lightness. A
  single LED cannot fade, so the owner saw blinking. The owner wants LEDs to blink only in time with the music.
- **Two movements are layered.** A square window sways and moves across the wide background and back in one minute. It
  brings its hues to the lit LEDs. Slow waves, like those of the Plasma effect, turn every hue by up to 12 degrees, so
  even a single-colour cover moves.
- **The next song's colours grow out of the last one's.** The look starts from the picture on the curtain. The hues turn
  towards the new colours. The LEDs that must go on or off switch one after another, at most 60 a second. This takes
  about 5 seconds. All hues that have far to go turn in the same direction. When each hue took its own short way round,
  the curtain turned green and pink at once on the way from gold to blue. If the curtain was off, or showed something it
  moves or draws itself, the new colours appear at once, because Curtain Studio does not know that picture.
- **The brightness stays as the owner set it.** The first version pulsed. The whole curtain went from 62 % to 100 % on the
  beats, or, in a song without beats, on the loud moments the app found. To the owner it looked random, as if something
  was breaking. In a measurement of 26 recordings, only about six in ten loud moments fell on a beat. The owner has
  dropped brightness changes for now. Wokal still sends `beats`. Curtain Studio accepts them but does not use them.
- **The show is timed in wall-clock seconds.** The owner practises at slower tempos. Dividing every time by the tempo
  keeps the uploads, budgets and flash cap correct without changing the runner. A different tempo rebuilds the show.
- **The curtain belongs to whoever took it last.** If something else starts on the curtain during a song, the app's
  colours return only with the next song. After a Bluetooth failure, they return by themselves.
- **A curtain that was off is switched off again.** This happens 20 s after the app closes the song, or 45 s after its
  last report if the app crashed or lost the network. The curtain stays lit between two songs in a row. A curtain that
  was on keeps the last picture, as after any show. Curtain Studio notes whether a curtain was off at the moment the
  app takes it, also when it is chosen during a song.

- **A song that has a choreography plays it (2026-12-27).** The owner asked why the curtain doesn't change when he plays a song in Wokal. That song had a choreography, but the session didn't look for it and showed the flowing colours for 17 minutes. `BackdropManager` now asks `Choreographies.find`, as auto shows do, so what the owner picked for a song in the panel applies here too. Curtains on Bluetooth keep the colours or the scene.
  - Wokal leaves the version out of the title, so titles are matched without it. The length tells the recordings apart.
  - Nothing corrects the device's sound delay yet. Over Bluetooth or AirPlay, the pictures would come before the sound.
- **The app can get the colours of the choreography (2026-12-27).** The owner wants the projector, the curtain and the room to match. While a choreography plays, the app's own background would stand out, because its colours come from the cover.
  - `choreography_colours.py` reads the colours from the choreography's stored pictures. For each stretch of the song, it returns up to four colours, the brightness and the time the stretch begins. It works for every choreography, including those made before this decision.
  - A colour change counts only if about 40 % of the light changes hue and stays that way for 2 seconds. Otherwise, flashes and moving shapes would make the screen behind the lyrics flicker.
  - The app gets the colours with `GET colours`. The field `choreography` in the answers to `song` and `position` has another value when it has to ask again.
  - The lamps in the room will use the same list (docs/adr/019).

## Rejected options

| Option | Why rejected |
|---|---|
| Send the finished 20×20 pictures from the app | The app would need to know the curtain's colours, upload times and visible area. Every change here would need a new app version on three devices. |
| Stream the projector's picture | The projector's page also shows the lyrics, and the app would need to know how many pictures the curtain takes. |
| A long-lived Home Assistant token in the app | It opens the whole house. |
| Home Assistant actions (`curtain_studio.show_image` and others) | They need such a token, and they cannot follow the song's position. |
| The curtain's own movements (`breathe`, `loop_left`) | They do not keep to the beat. Without a pulse, that no longer matters; see *Open*. |
| The curtain's microphone mode | It replaces the picture with the curtain's own animation. |
| Restore what the curtain showed before the song | Nothing records it (docs/adr/005). Off is the only known state. |

## Open

- On 2026-12-22 the owner played a song on his living-room curtain with `tools/try_on_curtain.py`. He compared it with
  a preview drawn by the code of `ground.py`, and the curtain matched the preview. Later that day, Wokal's
  preview on the Mac also sent its colours to the curtain. Both tries showed the first version. The flowing colours have
  not been on the real curtain yet.
- The owner wants more striking animations later, and named *Rainbow river* as smooth. There the curtain moves one
  uploaded picture by itself. A picture in the cover's colours could move the same way.
- Wokal does not know its songs' beats yet. Its change `song-metronome` adds them. Until then, it sends `onsets`.
- The same pictures made from the album cover now fill the wait at the start of an auto show (docs/adr/011).
