// Curtain Studio – walking through the 3D room (docs/adr/029): where a click leads, where one can stand, how two fingers move, and the plan of the room.
// Nothing here draws in 3D or knows the page, so tests/frontend/room.mjs tries it without a browser.
const V = new URL(import.meta.url).search;
const { add, sub, mul, dot, cross, normalize, length } = await import(new URL(`./room_scene.js${V}`, import.meta.url).href);

/** The height of the eyes of somebody who stands, and how close to a wall they come. */
export const EYES = 1.5;
const BODY = 0.12;

const within = (room, p) => room.spaces.some((s) => p.every((v, i) => v > s.min[i] && v < s.min[i] + s.size[i]));
/** A point as a box sees it: from its middle and before its turn. */
const seenFrom = (b, [x, y, z]) => {
  const c = Math.cos(b.turn), s = Math.sin(b.turn), [dx, dz] = [x - b.centre[0], z - b.centre[2]];
  return [c * dx - s * dz, y - b.centre[1], s * dx + c * dz];
};
/** Whether somebody whose eyes are at p fits there: inside the room on every side, and not in something that reaches up to the eyes. */
export function fits(room, p) {
  const around = [[BODY, 0], [-BODY, 0], [0, BODY], [0, -BODY]].map(([x, z]) => [p[0] + x, p[1], p[2] + z]);
  if (!around.every((q) => within(room, q))) return false;
  return !room.boxes.some((b) => {
    if (Math.max(b.half[0], b.half[2]) < 0.06) return false; // a lamp on a cable gives way
    const q = seenFrom(b, p);
    return Math.abs(q[1]) < b.half[1] + 0.1 && Math.abs(q[0]) < b.half[0] + BODY && Math.abs(q[2]) < b.half[2] + BODY;
  });
}
/** Whether there is floor to stand on at x, z: no furniture that is higher than a carpet. */
export function floorAt(room, x, z) {
  return fits(room, [x, EYES, z]) && !room.boxes.some((b) => {
    const q = seenFrom(b, [x, b.centre[1], z]);
    return b.centre[1] + b.half[1] > 0.1 && b.centre[1] - b.half[1] < EYES && Math.abs(q[0]) < b.half[0] + BODY && Math.abs(q[2]) < b.half[2] + BODY;
  });
}
/** What is left of a step that goes off by an angle, as along a wall that runs askew. */
const aside = ([x, y, z], angle) => {
  const c = Math.cos(angle), s = Math.sin(angle);
  return [c * (c * x + s * z), y, c * (c * z - s * x)];
};
/** Where a step leads. A wall takes away only the part of the step that goes into it, so one slides along it. */
export function stepTo(room, from, step) {
  let at = from;
  const parts = Math.max(1, Math.ceil(length(step) / 0.04)), part = mul(step, 1 / parts);
  for (let k = 0; k < parts; k++) {
    const free = !fits(room, at); // a view may begin in a corner where nobody fits: from there every way inside the room is open
    const ways = [part, [part[0], part[1], 0], [0, part[1], part[2]], ...[0.6, -0.6, 0.95, -0.95].map((angle) => aside(part, angle))].map((way) => add(at, way));
    const next = ways.find((q) => (free ? within(room, q) : fits(room, q)) && length(sub(q, at)) > 1e-6);
    if (!next) return at;
    at = next;
  }
  return at;
}

/** The direction from the camera through a place in the picture, where x and y go from 0 to 1 from the upper left corner. */
export function through(camera, x, y, aspect) {
  const ahead = normalize(sub(camera.look, camera.eye)), side = normalize(cross(ahead, camera.up || [0, 1, 0])), up = cross(side, ahead), wide = Math.tan((camera.fov * Math.PI) / 360);
  return normalize(add(ahead, add(mul(side, (2 * x - 1) * wide * aspect), mul(up, (1 - 2 * y) * wide))));
}
/** The first surface that is seen in a direction, or null. Whatever has no air of the room before it is not drawn, so from outside the ceiling is no hindrance. */
export function seenAt(room, from, way) {
  let best = null;
  for (const b of room.boxes) {
    const o = seenFrom(b, from), d = sub(seenFrom(b, add(from, way)), o);
    let near = -Infinity, far = Infinity;
    for (let i = 0; i < 3; i++) {
      const [a, c] = [(-b.half[i] - o[i]) / (d[i] || 1e-12), (b.half[i] - o[i]) / (d[i] || 1e-12)];
      near = Math.max(near, Math.min(a, c));
      far = Math.min(far, Math.max(a, c));
    }
    if (near > far || near < 1e-3 || (best && near >= best.far)) continue;
    if (within(room, add(from, mul(way, near - 0.01)))) best = { far: near, at: add(from, mul(way, near)) };
  }
  return best;
}
/** The place on the floor nearest to a point where somebody can stand, or null. Of two alike, the one nearer to `from` counts. */
export function standNear(room, [x, , z], from = null) {
  if (floorAt(room, x, z)) return [x, z];
  let best = null;
  for (let r = 0.06; r < 1.6 && (!best || r < best.cost); r += 0.06)
    for (let k = 0; k < 24; k++) {
      const p = [x + r * Math.cos((k * Math.PI) / 12), z + r * Math.sin((k * Math.PI) / 12)], cost = r + (from ? 0.3 * Math.hypot(p[0] - from[0], p[1] - from[2]) : 0);
      if ((!best || cost < best.cost) && floorAt(room, ...p)) best = { p, cost };
    }
  return best && best.p;
}
/** Where a click in the picture leads, as x and z on the floor, or null when it meets nothing. */
export function clickTo(room, camera, x, y, aspect) {
  const seen = seenAt(room, camera.eye, through(camera, x, y, aspect));
  return seen && standNear(room, seen.at, camera.outside ? null : camera.eye);
}

