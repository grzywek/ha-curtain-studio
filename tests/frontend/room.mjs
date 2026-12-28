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
/** The stool of the test room alone on its floor, and `on` it another box: where it is, which way it looks, and what light its corners take. */
function stoolOf(on = []) {
  const { vertices, indices, stride, faces, size } = buildScene(readRoom({ ...room, boxes: [room.boxes[0], ...on], rods: [], drawings: [], lights: [] }), 256);
  const corners = Array.from({ length: vertices.length / stride }, (_, i) => [...vertices.slice(i * stride, (i + 1) * stride)]).slice(4 + 20 * on.length); // the floor has four, a box that stands on something twenty
  const floor = faces.find((f) => f.box === 0).chart, shade = LAYOUT.slice(0, 6).reduce((a, b) => a + b) + 2;
  const onFloor = (c) => c[6] * size > floor.x && c[6] * size < floor.x + floor.w && c[7] * size > floor.y && c[7] * size < floor.y + floor.h;
  let outwards = 0, triangles = 0;
  for (let i = 0; i < indices.length; i += 3) {
    const at = [0, 1, 2].map((k) => corners[indices[i + k] - (4 + 20 * on.length)]);
    if (at.includes(undefined)) continue;
    const [u, w] = [1, 2].map((k) => [0, 1, 2].map((d) => at[k][d] - at[0][d])), n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]];
    triangles++;
    if (n[0] * at[0][3] + n[1] * at[0][4] + n[2] * at[0][5] > 0) outwards++;
  }
  const span = [0, 1, 2].map((k) => [Math.min(...corners.map((c) => c[k])), Math.max(...corners.map((c) => c[k]))]), of = (test) => [...new Set(corners.filter(test).map((c) => Math.round(c[shade] * 100) / 100))];
  return {
    span, triangles, outwards, top: of((c) => c[1] > 0.48 && c[4] > 0.9), foot: of((c) => c[1] < 0.01),
    footOnFloor: corners.filter((c) => c[1] < 0.01).every(onFloor), topOnFloor: corners.filter((c) => c[1] > 0.48).some(onFloor),
  };
}
/** From which face of which box the last thing in a small room takes most of its light: ["1", "+x"] is the right side of the second box. */
function lightOfTheLast(file) {
  const { vertices, stride, faces, size } = buildScene(readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [4, 2.5, 3] }], materials: { m: { color: "#808080" } }, ...file }), 256), last = [...vertices.slice(-stride)];
  const most = [12, 13, 14].reduce((a, b) => (last[b] > last[a] ? b : a)) - 12, [x, y] = [last[6 + most * 2] * size, last[7 + most * 2] * size];
  const face = faces.find(({ chart: c }) => x >= c.x && x <= c.x + c.w && y >= c.y && y <= c.y + c.h);
  return [String(face.box), ["+x", "-x", "+y", "-y", "+z", "-z"][face.side]];
}
/** One triangle at the right end of a sofa of two metres, as in a fold, that looks to the left. */
function fold() {
  const bytes = new Uint8Array(3 * 14 + 6), at = new Uint16Array(bytes.buffer, 0, 9);
  at.set([65000, 20000, 30000, 65000, 40000, 30000, 65535, 0, 65535]);
  new Uint16Array(bytes.buffer, 30, 3).set([0, 1, 2]);
  new Int8Array(bytes.buffer, 36, 9).set([-127, 0, 0, -127, 0, 0, -127, 0, 0]);
  bytes.fill(255, 45);
  return { size: [2, 0.4, 0.8], points: 3, parts: [{ name: "cloth", triangles: 1 }], blocks: [{ at: [-1, 0, -0.4], size: [2, 0.4, 0.8] }], data: btoa(String.fromCharCode(...bytes)) };
}
const nearest = {
  fold: lightOfTheLast({ models: { sofa: fold() }, objects: [{ model: "sofa", at: [2, 0.1, 1.5], materials: { cloth: "m" } }] }),
  poster: lightOfTheLast({ boxes: [{ at: [-0.1, 0, 0], size: [0.1, 2.5, 3], material: "m" }, { at: [0, 1, 1], size: [0.012, 1, 0.7], material: "m" }], drawings: [{ at: [0.012, 1.1, 1.6], right: [0, 0, -1], up: [0, 1, 0], areas: [{ rect: [0, 0, 0.5, 0.7], color: "#ff0000" }] }] }),
};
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
  nearest, stool: stoolOf(), covered: stoolOf([{ at: [2, 0.49, 1], size: [1, 0.2, 1], material: "wall" }]), verdicts, shares, bad, uv: [Math.min(...uv), Math.max(...uv)], stride: scene.stride === LAYOUT.reduce((a, b) => a + b), patterns: PATTERNS, ideas, live, example, exampleRoom: EXAMPLE_ROOM,
  open: { round: openEdges({ size: [0.05, 0.2, 0.4], shape: "round", round: [0.026, 0.075, 0.1], puff: 0.012 }), even: openEdges({ size: [1, 0.4, 0.9], shape: "round", round: 0.03, puff: 0.008 }), pillow: openEdges({ size: [0.5, 0.4, 0.15], shape: "pillow" }), border: openEdges({ size: [0.5, 0.4, 0.15], shape: "pillow", rim: 0.03 }) },
}));
