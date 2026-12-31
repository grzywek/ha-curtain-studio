# 044: The lights follow the television

Date: 2026-12-30. Status: accepted, and changed the same evening after the owner had seen it in his room.

## Context

The owner watches TiviMate channels and YouTube on a projector with Google TV. He asked for light that fits the picture, "above all the colours", starting with the most basic version. All of Curtain Studio should take part: the curtain, the strips and the lamps.

Everything he watches comes from apps on the projector. Nothing is connected by HDMI, so there is no cable where a box could read the picture.

An app on the projector can capture the screen instead. The owner tried Universal Ambient Light, which is free on Google Play. It picked up colours from TiviMate and from some YouTube videos, but other YouTube videos gave only white light. Those are probably HDR videos: many devices draw them on a separate layer that no app can see.

## Decision

**The app sends its pictures to Curtain Studio, and Curtain Studio makes the light.** The app could send directly to WLED and Hue. But then two programs would control the same strip, which makes it flicker, and the app knows nothing about music.

- **`tv_pictures.py` receives the pictures.** It supports the part of Hyperion's network protocol that the app uses. The protocol sends the whole picture, and the app needs only an address. A second app for Android TV, Hyperion Android Reborn, supports it too, so the owner can switch apps. No Python package is added.
- **The port is closed until the owner switches the feature on.** The protocol has no password. The first device that then sends a picture is treated as the projector, and only its address may send. If another device tries, the page asks whether to use that one instead. When the owner switches the feature off, the port stays open as long as the projector is connected, so that switching on again takes no time.
- **`tv_light.py` turns a picture into light.** Each light shows the part of the picture nearest to it, based on the screen and light positions in the room file:
  - the strip under the screen shows the bottom edge, from left to right
  - the curtain by the window shows the left side
  - the strip in the hallway shows the right side

  Lights further from the screen show a wider part and follow more slowly.
- **The light is a glow, not a copy of the picture: clear colours where the picture has a colour, soft white where it is mostly white.**
  - The more white exceeds colour in the part of the picture that a light sees, the whiter the light.
  - White gives half the light of a colour, with a touch of the strongest colour near it.
  - Dim scenes are brightened a little. A black picture leaves the room dark.
  - Black bars around a film are ignored.
- **The owner found this balance on the first evening, after two other approaches:**
  - 2.37.0 showed the average of the picture with half of its white, and 2.37.1 with a tenth. That was too much, because most television pictures are pale, and the strips' white LEDs outshone the colours. Any colour with some white in it turned the white LEDs on by at least one brightness step, while a strip that is set this dim has only a few steps of colour.
  - 2.37.2 to 2.40.0 showed no white at all. Under a film scene with a white table in the sun, the strip glowed amber.
- **The white LEDs give only as much white as the light needs.** One of their brightness steps counts as two steps of red, green and blue together. This ratio is an estimate from their power.
- **Clear colours are never mixed.** When a light sees several colours, it shows the strongest one: the one with the most coloured light in its part of the picture. It switches only when another colour is clearly stronger. Up to 2.37.2, a light averaged the colours it saw. The owner sent a photo of a news channel with a blue background and a yellow bar: some lights were pink, though nothing on the screen was. Blue and yellow average to grey, and since the light leaves white out, a little pink was all that remained of that grey.
- **The television has its own brightness** for the curtain, the strips and the lamps, because light in the room washes out the black in a projected picture. The curtain and the lamps start low.
- **The lighting mode decides only how fast the light follows.** It is slow in calm, where nothing goes dark suddenly, and faster in normal and party.

**The owner chooses which lamps follow the television.** Each lamp has a check box for it in the tab Room, and it is on at first. The owner asked for it on the first evening, because the ceiling lamps lit up the projection screen. During music, such a lamp plays as before.

**Music comes first.** A show takes the lights at once. The television gets them back ten seconds after the last show, or when the music has been paused for 15 seconds. When the music plays again, the show restarts.

**A lamp that is on as normal light stays as it is.** For example, the strip under the cupboards is also the owner's kitchen light. When somebody switches such a lamp off, it joins in. If somebody uses a lamp during a film, it is left alone until the television is switched off and on.

**Afterwards, the lamps return to what they were before.** The curtain fades out and switches off. If it was on before and follows the schedule, the schedule takes over again. All this also happens after a minute of black picture, for example in Netflix, which hides its picture from other apps. When a picture comes back, the lights follow it again.

**It is not a show.** Shows (`runner.py`) follow a song with a position and an end, and they need a curtain. The lamps should follow the television even without a curtain. `RoomLamps` plays both, so they reach the strips and lamps the same way.

## Consequences

- The app has to be started on the projector. After the projector restarts, Android may ask for permission again.
- Apps with copy protection stay black. This decision does not change that, and no way around the protection may be added.
- The light lags behind the picture by about 0.1 to 0.2 seconds, plus the smoothing. This is an estimate, not yet measured in the room.
- Lamps controlled through Home Assistant get about one update a second, because Zigbee takes only a few commands. Hue lamps get the picture's colours as a stream if their bridge is connected in the tab Room (docs/adr/043).

## Rejected

| Option | Why |
|---|---|
| The camera of Philips Hue (Play Screen Sync, 539.99 zł) | Only Hue lamps follow it, and it is made for televisions. |
| A box that reads HDMI (Hue Sync Box, or a splitter with HyperHDR) | Everything plays in apps on the projector, so it would need a separate player connected before the projector. |
| HyperHDR between the app and the lights | It is one more program that sends to the strips, and it knows nothing about music. |
| The API of the singing app (docs/adr/010) | It needs a key that capture apps cannot send, and every new picture would start a new show. |
| The app's own output for Home Assistant | It needs a token that gives access to the whole house. |
| What Home Assistant knows about the projector | It knows which app is open, but not the picture. |

## Open

- Some YouTube videos give only white light. The GitHub version of the app can read the picture from the projector's MediaTek chip. [Somebody got colours](https://github.com/vasmarfas/universal-ambient-light/pull/82) from an HDR video this way on a television with a chip of the same family. It needs Android's network debugging, which would have to stay on. That gives programs in the home network a way into the projector, so the owner has to decide.
- The projector has a camera for its autofocus. It is not known whether apps can use it.
- Later: brightness from the television's sound, and beats from music videos. The listener (docs/adr/023) does not hear this sound, because it does not pass through Music Assistant.
