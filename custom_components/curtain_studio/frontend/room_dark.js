// Curtain Studio – how the owner's settings Brightness and Darkness change the light that was designed for a song (docs/adr/034). The same as darkness.py,
// party.py and lamps.py do for the real lamps; tests/fixtures/darkness.json holds both to the same result. The numbers are explained there.
const FPS = 15, PICTURE = 1200;

/** What each mode begins with, as in lighting.py. Calm has no Darkness. */
export const LEVELS = { calm: { brightness: 50 }, normal: { brightness: 50, darkness: 60 }, party: { brightness: 50, darkness: 70 } };
const MOST_DARK = 0.85, GLOW = 0.3, BLACK = { normal: 0.9, party: 0.7 };
const LEAST = 6, LONGEST_DARK = 45, LEAVES = 12, AROUND = 40, WINDOW = 2, LONGEST_BAR = 6; // seconds
const PHRASE = 8, BEFORE_BEATS = 2, BEFORE = 1.2, BEFORE_LEFT = 0.1, FADE = 0.15;
const FADES = 1, KEEPS = [6, 30], MOVES = 0.29, STRONGER = 1.2, TAIL = 0.5, PATCHES = 3, LIT = 0.4, BLOCKS = [0, 2, 1, 3], SPARKS = 4, FLASH = 0.6, BLINK = 0.5, SOFT = 0.8, STEPS = 16;
const CHANGES = 16, HURRIES = 4, SLIDES = ["run", "jump", "burst", "chase", "fill", "sparks"]; // beats, and the movements
const PALE = 0.65, WHITE = [1, 0.75, 0.45];

const whole = (x) => Math.floor(x + 0.5), clamp = (x) => Math.max(0, Math.min(1, x));

// ------------------------------------------------------------------ when
function edgesOf(bars, duration) {
  const known = [0, ...bars.filter((b) => b > 0.05 && b < duration - 0.05), duration], out = [];
  for (let k = 0; k + 1 < known.length; k++) {
    const start = known[k], long = known[k + 1] - start, pieces = long > LONGEST_BAR ? Math.max(1, whole(long / WINDOW)) : 1;
    for (let n = 0; n < pieces; n++) out.push(start + (long * n) / pieces);
  }
  return [...out, duration];
}
/** The mean of `value` of the bytes in each bar. `size`: bytes at one moment, of which there are `often` a second. */
function perBar(data, size, often, edges, value) {
  const count = Math.floor(data.length / size);
  return edges.slice(1).map((end, k) => {
    const first = Math.min(whole(edges[k] * often), count - 1), last = Math.max(first + 1, Math.min(whole(end * often), count));
    let sum = 0;
    for (let i = first * size; i < last * size; i++) sum += value(data[i]);
    return sum / ((last - first) * size);
  });
}
const middle = (values) => values.map((_, n) => [-2, -1, 0, 1, 2].map((k) => values[Math.max(0, Math.min(values.length - 1, n + k))]).sort((a, b) => a - b)[2]);
const placeOf = (value, others) => (others.filter((v) => v < value).length + others.filter((v) => v <= value).length) / 2 / others.length;
function runs(opens) {
  const starts = opens.map((_, n) => n).filter((n) => !n || opens[n] !== opens[n - 1]);
  return starts.map((start, k) => [start, starts[k + 1] ?? opens.length]);
}
function settle(opens, edges) {
  for (;;) {
    const all = runs(opens), long = ([a, b]) => edges[b] - edges[a], [first, last] = all.reduce((least, run) => (long(run) < long(least) ? run : least));
    if (all.length < 2 || edges[last] - edges[first] >= LEAST) return;
    opens.fill(!opens[first], first, last);
  }
}
function wake(opens, strength, edges) {
  const todo = runs(opens).filter(([a]) => !opens[a]);
  while (todo.length) {
    const [start, end] = todo.pop(), inside = [];
    for (let n = start; n < end; n++) if (edges[n] >= edges[start] + LEAVES && edges[n + 1] <= edges[end] - LEAVES) inside.push(n);
    if (edges[end] - edges[start] <= LONGEST_DARK || !inside.length) continue;
    let first = inside.reduce((best, n) => (strength[n] > strength[best] ? n : best)), last = first + 1;
    while (first > start && last < end && (edges[last] - edges[first] < LEAST || last - first < PHRASE / 2)) strength[first - 1] > strength[last] ? first-- : last++;
    opens.fill(true, first, last);
    todo.push([start, first], [last, end]);
  }
}
/** The song in stretches, with the lamps (`open`) and without them: [{start, end, open}]. `mode`: of a lights file. `cells`: how many it has. */
export function stretches(mode, cells, pictures, bars, duration, darkness) {
  const edges = edgesOf(bars, duration), lamps = perBar(mode.data, cells * 3, mode.fps, edges, (v) => Math.floor((v * v + 127) / 255)), curtain = perBar(pictures, PICTURE, FPS, edges, (v) => v);
  const mixed = middle(lamps.map((v, n) => 0.6 * placeOf(v, lamps) + 0.4 * placeOf(curtain[n], curtain)));
  const strength = mixed.map((v, n) => {
    const from = edges.findIndex((e) => e >= edges[n] - AROUND), to = edges.filter((e) => e <= edges[n] + AROUND).length;
    return placeOf(v, mixed) + placeOf(v, mixed.slice(from, to));
  });
  let dark = ((MOST_DARK * darkness) / 100) * duration, limit = 0;
  for (const [place, seconds] of strength.map((v, n) => [v, edges[n + 1] - edges[n]]).sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
    if (dark < seconds / 2) break;
    dark -= seconds;
    limit = place;
  }
  const opens = strength.map((v) => v > limit);
  settle(opens, edges);
  if (darkness < 100) wake(opens, strength, edges);
  return runs(opens).map(([a, b]) => ({ start: edges[a], end: edges[b], open: opens[a] }));
}
/** The same with the open stretches cut into phrases of about PHRASE bars, for party. */
export function phrases(parts, bars) {
  return parts.flatMap((part) => {
    const inside = part.open ? bars.filter((b) => b > part.start + 0.05 && b < part.end - 0.05) : [], count = Math.max(1, whole((inside.length + 1) / PHRASE));
    const cuts = [part.start, ...Array.from({ length: count - 1 }, (_, n) => inside[(n + 1) * PHRASE - 1]), part.end];
    return cuts.slice(1).map((end, k) => ({ start: cuts[k], end, open: part.open }));
  });
}

