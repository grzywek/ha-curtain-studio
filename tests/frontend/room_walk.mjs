// What walking through the 3D room does in an invented one (frontend/room_walk.js), as JSON for tests/test_room_frontend.py. It needs no browser.
const from = new URL("../../custom_components/curtain_studio/frontend/", import.meta.url);
const { cross, dot, normalize, readRoom, sub } = await import(new URL("room_scene.js", from));
const { EYES, Fingers, between, clickTo, fits, floorAt, lookOf, planOf, seenAt, standNear, stepOf, stepTo, through } = await import(new URL("room_walk.js", from));

// 4 x 3 metres, 2.5 high: a table in the middle, a carpet beside it, a cupboard on the wall at eye height and a lamp on a cable.
const box = (at, size, more = {}) => ({ at, size, material: "m", ...more });
const room = readRoom({
  version: 1, spaces: [{ at: [0, 0, 0], size: [4, 2.5, 3] }], materials: { m: { color: "#808080" } },
  boxes: [
    box([-0.1, -0.1, -0.1], [4.2, 0.1, 3.2]), box([-0.1, 2.5, -0.1], [4.2, 0.1, 3.2]), box([-0.1, 0, -0.1], [0.1, 2.5, 3.2]), box([4, 0, -0.1], [0.1, 2.5, 3.2]), box([0, 0, -0.1], [4, 2.5, 0.1]), box([0, 0, 3], [4, 2.5, 0.1]),
    box([1.5, 0, 1], [1, 0.45, 1], { name: "table" }), box([2.7, 0, 1], [0.8, 0.012, 1], { name: "carpet" }), box([0, 1.2, 0], [1, 0.7, 0.35], { name: "cupboard" }), box([3.17, 1.4, 0.77], [0.06, 1.1, 0.06], { name: "lamp" }),
  ],
});
const at = (eye, look, more = {}) => ({ eye, look, fov: 66, up: [0, 1, 0], outside: false, ...more });
const inRoom = ([x, y, z]) => x > 0 && x < 4 && y > 0 && y < 2.5 && z > 0 && z < 3;
/** Where a point is in the picture of a camera: the way back from `through`. */
function placeOf({ eye, look, fov }, p, aspect) {
  const ahead = normalize(sub(look, eye)), side = normalize(cross(ahead, [0, 1, 0])), up = cross(side, ahead), to = sub(p, eye), wide = Math.tan((fov * Math.PI) / 360);
  return [(dot(to, side) / dot(to, ahead) / wide / aspect + 1) / 2, (1 - dot(to, up) / dot(to, ahead) / wide) / 2];
}

// Many steps in all directions, as somebody makes who holds the keys. Always the same ones.
let seed = 7, here = [0.6, EYES, 1.5], lost = 0, inside = 0;
const chance = () => (seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5;
for (let k = 0; k < 4000; k++) {
  here = stepTo(room, here, [chance() * 0.6, chance() * 0.2, chance() * 0.6]);
  if (!inRoom(here)) lost++;
  if (!fits(room, here)) inside++;
}

const down = at([1, EYES, 0.8], [1.2, 0, 0.9]), above = at([2, 7, 1.6], [2, 0, 1.5], { fov: 40, outside: true }), door = at([0.6, EYES, 1.5], [3, 1, 1.5]);
const click = (camera, p) => clickTo(room, camera, ...placeOf(camera, p, 1.5), 1.5);
const swipe = (mac, ...moves) => {
  const fingers = new Fingers(mac);
  let t = 0;
  return moves.map((m) => fingers.read({ timeStamp: (t += m.after ?? 10), ...m }));
};
const plan = planOf(room, 200), half = between(at([0, 1, 0], [Math.sin(3), 1, Math.cos(3)]), at([1, 2, 1], [1 + Math.sin(-3), 2, 1 + Math.cos(-3)], { fov: 40 }), 0.5);
// A wall that runs askew, as in the owner's hallway: 45 degrees across the corner at 0, 0.
const askew = readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [4, 2.5, 3] }], materials: { m: { color: "#808080" } }, boxes: [{ at: [-0.6, 0, 0.25], size: [3.2, 2.5, 0.5], turn: 45, material: "m" }] });
let slid = [2.6, EYES, 1.4];
for (let k = 0; k < 40; k++) slid = stepTo(askew, slid, [-0.1, 0, 0]);
console.log(JSON.stringify({
  lost, inside, askew: slid, askewFits: fits(askew, slid),
  slides: stepTo(room, [3.5, EYES, 1.5], [1, 0, 0.6]), stops: stepTo(room, [3.5, EYES, 1.5], [1, 0, 0]),
  top: stepTo(room, [0.6, EYES, 1.5], [0, 3, 0]), bottom: stepTo(room, [0.6, EYES, 1.5], [0, -3, 0]), stuck: stepTo(room, [0.05, EYES, 1.5], [0.3, 0, 0]),
  level: stepOf(down, 1), right: stepOf(at([0, 1, 0], [1, 1, 0]), 0, 1), lift: stepOf(down, 0, 0, 0.5),
  floor: click(door, [3.2, 0, 2.7]), table: click(door, [2, 0.45, 1.5]), above: click(above, [0.6, 0, 1.5]), aboveSees: seenAt(room, above.eye, through(above, 0.5, 0.5, 1.5)).at,
  stands: { table: floorAt(room, 2, 1.5), carpet: floorAt(room, 3.1, 1.5), cupboard: floorAt(room, 0.5, 0.3), wall: floorAt(room, 0.02, 1.5), lamp: floorAt(room, 3.2, 0.8) }, nearTable: standNear(room, [2, 0, 1.5], [0.6, EYES, 1.5]),
  mac: swipe(true, { deltaY: 10 }, { deltaY: 10, deltaX: 6 }), other: swipe(false, { deltaY: -10 }), turn: swipe(true, { deltaX: 12, deltaY: 3 }, { deltaX: 12, deltaY: 30 }), next: swipe(true, { deltaX: 12 }, { deltaY: 12, after: 400 }), pinch: swipe(true, { deltaY: -4, ctrlKey: true }), tiny: swipe(true, { deltaY: 1 }),
  half: { eye: half.eye, yaw: Math.abs(lookOf(half).yaw), fov: half.fov }, arrives: between(door, down, 1).eye,
  plan: { height: plan.height, back: plan.back(...plan.at(1.25, 2.5)), things: plan.things.length },
}));
