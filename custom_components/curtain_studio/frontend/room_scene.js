// Curtain Studio – the room preview's data (docs/adr/029): a room file becomes boxes, surfaces with a place in the light map, and light sources.
// Nothing here draws: room_gl.js does. Lengths are metres; x runs along the room, y up, z across it.

export const ROOM_VERSION = 1;
export const IMAGES = 48; // at most
const MODELS = 24;
const POINTS = 65535; // of one model: its triangles name them in 16 bits
const BLOCKS = 20;
const KINDS = ["curtain", "spot", "strip", "screen"];
const SHAPES = ["box", "round", "pillow"]; // how a box is drawn; for the light it stays a box

/** A room file that cannot be used, said in a sentence that names the part. */
export class RoomError extends Error {}

const isNumber = (v) => typeof v === "number" && Number.isFinite(v);
function vec(v, what) {
  if (!Array.isArray(v) || v.length !== 3 || !v.every(isNumber)) throw new RoomError(`${what} has to be three numbers, in metres.`);
  return v.slice();
}
function pair(v, what) {
  if (!Array.isArray(v) || v.length !== 2 || !v.every((n) => isNumber(n) && n > 0)) throw new RoomError(`${what} has to be two numbers above 0.`);
  return v.slice();
}
function positive(v, what, fallback) {
  if (v === undefined && fallback !== undefined) return fallback;
  if (!isNumber(v) || v <= 0) throw new RoomError(`${what} has to be a number above 0.`);
  return v;
}
function share(v, what) {
  if (v === undefined) return null;
  if (!isNumber(v) || v < 0 || v > 1) throw new RoomError(`${what} has to be a number from 0 to 1.`);
  return v;
}

export const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const mul = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
export const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const length = (a) => Math.hypot(a[0], a[1], a[2]);
export const normalize = (a) => mul(a, 1 / (length(a) || 1));

