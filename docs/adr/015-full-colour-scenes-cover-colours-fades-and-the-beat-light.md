# 015: Scenes in full colour, colours from the cover, soft changes and the beat light

Date: 2026-12-25. Status: accepted. The sharp scenes and the 0.65 s were approved on the curtain with the prototype; this implementation has not run on it yet.

## Context

The owner tried 2.16.0 on the living-room curtain, which is connected by wire (docs/adr/014). He asked for:

- scenes in the colours of the cover
- soft changes between songs and looks
- a light on the strong beat, to compare light and sound

The same day he compared two versions of the twelve scenes on the curtain and chose the one with sharp contours.

## Decisions

### Full colour

- **`prelude_rgb.py` is a port of the prototype the owner approved.** Its pictures must match the prototype's to within one level. The prototype's pictures are in `tests/fixtures/prelude_rgb.json`, made by `tools/prelude_reference.mjs`.
- **A line lights one or two LEDs, and the LEDs beside it are dark.** It moves by shifting light from one LED to the next. There is no glow, no copy of a line and no mixing with the previous picture. An LED that would only glimmer is switched off in all three colours, so its hue does not shift.
- **Each scene has a fixed gain.** A gain that followed the picture's light would dim the whole curtain on every beat. If a finished picture is above the curtain's limit after rounding, the whole picture is scaled down.
- **A picture depends only on the song's position, the beats and the palette.** It is drawn in a thread. A slow computer shows fewer pictures a second, but the scene keeps its speed.
- **Each picture is drawn for the moment the curtain has it.** By wire, that is about 40 ms after it is sent.

### Colours from the cover

- **Cover colours replace scene colours.** A scene has five colours, and the strength (`scene_colours`) decides which of them come from the cover. An action carries the result as `palette`, five `#rrggbb`.
- **Two colours of a scene differ by at least 0.075 in OKLab.** If a cover colour is too close to another one, it is made paler or its hue is changed, in small steps. It is not turned to a hue between 50 and 105 degrees (HSV) unless the cover's colour is already there: a pale yellow on an orange cover looked olive when dimmed. The closest pair in the scenes' own palettes differs by 0.082.
- **The scene starts without the cover.** When the cover arrives, the running scene changes to its colours in 0.8 s. The show does not restart.
- **On Bluetooth, each colour byte is matched to the nearest of the scene's own five colours.** It then moves to the palette colour that replaces that one, and keeps its distance in hue. A colour that is mostly white becomes one of the two whites (docs/adr/012).

### Soft changes

- **`WiredLink` mixes the pictures**, in linear light and with eased ends. A fade continues through all the pictures that follow, so pictures, effects and scenes need no fade code of their own. Whoever sends a picture sets the length of the fade.
- **The length depends on the change:**

| Change | Fade |
|---|---|
| A song, show, effect or animation starts | 1.2 s |
| One look to the next | 0.65 s, approved by the owner on the curtain |
| The same scene goes on when its beats arrive or Wokal sends its song again | none |
| Texts, clocks, single pictures and switching off | none |
| The calibration show, where the owner compares a change with a click | none |

- **A change between looks starts on its cue**, because a fade that is sent early shows early.
- **When one scene follows another, both move during the change.** The runner keeps the old scene's source for 0.65 s and passes its picture to the link. For all other looks, the last picture of the old look fades.
- **After a song, its scene keeps moving for up to ten seconds**, until the next show starts on the curtain.

### The beat light

- **By wire, the runner decides when the LED lights, and the link draws it over the picture it sends.** In a scene or a choreography, the light goes into the picture sent nearest to the beat, so it is up to 33 ms early or late.

  Until 2026-12-28, the picture waited for the beat. The light was exact, but the picture before it was skipped, and the owner saw the movement stop briefly in almost every bar.

  If a cue is due within one picture of the beat, the light goes into the cue's picture instead. The light may then be up to 67 ms late, because the show's own timing comes first.
- **On Bluetooth, the LED lights only if on and off both fit before the next picture.** So it works on still pictures and stays dark in a moving scene.
- **Bars are not guessed for Wokal.** When Wokal sends beats, it also says which ones start a bar. Its loud moments (`onsets`) do not, so there is no light.

## Rejected

- **Mixing the cover's colours with the scene's own.** Half neon and half cover gives a colour that neither has.
- **A fade on Bluetooth.** An LED there has one brightness for its colour. Instead, LEDs switch in a scattered order, as the album's colours do.
- **numpy.** Home Assistant does not ship it with this integration's requirements, and plain Python draws a picture in under 1 ms on the owner's Mac.
- **Making the picture sharper or softer with a filter afterwards.** An earlier prototype mixed each picture with the ones before and after it (14 %, 72 %, 14 %). The owner turned that down on the curtain, because contours looked blurred or doubled.
- **A change of 0.35 s between looks**, as the plan first said. After two full runs on the curtain, the owner chose 0.65 s.

## Consequences

- A look that fades in starts to change on the cue and is complete 0.65 s later. Looks used to be complete on the cue.
- Bluetooth sends at most 79 changed LEDs in one message. At the slower speed profiles, a new scene therefore takes longer than 1.5 s to arrive.
