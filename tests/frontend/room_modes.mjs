// What the room's code makes of lights files and of the three lighting modes, as JSON for tests/test_room_modes.py. It needs no browser.
// Standard input: {files: {name: base64}, song}, where the files are made by the test in Python, so that the reader does not check itself.
import { readFileSync } from "node:fs";

const from = new URL("../../custom_components/curtain_studio/frontend/", import.meta.url);
const { Follower, IDEAS, LINKS, MODES, brightest, commandAt, commandsOf, ideaAt, lightsAt, makeSong, passOver, placesOf, readLights, speaksFor } = await import(new URL("room_light.js", from));
const { readRoom } = await import(new URL("room_scene.js", from));
const { findSongs, timingOf } = await import(new URL("room_songs.js", from));
const given = JSON.parse(readFileSync(0, "utf8")), out = { refused: {}, read: {} };
const bytes = (name) => Uint8Array.from(Buffer.from(given.files[name], "base64")).buffer;

for (const name of Object.keys(given.files)) {
  try {
    const file = await readLights(bytes(name));
    out.read[name] = { lights: file.lights, modes: Object.keys(file.modes), moments: Object.values(file.modes).map((m) => m.moments), curtain: Object.values(file.modes).map((m) => m.curtain?.count ?? null), idea: file.idea, designer: file.designer, choreography: file.choreography };
  } catch (e) {
    out.refused[name] = `${e.constructor.name}: ${e.message}`;
  }
}

const two = await readLights(bytes("two modes")), at = (mode, t, pixels) => {
  const { lights, curtain } = lightsAt(two, mode, t, pixels);
  return { ...Object.fromEntries(Object.entries(lights).map(([id, v]) => [id, [...v]])), curtain: curtain && [curtain[0], curtain[1], curtain[1199]] };
};
out.light = {
  first: at("normal", 0), second: at("normal", 0.5), between: at("normal", 0.25), before: at("normal", -3), last: at("normal", 1.9), after: at("normal", 2.1), calm: at("calm", 0), calmBetween: at("calm", 0.5), missing: at("party", 0),
  wider: at("normal", 0, { shelf: 5 }).shelf, named: [speaksFor(two, "normal", "shelf"), speaksFor(two, "normal", "other"), speaksFor(two, "party", "shelf")],
};

/** What a lamp on a slow connection shows while a file plays, 60 times a second, and when it got its commands. */
function played(file, id, link, beats, seconds) {
  const follower = new Follower(link), shows = [], sent = [];
  for (let n = 0; n < seconds * 60; n++) {
    const t = n / 60, { index, colours } = commandAt(commandsOf(file, "party", id, LINKS[link].every, beats), t, 1);
    shows.push(follower.follow(colours, t, index)[0]);
    if (follower.sent === t) sent.push(t);
  }
  return { shows, sent };
}
out.slow = {};
for (const [name, { beats = [], seconds }] of Object.entries(given.slow)) {
  const file = await readLights(bytes(name));
  out.slow[name] = { ...played(file, "lamp", "hue", beats, seconds), commands: commandsOf(file, "party", "lamp", 0.25, beats).map((c) => [c.at, Math.round(c.bytes[0])]) };
}

out.brightest = Object.fromEntries(MODES.map(({ id }) => [id, [brightest({ strength: 0.1, party: null }, id), brightest({ strength: 0.4, party: null }, id), brightest({ strength: 0.4, party: 0.6 }, id), brightest({ strength: 0.4, party: 0 }, id)]]));
let shares = { calm: 0, normal: 1, party: 0 };
const steps = [];
for (let n = 0; n < 75; n++) steps.push((shares = passOver(shares, n < 15 ? "calm" : "party", 1 / 60)));
out.passes = { sums: steps.map((s) => s.calm + s.normal + s.party), early: steps[14], half: steps[44], end: steps[74] };

// The ideas in the modes: a song of red pictures at 120 beats a minute that goes dark in its middle.
const room = readRoom({ version: 1, spaces: [{ at: [0, 0, 0], size: [6, 2.6, 6] }], lights: [
  { id: "curtain", kind: "curtain", at: [6, 2.4, 0.5], right: [0, 0, 1.9], down: [0, -1.9, 0], lumens: 60 }, { id: "strip", kind: "strip", from: [5, 2, 0.1], to: [3, 2, 0.1], lumens: 600 },
  { id: "one", kind: "spot", at: [4, 2.5, 1], lumens: 400 }, { id: "two", kind: "spot", at: [2, 2.5, 2], lumens: 400 }, { id: "three", kind: "spot", at: [1, 2.5, 1], lumens: 400 } ] });
const pictures = new Uint8Array(40 * 15 * 1200);
for (let n = 0; n < 40 * 15; n++) if (n < 15 * 15 || n > 25 * 15) for (let i = 0; i < 1200; i += 3) pictures[n * 1200 + i] = 120;
const song = makeSong({ duration: 40, pictures, beats: Array.from({ length: 80 }, (_, i) => i / 2), bars: Array.from({ length: 20 }, (_, i) => i * 4) });
out.ideas = Object.fromEntries(IDEAS.map(({ id }) => [id, Object.fromEntries(MODES.map(({ id: mode }) => {
  const lit = [], dark = [];
  let jump = 0, least = 9, most = 0;
  for (const place of placesOf(room.lights)) {
    let before = null;
    for (let t = 5; t < 35; t += 1 / 30) {
      const now = ideaAt(id, song, t, place, mode), sum = now.reduce((a, v) => a + v, 0) / place.pixels.length;
      if (before !== null) jump = Math.max(jump, Math.abs(sum - before));
      before = sum;
      (t > 17 && t < 24 ? dark : lit).push(sum);
      for (const v of now) most = Math.max(most, v);
      least = Math.min(least, Math.max(...now));
    }
  }
  const mean = (list) => list.reduce((a, v) => a + v, 0) / list.length;
  return [mode, { mean: mean(lit), dark: Math.min(...dark), jump, least, most }];
}))]));

out.found = Object.fromEntries(given.searches.map((text) => [text, findSongs(given.songs, text).map((s) => s.title)]));
out.timing = given.timing.map((t) => {
  try {
    const { at, long } = timingOf(t);
    return [at(0), at(10), long(200)];
  } catch (e) {
    return e.message;
  }
});
console.log(JSON.stringify(out));
