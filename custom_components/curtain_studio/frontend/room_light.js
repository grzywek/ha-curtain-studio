// Curtain Studio – what the lights in the room do while a song plays (docs/adr/029, 033): what a lights file says (docs/lights-format.md), or one
// of the ideas, which are made from the curtain's pictures. Both know three lighting modes.
// Everything is a function of the song's time, so a jump in the song shows the same as playing up to there. Colours are linear, 0 to 1.
const V = new URL(import.meta.url).search;
const { sub, dot, cross, normalize, length, pixelAt } = await import(new URL(`./room_scene.js${V}`, import.meta.url).href);

export const FPS = 15;
const LEDS = 400;
const PICTURE = LEDS * 3;
const STEP = 0.5; // seconds: how often the colours of the pictures are looked at
const HUES = 12;
const BEAT_WAY = 6.4; // metres that the picture flows in a beat
const BESIDE = 0.6; // metres: a light this far beside the curtain is as near as one before it

/** The first one is what a room begins with (the owner's order, 2026-12-28). */
export const IDEAS = [
  { id: "spill", name: "The picture flows out", about: "The colours at the curtain's edges continue on the strips and lamps." },
  { id: "round", name: "Round the room", about: "Each beat moves to the next light, so the rhythm travels round the room." },
  { id: "calm", name: "Quiet colours", about: "The room takes the song's colours and changes slowly, without the beat." },
  { id: "pulse", name: "Beat in the light", about: "The same colours, a little brighter on every beat and more on the first beat of a bar." },
  { id: "wave", name: "Wave from the curtain", about: "On the first beat of a bar, light leaves the curtain and runs through the room." },
];

/** The lighting modes (docs/adr/033). */
export const MODES = [
  { id: "calm", name: "Calm", about: "Slow, soft background light" },
  { id: "normal", name: "Normal", about: "Light that follows the song" },
  { id: "party", name: "Party", about: "As bright and fast as the lamps can go" },
];
/** How much of its full light a light uses in a show, unless the user says otherwise: a GU10 gives far more light than the whole curtain. */
export const STRENGTH = { curtain: 1, spot: 0.12, strip: 0.12, screen: 0.5 };
export const CALM = 0.7;
export const PARTY = 5;
/** How bright a lamp gets in a mode at most, as a share of its full light (docs/lights-format.md). */
export const brightest = (light, mode) => (mode === "party" ? Math.min(1, light.party ?? PARTY * light.strength) : mode === "calm" ? CALM * light.strength : light.strength);
/** The shares of the modes, 1 together, some seconds on, while the light passes over to a mode: in a second from any other. */
export function passOver(shares, mode, seconds) {
  const was = shares[mode], now = Math.min(1, was + seconds), left = was < 1 ? (1 - now) / (1 - was) : 0;
  return Object.fromEntries(MODES.map(({ id }) => [id, id === mode ? now : shares[id] * left]));
}

/** How fast a light can follow, by its connection. `every`: seconds between two commands, `fade`: seconds until the lamp has the new colour. */
export const LINKS = {
  direct: { name: "By wire", every: 1 / FPS, fade: 0 },
  wled: { name: "WLED", every: 1 / 30, fade: 0.02 },
  hue: { name: "Hue through Home Assistant", every: 0.25, fade: 0.3 },
  hue_fast: { name: "Hue Entertainment (the bridge's fast mode)", every: 0.05, fade: 0.08 },
};

// ------------------------------------------------------------------ songs
export async function unpack(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}
/** A choreography file (docs/choreography-format.md) as a song. */
export async function readChoreography(buffer) {
  const bytes = new Uint8Array(buffer);
  if (bytes.length < 9 || String.fromCharCode(...bytes.slice(0, 4)) !== "CSCH") throw new Error("This is not a choreography file (.csch).");
  if (bytes[4] !== 1) throw new Error(`The choreography file has version ${bytes[4]}; this page reads version 1.`);
  const size = new DataView(buffer).getUint32(5);
  const head = JSON.parse(new TextDecoder().decode(bytes.slice(9, 9 + size)));
  const pictures = await unpack(bytes.slice(9 + size));
  if (pictures.length !== head.pictures * PICTURE) throw new Error("The choreography file is damaged: its pictures do not match its header.");
  return Object.assign(makeSong({ title: head.song.title, artist: head.song.artist, duration: head.song.duration, pictures, beats: head.beats?.times || [], bars: head.beats?.bars || [] }), { made: head.made });
}

/** A song that the ideas can use. `pictures`: linear light, one byte a colour; `bars`: the indexes of the beats that start a bar. */
export function makeSong({ title = "", artist = "", duration, pictures, beats = [], bars = [] }) {
  const song = { title, artist, duration, pictures, beats, bars, steps: [], first: new Set(bars) };
  const count = Math.floor(pictures.length / PICTURE), per = STEP * FPS;
  for (let k = 0; Math.round(k * per) < count; k++) song.steps.push(tally(pictures, Math.round(k * per), Math.min(count, Math.round((k + 1) * per))));
  const sorted = song.steps.map((s) => s.light).sort((a, b) => a - b);
  song.bright = sorted[Math.floor(sorted.length * 0.95)] || 1;
  song.gap = gapOf(beats);
  return song;
}