const toLinear = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
/** "#rrggbb" as linear light, 0 to 1. */
export function linearColour(hex, what = "A colour") {
  if (typeof hex !== "string" || !/^#[0-9a-f]{6}$/i.test(hex)) throw new RoomError(`${what} has to be written as "#rrggbb".`);
  return [1, 3, 5].map((i) => toLinear(parseInt(hex.slice(i, i + 2), 16) / 255));
}

export const PATTERNS = ["plain", "planks", "wood", "fabric", "blind", "battens", "metal", "rug", "mirror"];
const MIRROR = PATTERNS.indexOf("mirror");
/**
 * A piece of furniture as a mesh. `data` holds, in this order and in little-endian numbers: the points (three times 16 bits, 0 to 65535 over `size`), their
 * places on the cloth (twice 16 bits with a sign, in quarters of a millimetre), the triangles (three times the 16-bit number of a point), the normals (three
 * signed bytes) and how much light reaches a point in a crease (a byte). The model stands on y = 0, its middle at x = z = 0.
 */
function readModel(name, m) {
  const what = `Model “${name}”`, whole = (v) => Number.isInteger(v) && v > 0;
  if (!m || typeof m !== "object" || !whole(m.points) || m.points > POINTS) throw new RoomError(`${what}: “points” has to be a whole number from 1 to ${POINTS}.`);
  const size = vec(m.size, `${what}: “size”`);
  if (size.some((v) => v <= 0)) throw new RoomError(`${what}: every side of “size” has to be above 0.`);
  if (!Array.isArray(m.parts) || !m.parts.length || !m.parts.every((p) => p && typeof p.name === "string" && whole(p.triangles))) throw new RoomError(`${what}: every one of its “parts” needs a “name” and its number of “triangles”.`);
  const triangles = m.parts.reduce((sum, p) => sum + p.triangles, 0), P = m.points;
  let bytes;
  try {
    bytes = Uint8Array.from(atob(m.data), (c) => c.charCodeAt(0));
  } catch {
    throw new RoomError(`${what}: its “data” cannot be read.`);
  }
  if (bytes.length !== 14 * P + 6 * triangles) throw new RoomError(`${what}: its “data” does not fit its “points” and “parts”.`);
  const at = new Uint16Array(bytes.buffer, 0, 3 * P), place = new Int16Array(bytes.buffer, 6 * P, 2 * P), corners = new Uint16Array(bytes.buffer, 10 * P, 3 * triangles);
  const normal = new Int8Array(bytes.buffer, 10 * P + 6 * triangles, 3 * P), shade = new Uint8Array(bytes.buffer, 13 * P + 6 * triangles, P);
  if (corners.some((c) => c >= P)) throw new RoomError(`${what}: a triangle uses a point that the model does not have.`);
  const blocks = (m.blocks || []).map((b, i) => {
    const min = vec(b.at, `${what}, block ${i + 1}: “at”`), side = vec(b.size, `${what}, block ${i + 1}: “size”`);
    if (side.some((v) => v <= 0)) throw new RoomError(`${what}, block ${i + 1}: every side of “size” has to be above 0.`);
    if (b.part !== undefined && !m.parts.some((p) => p.name === b.part)) throw new RoomError(`${what}, block ${i + 1}: the model has no part “${b.part}”.`);
    return { centre: add(min, mul(side, 0.5)), half: mul(side, 0.5), part: b.part ?? m.parts[0].name };
  });
  if (blocks.length > BLOCKS) throw new RoomError(`${what} can have ${BLOCKS} blocks.`);
  return { name, size, parts: m.parts, blocks, at, place, corners, normal, shade };
}

// The faces of a box: its normal, and the two directions along it (u × v = normal). Walls have v upwards.
export const FACES = [
  { name: "+x", n: [1, 0, 0], u: [0, 0, -1], v: [0, 1, 0] },
  { name: "-x", n: [-1, 0, 0], u: [0, 0, 1], v: [0, 1, 0] },
  { name: "+y", n: [0, 1, 0], u: [1, 0, 0], v: [0, 0, -1] },
  { name: "-y", n: [0, -1, 0], u: [1, 0, 0], v: [0, 0, 1] },
  { name: "+z", n: [0, 0, 1], u: [1, 0, 0], v: [0, 1, 0] },
  { name: "-z", n: [0, 0, -1], u: [-1, 0, 0], v: [0, 1, 0] },
];

/** Read a room file: checks it, fills in what it leaves out. Throws RoomError. */
export function readRoom(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new RoomError("This is not a room file.");
  if (raw.version !== ROOM_VERSION) throw new RoomError(`The room file has version ${raw.version ?? "none"}; this page reads version ${ROOM_VERSION}.`);
  // Pictures of surfaces, straightened and without the light they were taken in: a piece of the floor, a painting. Only inside the file, so that
  // opening a room does not make the browser ask a stranger's server.
  const images = Object.entries(raw.images || {}).map(([name, data]) => {
    if (typeof data !== "string" || !/^data:image\/(jpeg|png|webp);base64,/.test(data)) throw new RoomError(`Image “${name}” has to be a picture inside the file (data:image/jpeg;base64,…).`);
    return { name, data };
  });
  if (images.length > IMAGES) throw new RoomError(`A room can have ${IMAGES} images.`);
  const imageOf = (name, what) => {
    if (name === undefined || name === null) return -1;
    const at = images.findIndex((i) => i.name === name);
    if (at < 0) throw new RoomError(`${what} uses the image “${name}”, which the file does not have.`);
    return at;
  };
  const materials = {};
  for (const [name, m] of Object.entries(raw.materials || {})) {
    const pattern = m.pattern || "plain";
    if (!PATTERNS.includes(pattern)) throw new RoomError(`Material “${name}” has an unknown pattern: ${pattern}.`);
    materials[name] = { colour: linearColour(m.color, `The colour of material “${name}”`), pattern: PATTERNS.indexOf(pattern), gloss: m.gloss ?? 0, scale: m.scale ?? 1, image: imageOf(m.image, `Material “${name}”`), covers: m.covers ? pair(m.covers, `Material “${name}”: “covers”`) : [1, 1] };
  }
  const material = (name, what) => {
    if (!materials[name]) throw new RoomError(`${what} uses the material “${name}”, which the file does not describe.`);
    return name;
  };
  const spaces = (raw.spaces || []).map((s, i) => ({ min: vec(s.at, `Space ${i + 1}: “at”`), size: vec(s.size, `Space ${i + 1}: “size”`) }));
  if (!spaces.length) throw new RoomError("The room file has no “spaces”: the boxes of air that make the room.");
  const boxes = (raw.boxes || []).map((b, i) => {
    const what = `Box ${i + 1}${b.name ? ` (${b.name})` : ""}`;
    const at = vec(b.at, `${what}: “at”`), size = vec(b.size, `${what}: “size”`);
    if (size.some((v) => v <= 0)) throw new RoomError(`${what}: every side of “size” has to be above 0.`);
    const faces = {};
    for (const [face, name] of Object.entries(b.faces || {})) {
      if (!FACES.some((f) => f.name === face)) throw new RoomError(`${what}: unknown face “${face}”.`);
      faces[face] = material(name, what);
    }
    const shape = b.shape || "box";
    if (!SHAPES.includes(shape)) throw new RoomError(`${what}: “shape” has to be one of ${SHAPES.join(", ")}.`);
    const round = Array.isArray(b.round) ? vec(b.round, `${what}: “round”`) : new Array(3).fill(positive(b.round, `${what}: “round”`, 0.03));
    if (round.some((v) => v <= 0)) throw new RoomError(`${what}: “round” has to be above 0.`);
    if (b.rim !== undefined && (!isNumber(b.rim) || b.rim < 0 || b.rim > 1)) throw new RoomError(`${what}: “rim” has to be a number from 0 to 1.`);
    const box = { shape, round, puff: b.puff || 0, lean: b.lean || 0, rim: b.rim || 0, name: b.name || "", centre: add(at, mul(size, 0.5)), half: mul(size, 0.5), turn: ((b.turn || 0) * Math.PI) / 180, material: material(b.material, what), faces };
    if (shape !== "pillow") return box;
    // A cushion is thin at its seam and leans, so a smaller box, moved to where its middle is, throws its shadow.
    const { centre, half } = box;
    return { ...box, drawn: { centre, half }, centre: add(centre, spin([0, 0, box.lean * half[1]], box.turn)), half: [half[0] * 0.94, half[1], half[2] * 0.6] };
  });
  // Pieces of furniture. For the light, the blocks of its model stand in for each: they get and throw light as boxes do, but are not drawn.
  const models = Object.fromEntries(Object.entries(raw.models || {}).map(([name, m]) => [name, readModel(name, m)]));
  if (Object.keys(models).length > MODELS) throw new RoomError(`A room can have ${MODELS} models.`);
  const objects = (raw.objects || []).map((o, i) => {
    const what = `Object ${i + 1}${o.name ? ` (${o.name})` : ""}`, model = Object.hasOwn(models, o.model) ? models[o.model] : null;
    if (!model) throw new RoomError(`${what} uses the model “${o.model}”, which the file does not have.`);
    const at = vec(o.at, `${what}: “at”`), turn = ((o.turn || 0) * Math.PI) / 180, cloth = {};
    for (const { name } of model.parts) cloth[name] = material(o.materials?.[name], `${what}, part “${name}”,`);
    const blocks = model.blocks.map((b) => boxes.push({ shape: "block", round: [0, 0, 0], puff: 0, lean: 0, name: o.name || "", centre: add(at, spin(b.centre, turn)), half: b.half, turn, material: cloth[b.part], faces: {} }) - 1);
    return { name: o.name || "", model, at, turn, materials: cloth, blocks };
  });
  const ids = new Set();
  const lights = (raw.lights || []).map((l, i) => {
    const what = `Light ${i + 1}${l.name ? ` (${l.name})` : ""}`;
    if (!l.id || ids.has(l.id)) throw new RoomError(`${what} needs an “id” of its own.`);
    ids.add(l.id);
    if (!KINDS.includes(l.kind)) throw new RoomError(`${what}: “kind” has to be one of ${KINDS.join(", ")}.`);
    const light = {
      id: String(l.id), name: l.name || l.id, kind: l.kind, lumens: positive(l.lumens, `${what}: “lumens”`), on: l.on !== false, show: l.show !== false,
      link: l.link || (l.kind === "strip" ? "wled" : l.kind === "spot" ? "hue" : "direct"), entity: l.entity || null, note: l.note || "", group: l.group || "",
      white: l.white ? linearColour(l.white, `${what}: “white”`) : null, strength: share(l.strength, `${what}: “strength”`), party: share(l.party, `${what}: “party”`),
    };
    if (l.kind === "spot") {
      light.at = vec(l.at, `${what}: “at”`);
      light.aim = l.aim ? normalize(vec(l.aim, `${what}: “aim”`)) : [0, -1, 0];
      light.beam = positive(l.beam, `${what}: “beam”`, 38);
      light.w = light.h = 1;
    } else if (l.kind === "strip") {
      light.from = vec(l.from, `${what}: “from”`);
      light.to = vec(l.to, `${what}: “to”`);
      light.facing = l.facing ? normalize(vec(l.facing, `${what}: “facing”`)) : [0, -1, 0];
      if (length(sub(light.to, light.from)) < 0.05) throw new RoomError(`${what}: “from” and “to” are the same place.`);
      light.w = Math.max(2, Math.min(400, Math.round(length(sub(light.to, light.from)) * positive(l.parts, `${what}: “parts”`, 14))));
      light.h = 1;
    } else {
      light.at = vec(l.at, `${what}: “at”`); // the first LED or picture point: top left, as the audience sees it
      light.right = vec(l.right, `${what}: “right”`); // from the first to the last one in a row
      light.down = vec(l.down, `${what}: “down”`);
      light.w = l.kind === "curtain" ? 20 : 16;
      light.h = l.kind === "curtain" ? 20 : 9;
    }
    return light;
  });
  if (lights.filter((l) => l.kind === "curtain").length > 1) throw new RoomError("A room can have one curtain.");
  const drawings = (raw.drawings || []).map((d, i) => ({
    at: vec(d.at, `Drawing ${i + 1}: “at”`), right: normalize(vec(d.right, `Drawing ${i + 1}: “right”`)), up: normalize(vec(d.up, `Drawing ${i + 1}: “up”`)),
    colour: linearColour(d.color || "#101010"), width: positive(d.width, `Drawing ${i + 1}: “width”`, 0.008), lines: d.lines || [], discs: d.discs || [], areas: d.areas || [],
    pictures: (d.pictures || []).map((q) => ({ rect: q.rect, image: imageOf(q.image, `Drawing ${i + 1}`) })),
  }));
  // Thin bars in any direction: legs and frames. They are drawn, but they throw no shadow.
  const rods = (raw.rods || []).map((r, i) => ({ from: vec(r.from, `Rod ${i + 1}: “from”`), to: vec(r.to, `Rod ${i + 1}: “to”`), width: positive(r.width, `Rod ${i + 1}: “width”`, 0.012), material: material(r.material, `Rod ${i + 1}`) }));
  const views = (raw.views || []).map((v, i) => ({
    id: v.id || `view${i}`, name: v.name || `View ${i + 1}`, eye: vec(v.eye, `View ${i + 1}: “eye”`), look: vec(v.look, `View ${i + 1}: “look”`), fov: positive(v.fov, `View ${i + 1}: “fov”`, 65),
    outside: !!v.outside, up: v.up ? vec(v.up, `View ${i + 1}: “up”`) : [0, 1, 0],
  }));
  if (!views.length) {
    const s = spaces[0];
    views.push({ id: "corner", name: "Corner", eye: add(s.min, [0.3, 1.6, 0.3]), look: add(s.min, mul(s.size, 0.5)), fov: 70, outside: false, up: [0, 1, 0] });
  }
  const credits = raw.credits || [];
  if (!Array.isArray(credits) || credits.length > 20 || !credits.every((c) => typeof c === "string" && c.length <= 200)) throw new RoomError("“credits” has to be a list of up to 20 texts, each up to 200 characters long.");
  return { name: raw.name || "Room", credits, materials, spaces, boxes, lights, drawings, views, images, rods, objects, sockets: raw.sockets || null };
}

const spin = (p, turn) => {
  if (!turn) return p;
  const c = Math.cos(turn), s = Math.sin(turn);
  return [c * p[0] + s * p[2], p[1], -s * p[0] + c * p[2]];
};
const insideBox = (p, b, slack) => {
  const q = spin(sub(p, b.centre), -b.turn);
  return Math.abs(q[0]) < b.half[0] - slack && Math.abs(q[1]) < b.half[1] - slack && Math.abs(q[2]) < b.half[2] - slack;
};
const insideSpace = (p, s) => [0, 1, 2].every((i) => p[i] >= s.min[i] - 1e-6 && p[i] <= s.min[i] + s.size[i] + 1e-6);

/** Every face of every box: where it is, how it is turned, and how long its two sides are. */
function facesOf(room) {
  const faces = [];
  room.boxes.forEach((b, box) => {
    const axis = (d) => Math.abs(d[0]) * b.half[0] + Math.abs(d[1]) * b.half[1] + Math.abs(d[2]) * b.half[2];
    FACES.forEach((f, side) => {
      const n = spin(f.n, b.turn), u = spin(f.u, b.turn), v = spin(f.v, b.turn);
      const [hu, hv, hn] = [axis(f.u), axis(f.v), axis(f.n)];
      const middle = add(b.centre, mul(n, hn));
      faces.push({ box, side, n, u, v, lu: 2 * hu, lv: 2 * hv, corner: sub(sub(middle, mul(u, hu)), mul(v, hv)), material: b.faces[f.name] || b.material });
    });
  });
  return faces;
}

/** What a point on a face sees right before it: air of the room (true), or another box or the outside (false). A gap of a few millimetres is no air. */
function open(room, near, face, s, t) {
  const p = add(add(face.corner, mul(face.u, s * face.lu)), mul(face.v, t * face.lv));
  return [0.002, 0.007].every((height) => {
    const q = add(p, mul(face.n, height));
    return room.spaces.some((space) => insideSpace(q, space)) && !near.some((b) => insideBox(q, b, 0.0005));
  });
}
/** The boxes that come near a face, so that not every box has to be asked for every point. */
function boxesNear(room, face) {
  const corners = [0, 1, 2, 3].map((i) => add(add(face.corner, mul(face.u, (i & 1) * face.lu)), mul(face.v, (i >> 1) * face.lv)));
  const low = [0, 1, 2].map((a) => Math.min(...corners.map((c) => c[a])) - 0.01), high = [0, 1, 2].map((a) => Math.max(...corners.map((c) => c[a])) + 0.01);
  return room.boxes.filter((b, i) => {
    if (i === face.box) return false;
    const flat = b.turn ? Math.hypot(b.half[0], b.half[2]) : null;
    const h = [flat ?? b.half[0], b.half[1], flat ?? b.half[2]];
    return [0, 1, 2].every((a) => b.centre[a] - h[a] < high[a] && b.centre[a] + h[a] > low[a]);
  });
}

function pack(faces, size, density, height) {
  // Shelves: the tall charts first. A chart has one texel of margin on every side.
  const charts = faces.map((f, i) => ({ i, w: Math.max(2, Math.ceil(f.lu * density)), h: Math.max(2, Math.ceil(f.lv * density)) }));
  charts.sort((a, b) => b.h - a.h || b.w - a.w);
  const out = new Array(faces.length);
  let x = 0, y = 0, shelf = 0;
  for (const c of charts) {
    if (c.w + 2 > size) return null;
    if (x + c.w + 2 > size) {
      x = 0;
      y += shelf;
      shelf = 0;
    }
    if (!shelf) shelf = c.h + 2;
    if (y + shelf > height) return null;
    out[c.i] = { x: x + 1, y: y + 1, w: c.w, h: c.h };
    x += c.w + 2;
  }
  return out;
}

/** The boxes in bunches of near ones, each bunch in a box of its own: a ray that misses that one misses them all. */
function bunch(boxes) {
  const reach = boxes.map((b) => {
    const c = Math.abs(Math.cos(b.turn)), s = Math.abs(Math.sin(b.turn)), h = [c * b.half[0] + s * b.half[2], b.half[1], s * b.half[0] + c * b.half[2]];
    return { low: sub(b.centre, h), high: add(b.centre, h) };
  });
  const bunches = [];
  const split = (list) => {
    if (list.length <= 6) return void (list.length && bunches.push(list));
    const spread = [0, 1, 2].map((a) => Math.max(...list.map((i) => boxes[i].centre[a])) - Math.min(...list.map((i) => boxes[i].centre[a])));
    const axis = spread.indexOf(Math.max(...spread)), sorted = [...list].sort((i, k) => boxes[i].centre[axis] - boxes[k].centre[axis]), half = sorted.length >> 1;
    split(sorted.slice(0, half));
    split(sorted.slice(half));
  };
  const large = boxes.map((_, i) => i).filter((i) => Math.max(...boxes[i].half) > 1); // walls and floors would make every bunch as big as the room
  split(large);
  split(boxes.map((_, i) => i).filter((i) => !large.includes(i)));
  const rank = [], out = new Float32Array(boxes.length * 8), groups = new Float32Array(bunches.length * 8);
  let n = 0;
  bunches.forEach((list, g) => {
    const low = [0, 1, 2].map((a) => Math.min(...list.map((i) => reach[i].low[a]))), high = [0, 1, 2].map((a) => Math.max(...list.map((i) => reach[i].high[a])));
    groups.set([...low, n, ...high, n + list.length], g * 8);
    for (const i of list) {
      out.set([...boxes[i].centre, Math.cos(boxes[i].turn), ...boxes[i].half, Math.sin(boxes[i].turn)], n * 8);
      rank[i] = n++;
    }
  });
  return { boxes: out, boxCount: boxes.length, groups, groupCount: bunches.length, rank };
}

/** A model with corners no further apart than STEP, because its light is worked out at its corners. An edge is halved alike in both of its triangles. */
const STEP = 0.06;
function finer(model) {
  const P = [], N = [], place = [], shade = [], halves = new Map();
  for (let k = 0; k < model.shade.length; k++) {
    P.push([0, 1, 2].map((a) => (model.at[k * 3 + a] / 65535 - (a === 1 ? 0 : 0.5)) * model.size[a]));
    N.push(normalize([0, 1, 2].map((a) => model.normal[k * 3 + a] / 127)));
    place.push([model.place[k * 2] / 4000, model.place[k * 2 + 1] / 4000]);
    shade.push(model.shade[k] / 255);
  }
  const half = (a, b) => {
    const key = Math.min(a, b) * 2 ** 24 + Math.max(a, b);
    if (!halves.has(key)) {
      const n = add(N[a], N[b]);
      halves.set(key, P.length);
      P.push(mul(add(P[a], P[b]), 0.5));
      N.push(dot(n, n) > 1e-6 ? normalize(n) : N[a]);
      place.push([0, 1].map((i) => (place[a][i] + place[b][i]) / 2));
      shade.push((shade[a] + shade[b]) / 2);
    }
    return halves.get(key);
  };
  let from = 0;
  const parts = model.parts.map(({ name, triangles }) => {
    const corners = [], left = [];
    for (let t = from; t < from + triangles; t++) left.push([0, 1, 2].map((k) => model.corners[t * 3 + k]));
    from += triangles;
    while (left.length) {
      const [a, b, c] = left.pop(), long = [[a, b, c], [b, c, a], [c, a, b]].map((t) => ({ t, far: length(sub(P[t[0]], P[t[1]])) })).sort((x, y) => y.far - x.far)[0];
      if (long.far <= STEP) corners.push(a, b, c);
      else {
        const [x, y, z] = long.t, m = half(x, y);
        left.push([x, m, z], [m, y, z]);
      }
    }
    return { name, corners };
  });
  return { P, N, place, shade, parts };
}

/**
 * Where the light on models and cushions is worked out. Boxes have charts in the light map, but a curved thing in a few boxes would show their edges as teeth
 * (2026-12-28, the stools). So points all over such a thing get a texel each, a sample, about `cell` metres apart and more of them where it curves. `at`: where
 * they are and where they look. `things`: for each object and each cushion its corners in the room, and for each corner the samples `of` which it takes its
 * light, their `share`, and how much of it is `seen`.
 */
const REACH = 0.12;
/** The digits of three numbers in turn: points that are near in the room have near numbers. */
const mingled = ([x, y, z]) => {
  let out = 0;
  for (let i = 9; i >= 0; i--) out = out * 8 + ((x >> i) & 1) + ((y >> i) & 1) * 2 + ((z >> i) & 1) * 4;
  return out;
};
/** Every second digit of a number below 64. */
const even = (v) => (v & 1) | ((v >> 1) & 2) | ((v >> 2) & 4);
function samplesOf(room, cell) {
  const at = [], things = new Map();
  for (const o of room.objects) {
    const fine = (o.model.fine ||= finer(o.model));
    things.set(o, sampled(fine.P.map((p) => add(o.at, spin(p, o.turn))), fine.N.map((n) => spin(n, o.turn))));
  }
  for (const b of room.boxes) {
    if (b.shape !== "pillow") continue;
    const sheets = pillow(b), points = sheets.flatMap((sheet) => sheet.points);
    things.set(b, { sheets, ...sampled(points.map(({ p }) => add(b.drawn.centre, spin([p[0], p[1], p[2] + b.lean * (p[1] + b.half[1])], b.turn))), points.map(({ n }) => spin(n, b.turn))) });
  }
  function sampled(P, N) {
    const reach = [0, 1, 2].map((a) => P.reduce(([low, high], p) => [Math.min(low, p[a]), Math.max(high, p[a])], [1e9, -1e9]));
    const near = room.boxes.filter((b) => {
      const flat = b.turn ? Math.hypot(b.half[0], b.half[2]) : null, h = [flat ?? b.half[0], b.half[1], flat ?? b.half[2]];
      return reach.every(([low, high], a) => b.centre[a] - h[a] < high + REACH && b.centre[a] + h[a] > low - REACH);
    });
    /** The first point in front of a corner that is in the air: the boxes that stand for a model are not exactly where its surface is. */
    const outside = (p, n) => {
      let far = 0.002;
      for (let turns = 0; turns < 8 && far < REACH; turns++) {
        const q = add(p, mul(n, far)), b = near.find((box) => insideBox(q, box, 0.0005) || insideBox(add(q, mul(n, 0.005)), box, 0.0005));
        if (!b) return room.spaces.some((space) => insideSpace(q, space)) ? q : null;
        const from = spin(sub(p, b.centre), -b.turn), d = spin(n, -b.turn);
        far = Math.min(...[0, 1, 2].map((a) => (Math.abs(d[a]) < 1e-6 ? 1e9 : (Math.sign(d[a]) * b.half[a] - from[a]) / d[a]))) + 0.002;
      }
      return null;
    };
    const cells = new Map(), found = [];
    P.forEach((p, k) => {
      const look = N[k].map((v) => Math.round(v * 2)), place = p.map((v) => Math.floor(v / cell)), key = `${look} ${place}`;
      if (cells.has(key)) return;
      const q = outside(p, N[k]);
      if (!q) return; // another corner in this cell may be in the open
      cells.set(key, true);
      const size = N[k].map(Math.abs), axis = size.indexOf(Math.max(...size)); // near ones that look the same way come one after the other
      found.push({ p: q, n: N[k], on: p, order: (axis * 2 + (N[k][axis] < 0 ? 1 : 0)) * 2 ** 30 + mingled(place.map((v) => v & 1023)) });
    });
    found.sort((a, b) => a.order - b.order);
    const first = at.length, wide = REACH / 2, grid = new Map(), cellOf = (p) => p.map((v) => Math.floor(v / wide) + 512), keyOf = (x, y, z) => (x * 1024 + y) * 1024 + z;
    at.push(...found.map(({ p, n }) => ({ p, n })));
    found.forEach((s, i) => {
      const key = keyOf(...cellOf(s.on));
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(i);
    });
    const light = P.map((p, k) => {
      // The three nearest samples. A share is nothing at the distance of the fourth, so that no light jumps where one sample takes another's place.
      const best = [], [x, y, z] = cellOf(p), n = N[k];
      const look = (i, j, l) => {
        for (const s of grid.get(keyOf(x + i, y + j, z + l)) || []) {
          const { on, n: m } = found[s];
          const far = Math.sqrt((on[0] - p[0]) ** 2 + (on[1] - p[1]) ** 2 + (on[2] - p[2]) ** 2 + 0.0036 * ((m[0] - n[0]) ** 2 + (m[1] - n[1]) ** 2 + (m[2] - n[2]) ** 2));
          if (far > REACH || (best.length === 4 && far >= best[3].far)) continue;
          let q = best.length;
          while (q && best[q - 1].far > far) q--;
          best.splice(q, 0, { s, far });
          if (best.length > 4) best.pop();
        }
      };
      for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) for (let l = -1; l <= 1; l++) look(i, j, l);
      // Those within `wide` have been seen. Only where they are too few, the cells around are asked too.
      if (!(best[3]?.far <= wide)) for (let i = -2; i <= 2; i++) for (let j = -2; j <= 2; j++) for (let l = -2; l <= 2; l++) if (Math.max(Math.abs(i), Math.abs(j), Math.abs(l)) === 2) look(i, j, l);
      if (!best.length) return { of: [first, first, first], share: [1, 0, 0], seen: found.length ? 0.05 : 0 };
      const end = best[3]?.far ?? REACH, shares = [0, 1, 2].map((i) => (best[i] ? (1 - best[i].far / (end + 1e-6)) ** 2 + (i ? 0 : 1e-6) : 0)), sum = shares[0] + shares[1] + shares[2];
      const hidden = Math.min(1, Math.max(0, (best[0].far - 0.05) / (REACH - 0.05)));
      return { of: [0, 1, 2].map((i) => first + (best[i] || best[0]).s), share: shares.map((v) => v / sum), seen: 1 - 0.95 * hidden * hidden * (3 - 2 * hidden) };
    });
    return { P, N, light };
  }
  if (!at.length) at.push({ p: [0, 0, 0], n: [0, 1, 0] }); // so that a hidden model has a texel to point at
  return { at, things };
}

