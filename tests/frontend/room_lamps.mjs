// What the list of lamps under the 3D room makes of a room file, as JSON for tests/test_room_lamps_page.py. It needs no browser.
// Standard input: {"messages": [...]}, what lamps.py says about wrong lamps.
import { readFileSync } from "node:fs";

const from = new URL("../../custom_components/curtain_studio/frontend/", import.meta.url);
const { cellsOf, dimmable, entitiesOf, lampsOf, missingIn, named, partOf, rowsOf, same, stateOf, whereIs } = await import(new URL("room_lamps.js", from));
const { messages } = JSON.parse(readFileSync(0, "utf8")), out = {};

// The middle of the curtain is at (5, 1.45, 2), and it looks along -x.
const curtain = { id: "curtain", kind: "curtain", at: [5, 2.4, 1.05], right: [0, 0, 1.9], down: [0, -1.9, 0] };
const across = { id: "across", name: "Across the room", kind: "strip", from: [2, 2.5, 0], to: [2, 2.5, 5.2], strength: 0.2, party: 0.9 };
const spot = { id: "spot", name: "Lamp", kind: "spot", at: [3, 2.5, 1.43], entity: "light.lamp" };
const room = { version: 1, lights: [curtain, across, spot, { id: "plain", kind: "spot", at: [3, 2.5, 2] }, { id: "kitchen", kind: "strip", show: false, from: [0, 0, 0], to: [1, 0, 0] }, { id: "beamer", kind: "screen" }] };

const strip = (metres, parts) => cellsOf({ kind: "strip", from: [0, 1, 0], to: [metres, 1, 0], ...(parts ? { parts } : {}) });
out.cells = [strip(5.2), strip(0.75), strip(1.25), strip(1.75), strip(0.01), strip(1, 30), cellsOf(spot)];
const turned = { id: "c", kind: "curtain", at: [2.95, 2.4, 5], right: [-1.9, 0, 0], down: [0, -1.9, 0] }; // on another wall: its middle is at (2, 1.45, 5), and it looks along -z
out.where = {
  across: whereIs(across, curtain), back: whereIs({ ...across, from: across.to, to: across.from }, curtain), spot: whereIs(spot, curtain),
  turned: whereIs({ kind: "spot", at: [2.57, 2.5, 3] }, turned), alone: whereIs(spot, undefined),
};

out.part = partOf(room).map((l) => l.id);
const fresh = rowsOf(room, []);
out.fresh = fresh.map(({ id, name, how, light, pixels }) => [id, name, how, light, pixels]);
const rows = structuredClone(fresh);
Object.assign(rows[0], { how: "wled", address: " wled-room.local:8080 ", first: 10, reversed: true, offset_ms: 40, edited: true });
Object.assign(rows[1], { light: "light.new", enabled: false, television: false, edited: true });
out.lamps = lampsOf(room, rows);
out.entities = entitiesOf(room, rows);
out.missing = [fresh.map((r) => ({ ...r, how: "light", light: "" })), fresh.map((r) => ({ ...r, how: "wled", address: " " })), rows].map(missingIn);

// Saved, read again and shown: nothing may differ, or the page would ask for ever to save.
const saved = out.lamps.map((l) => ({ ...l, budget: 4 })), again = rowsOf({ ...room, lights: room.lights.map((l) => ({ ...l, entity: out.entities.find((e) => e.id === l.id)?.entity ?? l.entity })) }, saved);
out.again = [same(lampsOf(room, again), saved), lampsOf(room, again).map((l) => l.budget), again.map((r) => r.how), again[0].address];
out.brighter = same(lampsOf({ ...room, lights: room.lights.map((l) => (l.id === "spot" ? { ...l, party: 1 } : l)) }, again), saved);
const off = again.map((r) => ({ ...r, how: "none", edited: true }));
out.off = [lampsOf(room, off), entitiesOf(room, off), rowsOf(room, saved, off).map((r) => r.how), rowsOf(room, saved, []).map((r) => r.how)];

out.named = messages.map((m) => named(m, [{ name: "First" }, { name: "Second" }]));
out.states = [undefined, { state: "idle", problem: "" }, { state: "off", problem: "" }, { state: "playing", problem: "Something is wrong." }, { state: "failed", problem: "This lamp cannot be dimmed." }, { state: "new", problem: "" }].map(stateOf);
const light = (modes) => ({ attributes: { supported_color_modes: modes } });
out.dimmable = dimmable(["light.a", "light.b", "light.c", "light.d"].map((entity_id) => ({ entity_id })), { "light.a": light(["xy"]), "light.b": light(["onoff"]), "light.c": light(["brightness"]) }).map((l) => l.entity_id);
console.log(JSON.stringify(out));
