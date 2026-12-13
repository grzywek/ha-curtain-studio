# 009: A curtain's visible area and mirror, and where each picture goes

Date: 2026-12-13. Status: accepted.

## Context

The owner's home curtain hangs in a window. From the road only part of it shows, and pictures read mirrored,
because the curtain faces into the room. He asked for four things:

- a visible area, for example 15×15 of the 20×20, so he can plan what the curtain shows for that part only;
- a mirror switch, so pictures and text read correctly from the road;
- a size, position and mirror for each picture or animation in a playlist;
- *Duplicate playlist*.

## Decisions

### Each curtain has a view

The view is stored under `view` in the curtain's config entry options:

| Key | Meaning | Default |
|---|---|---|
| `x`, `y`, `width`, `height` | The visible area as the audience sees it, at least 3×3. | 0, 0, 20, 20 |
| `mirror` | The audience watches from behind, so the LEDs get every row reversed. | false |
| `flip_vertical` | The curtain hangs upside down. | false |
| `size` | How a 20×20 picture fits the area. `fit` shrinks it to fill the area. `original` uses one LED per pixel and cuts off the edges. | `fit` |

The page saves the view through `curtain_studio/curtain_view/save`.

If a stored view cannot be read, the curtain shows the whole matrix and logs a warning. The stored value stays as it
is, for the owner to fix.

### One rule places every frame: `view.to_curtain`

`CurtainEngine.send` and `upload_plan` call it on every frame. As a result, effects, the gallery, text, playlists, the
schedule and music shows follow the view without knowing about it. Sources draw what the audience should see.

Two uploads skip the rule (`raw=True`), because their frame is already what the LEDs need:
- re-sending the picture already on the LEDs (a brightness change);
- the speed test, whose border checks the whole matrix.

### A placement is `{"size", "x", "y", "mirror"}`

- `size`: `fit`, `original` or a side of 3 to 20 LEDs.
- `x`, `y`: the picture's top-left corner as the audience sees it. When they are unset, the picture is centred in the
  area.
- `mirror`: overrides the curtain's setting.

Pixels outside the area stay off.

Any action may carry a `place`, and a saved library item keeps the one its action has. A playlist step's `place`
overrides the item's, key by key. A key that is unset follows the curtain.

### Shrinking keeps pixel art readable

Each old pixel lands in the new pixel its centre falls in. A new pixel takes the colour with the most votes; a dark
pixel's vote counts 0.3, a lit one's 1. Down to half size (10×10) at most four old pixels share a new one, so single
lit pixels and one-pixel lines always survive. Colours are not mixed. Dark details inside a lit shape, such as a
snowman's buttons, can disappear; for such pictures the owner picks *original*.

Three options were rejected:
- nearest-neighbour sampling, because it drops every fourth row and column at 20→15;
- averaging, because a colour byte is a hue, so the average of two hues is a third colour;
- weighing each old pixel by how much of a new pixel it covers, because a pixel split over two new pixels can lose
  in both (216 of 400 single pixels vanished at 11×11).

### Text is drawn at the size of its box instead of being shrunk

This applies to text and live text. `action_source` takes a `canvas`, and the engine passes the box the placement
gives: the visible area for `fit`, 20×20 for `original`, or the square of a numeric size.

Effects, clocks, Home screens, gallery pictures and GIFs draw at 20×20 and are shrunk. Rewriting the 53 effects to
draw at any size was rejected for now.

### The Draw tab saves drawings with `{"size": "original", "x": 0, "y": 0}`

A drawing stays where it was drawn. The Draw canvas dims the hidden part.

### Mirroring turns the curtain's own movements around too

When the effective mirror is on, left and right swap, and so do Loop left and Loop right. When the curtain hangs
upside down, up and down swap. Without these swaps, scrolling text would run backwards when seen from the road.

An item's own `mirror` turns its picture around inside the visible area, so the picture stays in the area.

### The curtain's own movements still cross the hidden part

Loop left, Slide down and the other movements move the whole 20×20 picture inside the curtain itself. A moving
picture therefore passes through the hidden part. The view editor and the stage's movement label say so.

Scrolling inside the area in software was rejected, because every step would be an upload of 0.3 to 3 s.

### Delta uploads compare the LEDs' pictures

`last_frame` is the picture after placing, so a delta sends exactly the LEDs that change. A smaller area means fewer
LEDs change.

### The stage shows the curtain as seen from the road

The stage is the live preview at the top of the page. It reverses the LEDs' picture when the curtain is mirrored,
and dims the hidden part. A button switches to the view from the room.

Previews come from the server already placed (`preview_action` with `curtain` and `place`). The page therefore holds
no copy of the placing rule. It only turns the picture around for display.

### Duplicate playlist copies every step

`Library.duplicate_playlist` (websocket `curtain_studio/playlist/duplicate`) copies the steps with their placements,
the loop and the shuffle setting. The copy is called "<name> (copy)", then "(copy 2)" and so on, unless a name is
given. The limit of 50 playlists applies.

## Known gaps

- The budget checker (`budget.cue_costs`) estimates a show's delta uploads from unplaced frames. A full upload sends
  all 400 LEDs either way. A delta of a placed frame usually changes fewer LEDs, so the estimate errs on the slow
  side.
- No one has checked yet how shrunk pictures look on the real curtain.