/**
 * The room as the graphics card needs it. `size`: the side of the square light map.
 * Every visible face has a chart in the map. `source` says for each texel from which texel its light comes: itself, or the nearest one
 * that is not covered, so that the edge of a sofa on the floor does not draw a black line.
 */
export function buildScene(room, size = 512) {
  const all = facesOf(room);
  const faces = [];
  for (const f of all) {
    f.near = boxesNear(room, f);
    // Only the part of a face that can be seen gets a place in the map: most of a wall may be behind furniture.
    const nu = Math.max(3, Math.min(120, Math.ceil(f.lu / 0.04))), nv = Math.max(3, Math.min(120, Math.ceil(f.lv / 0.04)));
    let [s0, s1, t0, t1] = [nu, -1, nv, -1];
    for (let j = 0; j < nv; j++)
      for (let i = 0; i < nu; i++)
        if (open(room, f.near, f, (i + 0.5) / nu, (j + 0.5) / nv)) [s0, s1, t0, t1] = [Math.min(s0, i), Math.max(s1, i), Math.min(t0, j), Math.max(t1, j)];
    if (s1 < 0) continue;
    [s0, s1, t0, t1] = [Math.max(0, s0 - 1) / nu, Math.min(nu, s1 + 2) / nu, Math.max(0, t0 - 1) / nv, Math.min(nv, t1 + 2) / nv];
    f.part = { s: s0, t: t0, w: s1 - s0, h: t1 - t0 };
    f.from = [s0 * f.lu, t0 * f.lv]; // metres, so that a pattern stays where it was
    f.corner = add(add(f.corner, mul(f.u, f.from[0])), mul(f.v, f.from[1]));
    f.lu *= f.part.w;
    f.lv *= f.part.h;
    faces.push(f);
  }
  // The last rows are for the samples, in squares of 8 by 8 that are filled in the order of `mingled`, so that near ones are neighbours both ways.
  const samples = samplesOf(room, size < 512 ? 0.03 : 0.022), wide = size >> 3, free = size - 8 * Math.ceil(samples.at.length / 64 / wide);
  const texelOf = (i) => [((i >> 6) % wide) * 8 + even(i & 63), free + (((i >> 6) / wide) | 0) * 8 + even((i & 63) >> 1)];
  samples.uv = (i) => texelOf(i).map((v) => (v + 0.5) / size);
  let low = 2, high = 200, charts = pack(faces, size, low, free);
  if (!charts) throw new RoomError("The room has too many surfaces for the light map.");
  for (let k = 0; k < 14; k++) {
    const middle = (low + high) / 2, tried = pack(faces, size, middle, free);
    if (tried) [low, charts] = [middle, tried];
    else high = middle;
  }
  const count = size * size;
  const position = new Float32Array(count * 4); // xyz, and 1 where a texel has light of its own, or 2 where it is a sample of a model
  const normal = new Float32Array(count * 4); // xyz, and 1 on surfaces right behind the curtain
  const albedo = new Float32Array(count * 4);
  const source = new Uint16Array(count * 2);
  samples.at.forEach(({ p, n }, i) => {
    const [x, y] = texelOf(i), at = y * size + x;
    position.set([...p, 2], at * 4);
    normal.set([...n, 0], at * 4);
    source.set([x, y], at * 2);
  });
  const curtain = room.lights.find((l) => l.kind === "curtain");
  const curtainNormal = curtain && normalize(cross(curtain.right, curtain.down));
  const { rank, ...bunches } = bunch(room.boxes);
  const table = new Float32Array(room.boxes.length * 6 * 4).fill(-1); // the chart of a box's face, for a ray that hits it
  const kept = [];
  faces.forEach((f, k) => {
    const c = charts[k], m = room.materials[f.material];
    const ownLight = new Uint8Array(c.w * c.h);
    let lit = 0;
    for (let j = 0; j < c.h; j++)
      for (let i = 0; i < c.w; i++) {
        const s = (i + 0.5) / c.w, t = (j + 0.5) / c.h, at = ((c.y + j) * size + c.x + i) * 4;
        const p = add(add(f.corner, mul(f.u, s * f.lu)), mul(f.v, t * f.lv));
        const behind = curtain && Math.abs(dot(f.n, curtainNormal)) > 0.95 && Math.abs(dot(sub(p, curtain.at), curtainNormal)) < 0.25 && dot(sub(curtain.at, p), f.n) > 0.005;
        const fine = open(room, f.near, f, s, t);
        position.set([...p, fine ? 1 : 0], at);
        normal.set([...f.n, behind ? 1 : 0], at);
        albedo.set([...m.colour, 1], at);
        if (fine) {
          ownLight[j * c.w + i] = 1;
          lit++;
        }
      }
    if (!lit) return;
    kept.push(f);
    f.chart = c;
    f.behind = !!curtain && Math.abs(dot(f.n, curtainNormal)) > 0.95 && Math.abs(dot(sub(f.corner, curtain.at), curtainNormal)) < 0.25 && dot(sub(curtain.at, f.corner), f.n) > 0.005;
    const w = c.w / f.part.w, h = c.h / f.part.h; // the chart as if the whole face were in it
    // A ray that meets a mirror goes on from there (TRACE in room_gl.js knows it by the -2).
    table.set(m.pattern === MIRROR ? [0, 0, -2, 0] : [c.x - f.part.s * w, c.y - f.part.t * h, w, h], (rank[f.box] * 6 + f.side) * 4);
    // Every texel without light of its own, and the margin, takes the nearest one that has: rings that grow from those.
    const W = c.w + 2, H = c.h + 2, from = new Int32Array(W * H).fill(-1);
    let ring = [];
    for (let j = 0; j < c.h; j++) for (let i = 0; i < c.w; i++) if (ownLight[j * c.w + i]) ring.push((from[(j + 1) * W + i + 1] = (j + 1) * W + i + 1));
    while (ring.length) {
      const next = [];
      for (const q of ring) {
        const x = q % W, y = (q / W) | 0;
        for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
          const X = x + dx, Y = y + dy;
          if (X < 0 || Y < 0 || X >= W || Y >= H || from[Y * W + X] >= 0) continue;
          from[Y * W + X] = from[q];
          next.push(Y * W + X);
        }
      }
      ring = next;
    }
    for (let q = 0; q < W * H; q++) {
      const x = c.x - 1 + (q % W), y = c.y - 1 + ((q / W) | 0), origin = from[q];
      source[(y * size + x) * 2] = c.x - 1 + (origin % W);
      source[(y * size + x) * 2 + 1] = c.y - 1 + ((origin / W) | 0);
    }
  });
  return { room, size, density: low, faces: kept, mirrors: mirrorsOf(room, kept), wires: curtain ? lightBehind(curtain, kept, size) : null, ...bunches, table, position, normal, albedo, source, curtain, samples: samples.at.length, ...meshOf(room, kept, size, samples) };
}

