# The room file

A room file describes a room for the panel's **Room** tab (docs/adr/029): its walls, furniture and lights, and the places to look from. It is a JSON file that you open and save under *Files* in the panel. For a small complete example, see `frontend/room_example.js`.

- **Positions and lengths** are in metres, as `[x, y, z]`: x runs along the room, y goes up and z runs across the room.
- **Colours** are written as `"#rrggbb"`.
- **Checks:** both the page (`readRoom` in `frontend/room_scene.js`) and the server (`check` in `room.py`) check the file. `tests/fixtures/room_files.json` tests both with the same cases. Unknown keys are kept.
- **Required:** `version` and `spaces`. In every object, the keys in the tables are required unless the text calls them optional.

| Key | What it is |
| --- | --- |
| `version` | `1` |
| `name` | The room's name |
| `spaces` | The boxes of air that make up the room: `{at, size}`. Only surfaces that touch this air are drawn and lit. |
| `materials` | By name: `color`, and optionally `pattern`, `gloss` (0 to 1), `scale` (above 1 makes the pattern finer), `image` and `covers` |
| `images` | By name: pictures stored in the file (`data:image/jpeg;base64,…`, also PNG and WebP). At most 48, and 3 MB in total as they are written in the file. |
| `boxes` | Walls and furniture, see Boxes |
| `rods` | Thin bars in any direction, such as table legs: `{from, to, width, material}`. They cast no shadow. |
| `drawings` | Lines, areas, discs and pictures on a surface, see Drawings |
| `lights` | See Lights |
| `views` | Places to look from: `{id, name, eye, look, fov}`. `fov` is the height of the picture in degrees. With `outside: true`, the camera may be outside the room. |
| `sockets` | How many bulbs you have for a group of lights: `{group, bulbs, name}`. `group` is the `group` of those lights. The page warns you when more are switched on. |

## Materials

- `pattern` is drawn by the page: `plain`, `planks`, `wood`, `fabric`, `blind`, `battens`, `metal` or `rug`.
- `image` replaces the pattern.
- `covers` is the size of the image in metres, `[width, height]`. Beyond that size, the image repeats, mirrored.
- `color` should be the image's mean colour, because reflected light uses it.

With the pattern `planks`, an image shows four boards side by side, each 19.3 cm wide and 70 cm long. The page lays a floor from them in varying order.

## Boxes

Only `at`, `size` and `material` are required.

| Key | What it is |
| --- | --- |
| `at`, `size` | The corner with the smallest x, y and z, and the three lengths |
| `material`, `faces` | The material, and different ones for single faces: `{"+x": "name"}` with `+x`, `-x`, `+y`, `-y`, `+z`, `-z` |
| `turn` | Rotation around the vertical line through the box's middle, in degrees. A positive number turns +x towards −z. |
| `shape` | `box` (the default), `round` for rounded edges, or `pillow` for a cushion whose front faces along z |
| `round` | The radius of the edges: one number, or one for each axis |
| `puff` | How far the faces of a round box bulge, in metres |
| `lean` | How far a cushion leans for each metre of height. A negative number leans it towards smaller z. |

Shadows always use the plain box shape.

## Drawings

A drawing lies on a face. `at` is its origin, and `right` and `up` are its directions. Everything in it is measured in metres from the origin:

| Key | Contents |
| --- | --- |
| `lines` | Lists of points, with `width` and `color` |
| `areas` | `{rect: [x, y, width, height], color}` |
| `discs` | `{at, r, color}` |
| `pictures` | `{rect, image}` |

## Lights

Every light has an `id`, a `kind` and `lumens`. Its kind decides which other keys describe it:

| Kind | Keys |
| --- | --- |
| `curtain` | `at`: the first LED (top left, seen from the room). `right`: from the first to the last LED of a row. `down`: from the top to the bottom row. At most one curtain per room. |
| `strip` | `from` and `to`, and optionally `facing` (a direction, down if missing) and `parts`: the number of colours per metre (14 if missing) |
| `spot` | `at`, and optionally `aim` (a direction, down if missing) and `beam`: the full angle, in degrees, at whose edge it is half as bright as in its middle (38 if missing) |
| `screen` | A projected picture: `at`, `right` and `down`, as for the curtain |

Optional keys for every light:

| Key | What it is |
| --- | --- |
| `name`, `note` | What the list of lights shows |
| `on` | `false` when the preview starts with this light switched off |
| `group` | The group that `sockets` counts |
| `strength` | How much of its light it uses in a show, 0 to 1 |
| `link` | How fast it can follow, by its connection: `direct` (by wire), `wled`, `hue_fast` (the fast mode of a Hue bridge) or, the slowest, `hue` (through Home Assistant) |
| `entity` | Its `light.…` in Home Assistant, for *Live* |
| `white` | The colour of the lamp's white |
| `show` | `show: false` for a lamp that takes no part in shows |

For the curtain, `curtain` says which of your curtains hangs in this room. It is the curtain's address, as Curtain Studio's actions take it, and the tab writes it when you choose the curtain there.