/** Seconds between two beats of a song, half a second without beats. A very slow or fast beat is halved or doubled, so what moves with it keeps its pace. */
function gapOf(beats) {
  let gap = beats.slice(1).map((b, i) => b - beats[i]).sort((a, b) => a - b)[(beats.length - 1) >> 1] || 0.5;
  while (gap > 0.75) gap /= 2;
  while (gap < 0.3) gap *= 2;
  return gap;
}

/** The light of some pictures by hue: [light, red, green, blue] for each of HUES hues and white. */
function tally(pictures, first, last) {
  const bins = Array.from({ length: HUES + 1 }, () => [0, 0, 0, 0]);
  let light = 0, n = 0;
  for (let p = first; p < last; p += 3, n++)
    for (let i = p * PICTURE; i < (p + 1) * PICTURE; i += 3) {
      const r = pictures[i], g = pictures[i + 1], b = pictures[i + 2], top = Math.max(r, g, b);
      light += r + g + b;
      if (top < 6) continue;
      const least = Math.min(r, g, b), spread = top - least;
      // In linear light a pale colour has little spread; under a third it counts as white.
      const hue = spread < top * 0.35 ? HUES : Math.round((top === r ? (g - b) / spread + 6 : top === g ? (b - r) / spread + 2 : (r - g) / spread + 4) * (HUES / 6)) % HUES;
      const bin = bins[hue];
      bin[0] += top;
      bin[1] += r;
      bin[2] += g;
      bin[3] += b;
    }
  return { bins, light: light / Math.max(1, n) };
}

const full = (c) => {
  const top = Math.max(c[0], c[1], c[2]);
  return top > 0 ? [c[0] / top, c[1] / top, c[2] / top] : [0, 0, 0];
};
/** A colour for a whole wall: paler colours of single LEDs would all look the same grey there. */
const vivid = (c) => full(c.map((v) => v - 0.8 * Math.min(...c)));
const mix = (a, b, k) => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];

/**
 * The colours for the room around a step of the song, the most useful first: from what the curtain shows some seconds around it,
 * those it shows little of right now. So the room completes the picture (docs/adr/019).
 */
function paletteAt(song, k) {
  if (!song.steps.length) return [];
  song.palettes ||= [];
  if (song.palettes[k]) return song.palettes[k];
  const around = Array.from({ length: HUES + 1 }, () => [0, 0, 0, 0]);
  let sum = 0;
  for (let i = Math.max(0, k - 8); i <= Math.min(song.steps.length - 1, k + 8); i++)
    song.steps[i].bins.forEach((bin, h) => {
      for (let c = 0; c < 4; c++) around[h][c] += bin[c];
      sum += bin[0];
    });
  const now = song.steps[k].bins, light = now.reduce((a, bin) => a + bin[0], 0);
  const rows = around.map((bin, h) => ({ h, colour: full(bin.slice(1)), share: sum ? bin[0] / sum : 0, here: light ? now[h][0] / light : 0 })).filter((r) => r.share > 0.05);
  rows.sort((a, b) => b.share - 0.6 * b.here - (a.share - 0.6 * a.here));
  return (song.palettes[k] = rows.slice(0, 4).map((r) => (r.h === HUES ? r.colour : vivid(r.colour))));
}
/** One of these colours at a time, passing over smoothly. `which` picks a different one for each light. */
export function colourAt(song, t, which = 0) {
  const at = t / STEP - 0.5, sum = [0, 0, 0];
  let weight = 0;
  for (let k = Math.floor(at) - 3; k <= Math.floor(at) + 4; k++) {
    const step = Math.min(song.steps.length - 1, Math.max(0, k)), palette = paletteAt(song, step);
    if (!palette.length) continue;
    const w = Math.max(0, 1 - Math.abs(k - at) / 3.5) ** 2, a = Math.floor(which), one = palette[a % palette.length], two = palette[(a + 1) % palette.length], c = mix(one, two, which - a);
    for (let i = 0; i < 3; i++) sum[i] += c[i] * w;
    weight += w;
  }
  return weight ? full(sum) : [0, 0, 0];
}
/** How much light the curtain gives around a time, 0 to 1 of the song's bright parts: a dark curtain means a dark room. */
export function levelAt(song, t) {
  const at = t / STEP - 0.5;
  let sum = 0, weight = 0;
  for (let k = Math.floor(at) - 1; k <= Math.floor(at) + 2; k++) {
    const step = song.steps[Math.min(song.steps.length - 1, Math.max(0, k))];
    if (!step) continue;
    const w = Math.max(0, 1 - Math.abs(k - at) / 2);
    sum += w * step.light;
    weight += w;
  }
  return weight ? Math.min(1, sum / weight / song.bright) ** 0.7 : 0;
}
/** The beat before a time: which one, how long ago, whether it starts a bar, and the time from it to the next. Null before the first and without beats. */
export function beatAt(song, t) {
  const b = song.beats;
  if (!b.length || t < b[0]) return null;
  let low = 0, high = b.length - 1;
  while (low < high) {
    const middle = (low + high + 1) >> 1;
    if (b[middle] <= t) low = middle;
    else high = middle - 1;
  }
  const gap = low + 1 < b.length ? b[low + 1] - b[low] : low ? b[low] - b[low - 1] : 0.5;
  if (t - b[low] > gap * 1.5) return null;
  let bar = low;
  while (bar > 0 && !song.first.has(bar)) bar--;
  return { index: low, since: t - b[low], gap, first: song.first.has(low), bar: song.first.has(bar) ? bar : null, sinceBar: song.first.has(bar) ? t - b[bar] : null };
}