// ------------------------------------------------------------------ party
const DIMMED = Array.from({ length: STEPS + 1 }, (_, step) => Uint8Array.from({ length: 256 }, (_, v) => whole((v * step) / STEPS)));
/** What lights up fades within a beat, although the design leaves it on. A cell gets darker as a whole, so its colour stays. */
function faded(data, size, beat, share) {
  const cells = size / 3, count = data.length / size, part = Math.floor((256 * share) / beat), out = new Uint8Array(data.length), sum = new Uint32Array(cells), tops = new Uint8Array(cells * count);
  for (let n = 0; n < count; n++)
    for (let c = 0; c < cells; c++) {
      const at = n * size + c * 3, top = Math.max(data[at], data[at + 1], data[at + 2]);
      tops[n * cells + c] = top;
      sum[c] += top - (n >= beat ? tops[(n - beat) * cells + c] : 0);
      const left = Math.max(0, top - ((sum[c] * part) >> 8)), gain = left ? Math.min(STEPS, whole((STEPS * STRONGER * left) / top)) : 0;
      for (let k = 0; k < 3; k++) out[at + k] = DIMMED[gain][data[at + k]];
    }
  return out;
}
/** How much of its light a cell of a strip gives, 0 to 1. */
function gainOf(slide, cell, cells, way, beat, back) {
  let x = (cell + 0.5) / cells;
  const step = beat * 2 + Math.floor(way * 2);
  if (slide === "sparks") return (cell * 7 + step * 5 + cell * step) % SPARKS === 0 ? 1 - ((way * 2) % 1) : 0;
  if (slide === "jump") return Math.floor(x * 4) === BLOCKS[(step + (back ? 2 : 0)) % 4] ? 1 - ((way * 2) % 1) : 0;
  if (slide === "chase") {
    const behind = ((back ? x : 1 - x) * PATCHES + beat + way) % 1;
    return behind < LIT ? 1 - behind / LIT : 0;
  }
  if (slide === "burst") x = Math.abs(2 * x - 1);
  if ((beat % 2 === 1) !== back) x = 1 - x;
  if (slide === "fill") return x < way * 2 ? Math.min(1, 2 - 2 * way) : 0;
  const behind = way * (1 + TAIL) - x;
  return behind >= 0 && behind < TAIL ? 1 - behind / TAIL : 0;
}
/** A strip's own colours, seen through a movement. */
function slid(data, out, size, light, times, strong, number, back) {
  const begin = times[0][0], end = times.at(-1)[0];
  times.forEach(([beat, way], n) => {
    const slide = SLIDES[(number * 2 + Math.floor((beat - begin) / CHANGES)) % SLIDES.length], flash = strong.has(beat) ? Math.max(0, 1 - way / FLASH) : 0;
    if (beat > end - HURRIES) [beat, way] = [beat * 2 + Math.floor(way * 2), (way * 2) % 1];
    for (let cell = 0; cell < light.cells; cell++) {
      const step = whole(STEPS * Math.max(flash, gainOf(slide, cell, light.cells, way, beat, back))), at = n * size + (light.from + cell) * 3;
      for (let k = 0; k < 3; k++) out[at + k] = DIMMED[step][data[at + k]];
    }
  });
}
/** A spot that takes its turn with the others, in the brightest colour that the design has for it in that beat. */
function blinks(data, out, size, light, times, strong, turn, spots) {
  const best = new Map();
  times.forEach(([beat], n) => {
    const colour = data.subarray(n * size + light.from * 3, n * size + light.from * 3 + 3);
    if (!best.has(beat) || Math.max(...colour) > Math.max(...best.get(beat))) best.set(beat, colour);
  });
  times.forEach(([beat, way], n) => {
    const colour = best.get(beat), top = Math.max(...colour), first = strong.has(beat), full = top >= 24 && (first || beat % spots === turn) ? (first ? 255 : whole(255 * SOFT)) : 0, left = Math.max(0, 1 - way / BLINK);
    for (let k = 0; k < 3; k++) out[n * size + light.from * 3 + k] = full ? whole(whole((colour[k] * full) / top) * left) : 0;
  });
}
/** One phrase of a song: the moments `first` to `last` as they are in party. */
function played(mode, lights, size, first, last, beats, bars, share, number) {
  if (last <= first) return new Uint8Array(0);
  const data = mode.data.subarray(first * size, last * size), strong = new Set(), starts = new Set(bars.map((b) => b.toFixed(3))), times = [];
  for (let n = first; n < last; n++) {
    const t = n / mode.fps + 1e-6, after = beats.findIndex((b) => b > t), k = after < 0 ? beats.length - 1 : after - 1;
    const gap = k >= 0 && k < beats.length - 1 ? beats[k + 1] - beats[k] : 0.5, since = k >= 0 ? t - beats[k] : t;
    times.push(since < gap ? [k, since / gap] : [k + 1000 + Math.floor(since / gap), (since / gap) % 1]);
    if (k >= 0 && since < gap && starts.has(beats[k].toFixed(3))) strong.add(k);
  }
  const next = Math.min(beats.length - 1, Math.max(1, times[0][0] + 1)), gap = beats.length > 1 ? beats[next] - beats[next - 1] : 0.5;
  const out = faded(data, size, Math.min(KEEPS[1], Math.max(KEEPS[0], whole(FADES * gap * mode.fps))), Math.min(1, 1.3 * share)), spots = lights.filter((l) => l.kind === "spot"), strips = lights.filter((l) => l.kind !== "spot");
  for (const light of lights) {
    if (light.kind === "spot") {
      if (beats.length > 1) blinks(data, out, size, light, times, strong, spots.indexOf(light), spots.length);
      continue;
    }
    let before = 0, left = 0;
    for (let n = 0; n < times.length; n++)
      for (let i = n * size + light.from * 3; i < n * size + (light.from + light.cells) * 3; i++) {
        before += data[i];
        left += out[i];
      }
    if (left < MOVES * before) slid(data, out, size, light, times, strong, number, strips.indexOf(light) % 2 === 1);
  }
  return out;
}