/** Which way the camera looks: angles around the vertical line and up, and how far away the point is that it looks at. */
export function lookOf(camera) {
  const d = sub(camera.look, camera.eye), far = length(d);
  return { yaw: Math.atan2(d[0], d[2]), pitch: Math.asin(Math.max(-1, Math.min(1, d[1] / far))), far };
}
/** A step in metres: ahead, to the right and up. It goes along the floor, also when the camera looks down. */
export function stepOf(camera, ahead, aside = 0, up = 0) {
  const { yaw } = lookOf(camera), c = Math.cos(yaw), s = Math.sin(yaw);
  return [s * ahead - c * aside, up, c * ahead + s * aside];
}
export const wayOf = (yaw, pitch) => [Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)];
/** A camera on its way from one place to another. `share`: 0 to 1. It turns the shorter way round. */
export function between(a, b, share) {
  const k = share * share * (3 - 2 * share), [p, q] = [lookOf(a), lookOf(b)], mix = (v, w) => v + (w - v) * k;
  const turn = ((((q.yaw - p.yaw) % (2 * Math.PI)) + 3 * Math.PI) % (2 * Math.PI)) - Math.PI, eye = a.eye.map((v, i) => mix(v, b.eye[i]));
  return { ...b, eye, look: add(eye, mul(wayOf(p.yaw + turn * k, mix(p.pitch, q.pitch)), mix(p.far, q.far))), fov: mix(a.fov, b.fov) };
}

/**
 * What a wheel or two fingers on a touchpad ask for: {walk} in metres ahead, {turn} in points to the right, or {zoom} for a pinch. One movement does one
 * thing: whoever walks does not turn by accident. On a Mac, fingers that go away from you send positive numbers, elsewhere a wheel sends negative ones.
 */
export class Fingers {
  constructor(mac) {
    this.away = mac ? 1 : -1;
    this.last = -Infinity;
  }
  read({ deltaX = 0, deltaY = 0, deltaMode = 0, ctrlKey = false, timeStamp = 0 }) {
    const unit = deltaMode ? 16 : 1, [x, y] = [deltaX * unit, deltaY * unit];
    if (ctrlKey) return { zoom: y };
    if (timeStamp - this.last > 180) [this.x, this.y, this.does] = [0, 0, null];
    this.last = timeStamp;
    this.x += Math.abs(x);
    this.y += Math.abs(y);
    if (!this.does && this.x + this.y >= 4) this.does = this.x > this.y ? "turn" : "walk";
    if (this.does === "turn") return { turn: x };
    if (this.does === "walk") return { walk: Math.max(-0.3, Math.min(0.3, this.away * y * 0.005)) };
    return {};
  }
}

/** The plan of the room: its outline, what stands in it from low to high, and how a place in the room becomes one on the plan. */
export function planOf(room, width) {
  const edge = 0.12, low = [0, 2].map((i) => Math.min(...room.spaces.map((s) => s.min[i])) - edge), high = [0, 2].map((i) => Math.max(...room.spaces.map((s) => s.min[i] + s.size[i])) + edge);
  const k = width / (high[0] - low[0]), at = (x, z) => [(x - low[0]) * k, (z - low[1]) * k];
  const corners = (b) => [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([i, j]) => {
    const [x, z] = [i * b.half[0], j * b.half[2]], c = Math.cos(b.turn), s = Math.sin(b.turn);
    return at(b.centre[0] + c * x + s * z, b.centre[2] - s * x + c * z);
  });
  const things = room.boxes.filter((b) => b.centre[1] - b.half[1] < 1.2 && b.centre[1] + b.half[1] > 0.1 && within(room, [b.centre[0], Math.max(0.05, Math.min(2, b.centre[1])), b.centre[2]]))
    .sort((a, b) => a.centre[1] + a.half[1] - b.centre[1] - b.half[1]).map((b) => ({ corners: corners(b), high: b.centre[1] + b.half[1] }));
  return {
    width, height: (high[1] - low[1]) * k, k, at, back: (x, y) => [x / k + low[0], y / k + low[1]], things,
    floors: room.spaces.map((s) => [...at(s.min[0], s.min[2]), s.size[0] * k, s.size[2] * k]),
  };
}
