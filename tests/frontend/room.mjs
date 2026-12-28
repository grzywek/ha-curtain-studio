// What the 3D room's own code makes of tests/fixtures/room_files.json, as JSON for tests/test_room_frontend.py. It needs no browser.
import { readFileSync } from "node:fs";

const from = new URL("../../custom_components/curtain_studio/frontend/", import.meta.url);
const { LAYOUT, PATTERNS, buildScene, partsOf, readRoom } = await import(new URL("room_scene.js", from));
const { EXAMPLE_ROOM } = await import(new URL("room_example.js", from));
const { IDEAS, demoSong, ideaAt, placesOf } = await import(new URL("room_light.js", from));
const { curtainLight } = await import(new URL("tabs_room.js", from));
const { room, cases } = JSON.parse(readFileSync(new URL("../fixtures/room_files.json", import.meta.url), "utf8"));

function changed({ path, remove, value }) {
  const file = structuredClone(room), last = path.at(-1);
  if (!path.length) return file;
  const place = path.slice(0, -1).reduce((at, step) => at[step], file);
  if (remove) delete place[last];
  else place[last] = value;
  return file;
}
const verdicts = Object.fromEntries(cases.map((c) => {
  try {
    readRoom(changed(c));
    return [c.name, null];
  } catch (e) {
    return [c.name, `${e.constructor.name}: ${e.message}`];
  }
}));

// Every pixel of a light belongs to its parts exactly once, or the walls would get more or less light than the LEDs give.
const read = readRoom(room), shares = {};
for (const light of read.lights) {
  const sum = new Array(light.w * light.h).fill(0);
  for (const part of partsOf(light)) for (const [i, share] of part.shares) sum[i] += share;
  shares[light.id] = [Math.min(...sum), Math.max(...sum)];
}

/** Edges of a drawn thing that belong to one triangle only: a closed surface has none. */
function openEdges(box) {
  const alone = readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [3, 3, 3] }], materials: { m: { color: "#808080" } }, boxes: [{ at: [1, 1, 1], material: "m", ...box }] });
  const { vertices, indices, stride } = buildScene(alone, 128), seen = new Map();
  const at = (i) => [0, 1, 2].map((k) => Math.round(vertices[i * stride + k] * 1e4)).join();
  for (let i = 0; i < indices.length; i += 3)
    for (const [a, b] of [[0, 1], [1, 2], [2, 0]]) {
      const edge = [at(indices[i + a]), at(indices[i + b])];
      if (edge[0] !== edge[1]) seen.set(edge.sort().join("|"), (seen.get(edge.sort().join("|")) || 0) + 1);
    }
  return [...seen.values()].filter((n) => n === 1).length;
}
const scene = buildScene(read, 256), uv = [], bad = [...scene.vertices].filter((v) => !Number.isFinite(v)).length;
for (let i = 0; i < scene.vertices.length; i += scene.stride) uv.push(...scene.vertices.slice(i + 6, i + 12));

const song = demoSong(), ideas = {};
for (const { id } of IDEAS) {
  const values = placesOf(read.lights).flatMap((place) => [0, 1.3, 7.7].flatMap((t) => [...ideaAt(id, song, t, place)]));
  ideas[id] = [Math.min(...values), Math.max(...values)];
}

// The curtain in the tab Live.
const dark = new Array(400).fill(254), red = [...dark];
red[0] = 0; // the first LED, red
const rgb = new Array(1200).fill(0).fill(255, 0, 3), view = { flip_vertical: false, mirror: false };
const lit = (snap) => {
  const { picture, note } = curtainLight({ frame: red, level: 100, native: null, view, link: { available: true }, motion: null, ...snap });
  return { lit: picture.reduce((n, v, i) => (i % 3 === 0 && picture[i] + picture[i + 1] + picture[i + 2] > 0 ? [...n, i / 3] : n), []), first: [...picture.slice(0, 3)], note };
};
const live = {
  picture: lit({}), dimmed: lit({ level: 50 }), wired: lit({ frame: rgb }), mirrored: lit({ view: { ...view, mirror: true } }), upsideDown: lit({ view: { ...view, flip_vertical: true } }),
  away: lit({ link: { available: false } }), scene: lit({ native: { type: "scene", label: "Scene 4" } }), moving: lit({ motion: { x: 1 } }),
};

let example = null;
try {
  buildScene(readRoom(EXAMPLE_ROOM), 128);
} catch (e) {
  example = e.message;
}
console.log(JSON.stringify({
  verdicts, shares, bad, uv: [Math.min(...uv), Math.max(...uv)], stride: scene.stride === LAYOUT.reduce((a, b) => a + b), patterns: PATTERNS, ideas, live, example, exampleRoom: EXAMPLE_ROOM,
  open: { round: openEdges({ size: [0.05, 0.2, 0.4], shape: "round", round: [0.026, 0.075, 0.1], puff: 0.012 }), even: openEdges({ size: [1, 0.4, 0.9], shape: "round", round: 0.03, puff: 0.008 }), pillow: openEdges({ size: [0.5, 0.4, 0.15], shape: "pillow" }) },
}));