// ------------------------------------------------------------------ the light
function beatBefore(beats, t) {
  const n = beats.findIndex((b) => b >= t - 0.05);
  return n > 0 ? Math.min(1, Math.max(0.25, beats[n] - beats[n - 1])) : 0.5;
}
const darkBefore = (parts, n, beats) => Math.min(BEFORE, BEFORE_BEATS * beatBefore(beats, parts[n].start), (parts[n - 1].end - parts[n - 1].start) / 2);
function lampsOf(id, mode, lights, parts, beats, bars, darkness) {
  const share = darkness / 100, party = id === "party", size = lights.reduce((sum, l) => sum + l.cells, 0) * 3, left = GLOW * Math.max(0, 1 - share / BLACK[id]) ** 2;
  const out = new Uint8Array(mode.data.length), at = (t) => Math.min(mode.moments, Math.max(0, whole(t * mode.fps)));
  let phrase = 0;
  const put = (first, last, gate) => {
    for (let i = first * size; i < last * size; i++) out[i] = gate >= 1 ? mode.data[i] : Math.floor(mode.data[i] * Math.sqrt(gate) + 0.5);
  };
  const passOver = (first, steps, up) => {
    for (let k = 0; k < steps; k++) {
      const way = (k + 1) / (steps + 1);
      put(first + k, first + k + 1, left + (1 - left) * (up ? way : 1 - way) ** 2);
    }
    return first + steps;
  };
  parts.forEach((part, n) => {
    let first = at(part.start);
    const last = at(part.end);
    if (!part.open) {
      if (n && !party) first = passOver(first, Math.min(last - first, whole(Math.min(2.5, 4 * beatBefore(beats, part.start)) * mode.fps)), false);
      put(first, last, left);
    } else if (party) {
      const dark = parts[n + 1]?.open ? Math.max(first, last - whole(darkBefore(parts, n + 1, beats) * mode.fps)) : last;
      out.set(played(mode, lights, size, first, dark, beats, bars, share, phrase++), first * size);
      put(dark, last, left);
    } else {
      if (n) first = passOver(first, Math.min(last - first, whole(beatBefore(beats, part.start) * mode.fps)), true);
      put(first, last, 1);
    }
  });
  return out;
}
function curtainOf(pictures, parts, beats, darkness) {
  const left = 1 - (1 - BEFORE_LEFT) * Math.min(1, darkness / 50), count = Math.floor(pictures.length / PICTURE), fade = Math.max(1, whole(FADE * FPS)), out = pictures.slice();
  let done = 0;
  parts.forEach((part, n) => {
    if (!n || !part.open) return;
    const last = Math.min(count, whole(part.start * FPS)), first = Math.max(done, last - Math.max(1, whole(darkBefore(parts, n, beats) * FPS)));
    for (let k = 0; k < last - first; k++) {
      const gate = 1 - (1 - left) * Math.min(1, (k + 1) / fade);
      for (let i = (first + k) * PICTURE; i < (first + k + 1) * PICTURE; i++) out[i] = Math.floor(pictures[i] * gate + 0.5);
    }
    done = Math.max(done, last);
  });
  return out;
}
/** A mode's own pictures for the curtain, as many as the choreography has. */
function ownPictures({ fps, count, pictures }, wanted) {
  const out = new Uint8Array(wanted * PICTURE);
  for (let n = 0; n < wanted; n++) {
    const at = Math.min(count - 1, (n / FPS) * fps), a = Math.floor(at), b = Math.min(count - 1, a + 1);
    for (let i = 0; i < PICTURE; i++) out[n * PICTURE + i] = pictures[a * PICTURE + i] + (pictures[b * PICTURE + i] - pictures[a * PICTURE + i]) * (at - a) + 0.5;
  }
  return out;
}
/** A mode of a lights file with a Darkness, like the mode itself. `lights`: those of the file. `beats`, `bars`: seconds. */
export function darkened(id, mode, lights, pictures, beats, bars, duration, darkness) {
  const cells = lights.reduce((sum, l) => sum + l.cells, 0), shown = mode.curtain ? ownPictures(mode.curtain, Math.floor(pictures.length / PICTURE)) : pictures;
  let parts = stretches(mode, cells, shown, bars, duration, darkness);
  if (id !== "party") return { ...mode, data: lampsOf(id, mode, lights, parts, beats, bars, darkness) };
  parts = phrases(parts, bars);
  const dark = curtainOf(shown, parts, beats, darkness);
  return { ...mode, data: lampsOf(id, mode, lights, parts, beats, bars, darkness), curtain: { fps: FPS, count: Math.floor(dark.length / PICTURE), pictures: dark } };
}