/**
 * Where the light map has the light that falls on the curtain's wires: on the first surface behind them (the wall behind a blind is dark), or null when they hang free. A place on the curtain,
 * `right` and `down` from 0 to 1, is at `from` + right · `across` + down · `along`, kept between `least` and `most`.
 */
function lightBehind(curtain, faces, size) {
  const middle = add(curtain.at, mul(add(curtain.right, curtain.down), 0.5)), off = (f) => Math.hypot(...[[f.u, f.lu], [f.v, f.lv]].map(([axis, long]) => { const s = dot(sub(middle, f.corner), axis); return Math.max(0, -s, s - long); }));
  const far = (f) => dot(sub(middle, f.corner), f.n), f = faces.filter((g) => g.behind && far(g) > 0).sort((a, b) => off(a) - off(b) || far(a) - far(b))[0];
  if (!f) return null;
  const { x, y, w, h } = f.chart, place = (d) => [(dot(d, f.u) / f.lu) * ((w - 1) / size), (dot(d, f.v) / f.lv) * ((h - 1) / size)], least = [(x + 0.5) / size, (y + 0.5) / size], from = place(sub(curtain.at, f.corner));
  return { from: [least[0] + from[0], least[1] + from[1]], across: place(curtain.right), along: place(curtain.down), least, most: [(x + w - 0.5) / size, (y + h - 0.5) / size] };
}

