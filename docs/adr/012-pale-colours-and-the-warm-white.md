# 012: Pale colours are a mix of two whites and a pure hue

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

The owner then matched the warm white with covers. The gold letters of one cover and the cream wall of another look like
it, and the grey wall of a third should be a mix of the two whites. The first rule, at most a third of white LEDs among
the coloured ones, had left all three yellow or orange.

## Decision

- **A colour is mixed from light, the way the LEDs mix it.** Curtain Studio works out how much warm white and cool white
  the colour contains, and which pure hue remains. The lit LEDs are divided in that proportion.
- **The warm white counts as the colour of those gold letters:** red 230, green 217, blue 185.
- **A small leftover hue is dropped.** Next to the warm white, a hue that makes up less than a quarter of the mix gets no
  LEDs. The cream wall has a little more than that, and the owner sees it as the warm white itself. Next to the cool
  white, the limit is a tenth.
- **The mix starts from the cover's own colours.** Wokal's projector page makes them up to 1.9 times more saturated, and
  the album colours used to do the same. That turned the cream wall into full orange before the curtain received it.
- **The white LEDs stay in place for the whole song,** like the dark ones (docs/adr/010). Nothing blinks.
- **This applies to the look `ground`,** which covers Wokal's colours and the album colours. Images and GIFs keep their
  own conversion, with settings the owner chooses.

## Rejected options

| Option | Why rejected |
|---|---|
| At most a third of white LEDs | It kept the gold letters gold, but the owner sees them as the warm white. |
| Decide by hue: a pale, warm colour becomes the warm white | A cover with pink, yellow and mint turned all white. |
| Spread the hues apart, so a cover of one hue shows several | The curtain would show colours the cover lacks. |
| Show a pale colour with the curtain's solid-colour command | It can show pale colours, but only one for all LEDs. |

## Consequences

- A cover without strong colours looks still. During a song only the coloured LEDs change, and a beige or grey cover has
  none. White LEDs could shift slowly between warm and cool, but an LED jumps from one to the other, and the owner
  dislikes single LEDs that jump.
- Wokal must send the cover's own colours. Its branch `curtain-colours` still sends the more saturated ones, so the
  cream wall stays orange there until that changes. `tools/try_on_curtain.py` sends the cover's own colours.

## Open

- So far, the mix has only been seen in a drawn preview. White LEDs may be brighter than coloured ones, so the real
  curtain may show too much white.
- The colour test ran on only one curtain, and the other one may handle 253 differently. Running the colour test on it
  will show this.
