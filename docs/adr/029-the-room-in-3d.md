# 029: The room in 3D, as a preview and live

Date: 2026-12-28. Status: accepted for the preview and the live view. docs/adr/033 decides how the lights work in real shows, and their three lighting modes.

## Context

The owner is about to buy room lights that will play along with the curtain: LED strips under the cupboards and the projection screen, and Hue bulbs for the five sockets in the ceiling, three of them at first. He asked for a 3D model of his living room, so that he can try out light positions, see our ideas with real songs, and later see what is really shining in the room. He also wants to show the preview to friends.

The preview is only useful if its light behaves like real light. A strip under a cupboard lights the wall below it, a red curtain tints the whole room, and a 400 lm bulb is far brighter than the curtain.

## Decision

- **The room is data.** A room file (`docs/room-file.md`) lists boxes, materials, lights and views in metres. The panel stores one. The repository includes an invented room as an example. The owner's own room, and the photos it was measured from, stay out of the repository.
- **Our own renderer in WebGL 2, without a library** (`frontend/room_gl.js`). The panel has no build step and no dependencies.
- **Light is calculated once, then mixed while a song plays.** When the room opens, the graphics card traces the light from each part of the curtain, each part of a strip and each lamp, with shadows and four reflections. This takes a few seconds and creates one light map per part. Each frame then only adds up the maps in the current colours, which takes about 2 ms on the owner's Mac when no other program is using the graphics card. How many maps the graphics card can draw at once differs between devices, so the page tries it out first. The speed on a phone has not been measured.
- **The colours of a show are drawn a little richer than calculated.** The owner found the calculated ones pale. The room's normal lamps keep their calculated colours (`RICH` in `frontend/room_gl.js`). Until a song starts, the show's bulbs shine white, as normal lamps do.
- **Mirrors show the room.** The owner's hallway has a mirror as high as the wall, and a strip above it seems twice as long. When a mirror is in the picture, and only then, the page draws the room a second time, as seen from behind the mirror. Mirrors also pass on light that other surfaces reflect. Light that travels straight from a lamp or the curtain to a mirror and on into the room is left out, because the owner's lights hardly shine into the mirror.
- **A picture that flows out of the curtain keeps to the beat.** Each light repeats what the curtain's edge showed a little earlier. The picture flows 6.4 m per beat, and the start of each light is rounded to a beat or to halfway between two. At first, the delay was counted in seconds (2.2 m a second). A strip 3.2 m from the curtain then changed about 1.45 s after the curtain, at no fixed point of the beat, and the owner saw it as late.
- **A strip is 1 cm wide when its light is calculated, and its position decides how far the light gets.** As a thin line, it threw hard-edged shadows. In the owner's trough, a strip close behind the lip lit the ceiling only 8 cm beyond the lip. The preview now has it on the back wall of the trough, with its LEDs facing the hallway. There it lights the ceiling as far as the opposite wall.
- **A song can bring its own light** (added 2026-12-29). The preview reads lights files (docs/lights-format.md) and lists them before the ideas, which are the light effects it makes itself from the curtain's pictures. A song starts with its first lights file. If the file does not name a lamp, that lamp plays the idea “The picture flows out”, so a strip added in the preview still shows something. For real lamps, the format asks for such a lamp to stay dark. Before 2.34.0, only `tools/room-preview` read lights files, and the tab Room showed ideas for every song, even one with a designed light. The tab now gets the lights files from Home Assistant, and a song's preview under Music can open the song there.
- **The lighting mode is a switch beside the play button.** The light takes a second to change over. The ideas adapt to the mode as well. In normal they are what they were before.
  - Calm: they follow several seconds of the song at once and always keep some light in the room.
  - Party: they are nearly dark between beats, and each beat strikes all lights at the same time. In a first version, the beat travelled through the room with the colours. The lights lit up one after another, and the room never got dark.