/** The mirrors of the room: those in one plane are one mirror. Its plane is n · x = far, and `sheets` has the four corners of each of its pieces. */
function mirrorsOf(room, faces) {
  const mirrors = [];
  for (const f of faces) {
    if (room.materials[f.material].pattern !== MIRROR) continue;
    const far = dot(f.n, f.corner), sheet = [[0, 0], [1, 0], [1, 1], [0, 1]].map(([s, t]) => add(f.corner, add(mul(f.u, s * f.lu), mul(f.v, t * f.lv))));
    const same = mirrors.find((m) => dot(m.n, f.n) > 0.9999 && Math.abs(m.far - far) < 0.002);
    if (same) same.sheets.push(sheet);
    else mirrors.push({ n: f.n, far, sheets: [sheet] });
  }
  return mirrors;
}

/** The numbers of one corner of the drawn room: see `corner` in meshOf. */
export const LAYOUT = [3, 3, 2, 2, 2, 3, 3, 3, 3, 4];
const STRIDE = LAYOUT.reduce((a, b) => a + b);

/**
 * Corners and triangles of what is drawn. Each corner has: its position and normal; its places in the light map for up to three faces and how much of
 * each it takes (a rounded edge has light from both sides); metres along the face, and how much light reaches it in a crease; its place in an image and
 * which one; colour; and pattern, gloss, scale and 1 for "right behind the curtain" or 2 for a corner of a model or cushion, whose three places are samples (see
 * samplesOf) and not faces.
 */