// ------------------------------------------------------------------ how bright
/** How much white is in calm light: with more light, the colours get paler. */
export function paleness(brightness) {
  const way = clamp(brightness / 50 - 1);
  return PALE * way * way * (3 - 2 * way);
}
/** The most that a lamp gives at a Brightness. `most`: the same at 50. */
export const dimmed = (most, brightness) => (brightness <= 50 || !most ? most * (Math.max(0, brightness) / 50) ** 2.2 : most ** (1 - clamp(brightness / 50 - 1)));
/** The share of its light that a curtain gives at a Brightness. */
export const curtainShare = (brightness) => Math.max(0.08, Math.min(1, brightness / 50) ** 1.5);

/** A lights file as it plays with the owner's settings. `song`: from makeSong. What the settings leave alone stays the file's own. */
export function settled(file, song, levels = LEVELS) {
  if (!file) return file;
  const beats = song.beats || [], bars = (song.bars || []).map((n) => beats[n]), modes = { ...file.modes };
  for (const [id, mode] of Object.entries(file.modes)) {
    const { brightness, darkness } = levels[id], white = id === "calm" ? paleness(brightness) : 0;
    if (darkness) modes[id] = darkened(id, mode, file.lights, song.pictures, beats, bars, file.song.duration, darkness);
    else if (white) modes[id] = { ...mode, data: mode.data.map((v, i) => Math.floor(255 * Math.sqrt((1 - white) * (v / 255) ** 2 + white * WHITE[i % 3]) + 0.5)) };
  }
  return { ...file, modes, commands: {} };
}