/** The curtain's picture at a time, linear, 0 to 1. */
export function pictureAt(song, t, out = new Float32Array(PICTURE)) {
  const n = Math.floor(Math.max(0, t) * FPS) * PICTURE;
  if (n + PICTURE > song.pictures.length) return out.fill(0);
  for (let i = 0; i < PICTURE; i++) out[i] = song.pictures[n + i] / 255;
  return out;
}

// ------------------------------------------------------------------ lights files
const MOST = { bytes: 12000000, seconds: 900, lights: 20, cells: 600 };
/**
 * A lights file (docs/lights-format.md): what every lamp of a room does during a song, in up to three modes. `lights`: {id, kind, cells, from}, where
 * `from` is its first cell in a moment. `modes`, by id: {fps, moments, data} and, when the curtain has pictures of its own, `curtain`: {fps, count, pictures}.
 */
export async function readLights(buffer) {
  const bytes = new Uint8Array(buffer), above = (v) => typeof v === "number" && Number.isFinite(v) && v > 0;
  if (bytes.length < 9 || String.fromCharCode(...bytes.slice(0, 4)) !== "CSLT") throw new Error("This is not a lights file (.cslt).");
  if (bytes[4] !== 1) throw new Error(`The lights file has version ${bytes[4]}; this page reads version 1.`);
  const right = (fine, what) => {
    if (!fine) throw new Error(`Cannot use this lights file: ${what}.`);
  };
  right(bytes.length <= MOST.bytes, "it is larger than 12 MB");
  const size = new DataView(buffer).getUint32(5);
  let head = null;
  try {
    if (9 + size <= bytes.length) head = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(9, 9 + size)));
  } catch {} // said in the next line
  right(head && typeof head === "object" && !Array.isArray(head), "its header cannot be read");
  const { song, lights, modes } = head;
  right(song && typeof song.title === "string" && above(song.duration), "its header does not say which song it is for and how long that is");
  right(song.duration <= MOST.seconds, "its song is longer than 15 minutes");
  right(Array.isArray(lights) && lights.length && lights.every((l) => l && typeof l.id === "string" && l.id && Number.isInteger(l.cells) && l.cells > 0 && (l.kind === "strip" || (l.kind === "spot" && l.cells === 1))), "a light in its header is not a spot with one cell or a strip with some");
  right(new Set(lights.map((l) => l.id)).size === lights.length, "two of its lights have the same id");
  right(Array.isArray(modes) && modes.length && modes.every((m) => m && MODES.some(({ id }) => id === m.id) && above(m.fps) && (m.curtain === undefined || above(m.curtain))), "a mode in its header is not calm, normal or party with its moments a second");
  right(new Set(modes.map((m) => m.id)).size === modes.length, "one of its modes is there twice");
  const cells = lights.reduce((sum, l) => sum + l.cells, 0);
  right(lights.length <= MOST.lights && cells <= MOST.cells, `it has more than ${MOST.lights} lights or ${MOST.cells} cells`);
  const data = await unpack(bytes.slice(9 + size)).catch(() => right(false, "its light is damaged")), file = { song, choreography: head.choreography, designer: head.designer || "", idea: head.idea || "", parts: Array.isArray(head.parts) ? head.parts : [], wings: Array.isArray(head.wings) ? head.wings : [], lights: [], cells, modes: {}, commands: {} };
  let at = 0;
  const take = (length) => data.subarray(at, (at += length));
  for (const { id, kind, cells: own } of lights) file.lights.push({ id, kind, cells: own, from: file.lights.reduce((sum, l) => sum + l.cells, 0) });
  for (const { id, fps, curtain } of modes) {
    const mode = (file.modes[id] = { fps, moments: Math.ceil(song.duration * fps), curtain: null });
    mode.data = take(mode.moments * cells * 3);
    if (curtain) {
      const count = Math.ceil(song.duration * curtain);
      mode.curtain = { fps: curtain, count, pictures: take(count * PICTURE) };
    }
  }
  right(at === data.length, "its light does not match its header");
  return file;
}
/** The two moments around a second and how far it is from the first to the second one, or null after the last. */
function around(t, fps, count) {
  const at = Math.max(0, t) * fps, n = Math.floor(at);
  return n < count ? [n, Math.min(count - 1, n + 1), at - n] : null;
}
/** Whether a lights file says what a light does in a mode. */
export const speaksFor = (file, mode, id) => !!file.modes[mode] && file.lights.some((l) => l.id === id);
/** The bytes of a light's cells at a moment. */
const cellsAt = (file, mode, light, n) => file.modes[mode].data.subarray((n * file.cells + light.from) * 3, (n * file.cells + light.from + light.cells) * 3);
/** Bytes of a lights file as light, for as many pixels as the light has in the room. Between two cells they pass into each other. */
function shining(bytes, pixels) {
  const cells = bytes.length / 3, out = new Float32Array(pixels * 3);
  for (let i = 0; i < pixels; i++) {
    const at = cells === pixels ? i : Math.max(0, Math.min(cells - 1, ((i + 0.5) / pixels) * cells - 0.5)), a = Math.floor(at), b = Math.min(cells - 1, a + 1);
    for (let c = 0; c < 3; c++) out[i * 3 + c] = ((bytes[a * 3 + c] + (bytes[b * 3 + c] - bytes[a * 3 + c]) * (at - a)) / 255) ** 2;
  }
  return out;
}
/**
 * What a lights file has for a second of its choreography in a mode: `lights`, the colours of every light by its id, and `curtain`, the curtain's own
 * picture, or null when it shows the choreography's. `pixels`: how many the lights have in the room, by id, where that is not the number of their cells.
 */
