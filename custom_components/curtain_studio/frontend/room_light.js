// Curtain Studio – what the lights in the room do while a song plays: the ideas that the room preview shows (docs/adr/029, 019).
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
  return makeSong({ title: head.song.title, artist: head.song.artist, duration: head.song.duration, pictures, beats: head.beats?.times || [], bars: head.beats?.bars || [] });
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

/** The colours of one light at a time of the song. `picture`: what the curtain shows then. */
export function ideaAt(idea, song, t, place, out = new Float32Array(place.pixels.length * 3)) {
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
 * `follow` takes the colours the idea wants now and gives back what the lamp shows.
 */
export class Follower {
  constructor(link) {
    this.link = LINKS[link] || LINKS.direct;
    this.sent = -1e9;
    this.beat = null;
  }
  follow(wanted, t, beat = null) {
    const { every, fade } = this.link, since = t - this.sent, struck = beat !== this.beat;
    if (!this.to || since < 0 || since >= every * 1.5 || (struck && since >= every * 0.75) || (every < 0.1 && since >= every)) {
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
