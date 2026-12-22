# 010: The curtain takes its colours from the app that plays the song

Date: 2026-12-22. Status: accepted.

## Context

The owner sings with Wokal, his own app. It plays the backing track on an iPad, an iPhone or a Mac. It also shows the
lyrics on a projector, over a soft, dark picture made from the song's cover. On 2026-12-22 he asked to see that
background on the curtain, moving slightly and pulsing, perhaps to the music. He wants to enter the Home Assistant
address in Wokal's settings.

So far, shows follow a Home Assistant media player and get their beats from Music Assistant. Wokal is neither of
these, so Home Assistant cannot see what it plays.

Limits of the curtain:

- Each LED shows one pure hue, white or nothing. All LEDs share one brightness.
- A full picture takes 1 to 3 seconds to upload, depending on the speed profile.
- One Bluetooth message carries up to 79 changed LEDs. It takes about 0.7 s on the *fast* profile and 1.7 s on *safe*.
- One short packet changes the brightness of the whole picture (docs/adr/005).

## Decisions

- **The app sends what it knows, and Curtain Studio decides how the curtain shows it.** The app sends the background
  as a small picture, plus the song's beats and position. It knows nothing about LEDs, uploads or budgets. The
  background is the same picture the projector shows, so the two always match.
- **The API has its own key.** The address is `/api/curtain_studio/backdrop/v1`. The key opens this API only. The
  panel shows the key and can renew it, as it does for the token of the song analysis worker (docs/adr/008). The
  module docstring of `backdrop.py` describes the requests.
- **It is a show.** The runner, the budgets, the flash cap, the visible area and the rule that the schedule waits for
  a show (docs/adr/005) apply unchanged. `PushedClock` replaces the media player's clock. The app reports its position
  at every start, pause, jump and loop, and every few seconds in between.
- **The hue gives the colour, and the number of lit LEDs gives the darkness.** The background is very dark, but its
  hues are clear. A dark area lights about a third of its LEDs, and a bright area lights almost all of them. Grey
  becomes sparse white. This was tested on six covers from the owner's library before it was built.
- **The picture drifts in small steps.** A square window moves slowly across the wide background and back. Each step
  changes at most 79 LEDs, so it is the shortest upload possible. Steps are at least 4 seconds apart. When the song
  has beats, a step moves onto the beat nearest to it.
- **The pulse is slow and light.** The brightness rises from 62 % to 100 % of the curtain's own brightness. Pulses are
  at least 0.6 s apart. With faster beats, only every second or fourth beat pulses, counting from the first beat of a
  bar. As in every show, a curtain pulses only after it passed the Brightness test in the panel's settings
  (docs/adr/005).
- **Without beats, the pulse follows the loud moments that the app finds.** The app sends them as `onsets`, and the
  panel says that the song has no beats. Curtain Studio does not guess a beat grid.
- **The show is timed in wall-clock seconds.** The owner practises at slower tempos. Dividing every time by the tempo
  keeps the uploads, budgets and flash cap correct without changing the runner. A different tempo rebuilds the show.
- **The curtain belongs to whoever took it last.** If something else starts on the curtain during a song, the app's
  colours return only with the next song. After a Bluetooth failure, they return by themselves.
- **A curtain that was off is switched off again.** This happens 20 s after the app closes the song, or 45 s after its
  last report if the app crashed or lost the network. The curtain stays lit between two songs in a row. A curtain that
  was on keeps the last picture, as after any show. Curtain Studio notes whether a curtain was off at the moment the
  app takes it, also when it is chosen during a song.

## Rejected options

| Option | Why rejected |
|---|---|
| Send the finished 20×20 pictures from the app | The app would need to know the curtain's colours, upload times and visible area. Every change here would need a new app version on three devices. |
| Stream the projector's picture | The curtain can take one picture per second at best, and the projector's page also contains the lyrics. |
| A long-lived Home Assistant token in the app | It opens the whole house. |
| Home Assistant actions (`curtain_studio.show_image` and others) | They need such a token, and they cannot follow the song's position. |
| The curtain's own movements (`breathe`, `loop_left`) | They do not keep to the beat. It is also unknown whether a brightness packet restarts a movement. |
| The curtain's microphone mode | It replaces the picture with the curtain's own animation. |
| Restore what the curtain showed before the song | Nothing records it (docs/adr/005). Off is the only known state. |

## Open

- On 2026-12-22 the owner played a song on his living-room curtain with `tools/try_on_curtain.py`. He compared it with
  a preview drawn by the code of `ground.py`, and the curtain matched the preview. Wokal itself does not send its
  colours yet.
- Wokal does not know its songs' beats yet. Its change `song-metronome` adds them. Until then, it sends `onsets`.
- The same pictures made from the album cover now fill the wait at the start of an auto show (docs/adr/011).