export function lightsAt(file, mode, t, pixels = {}) {
  const m = file.modes[mode], at = m && around(t, m.fps, m.moments), lights = {};
  if (!m) return { lights, curtain: null };
  for (const light of file.lights) {
    const wide = pixels[light.id] || light.cells;
    if (!at) {
      lights[light.id] = new Float32Array(wide * 3);
      continue;
    }
    const one = cellsAt(file, mode, light, at[0]), two = cellsAt(file, mode, light, at[1]), mixed = new Float32Array(one.length);
    for (let i = 0; i < one.length; i++) mixed[i] = one[i] + (two[i] - one[i]) * at[2];
    lights[light.id] = shining(mixed, wide);
  }
  return { lights, curtain: m.curtain && ownPicture(m.curtain, t) };
}
/** A picture of the curtain from a lights file. The curtain takes 15 pictures a second, so the ones between two of the file change that often. */
function ownPicture({ fps, count, pictures }, t) {
  const at = around(Math.floor(t * FPS + 1e-6) / FPS, fps, count), out = new Float32Array(PICTURE);
  if (at) for (let i = 0; i < PICTURE; i++) out[i] = (pictures[at[0] * PICTURE + i] + (pictures[at[1] * PICTURE + i] - pictures[at[0] * PICTURE + i]) * at[2]) / 255;
  return out;
}

// ------------------------------------------------------------------ commands for a slow lamp
export const SLOW = 0.1; // seconds between two commands: from here on it matters which moments of a light are sent
const SEEN = 20; // of 255: a smaller change needs no command of its own
const SPAN = 4; // seconds: over this long, the lamp gets no more commands than its number a second. Two may follow each other faster.
/**
 * The commands with which a slow lamp shows its part of a lights file, for the whole song: [{at, bytes}]. A program that sends one whenever it may
 * misses a flash that lasts 0.1 s. So this one looks at the whole file:
 *
 * 1. The strongest change gets its moment first, and one on a beat counts half as much again.
 * 2. A flash takes two commands, there and back. If they do not fit between the stronger ones, it is left out as a whole.
 * 3. The room that is left goes to the slower changes.
 *
 * `every`: seconds between two commands of the lamp.
 */