function meshOf(room, faces, size, samples) {
  const vertices = [], indices = [];
  const corner = ({ p, n, light, metres, shade = 1, image, m, colour, behind }) => vertices.push(...p, ...n, ...light.flatMap((l) => l.uv), ...light.map((l) => l.share), ...metres, shade, ...image, ...(colour || m.colour), m.pattern, m.gloss, m.scale, Number(behind || 0));
  const plain = { colour: [0, 0, 0], pattern: 0, gloss: 0, scale: 1 }, count = () => vertices.length / STRIDE;
  const alone = (uv) => [{ uv, share: 1 }, { uv, share: 0 }, { uv, share: 0 }];
  /** The place in the light map for a point of a whole face, 0 to 1 along both sides, held inside the part that has light. */
  const inMap = (f, s, t) => {
    const x = Math.min(1, Math.max(0, (s - f.part.s) / f.part.w)), y = Math.min(1, Math.max(0, (t - f.part.t) / f.part.h));
    return [(f.chart.x + 0.5 + x * (f.chart.w - 1)) / size, (f.chart.y + 0.5 + y * (f.chart.h - 1)) / size];
  };
  const onImage = (m, x, y) => [x / m.covers[0], y / m.covers[1], m.image];
  const ofBox = new Map();
  for (const f of faces) {
    if (!ofBox.has(f.box)) ofBox.set(f.box, []);
    ofBox.get(f.box)[f.side] = f;
    if (room.boxes[f.box].shape !== "box") continue;
    const m = room.materials[f.material], first = count();
    for (const [s, t] of [[0, 0], [1, 0], [1, 1], [0, 1]]) {
      const metres = [f.from[0] + s * f.lu, f.from[1] + t * f.lv];
      corner({ p: add(add(f.corner, mul(f.u, s * f.lu)), mul(f.v, t * f.lv)), n: f.n, light: alone([(f.chart.x + s * f.chart.w) / size, (f.chart.y + t * f.chart.h) / size]), metres, image: onImage(m, ...metres), m, behind: f.behind });
    }
    indices.push(first, first + 1, first + 2, first, first + 2, first + 3);
  }
  /**
   * The light on a rounded thing: a corner takes that of the faces it looks to, as much as it looks to them. `p` is seen from the middle of the box, before
   * the box is turned. `away`: for each axis, whether the light of the face at its lower end is meant; the corners of a triangle have to agree on that.
   */
  const lightOn = (i, p, n, away) => {
    const b = room.boxes[i], sides = ofBox.get(i);
    const light = [0, 1, 2].map((axis) => {
      const side = axis * 2 + (away[axis] ? 1 : 0), f = sides[side], along = (d) => 0.5 + dot(p, d) / (2 * dot(b.half, d.map(Math.abs)));
      return f ? { uv: inMap(f, along(FACES[side].u), along(FACES[side].v)), share: Math.max(0, away[axis] ? -n[axis] : n[axis]) ** 2 + 1e-4 } : { uv: null, share: 0 };
    });
    const known = light.find((l) => l.uv);
    for (const l of light) l.uv ||= known?.uv;
    return known ? light : null;
  };
  /** The surface under a point, for thin things that take the light of what they stand on. */
  const under = (p) => faces.filter((f) => f.n[1] > 0.99 && f.corner[1] <= p[1] + 0.01 && [f.u, f.v].every((d, i) => { const q = dot(sub(p, f.corner), d); return q >= 0 && q <= [f.lu, f.lv][i]; })).sort((x, y) => y.corner[1] - x.corner[1])[0];
  const lightFrom = (f, p) => {
    const q = sub(p, f.corner), [s, t] = [dot(q, f.u) / f.lu, dot(q, f.v) / f.lv].map((v) => Math.min(1, Math.max(0, v)));
    return alone([(f.chart.x + 0.5 + s * (f.chart.w - 1)) / size, (f.chart.y + 0.5 + t * (f.chart.h - 1)) / size]);
  };
  const bySamples = ({ of, share, seen }, shade = 1) => ({ light: of.map((i, j) => ({ uv: samples.uv(i), share: share[j] })), shade: shade * seen, behind: 2 });
  room.boxes.forEach((b, i) => {
    if (b.shape === "box" || b.shape === "block" || !ofBox.has(i)) return;
    const cushion = samples.things.get(b);
    let k = 0;
    for (const sheet of cushion ? cushion.sheets : rounded(b)) {
      const first = count(), m = room.materials[b.faces[FACES[sheet.side].name] || b.material];
      for (const { p, n, metres } of sheet.points) {
        const light = cushion ? bySamples(cushion.light[k]) : { light: lightOn(i, p, n, n.map((v) => v < 0)) || lightOn(i, p, mul(n, -1), n.map((v) => v >= 0)) };
        corner({ p: cushion ? cushion.P[k] : add(b.centre, spin([p[0], p[1], p[2] + b.lean * (p[1] + b.half[1])], b.turn)), n: spin(n, b.turn), ...light, metres, image: onImage(m, ...metres), m });
        k++;
      }
      const w = sheet.wide;
      for (let q = 0; q + w < sheet.points.length; q++) if ((q + 1) % w) indices.push(first + q, first + q + 1, first + q + w + 1, first + q, first + q + w + 1, first + q + w);
    }
  });
  room.objects.forEach(meshOfObject);
  function meshOfObject(o) {
    const { place, shade, parts } = o.model.fine, { P, N, light } = samples.things.get(o);
    for (const part of parts) {
      const m = room.materials[o.materials[part.name]], known = new Map(); // each part has another material
      for (const k of part.corners) {
        if (!known.has(k)) {
          known.set(k, count());
          corner({ p: P[k], n: N[k], ...bySamples(light[k], shade[k]), metres: place[k], image: onImage(m, ...place[k]), m });
        }
        indices.push(known.get(k));
      }
    }
  }
  // Thin bars take the light of what is under them.
  for (const r of room.rods) {
    const m = room.materials[r.material], along = normalize(sub(r.to, r.from)), a = normalize(cross(along, Math.abs(along[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0])), c = cross(along, a);
    const ground = under(mul(add(r.from, r.to), 0.5));
    if (!ground) continue;
    const N = 6;
    for (let k = 0; k < N; k++) {
      const first = count();
      for (const [step, end] of [[k, r.from], [k + 1, r.from], [k + 1, r.to], [k, r.to]]) {
        const angle = (2 * Math.PI * step) / N, n = add(mul(a, Math.cos(angle)), mul(c, Math.sin(angle))), p = add(end, mul(n, r.width / 2));
        corner({ p, n, light: lightFrom(ground, p), metres: [0, 0], image: [0, 0, -1], m });
      }
      indices.push(first, first + 1, first + 2, first, first + 2, first + 3);
    }
  }
  // Drawings lie on a surface and take its light.
  for (const d of room.drawings) {
    const n = normalize(cross(d.right, d.up));
    // The face it lies on: a poster in a frame is as good as on the wall behind it, so the nearest one counts.
    const off = (f) => Math.abs(dot(sub(d.at, f.corner), n));
    const face = faces.filter((f) => dot(f.n, n) > 0.99 && off(f) < 0.02 && [f.u, f.v].every((axis, i) => {
      const along = dot(sub(d.at, f.corner), axis);
      return along > -0.01 && along < [f.lu, f.lv][i] + 0.01;
    })).sort((a, b) => off(a) - off(b))[0];
    if (!face) {
      console.warn(`The room preview left out a drawing: there is no surface at ${d.at.join(", ")}.`);
      continue;
    }
    let height = 0.0015;
    const point = (x, y, colour, image = [0, 0, -1]) => {
      const p = add(add(d.at, mul(d.right, x)), mul(d.up, y)), q = sub(p, face.corner);
      const s = Math.min(1, Math.max(0, dot(q, face.u) / face.lu)), t = Math.min(1, Math.max(0, dot(q, face.v) / face.lv));
      corner({ p: add(p, mul(n, height)), n, light: alone([(face.chart.x + s * face.chart.w) / size, (face.chart.y + t * face.chart.h) / size]), metres: [x, y], image, m: plain, colour, behind: face.behind });
    };
    for (const { rect: [x, y, w, h], image } of d.pictures) {
      const first = count();
      for (const [a, b] of [[0, 0], [1, 0], [1, 1], [0, 1]]) point(x + a * w, y + b * h, [1, 1, 1], [a, b, image]);
      indices.push(first, first + 1, first + 2, first, first + 2, first + 3);
    }
    height = 0.003;
    for (const line of d.lines)
      for (let k = 0; k + 1 < line.length; k++) {
        const [a, b] = [line[k], line[k + 1]], L = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1, dx = ((b[0] - a[0]) / L) * d.width / 2, dy = ((b[1] - a[1]) / L) * d.width / 2;
        const first = count();
        for (const [x, y] of [[a[0] - dx + dy, a[1] - dy - dx], [b[0] + dx + dy, b[1] + dy - dx], [b[0] + dx - dy, b[1] + dy + dx], [a[0] - dx - dy, a[1] - dy + dx]]) point(x, y, d.colour);
        indices.push(first, first + 1, first + 2, first, first + 2, first + 3);
      }
    height = 0.004;
    for (const area of d.areas) {
      const colour = area.color ? linearColour(area.color) : d.colour, first = count();
      const [x, y, w, h] = area.rect;
      for (const [a, b] of [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]) point(a, b, colour);
      indices.push(first, first + 1, first + 2, first, first + 2, first + 3);
    }
    for (const disc of d.discs) {
      const colour = disc.color ? linearColour(disc.color) : d.colour, first = count(), N = 24;
      point(disc.at[0], disc.at[1], colour);
      for (let k = 0; k < N; k++) point(disc.at[0] + disc.r * Math.cos((2 * Math.PI * k) / N), disc.at[1] + disc.r * Math.sin((2 * Math.PI * k) / N), colour);
      for (let k = 0; k < N; k++) indices.push(first, first + 1 + k, first + 1 + ((k + 1) % N));
    }
  }
  return { vertices: new Float32Array(vertices), indices: new Uint32Array(indices), stride: STRIDE };
}

/** A box with rounded edges and, with `puff`, faces that bulge: six sheets of points around its centre, before it is turned. */
function rounded(b) {
  const round = b.round.map((r, i) => Math.min(r, b.half[i])), inner = sub(b.half, round), CORNER = 4;
  // Along each side: the first edge, the middle in steps, the other edge. `tilt` turns the normal, `place` runs over the flat part.
  const steps = [];
  for (let k = CORNER; k > 0; k--) steps.push({ place: -1, tilt: -Math.tan((Math.PI / 4) * (k / CORNER)) });
  for (const place of [-1, -0.75, -0.4, 0, 0.4, 0.75, 1]) steps.push({ place, tilt: 0 });
  for (let k = 1; k <= CORNER; k++) steps.push({ place: 1, tilt: Math.tan((Math.PI / 4) * (k / CORNER)) });
  return FACES.map((f, side) => {
    const points = [];
    for (const t of steps)
      for (const s of steps) {
        const d = normalize(add(f.n, add(mul(f.u, s.tilt), mul(f.v, t.tilt))));
        const flat = add(f.n, add(mul(f.u, s.place), mul(f.v, t.place)));
        const p = [0, 1, 2].map((i) => flat[i] * inner[i] + d[i] * round[i]);
        let n = normalize(d.map((v, i) => v / round[i]));
        const [hu, hv] = [f.u, f.v].map((axis) => dot(b.half, axis.map(Math.abs))), x = dot(p, f.u) / hu, y = dot(p, f.v) / hv;
        if (b.puff) {
          const [i, j] = [s.place, t.place]; // only the flat part bulges, so that the six sheets still meet at the edges
          n = normalize(add(n, add(mul(f.u, (2 * b.puff * i * (1 - j * j)) / hu), mul(f.v, (2 * b.puff * j * (1 - i * i)) / hv))));
          for (let k = 0; k < 3; k++) p[k] += f.n[k] * b.puff * (1 - i * i) * (1 - j * j);
        }
        points.push({ p, n, metres: [(x + 1) * hu, (y + 1) * hv] });
      }
    return { side, points, wide: steps.length };
  });
}

/** A cushion that stands in its box: thick in the middle, thin at the seam, with four corners that stick out. Its front looks along z. `rim`: a flat border. */
function pillow(b) {
  const [w, h, d] = b.drawn.half, N = b.rim ? 32 : 20;
  const at = (a, c, sign) => {
    const x = w * a * (1 - 0.06 * (1 - c * c) * a * a), y = h * c * (1 - 0.08 * (1 - a * a) * c * c);
    const [e, g] = b.rim ? [a / (1 - b.rim / w), c / (1 - b.rim / h)] : [a, c], thick = Math.pow(Math.max(0, 1 - e * e) * Math.max(0, 1 - g * g), 0.42);
    const border = b.rim ? 0.003 * Math.min(1, 40 * (1 - a * a) * (1 - c * c)) : 0, wave = b.rim ? 0.006 * Math.sin(9 * a + 4 * c) * Math.sin(7 * c - 3 * a) * (1 - Math.min(1, thick * 1.5)) : 0;
    return [x, y, sign * (Math.max(border, d * thick * (1 + 0.04 * Math.sin(5 * a + 3 * c) * (1 - a * a)))) + wave];
  };
  return [1, -1].map((sign) => {
    const points = [];
    for (let j = 0; j <= N; j++)
      for (let i = 0; i <= N; i++) {
        // Closer together near the seam, where the cushion curves most. The back runs the other way, so that it looks outwards.
        const a = sign * Math.sin((Math.PI / 2) * ((2 * i) / N - 1)), c = Math.sin((Math.PI / 2) * ((2 * j) / N - 1)), e = 0.004;
        const [x0, x1, y0, y1] = [Math.max(-1, a - e), Math.min(1, a + e), Math.max(-1, c - e), Math.min(1, c + e)];
        const n = normalize(mul(cross(sub(at(x1, c, sign), at(x0, c, sign)), sub(at(a, y1, sign), at(a, y0, sign))), sign));
        const p = at(a, c, sign);
        points.push({ p, n, metres: [w * (1 + sign * a), h * (1 + c)] });
      }
    return { side: sign > 0 ? 4 : 5, points, wide: N + 1 };
  });
}

/**
 * The parts of a light whose light is worked out on its own. Between two parts the light passes over evenly (a tent for each part),
 * so a colour that runs along a strip runs over the walls too. `shares`: how much of each pixel belongs to a part.
 */
export function partsOf(light) {
  let [nu, nv] = [1, 1]; // a lamp, and a light with one colour all over that takes no part in shows
  if (light.kind === "curtain") [nu, nv] = [5, 5];
  // A strip has at least one pixel for each of its parts: a part without a pixel has no colour, and one such part made the whole room black (2026-12-30).
  else if (light.kind === "strip" && light.show) nu = Math.min(light.w, Math.max(8, Math.min(12, Math.round(length(sub(light.to, light.from)) / 0.42))));
  else if (light.kind === "screen") [nu, nv] = [3, 2];
  const parts = [];
  for (let j = 0; j < nv; j++)
    for (let i = 0; i < nu; i++) {
      const u = nu > 1 ? i / (nu - 1) : 0.5, v = nv > 1 ? j / (nv - 1) : 0.5, su = nu > 1 ? 1 / (nu - 1) : 0, sv = nv > 1 ? 1 / (nv - 1) : 0;
      const shares = [];
      let sum = 0;
      for (let y = 0; y < light.h; y++)
        for (let x = 0; x < light.w; x++) {
          const pu = light.w > 1 ? x / (light.w - 1) : 0.5, pv = light.h > 1 ? y / (light.h - 1) : 0.5;
          const share = (su ? Math.max(0, 1 - Math.abs(pu - u) / su) : 1) * (sv ? Math.max(0, 1 - Math.abs(pv - v) / sv) : 1);
          if (share > 0) {
            shares.push([y * light.w + x, share]);
            sum += share;
          }
        }
      parts.push({ u, v, su, sv, shares, sum });
    }
  return parts;
}

/** The mean colour of a part, from its light's pixels (red, green, blue, linear, 0 to 1). */
export function partColour(part, pixels) {
  let r = 0, g = 0, b = 0;
  for (const [i, share] of part.shares) {
    r += pixels[i * 3] * share;
    g += pixels[i * 3 + 1] * share;
    b += pixels[i * 3 + 2] * share;
  }
  return [r / part.sum, g / part.sum, b / part.sum];
}

/** Where a pixel of a light is in the room. */
export function pixelAt(light, x, y = 0) {
  if (light.kind === "spot") return light.at;
  if (light.kind === "strip") return add(light.from, mul(sub(light.to, light.from), light.w > 1 ? x / (light.w - 1) : 0.5));
  return add(add(light.at, mul(light.right, x / (light.w - 1))), mul(light.down, y / (light.h - 1)));
}