- **A slow lamp gets its commands chosen from the whole song.** A Hue bulb takes four commands a second, so a flash of 0.1 s mostly falls between two. The preview therefore looks ahead and chooses:
  - The strongest change gets its moment first. Changes on a beat count 1.5 times as much.
  - A flash gets two commands: one to change the light and one to change it back. If there is no room for both, the flash is left out.
  - Two commands can be 0.19 s apart, but in any four seconds there are about 16 at most.

  The ideas use the same choice in party, but not in calm and normal, because the owner likes how they look there.
- **One song can have several choreographies**, its own and universal ones, with a picker beside its title. The songs are in a list with a search field, because the owner wants to try all of them, about 40 songs.
- **Lights have their brightness in lumens and the delay of their connection.** A Hue bulb through Home Assistant gets four commands a second, a WLED strip thirty. The preview shows that delay, because an idea that works on a strip can fail on a bulb.
- **Photos provide only the materials.** Pieces of surfaces, such as floorboards, cupboard doors, cloth and a painting, are cut out of photos and straightened, and the original lighting is removed. The room file stores them as images. Furniture gets rounded edges, and cushions get a cushion shape.
- **Furniture can be a mesh, with simple boxes used to calculate its light.** The owner has the maker's model of his stools. For his sofa he has only pictures, so a script of his builds its mesh. A mesh has tens of thousands of triangles, too many for tracing light. Instead, a few boxes (`blocks`) in the same place cast the shadow and reflect light. The light on the mesh itself is calculated at points all over it, 2 to 3 cm apart, and each corner mixes the three nearest. Cushions work the same way. A tool in the repository turns OBJ and GLB files into models. The models themselves stay out of the repository, because their licences may forbid sharing them.
- **You walk by clicking the floor.** The camera glides to that spot. If you click furniture, it goes to the nearest free place beside it. Drag to turn your head. With two fingers on a touchpad you can walk or turn, but only one of them per movement. Walking stays level wherever you look. Before, the wheel moved the camera along its line of sight, so it was easy to drift to the floor or the ceiling and get lost. A plan in the corner shows where you are, and buttons let you walk, turn and change the height. The rules are in `frontend/room_walk.js`, which contains no drawing code, so tests can check them.
- **The page for friends is a folder of encrypted files.** `tools/room-preview/publish.mjs` encrypts the room, the choreographies and the recordings with a password (PBKDF2 and AES-GCM), and the browser decrypts them. The page works on any web server with HTTPS, without which browsers do not decrypt, and it does not contact Home Assistant. Anyone who knows the address can download the files and try passwords, so a long password is safer. The script accepts 5 characters or more; the owner lowered this from 12. The folder stays out of the repository.
- **Live shows only what is known.** The curtain's picture comes from its engine, and a lamp's colour from Home Assistant. There are two special cases:
  - If the curtain cannot be reached or plays one of its built-in scenes, whose pictures it makes itself, the room shows it dark and the page says why.
  - If a light is not in Home Assistant yet, it plays the chosen idea with the curtain's colours but without the beat, because the curtain's live picture does not say where the beats are. Its row says that it is not in Home Assistant.

## Rejected

- **Reading OBJ and GLB files in the panel:** someone has to choose the units, the parts and the boxes once, at a computer. After that, the room file contains everything.
- **A password that only the page's code checks:** anyone who found the files' addresses could still open them.
- **Leaving the password to the web server:** the setup differs between servers, and some offer no password. The owner has not said where the page will be. A server's own password can still be added on top.
- **Three.js or another 3D library:** it would be the panel's first dependency, and it has no reflected light of its own.
- **Taking a mesh's light from its boxes:** built and replaced on 2026-12-28. Where two boxes met, neighbouring triangles took their light from different boxes. On the stools, that drew black teeth along the crease between seat and back.
- **Calculating reflected light for every frame:** too slow on a phone.
- **Projecting whole photos onto the model:** built and dropped on 2026-12-28. It looked right only from where the photographer had stood. From anywhere else, everything whose shape differed from the model was smeared: cushions lay across the wall, and the edge of the bar lay on the cabinet.
- **An address for an image in the room file:** opening somebody else's room would make the browser contact a server of their choice. Images have to be inside the file.