export function commandsOf(file, mode, id, every, beats = []) {
  const key = `${mode} ${id} ${every}`;
  if (file.commands[key]) return file.commands[key];
  const { fps, moments } = file.modes[mode], light = file.lights.find((l) => l.id === id), whole = (seconds) => Math.ceil(seconds * fps - 1e-6);
  const near = whole(0.75 * every), usual = whole(every), many = Math.round(SPAN / every), quick = Math.round(0.1 * fps); // the first two: moments between two commands, at least and as a rule
  const at = Array.from({ length: moments }, (_, n) => cellsAt(file, mode, light, n)), calm = at.slice(); // `calm`: without the flashes that are left out
  const apart = (a, b) => {
    let sum = 0;
    for (let i = 0; i < a.length; i += 3) sum += Math.max(Math.abs(a[i] - b[i]), Math.abs(a[i + 1] - b[i + 1]), Math.abs(a[i + 2] - b[i + 2]));
    return (sum * 3) / a.length;
  };
  /** Of the moments from one to before another, the one that is furthest from a colour. */
  const furthest = (list, from, to, colour) => {
    let best = from, far = -1;
    for (let n = from; n < Math.min(to, moments); n++) {
      const d = apart(list[n], colour);
      if (d > far) [best, far] = [n, d];
    }
    return best;
  };

  // How strong the change is that begins at each moment. Going back to what the lamp has just shown, as at the end of a flash, is no change of its own,
  // unless it leads away from the colour of the second around it: then it is the next of several flashes.
  const beaten = new Set(beats.flatMap((b) => [Math.floor(b * fps), Math.ceil(b * fps)])), all = (bytes) => bytes.reduce((sum, v) => sum + v, 0), changes = [];
  const half = Math.ceil(fps / 2), second = new Float32Array(light.cells * 3), mean = new Float32Array(light.cells * 3), steps = new Float32Array(moments);
  const from = (n, first, away) => {
    let least = apart(at[n], at[first - 1]);
    if (!away) for (let b = first - 2; b >= Math.max(0, first - usual - 1); b--) least = Math.min(least, apart(at[n], at[b]));
    return least;
  };
  const leads = new Uint8Array(moments);
  for (let n = -half; n < moments; n++) {
    if (n + half < moments) at[n + half].forEach((v, i) => (second[i] += v));
    if (n - half - 1 >= 0) at[n - half - 1].forEach((v, i) => (second[i] -= v));
    if (n < 1) continue;
    const summed = Math.min(moments - 1, n + half) - Math.max(0, n - half) + 1;
    for (let i = 0; i < mean.length; i++) mean[i] = second[i] / summed;
    leads[n] = apart(at[n], mean) > apart(at[n - 1], mean) + SEEN ? 1 : 0;
    steps[n] = from(n, n, leads[n]);
  }
  for (let n = 1; n < moments; n++) {
    if (steps[n] < SEEN / 4) continue;
    let grown = steps[n], next = 0;
    for (let k = n + 1; k <= Math.min(moments - 1, n + quick); k++) [grown, next] = [Math.max(grown, from(k, n, leads[n])), Math.max(next, steps[k])];
    if (next > 1.3 * steps[n]) grown = steps[n]; // the stronger step comes right after it
    const darker = all(at[Math.min(moments - 1, n + 1)]) < all(at[n - 1]);
    const strength = ((steps[n] + grown) / 2) * (beaten.has(n) ? 1.5 : 1) * (darker ? 0.7 : 1); // the eye goes to a light that comes on
    if (strength > SEEN) changes.push({ n, strength });
  }
  changes.sort((a, b) => b.strength - a.strength || a.n - b.n);

  const times = [0];
  /** Take moments for commands, if there is room for all of them. */
  const take = (...more) => {
    const after = times.findLastIndex((n) => n < more[0]) + 1, from = Math.max(0, after - many), some = [...times.slice(from, after), ...more, ...times.slice(after, after + many)].sort((a, b) => a - b);
    if (some.some((n, i) => (i && n - some[i - 1] < near) || (i >= many && n - some[i - many] < SPAN * fps))) return false;
    times.push(...more);
    times.sort((a, b) => a - b);
    return true;
  };
  const colours = new Map([[0, at[0]]]); // of the moments in `times`, as far as they are known
  for (const { n } of changes) {
    const before = at[n - 1], top = furthest(at, n, n + near, before), far = apart(at[top], before);
    let back = top + 1;
    while (back < moments && back <= n + usual && apart(at[back], at[top]) < far / 2) back++;
    const ends = Math.max(n + near, back), flash = back <= n + usual && ends < moments;
    if (flash ? take(n, ends) : take(n)) colours.set(n, at[top]);
    else if (flash) calm.fill(before, n, back);
  }

  /** What there is to send in the time between two commands, when the lamp shows `shown`. */
  const between = (n, next, shown) => {
    for (let k = n + usual; next === moments ? k < moments : k + near <= next; k++) {
      const end = Math.min(next, k + usual), far = furthest(calm, k, end, shown);
      if ((next === moments || far + near <= next) && apart(calm[far], shown) > 3 * SEEN && apart(calm[far], calm[far - 1]) > SEEN && take(far)) return [far, calm[far]]; // a quick one: its own moment
      const mean = new Float32Array(light.cells * 3);
      for (let i = k; i < end; i++) for (let c = 0; c < mean.length; c++) mean[c] += calm[i][c] / (end - k);
      if (apart(mean, shown) >= 4 && take(k)) return [k, mean];
    }
    return null;
  };
  const commands = [];
  for (let i = 0; i < times.length; i++) {
    const n = times[i], next = times[i + 1] ?? moments, shown = commands.at(-1)?.bytes;
    const bytes = colours.get(n) ?? calm[furthest(calm, n, Math.min(next, n + usual), shown)]; // the way back from a flash
    commands.push({ at: n / fps, bytes });
    const more = between(n, next, bytes);
    if (more) colours.set(...more);
  }
  return (file.commands[key] = commands);
}
/** The command that a slow lamp has at a second: its number and its colours, for as many pixels as the light has in the room. */
export function commandAt(commands, t, pixels) {
  let low = 0, high = commands.length - 1;
  while (low < high) {
    const middle = (low + high + 1) >> 1;
    if (commands[middle].at <= t + 1e-6) low = middle;
    else high = middle - 1;
  }
  return { index: low, colours: shining(commands[low].bytes, pixels) };
}

// ------------------------------------------------------------------ lights and their places
/**
 * Where every pixel of the lights is, seen from the curtain: `far` (metres from it, and on along a hallway), `side` (0 at its left edge, 1 at its right one),
 * `late` (beats until a picture that flows out of the curtain is there). Every light starts on a beat or half a beat: the owner heard that a strip 1.4 s
 * behind the curtain, between two beats, was late (2026-12-28).
 */
