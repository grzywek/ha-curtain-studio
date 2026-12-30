// What the 3D room's own code makes of tests/fixtures/room_files.json, as JSON for tests/test_room_frontend.py. It needs no browser.
import { readFileSync } from "node:fs";

const from = new URL("../../custom_components/curtain_studio/frontend/", import.meta.url);
const { LAYOUT, PATTERNS, buildScene, partsOf, readRoom } = await import(new URL("room_scene.js", from));
const { EXAMPLE_ROOM } = await import(new URL("room_example.js", from));
const { IDEAS, demoSong, ideaAt, makeSong, placesOf } = await import(new URL("room_light.js", from));
const { curtainLight, songsOf } = await import(new URL("tabs_room.js", from));
const { mirrorIn, mirrored, widest } = await import(new URL("room_gl.js", from));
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

// Strips of 1 to 40 pixels: how many of their parts have no pixel, and so no colour.
const strips = { ...room, lights: Array.from({ length: 40 }, (_, k) => ({ id: `strip-${k + 1}`, kind: "strip", from: [0, 1, 0], to: [1, 1, 0], parts: k + 1, lumens: 100 })) };
const short = readRoom(strips).lights.filter((l) => l.kind === "strip").map((l) => [l.w, partsOf(l).filter((part) => !(part.sum > 0)).length]);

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
/** The drawn corners of the models and cushions in a scene, each with the samples of the light map that it takes its light from: where they are and their share. */
function litCorners({ vertices, stride, position, size }) {
  const out = [], shade = LAYOUT.slice(0, 6).reduce((a, b) => a + b) + 2;
  for (let i = 0; i < vertices.length; i += stride) {
    const c = vertices.slice(i, i + stride);
    if (c[stride - 1] !== 2) continue;
    const from = [0, 1, 2].map((k) => {
      const at = (Math.floor(c[7 + k * 2] * size) * size + Math.floor(c[6 + k * 2] * size)) * 4;
      return { p: [...position.slice(at, at + 3)], kind: position[at + 3], share: c[12 + k] };
    });
    out.push({ i: i / stride, p: [...c.slice(0, 3)], n: [...c.slice(3, 6)], shade: Math.round(c[shade] * 100) / 100, from });
  }
  return out;
}
const apart = (a, b) => Math.hypot(...a.map((v, i) => v - b[i]));
/** How far off the light of a scene's models is taken at most (what is hidden is dark, wherever its light is from), whether it is all from samples, and how many of those are inside a box. */
function lightOf(scene) {
  const all = litCorners(scene).filter((c) => c.shade > 0.05).flatMap((c) => c.from.filter((s) => s.share > 0.01).map((s) => ({ ...s, far: apart(s.p, c.p) })));
  const inside = (p) => scene.room.boxes.some((b) => !b.turn && p.every((v, a) => Math.abs(v - b.centre[a]) < b.half[a] - 1e-4));
  return { corners: all.length, far: Math.max(...all.map((s) => s.far)), samples: all.every((s) => s.kind === 2), inside: all.filter((s) => inside(s.p)).length };
}
/** The stool of the test room alone on its floor, and `on` it another box: where it is, which way it looks, how dark it is, and where its light is from. */
function stoolOf(on = []) {
  const scene = buildScene(readRoom({ ...room, boxes: [room.boxes[0], ...on], rods: [], drawings: [], lights: [] }), 256), { indices } = scene;
  const corners = litCorners(scene), byNumber = new Map(corners.map((c) => [c.i, c]));
  let outwards = 0, triangles = 0, edge = 0;
  for (let i = 0; i < indices.length; i += 3) {
    const at = [0, 1, 2].map((k) => byNumber.get(indices[i + k]));
    if (at.includes(undefined)) continue;
    const [u, w] = [1, 2].map((k) => at[k].p.map((v, d) => v - at[0].p[d])), n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]];
    triangles++;
    edge = Math.max(edge, apart(at[0].p, at[1].p), apart(at[1].p, at[2].p), apart(at[2].p, at[0].p));
    if (n[0] * at[0].n[0] + n[1] * at[0].n[1] + n[2] * at[0].n[2] > 0) outwards++;
  }
  const middle = corners.filter((c) => c.p[1] > 0.48 && c.n[1] > 0.9 && Math.hypot(c.p[0] - 2.5, c.p[2] - 1.5) < 0.06);
  return { span: [0, 1, 2].map((k) => [Math.min(...corners.map((c) => c.p[k])), Math.max(...corners.map((c) => c.p[k]))]), triangles, outwards, edge, middle: [...new Set(middle.map((c) => c.shade))], light: lightOf(scene) };
}
const small = (file) => buildScene(readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [4, 2.5, 3] }], materials: { m: { color: "#808080" } }, ...file }), 256);
/** From which face of which box the last thing in a small room takes its light: ["1", "+x"] is the right side of the second box. */
function lightOfTheLast(file) {
  const { vertices, stride, faces, size } = small(file), last = [...vertices.slice(-stride)], [x, y] = [last[6] * size, last[7] * size];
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
const floor = { at: [0, -0.1, 0], size: [4, 0.1, 3], material: "m" }, cushion = { at: [1, 0.002, 1], size: [0.5, 0.4, 0.16], material: "m", shape: "pillow" };
/** How much of the floor under a box that hangs 2 mm above it counts as lit. */
function litUnder() {
  const { position, normal, size } = small({ boxes: [floor, { at: [1, 0.002, 1], size: [1, 0.4, 1], material: "m" }] });
  let lit = 0;
  for (let i = 0; i < size * size; i++) if (position[i * 4 + 3] === 1 && normal[i * 4 + 1] > 0.9 && Math.abs(position[i * 4 + 1]) < 1e-3 && [0, 2].every((a) => Math.abs(position[i * 4 + a] - 1.5) < 0.49)) lit++;
  return lit;
}
const light = {
  fold: lightOf(small({ models: { sofa: fold() }, objects: [{ model: "sofa", at: [2, 0.1, 1.5], materials: { cloth: "m" } }] })),
  cushion: lightOf(small({ boxes: [floor, { ...cushion, lean: -0.3, turn: 20 }] })), under: litUnder(),
  poster: lightOfTheLast({ boxes: [{ at: [-0.1, 0, 0], size: [0.1, 2.5, 3], material: "m" }, { at: [0, 1, 1], size: [0.012, 1, 0.7], material: "m" }], drawings: [{ at: [0.012, 1.1, 1.6], right: [0, 0, -1], up: [0, 1, 0], areas: [{ rect: [0, 0, 0.5, 0.7], color: "#ff0000" }] }] }),
  shadow: (({ centre, half }) => ({ centre, half }))(small({ boxes: [floor, { ...cushion, lean: -0.5 }] }).room.boxes[1]),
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

/** The songs of the tab Room with their choreographies and the light that was made for each: names, and what a file sent in pieces becomes. */
async function songsInTheRoom() {
  const file = [7, 1, 8, 2, 9], asked = [];
  const app = { ws: async ({ start, ...which }) => (asked.push(which), { start, piece: 2, total: file.length, data: btoa(String.fromCharCode(...file.slice(start, start + 2))) }) };
  const universal = [{ id: "tide", name: "Tide" }, { id: "reef", name: "Reef" }], song = { title: "One", artist: "Nobody", drawn: ["tide", "reef"], unavailable: { own: "none" } };
  const songs = songsOf(app, { universal, songs: [
    { ...song, key: "a", made: { lights: { designer: "a model" } }, plays: "own", lit: ["own", "reef"], unavailable: {} },
    { ...song, key: "b", made: null, plays: "reef", lit: [] },
    { ...song, key: "c", made: null, plays: "scene", drawn: [] },
  ] }, { makeSong: (s) => s, readLights: (buffer) => [...new Uint8Array(buffer)] });
  const [own, , reef] = songs[0].choreographies;
  return {
    songs: songs.map((s) => [s.id, s.choreographies.map((c) => [c.name, c.lights.map((l) => [l.name, l.designed])])]),
    file: await own.lights[0].load(), again: await reef.lights[0].load(), asked: [asked[0], asked.at(-1)], pieces: asked.length,
  };
}

/** A graphics chip that says it can draw into `says` maps at once, but does it only for `does`. */
function chip(says, does) {
  let drawn = 0;
  const known = { getParameter: () => says, drawBuffers: (list) => (drawn = list.length), checkFramebufferStatus: () => (drawn <= does ? "FRAMEBUFFER_COMPLETE" : "FRAMEBUFFER_UNSUPPORTED"), COLOR_ATTACHMENT0: 0 };
  return new Proxy(known, { get: (o, name) => (name in o ? o[name] : /^[A-Z]/.test(name) ? name : () => ({})) });
}
const together = [widest(chip(8, 8), 8), widest(chip(8, 4), 8), widest(chip(4, 4), 8), widest(chip(8, 1), 8)];

/** A mirror in two pieces on a wall that runs askew, and what a camera before it sees in it. */
function mirrorOf() {
  const turn = 40, a = (turn * Math.PI) / 180, side = [Math.cos(a), 0, -Math.sin(a)], out = [Math.sin(a), 0, Math.cos(a)], from = (s, y, off) => [2 + side[0] * s + out[0] * off, y, 1 + side[2] * s + out[2] * off];
  const piece = (y, high) => ({ at: [from(0, 0, 0.005)[0] - 0.5, y, from(0, 0, 0.005)[2] - 0.005], size: [1, high, 0.01], turn, material: "m", faces: { "+z": "glass" } }); // its face lies 1 cm before the wall
  const scene = buildScene(readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [4, 2.5, 4] }], materials: { m: { color: "#808080" }, glass: { color: "#e0e0e0", pattern: "mirror" } }, boxes: [piece(0.2, 1.5), piece(1.9, 0.4)] }), 256);
  const camera = { eye: [2.4, 1.4, 3.2], look: [2, 1.2, 1], fov: 66 }, aspect = 1.5, [mirror] = scene.mirrors;
  const dot = (p, q) => p.reduce((sum, v, i) => sum + v * q[i], 0), image = (p) => p.map((v, i) => v - 2 * (dot(p, mirror.n) - mirror.far) * mirror.n[i]);
  /** Where a point is in the camera's picture, worked out without a matrix. */
  const ahead = camera.look.map((v, i) => v - camera.eye[i]).map((v, _, d) => v / Math.hypot(...d)), right = [-ahead[2], 0, ahead[0]].map((v, _, d) => v / Math.hypot(...d));
  const up = [right[1] * ahead[2] - right[2] * ahead[1], right[2] * ahead[0] - right[0] * ahead[2], right[0] * ahead[1] - right[1] * ahead[0]], wide = Math.tan((camera.fov * Math.PI) / 360);
  const placed = (p) => { const to = p.map((v, i) => v - camera.eye[i]), far = dot(to, ahead); return [dot(to, right) / far / wide / aspect, dot(to, up) / far / wide]; };
  const { view, eye } = mirrored(camera, aspect, mirror), seen = (p) => [0, 1, 2, 3].map((r) => view[r] * p[0] + view[4 + r] * p[1] + view[8 + r] * p[2] + view[12 + r]);
  const off = Math.max(...[from(0.3, 1.1, 1.2), from(-0.4, 0.5, 0.3), from(0.1, 2, 2)].map((p) => { const q = seen(p); return apart([q[0] / q[3], q[1] / q[3]], placed(image(p))); }));
  const cut = (p) => ((q) => q[2] < -q[3])(seen(p));
  return {
    mirrors: scene.mirrors.length, pieces: mirror.sheets.length, rays: [...scene.table].filter((v, i) => i % 4 === 2 && v === -2).length, off, eye: apart(image(eye), camera.eye),
    cut: [cut(from(0, 1, -0.2)), cut(from(0, 1, 0.0095)), cut(from(0, 1, 0.3))], behind: mirrorIn(scene.mirrors, { ...camera, eye: from(0, 1, -1) }, view, 600, 400),
  };
}
/** When the lights get what the curtain shows from the fourth second on, in seconds after it. `gap`: between two beats of the song. */
function flowOf(gap) {
  const lights = [
    { id: "curtain", kind: "curtain", at: [6, 2.4, 0.5], right: [0, 0, 1.9], down: [0, -1.9, 0], lumens: 60 },
    { id: "along", kind: "strip", from: [5.9, 2, 0.1], to: [3.9, 2, 0.1], lumens: 600 },
    { id: "across", kind: "strip", from: [2.8, 2.5, 0.1], to: [2.8, 2.5, 5.1], lumens: 1800 }, // over the room's far end and on into a hallway
  ];
  const room = readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [6, 2.6, 6] }], lights }), pictures = new Uint8Array(8 * 15 * 1200).fill(200, 4 * 15 * 1200);
  const song = makeSong({ duration: 8, pictures, beats: Array.from({ length: Math.floor(8 / gap) }, (_, i) => i * gap) }), flow = {};
  for (const place of placesOf(room.lights)) {
    const first = place.pixels.map(() => null);
    for (let t = 3.9; t < 7; t += 0.005) ideaAt("spill", song, t, place).forEach((v, i) => (first[Math.floor(i / 3)] ??= v > 0 ? t - 4 : null));
    flow[place.light.id] = [first[0], first.at(-1)];
  }
  return flow;
}
/** How far the place in the light map that lights a wire is from the wall right behind it, in metres; and what a curtain gets that hangs free. */
function wiresOf() {
  const room = (x, blind = []) => readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [6, 2.6, 3] }], materials: { m: { color: "#808080" } }, boxes: [{ at: [6, 0, 0], size: [0.2, 2.6, 3], material: "m" }, { at: [0, -0.1, 0], size: [6, 0.1, 3], material: "m" }, ...blind],
    lights: [{ id: "c", kind: "curtain", at: [x, 2.4, 0.5], right: [0, 0, 1.9], down: [0, -1.9, 0], lumens: 60 }] });
  const off = (scene, wall, places) => Math.max(...places.map(([s, t]) => {
    const { wires, size, position } = scene, [x, y] = [0, 1].map((i) => Math.floor((wires.from[i] + s * wires.across[i] + t * wires.along[i]) * size)), k = (y * size + x) * 4;
    return apart([...position.slice(k, k + 3)], [wall, 2.4 - 1.9 * t, 0.5 + 1.9 * s]);
  }));
  return {
    off: off(buildScene(room(5.92), 256), 6, [[0, 0], [1, 0], [0, 1], [1, 1], [0.5, 0.5]]), free: buildScene(room(3), 256).wires,
    blind: off(buildScene(room(5.92, [{ at: [5.96, 0.8, 0.7], size: [0.03, 1.7, 1.5], material: "m" }]), 256), 5.96, [[0.2, 0.1], [0.8, 0.1], [0.5, 0.5], [0.8, 0.7]]),
  };
}
/** What the page says about a drawing that lies on nothing, beside one that lies on the floor. */
function lostDrawings() {
  const said = [], warn = console.warn, line = { right: [1, 0, 0], up: [0, 0, -1], lines: [[[0, 0], [0.5, 0]]] };
  console.warn = (text) => said.push(text);
  buildScene(readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [2, 2, 2] }], materials: { m: { color: "#808080" } }, boxes: [{ at: [0, -0.1, 0], size: [2, 0.1, 2], material: "m" }], drawings: [{ at: [1, 0, 1], ...line }, { at: [1, 0.5, 1], ...line }] }), 256);
  console.warn = warn;
  return said;
}
let example = null;
try {
  buildScene(readRoom(EXAMPLE_ROOM), 128);
} catch (e) {
  example = e.message;
}
console.log(JSON.stringify({
  short, songs: await songsInTheRoom(),
  wires: wiresOf(), lost: lostDrawings(), mirror: mirrorOf(), flow: { even: flowOf(0.5), slow: flowOf(1.2) }, together, light, stool: stoolOf(), covered: stoolOf([{ at: [2, 0.49, 1], size: [1, 0.2, 1], material: "wall" }]), verdicts, shares, bad, uv: [Math.min(...uv), Math.max(...uv)], stride: scene.stride === LAYOUT.reduce((a, b) => a + b), patterns: PATTERNS, ideas, live, example, exampleRoom: EXAMPLE_ROOM,
  open: { round: openEdges({ size: [0.05, 0.2, 0.4], shape: "round", round: [0.026, 0.075, 0.1], puff: 0.012 }), even: openEdges({ size: [1, 0.4, 0.9], shape: "round", round: 0.03, puff: 0.008 }), pillow: openEdges({ size: [0.5, 0.4, 0.15], shape: "pillow" }), border: openEdges({ size: [0.5, 0.4, 0.15], shape: "pillow", rim: 0.03 }) },
}));
