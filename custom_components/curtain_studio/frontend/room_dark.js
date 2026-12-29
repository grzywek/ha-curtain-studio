// Curtain Studio – how the owner's settings Brightness and Darkness change the light that was designed for a song (docs/adr/034). The same as darkness.py
// and lamps.py do for the real lamps; tests/fixtures/darkness.json holds both to the same result. The words of the settings are explained there.
const FPS = 15, PICTURE = 1200;

/** What each mode begins with, as in lighting.py. Calm has no Darkness. */
export const LEVELS = { calm: { brightness: 50 }, normal: { brightness: 50, darkness: 60 }, party: { brightness: 50, darkness: 70 } };
const MOST_DARK = 0.85, GLOW = 0.3, BLACK = { normal: 0.9, party: 0.7 };
const LEAST = 6, LONGEST_DARK = 45, LEAVES = 12, AROUND = 40, WINDOW = 2, LONGEST_BAR = 6; // seconds
const PHRASE = 8, COLOUR = 1.25, DIMMER = 0.8;
const BEFORE_BEATS = 2, BEFORE = 1.2, BEFORE_LEFT = 0.1, FADE = 0.15, PARTY_CLOSE = 0.4, SAMPLES = 1500;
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

// ------------------------------------------------------------------ the light
/** The colour that has the most light in these cells, at its full light. */
function colourOf(data) {
  const step = 3 * Math.max(1, Math.floor(data.length / 3 / SAMPLES)), light = new Array(12).fill(0), sums = Array.from({ length: 12 }, () => [0, 0, 0]);
  for (let i = 0; i + 2 < data.length; i += step) {
    const c = [data[i] ** 2, data[i + 1] ** 2, data[i + 2] ** 2], high = Math.max(...c), spread = high - Math.min(...c);
    if (spread < 0.2 * high || high < 64) continue; // white, or almost dark
    const [r, g, b] = c, turn = high === r ? ((g - b) / spread + 6) % 6 : high === g ? (b - r) / spread + 2 : (r - g) / spread + 4, hue = Math.floor(turn * 2 + 0.5) % 12;
    light[hue] += high;
    for (let k = 0; k < 3; k++) sums[hue][k] += c[k];
  }
  const near = (n) => light[n] + (light[(n + 11) % 12] + light[(n + 1) % 12]) / 2;
  let best = 0;
  for (let n = 1; n < 12; n++) if (near(n) > near(best)) best = n;
  const all = [0, 1, 2].map((c) => sums[(best + 11) % 12][c] / 2 + sums[best][c] + sums[(best + 1) % 12][c] / 2), top = Math.max(...all);
  return top <= 0 ? [1, 1, 1] : all.map((v) => v / top);
}
function beatBefore(beats, t) {
  const n = beats.findIndex((b) => b >= t - 0.05);
  return n > 0 ? Math.min(1, Math.max(0.25, beats[n] - beats[n - 1])) : 0.5;
}
const darkBefore = (parts, n, beats) => Math.min(BEFORE, BEFORE_BEATS * beatBefore(beats, parts[n].start), (parts[n - 1].end - parts[n - 1].start) / 2);
function lampsOf(id, mode, cells, parts, beats, darkness) {
  const share = darkness / 100, party = id === "party", size = cells * 3, left = GLOW * Math.max(0, 1 - share / BLACK[id]) ** 2, power = party ? 1 + DIMMER * share : 1;
  const out = new Uint8Array(mode.data.length), at = (t) => Math.min(mode.moments, Math.max(0, whole(t * mode.fps)));
  const put = (first, last, gate, colour = [1, 1, 1]) => {
    const tables = colour.map((c) => Uint8Array.from({ length: 256 }, (_, v) => Math.floor(255 * (v / 255) ** power * Math.sqrt(gate * c) + 0.5)));
    for (let i = first * size; i < last * size; i++) out[i] = tables[i % 3][mode.data[i]];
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
      if (n) first = passOver(first, Math.min(last - first, whole((party ? PARTY_CLOSE : Math.min(2.5, 4 * beatBefore(beats, part.start))) * mode.fps)), false);
      put(first, last, left);
    } else if (party) {
      const dark = parts[n + 1]?.open ? Math.max(first, last - whole(darkBefore(parts, n + 1, beats) * mode.fps)) : last;
      put(first, dark, 1, colourOf(mode.data.subarray(first * size, last * size)).map((c) => 1 - Math.min(1, COLOUR * share) * (1 - c)));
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
/** A mode of a lights file with a Darkness: {data, curtain}, like the mode itself. `beats`, `bars`: seconds. */
export function darkened(id, mode, cells, pictures, beats, bars, duration, darkness) {
  const shown = mode.curtain ? ownPictures(mode.curtain, Math.floor(pictures.length / PICTURE)) : pictures;
  let parts = stretches(mode, cells, shown, bars, duration, darkness);
  if (id !== "party") return { ...mode, data: lampsOf(id, mode, cells, parts, beats, darkness) };
  parts = phrases(parts, bars);
  const dark = curtainOf(shown, parts, beats, darkness);
  return { ...mode, data: lampsOf(id, mode, cells, parts, beats, darkness), curtain: { fps: FPS, count: Math.floor(dark.length / PICTURE), pictures: dark } };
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
    if (darkness) modes[id] = darkened(id, mode, file.cells, song.pictures, beats, bars, file.song.duration, darkness);
    else if (white) modes[id] = { ...mode, data: mode.data.map((v, i) => Math.floor(255 * Math.sqrt((1 - white) * (v / 255) ** 2 + white * WHITE[i % 3]) + 0.5)) };
  }
  return { ...file, modes, commands: {} };
}