export function placesOf(lights) {
  const curtain = lights.find((l) => l.kind === "curtain");
  const shown = lights.filter((l) => l.show && l.kind !== "curtain");
  const middle = curtain ? pixelAt(curtain, 9.5, 9.5) : [0, 0, 0];
  const out = curtain ? normalize(cross(curtain.down, curtain.right)) : [1, 0, 0], right = curtain ? normalize(curtain.right) : [0, 0, 1], wide = curtain ? length(curtain.right) : 2;
  // Round the room: by the angle around the middle of the lights, seen from above.
  const centres = shown.map((l) => pixelAt(l, (l.w - 1) / 2, (l.h - 1) / 2));
  const mean = [0, 1, 2].map((a) => centres.reduce((s, c) => s + c[a], 0) / Math.max(1, centres.length));
  const order = shown.map((l, i) => ({ i, angle: Math.atan2(centres[i][2] - mean[2], centres[i][0] - mean[0]) })).sort((a, b) => a.angle - b.angle);
  return shown.map((light, i) => {
    const pixels = [];
    for (let y = 0; y < light.h; y++) for (let x = 0; x < light.w; x++) {
      const d = sub(pixelAt(light, x, y), middle);
      const beside = Math.max(0, Math.abs(dot(d, right)) - wide / 2 - BESIDE);
      pixels.push({ far: Math.max(0, dot(d, out)) + beside, side: dot(d, right) / wide + 0.5 });
    }
    const nearest = Math.min(...pixels.map((p) => p.far)), start = Math.round((nearest / BEAT_WAY) * 2) / 2;
    for (const p of pixels) p.late = start + (p.far - nearest) / BEAT_WAY;
    return { light, pixels, turn: order.findIndex((o) => o.i === i), of: shown.length, index: i };
  });
}

/** At most 3 flashes a second: on faster songs only every other beat brightens the room (WCAG 2.3.1). */
const counts = (beat) => beat && (beat.gap >= 1 / 3 || beat.index % 2 === 0);
const fall = (since, seconds) => Math.exp(-since / seconds);

