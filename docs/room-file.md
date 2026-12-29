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
| `credits` | Optional. The people to credit for the models and images, as a list of up to 20 texts, each up to 200 characters long. The page shows them below its settings. |
| `spaces` | The boxes of air that make up the room: `{at, size}`. Only surfaces that touch this air are drawn and lit. |
| `materials` | By name: `color`, and optionally `pattern`, `gloss` (0 to 1), `scale` (above 1 makes the pattern finer), `image` and `covers` |
| `images` | By name: pictures stored in the file (`data:image/jpeg;base64,…`, also PNG and WebP). At most 48. Images and models together: at most 3 MB, as written in the file. |
| `models` | By name: pieces of furniture as meshes, see Models. At most 24. |
| `boxes` | Walls and furniture, see Boxes |
| `objects` | Where the models stand, see Models |
| `rods` | Thin bars in any direction, such as table legs: `{from, to, width, material}`. They cast no shadow. |
| `drawings` | Lines, areas, discs and pictures on a surface, see Drawings |
| `lights` | See Lights |
| `views` | Places to look from: `{id, name, eye, look, fov}`. `fov` is the height of the picture in degrees. With `outside: true`, the camera may be outside the room. |
| `sockets` | How many bulbs you have for a group of lights: `{group, bulbs, name}`. `group` is the `group` of those lights. The page warns you when more are switched on. |

## Materials

- `pattern` is drawn by the page: `plain`, `planks`, `wood`, `fabric`, `blind`, `battens`, `metal`, `rug` or `mirror`.
- `mirror` shows the room and passes on reflected light without loss. Its `color` says how bright the room looks in it. Mirrors in the same plane count as one. If mirrors in several planes are in the picture, only the one that takes up most of it shows the room, and the others have a plain colour.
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
| `rim` | The width of a cushion's flat border, in metres |

Shadows use plain boxes. A cushion's shadow uses a slightly smaller, upright box, moved to where the leaning cushion is.

## Models

A model is a mesh, for furniture that boxes cannot show. `tools/room-preview/model.py` makes one from an OBJ or GLB file:

```bash
python3 tools/room-preview/model.py stool.obj --block seat:-0.22,0.66,-0.2,0.44,0.07,0.4 > stool.json
```

- `--block` takes the part that the box belongs to, the corner of the box with the smallest x, y and z, and its width, height and depth. You can give several boxes.
- `--scale` corrects the size. The tool prints the size of the model; if it is wrong, the file is not in metres. For millimetres, add `--scale 0.001`.
- `--height` sets the height in metres, if that is the only size you know.

Some models come with a picture painted for them, such as the leaves of a plant. Choose GLB for these, because the file then contains the picture:

```bash
python3 tools/room-preview/model.py plant.glb --drop pot --height 0.35 --picture --images . > plant.json
```

- `--picture` keeps the picture in its place on the model.
- `--images` saves the pictures from the file in a folder. Put the picture into the room file as an image, and give its material `"covers": [1, 1]`.
- `--drop` leaves out a part.

The tool cannot read compressed GLB files (Draco or Meshopt), and the panel shows the transparent parts of a picture as solid.

Put the result into the room file under `models`. Then add one entry to `objects` for each place where the model stands:

```json
{"model": "stool", "at": [2.8, 0, 1.4], "turn": -90, "materials": {"seat": "tweed", "legs": "black"}}
```

| Key of an object | What it is |
| --- | --- |
| `model` | The name of the model |
| `at` | The position of the centre of its underside |
| `turn` | Rotation around the vertical line through `at`, as for boxes. Optional. |
| `materials` | A material for each part of the model. None may be missing. The tool lists the parts. |

The light on a model is calculated at points all over its surface, 2 to 3 cm apart. A mesh has too many triangles to cast a shadow or send light back into the room. Its `blocks` do that instead: invisible boxes in the places of its larger parts. A model without blocks casts no shadow.

| Key of a model | What it is |
| --- | --- |
| `size` | Width, height and depth |
| `points` | How many points it has, at most 65535 |
| `parts` | `{name, triangles}` for each part, in the order of the data |
| `blocks` | `{at, size, part}`, at most 20. `at` is measured from the centre of the model's underside. `part` names the part whose material the block uses. Optional. |
| `data` | The mesh in base64. `readModel` in `frontend/room_scene.js` describes its order. |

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
| `strength` | The share of its full light that the lamp uses in a show in the lighting mode Normal, from 0 to 1. Calm uses 70 % of this. The mode's setting *Brightness* makes the lamp darker or brighter than this. At 50 %, this value applies as it is. Without it, a strip or spot uses 0.12. |
| `party` | The same share for the mode Party, from 0 to 1. If you leave it out, Party uses 5 times `strength`, up to 1. |
| `link` | How fast it can follow, by its connection: `direct` (by wire), `wled`, `hue_fast` (the fast mode of a Hue bridge) or, the slowest, `hue` (through Home Assistant) |
| `entity` | The lamp's light in Home Assistant (`light.…`), used by *Live* and *Connect your lamps*. Choose the light in either one, and the tab Room writes it here |
| `white` | The colour of the lamp's white |
| `show` | `show: false` for a lamp that takes no part in shows |

For the curtain, `curtain` says which of your curtains hangs in this room. It is the curtain's address, as Curtain Studio's actions take it, and the tab writes it when you choose the curtain there.
