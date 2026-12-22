# 012: Pale colours are a mix of coloured and white LEDs

Date: 2026-12-23. Status: accepted.

## Context

The owner played a song with a beige cover, and the curtain showed orange. Each LED gets one byte for its colour. That
byte has no room for how pale or dark the colour is, so beige, brown and skin all became the same full orange.

Curtain Studio used the values 0 to 180, 254 and 255. Nobody knew what the curtain does with 181 to 253. The action
`curtain_studio.color_test` sent each of these values to one of the owner's curtains, below a row of usual colours for
comparison, and the owner took a photo:

| Value | What the LED shows |
|---|---|
| 0 to 180 | a hue, in steps of 2 degrees |
| 181 to 252 | the same hues as the values 1 to 72 |
| 253 | a warm white |
| 254 | off |
| 255 | a cool white |

## Decision

- **The paler a colour, the more of its lit LEDs are white.** From a few steps away, the white LEDs should blend with the
  coloured ones. A full colour gets no white LEDs. In the coloured parts of a picture, about a third of the lit LEDs are
  white at most. In a trial with up to 60 %, the gold letters on a cover turned white.
- **Warm colours mix with the warm white, and other colours with the cool white.** Grey with a warm tint also becomes
  warm white.
- **The white LEDs stay in place for the whole song,** like the dark ones (docs/adr/010). Nothing blinks.
- **This applies to the look `ground`,** which covers Wokal's colours and the album colours. Images and GIFs keep their
  own conversion, with settings the owner chooses.

## Rejected options

| Option | Why rejected |
|---|---|
| Move the hues apart, so that a cover of one hue shows several | The curtain would show colours the cover lacks. |
| Show a pale colour with the curtain's solid-colour command | It knows pale colours, but only one for all LEDs. |

## Open

- So far, the mix has only been seen in a drawn preview. White LEDs are brighter than coloured ones, so the share of
  white may be too high on the real curtain.
- The test ran on one curtain. The other one may handle 253 differently. The colour test shows it there, too.