/** The colours of one light at a time of the song, as shares of the brightest light that it has in this mode. */
export function ideaAt(idea, song, t, place, mode = "normal", out = new Float32Array(place.pixels.length * 3)) {
  if (mode === "calm") return calmAt(idea, song, t, place, out);
  if (mode === "party" && song.beats.length) return partyAt(idea, song, t, place, out); // without beats, only the light is stronger
  const beat = beatAt(song, t), level = levelAt(song, t), wide = place.pixels.length > 1;
  const speed = 4 / Math.max(0.6, Math.min(1.4, (beat?.gap || 0.5) * 2)); // a wave crosses four metres in two beats
  const plain = wide ? null : colourAt(song, t, place.index);
  place.pixels.forEach((p, i) => {
    let colour, gain;
    if (idea === "spill") {
      [colour, gain] = edgeAt(song, Math.max(0, t - p.late * song.gap), p.side);
    } else {
      // Along a strip two colours pass into each other and move slowly.
      colour = plain || colourAt(song, t, place.index + 0.5 + 0.5 * Math.sin((i / (place.pixels.length - 1)) * 2.6 + t * 0.35));
      gain = level * (idea === "calm" ? 0.7 : 0.4);
      if (beat && idea === "pulse" && counts(beat)) gain += level * (beat.first ? 0.6 * fall(beat.since, 0.28) : 0.22 * fall(beat.since, 0.2));
      if (beat && idea === "round" && counts(beat)) {
        const mine = beat.index % place.of === place.turn;
        gain = level * (0.18 + (mine ? 0.82 * fall(beat.since, 0.45 * beat.gap + 0.1) : 0));
      }
      if (beat && idea === "wave") {
        gain = level * 0.2;
        const since = beat.sinceBar ?? beat.since, behind = since * speed - p.far;
        if (behind > -0.35) gain += level * 0.8 * (behind < 0 ? 1 + behind / 0.35 : fall(behind, 1.1));
      }
    }
    for (let c = 0; c < 3; c++) out[i * 3 + c] = Math.min(1, colour[c] * gain);
  });
  return out;
}
/** What an idea does with one light in a whole song, as a lights file, so that a slow lamp gets its commands chosen in the same way (commandsOf). */
export function ideaFile(idea, song, place, mode) {
  const { id, kind } = place.light, cells = place.pixels.length, moments = Math.ceil(song.duration * FPS), data = new Uint8Array(moments * cells * 3), one = new Float32Array(cells * 3);
  for (let n = 0; n < moments; n++) {
    ideaAt(idea, song, n / FPS, place, mode, one);
    for (let i = 0; i < one.length; i++) data[n * one.length + i] = Math.round(255 * Math.sqrt(one[i]));
  }
  return { lights: [{ id, kind, cells, from: 0 }], cells, modes: { [mode]: { fps: FPS, moments, data, curtain: null } }, commands: {} };
}
const WARM = [1, 0.5, 0.2]; // for a room whose curtain is dark
/** A colour of the song and how much light it has there. The less there is, the warmer it gets. */
const warmer = (colour, light) => full(colour.map((v, c) => v * light + WARM[c] * 0.03));
/** An idea in calm: colours from some seconds of the song, no beats, half the light of normal and always some. */
function calmAt(idea, song, t, place, out) {
  const most = 0.5 / CALM, wide = place.pixels.length > 1, turns = (seconds, where) => 0.75 + 0.25 * Math.cos(2 * Math.PI * (t / seconds - where));
  const sway = idea === "round" ? turns(16, place.turn / place.of) : 1, one = wide || idea === "spill" ? null : slowColourAt(song, t, place.index), [, level] = slowEdgeAt(song, t, 0.5, 20);
  place.pixels.forEach((p, i) => {
    // The picture drifts out of the curtain at a slow walk. The other ideas have the song's colours, which wander along a strip.
    const [colour, light] = idea === "spill" ? slowEdgeAt(song, t - 0.7 * p.far, p.side) : [one || slowColourAt(song, t, place.index + 0.5 + 0.5 * Math.sin((i / (place.pixels.length - 1)) * 2.6 + t * 0.15)), level];
    const gain = most * (0.35 + 0.65 * light ** 0.7) * sway * (idea === "wave" ? turns(12, p.far / 8) : 1);
    for (let c = 0; c < 3; c++) out[i * 3 + c] = Math.min(1, colour[c] * gain);
  });
  return out;
}
/** An idea in party: dark between the beats, and on every beat as much light as there is. It begins white, as a flash does. */
function partyAt(idea, song, t, place, out) {
  const beat = beatAt(song, t), level = 0.35 + 0.65 * levelAt(song, t), wide = place.pixels.length > 1, plain = wide ? null : colourAt(song, t, place.index);
  const hit = (b, seconds) => (b && counts(b) ? (b.first ? 1 : 0.75) * fall(b.since, seconds) : 0);
  place.pixels.forEach((p, i) => {
    let colour = plain || colourAt(song, t, place.index + 0.5 + 0.5 * Math.sin((i / (place.pixels.length - 1)) * 2.6 + t)), gain, struck = beat;
    if (idea === "spill") {
      // The picture flows out as in normal, but the beat strikes everywhere at once: one light after the other, the room would never be dark.
      const [flows, light] = edgeAt(song, Math.max(0, t - p.late * song.gap), p.side);
      if (light > 0) colour = flows;
      gain = (0.4 + 0.6 * light) * (0.05 + 0.95 * hit(beat, 0.13));
    } else if (idea === "round") {
      const turn = beat ? (beat.index - place.turn + place.of * 1000) % place.of : -1, mine = turn === 0 || (place.of > 3 && turn === Math.floor(place.of / 2));
      gain = 0.04 + 0.96 * (beat?.first || mine ? hit(beat, 0.4 * (beat?.gap || 0.5)) : 0);
      if (!mine && !beat?.first) struck = null;
    } else if (idea === "wave") {
      struck = beatAt(song, t - (p.far / BEAT_WAY) * song.gap);
      gain = 0.04 + 0.96 * hit(struck, 0.12);
    } else if (idea === "pulse") gain = 0.05 + 0.95 * hit(beat, 0.14);
    else gain = 0.35 + 0.65 * hit(beat, 0.25);
    const white = idea === "calm" ? 0 : 0.6 * hit(struck, 0.045);
    for (let c = 0; c < 3; c++) out[i * 3 + c] = Math.min(1, (colour[c] + (1 - colour[c]) * white) * gain * level);
  });
  return out;
}
/** The light of the curtain's 20 columns in each step of the song: red, green and blue, for what moves slowly. */
function columnsOf(song) {
  if (song.columns) return song.columns;
  const count = Math.floor(song.pictures.length / PICTURE), per = STEP * FPS, columns = new Float32Array(song.steps.length * 60);
  for (let n = 0; n < count; n++) {
    const k = Math.min(song.steps.length - 1, Math.floor(n / per)) * 60;
    for (let i = 0; i < PICTURE; i++) columns[k + (i % 60)] += song.pictures[n * PICTURE + i] / per;
  }
  return (song.columns = columns);
}
/** The steps of the song in the three seconds before and after a time, each with its weight. */
function slowly(song, t, each) {
  const at = t / STEP - 0.5, last = song.steps.length - 1;
  if (last >= 0) for (let k = Math.ceil(at - 6); k < at + 6; k++) each(Math.max(0, Math.min(last, k)), Math.cos((Math.PI / 12) * (k - at)) ** 2);
}
/** What edgeAt says, over six seconds and some columns to each side, which pass into each other. */
function slowEdgeAt(song, t, side, columns = 7) {
  const light = columnsOf(song), middle = Math.max(0, Math.min(1, side)) * 19, sum = [0, 0, 0], from = Math.max(0, Math.ceil(middle - columns)), to = Math.min(19, Math.floor(middle + columns));
  let weight = 0;
  slowly(song, t, (step, near) => {
    for (let x = from; x <= to; x++) {
      const w = near * (1 - Math.abs(x - middle) / columns);
      weight += w;
      for (let c = 0; c < 3; c++) sum[c] += light[step * 60 + x * 3 + c] * w;
    }
  });
  const level = weight ? Math.min(1, (((sum[0] + sum[1] + sum[2]) / weight) * 20) / song.bright) : 0;
  return [warmer(vivid(full(sum)), level), level];
}
/** What colourAt says, over six seconds. */
function slowColourAt(song, t, which) {
  const a = Math.floor(which), sum = [0, 0, 0];
  let weight = 0;
  slowly(song, t, (step, near) => {
    const palette = paletteAt(song, step), light = Math.min(1, song.steps[step].light / song.bright);
    weight += near;
    if (palette.length) mix(palette[a % palette.length], palette[(a + 1) % palette.length], which - a).forEach((v, c) => (sum[c] += v * light * near));
  });
  return warmer(sum.map((v) => v / (weight || 1)), 1);
}
/** What the curtain shows at its nearer edge: the colour of its light there, and how much of it there is. */
function edgeAt(song, t, side) {
  const n = Math.floor(t * FPS) * PICTURE, at = Math.max(0, Math.min(14, side * 14)), from = Math.floor(at), sum = [0, 0, 0]; // six columns, which move along with the light
  if (n + PICTURE > song.pictures.length) return [sum, 0];
  for (let y = 0; y < 20; y++) for (let x = from; x < Math.min(20, from + 7); x++) for (let c = 0; c < 3; c++) sum[c] += song.pictures[n + (y * 20 + x) * 3 + c] * (x === from ? 1 - at + from : x === from + 6 ? at - from : 1);
  const light = (sum[0] + sum[1] + sum[2]) / 120;
  return [vivid(full(sum)), Math.min(1, light / Math.max(20, song.bright / 400)) ** 0.8];
}

