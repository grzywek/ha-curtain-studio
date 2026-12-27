// Draws a few pictures with the JavaScript prototype of the song scenes, to compare the Python port with
// (custom_components/curtain_studio/prelude_rgb.py, tests/test_prelude_rgb.py). The prototype is not in this repository.
//
//   node tools/prelude_reference.mjs <path>/prelude_rgb.mjs > tests/fixtures/prelude_rgb.json
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const { STYLES, frame, profile, coverPalette } = await import(pathToFileURL(resolve(process.argv[2])));
const beats = [[8, 1], [8.46, 0], [8.91, 0], [9.38, 0], [9.85, 1]];
const boards = [{ feeds: 2, led_boost: 1.5, firstLeft: true }, { feeds: 1, led_boost: 2.5, firstLeft: false }];
// Invented covers: each colour as often as its fourth number says.
const covers = {
  warm: [[230, 120, 30, 60], [250, 190, 90, 25], [120, 50, 10, 15], [240, 240, 238, 20]],
  three: [[241, 80, 62, 10], [254, 175, 63, 9], [54, 32, 220, 8], [5, 5, 5, 30]],
  one: [[200, 20, 20, 40]],
  grey: [[100, 100, 100, 40], [0, 0, 0, 20]],
};
const pixels = (cover) => cover.flatMap(([r, g, b, n]) => Array(n).fill([r, g, b]).flat());
const palettes = Object.fromEntries(Object.entries(covers).map(([name, cover]) => [name, { pixels: cover, palette: coverPalette(pixels(cover)) }]));
// Free movement, just after a first beat (as after a jump into the song), and between beats on the other board.
const moments = [[37.3, false, null, 0], [8.13, true, "three", 0], [9.52, true, null, 1]];
const retired = ["butterfly", "saturn", "highway", "ribbons"]; // the prototype still has these four (docs/adr/026)
const cases = STYLES.filter((style) => !retired.includes(style)).flatMap((style) => moments.map(([t, withBeats, cover, board]) => ({
  style, t, beats: withBeats, cover, board,
  frame: Buffer.from(frame(style, t, {
    beats: withBeats ? beats : [], palette: cover && palettes[cover].palette, device: profile(boards[board]),
  })).toString("base64"),
})));
const line = (value) => JSON.stringify(value);
process.stdout.write(`{"beats": ${line(beats)},\n "boards": ${line(boards)},\n "covers": ${line(palettes)},\n "frames": [\n${cases.map(line).join(",\n")}\n]}\n`);