/**
 * A lamp behind its connection: it gets a command now and then and needs a moment to follow. A beat is sent first, the rest when there is time.
 * `follow` takes the colours that the light should have now and gives back what the lamp shows. `beat`: what makes a moment one that goes first, the
 * number of a beat or of a command (commandAt).
 */
export class Follower {
  constructor(link) {
    this.link = LINKS[link] || LINKS.direct;
    this.sent = -1e9;
    this.beat = null;
  }
  follow(wanted, t, beat = null) {
    const { every, fade } = this.link, since = t - this.sent, struck = beat !== this.beat, due = since >= every * 1.5 && wanted.some((v, i) => v !== this.to?.[i]);
    if (!this.to || since < 0 || due || (struck && since >= every * 0.75) || (every < SLOW && since >= every)) {
      this.from = this.now ? this.now.slice() : new Float32Array(wanted);
      this.to = new Float32Array(wanted);
      this.sent = t;
      this.beat = beat;
    }
    const k = fade > 0 ? Math.min(1, Math.max(0, (t - this.sent) / fade)) : 1;
    this.now ||= new Float32Array(wanted.length);
    for (let i = 0; i < this.now.length; i++) this.now[i] = this.from[i] + (this.to[i] - this.from[i]) * k;
    return this.now.slice();
  }
}

// ------------------------------------------------------------------ a song made here, for a room without any
/** 64 seconds at 120 BPM: quiet, full, quiet, full. Neon frames open on the beat, single lights drift in the quiet parts. */
export function demoSong() {
  const duration = 64, beats = Array.from({ length: 128 }, (_, i) => i * 0.5), bars = Array.from({ length: 32 }, (_, i) => i * 4), pictures = new Uint8Array(duration * FPS * PICTURE);
  const colour = (h) => [0, 1 / 3, 2 / 3].map((o) => Math.max(0, Math.min(1, Math.abs((((h + o) % 1) * 6) - 3) - 1)) ** 2);
  const put = (n, x, y, c, k) => {
    if (x < 0 || y < 0 || x > 19 || y > 19) return;
    for (let i = 0; i < 3; i++) pictures[(n * LEDS + y * 20 + x) * 3 + i] = Math.min(255, pictures[(n * LEDS + y * 20 + x) * 3 + i] + 255 * c[i] * k);
  };
  for (let n = 0; n < duration * FPS; n++) {
    const t = n / FPS, part = Math.floor(t / 16) % 2, base = [0.58, 0.9, 0.5, 0.03][Math.floor(t / 16)];
    if (part)
      for (let ring = 0; ring < 5; ring++) {
        const age = t - (Math.floor(t / 0.5) - ring) * 0.5, r = age * 5.5, k = Math.max(0, 1 - age / 2.2) * (age < 0.13 ? 1 : 0.75), c = colour((base + 0.09 * ((Math.floor(t / 0.5) - ring) % 4)) % 1);
        for (let y = 0; y < 20; y++) for (let x = 0; x < 20; x++) put(n, x, y, c, k * Math.max(0, 1 - Math.abs(Math.max(Math.abs(x - 9.5), Math.abs(y - 9.5)) - r) / 0.9));
      }
    else
      for (let s = 0; s < 22; s++) {
        const x = (s * 7.3) % 20, y = (s * 3.7 + t * (0.5 + (s % 5) * 0.16)) % 22, c = colour((base + 0.05 * (s % 4)) % 1), k = 0.35 + 0.35 * Math.sin(t * 1.3 + s);
        put(n, Math.floor(x), Math.floor(y), c, Math.max(0, k) * (1 - (y % 1)));
        put(n, Math.floor(x), Math.floor(y) + 1, c, Math.max(0, k) * (y % 1));
      }
  }
  return { ...makeSong({ title: "Test loop", artist: "Curtain Studio", duration, pictures, beats, bars }), demo: true };
}
