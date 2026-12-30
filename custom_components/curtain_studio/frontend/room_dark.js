// Curtain Studio – how the owner's settings Brightness and Darkness change the light that was designed for a song (docs/adr/034). The same as darkness.py,
// party.py and lamps.py do for the real lamps; tests/fixtures/darkness.json holds both to the same result. The numbers are explained there.
const FPS = 15, PICTURE = 1200;

/** What each mode begins with, as in lighting.py. Calm has no Darkness, and only Calm has White. */
const LIGHTS = { curtain: 100, strips: 50, lamps: 50 };
export const LEVELS = { calm: { ...LIGHTS, white: 0 }, normal: { ...LIGHTS, darkness: 60 }, party: { ...LIGHTS, darkness: 70 } };
/** The settings as the owner sees them. */
export const LEVEL_NAMES = { curtain: "Curtain", strips: "LED strips", lamps: "Lamps", darkness: "Darkness", white: "White" };
const MOST_DARK = 0.85, GLOW = 0.3, BLACK = { normal: 0.9, party: 0.7 };
const LEAST = 6, LONGEST_DARK = 45, LEAVES = 12, AROUND = 40, WINDOW = 2, LONGEST_BAR = 6; // seconds
const WAKES = 4, BEFORE_BEATS = 2, BEFORE = 1.2, BEFORE_LEFT = 0.1, FADE = 0.15;
const KEEPS = [6, 30], STANDS = 0.29, FALL = 0.35, WEAKER = 0.7, SLOW_BEAT = 1.2, LEAST_GAP = 0.34, LEAD = 0.1, TAIL = 0.8, SMALL_TAIL = 0.35, STEPS = 16; // party.py
const WIDE = 7, FAINT = 24, UNKNOWN_BEAT = 1, LOOKS = 24, SECOND = 0.15, LOW = 0.5, LOWEST = 0.15, PULSE_STEPS = 64;
const LIFT = 0.7, WHITE = [1, 0.9, 0.78];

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
    while (first > start && last < end && (edges[last] - edges[first] < LEAST || last - first < WAKES)) strength[first - 1] > strength[last] ? first-- : last++;
    opens.fill(true, first, last);
    todo.push([start, first], [last, end]);
  }
}
const joined = (edges, opens) => runs(opens).map(([a, b]) => ({ start: edges[a], end: edges[b], open: opens[a] }));
/** How much light there is in each piece of the song, from 0 to 1. */
function lightIn(mode, cells, song, edges) {
  const lamps = perBar(mode.data, cells * 3, mode.fps, edges, (v) => Math.floor((v * v + 127) / 255)), curtain = perBar(song.pictures, PICTURE, FPS, edges, (v) => v);
  return lamps.map((v, n) => 0.6 * placeOf(v, lamps) + 0.4 * placeOf(curtain[n], curtain));
}
/**
 * The song in stretches, with the lamps (`open`) and without them: [{start, end, open}]. `mode`: of a lights file. `cells`: how many it has.
 * `song`: { pictures, beats, bars, duration, parts: [[start, letter]], runs }.
 */
export function stretches(mode, cells, song, darkness) {
  return (song.parts?.length > 1 ? byParts : byBars)(mode, cells, song, darkness);
}
function byParts(mode, cells, song, darkness) {
  const edges = [0, ...song.parts.slice(1).map(([start]) => start), song.duration], letters = song.parts.map(([, letter]) => letter), light = lightIn(mode, cells, song, edges), of = new Map();
  letters.forEach((letter, n) => {
    const long = edges[n + 1] - edges[n], was = of.get(letter) || { seconds: 0, light: 0 };
    of.set(letter, { seconds: was.seconds + long, light: was.light + light[n] * long });
  });
  const closed = new Set(), strength = ([, { seconds, light: sum }]) => sum / Math.max(seconds, 1e-6);
  let dark = ((MOST_DARK * darkness) / 100) * song.duration;
  for (const [letter, { seconds }] of [...of].sort((a, b) => strength(a) - strength(b))) {
    if (dark < seconds / 2 || closed.size === of.size - 1) break;
    dark -= seconds;
    closed.add(letter);
  }
  return joined(edges, letters.map((letter) => !closed.has(letter)));
}
function byBars(mode, cells, song, darkness) {
  const { bars, duration } = song, edges = edgesOf(bars, duration), mixed = middle(lightIn(mode, cells, song, edges));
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
  return joined(edges, opens);
}

// ------------------------------------------------------------------ party
const DIMMED = Array.from({ length: STEPS + 1 }, (_, step) => Uint8Array.from({ length: 256 }, (_, v) => whole((v * step) / STEPS)));
const mod = (a, b) => ((a % b) + b) % b;
/** The beats that pulse: in a fast song, every second one. */
const pulseBeats = (beats) => beats.filter((b, n) => !(n % 2 && b - beats[n - 1] < LEAST_GAP));
/** How much of its light standing light has `since` seconds after a beat. `gap`: until the next beat. `low`: how far it falls. */
function levelAt(since, gap, strong, low) {
  const share = low + ((strong ? 1 : WEAKER) - low) * Math.max(0, 1 - since / FALL);
  return gap > SLOW_BEAT ? Math.max(share, low + (1 - low) * Math.min(1, Math.max(0, since - FALL))) : share;
}
/** Where the moments of a song are between its beats. */
function beatsOf(beats, bars) {
  const marks = pulseBeats(beats), strong = new Set(bars.map((b) => whole(b * 1000)));
  const last = (t) => {
    let from = 0, to = marks.length;
    while (from < to) {
      const at = (from + to) >> 1;
      marks[at] <= t ? (from = at + 1) : (to = at);
    }
    return from - 1;
  };
  return {
    marks,
    /** The number of the last beat, the seconds since then, and those until the next one from there. */
    at(t) {
      const k = last(t);
      if (k < 0) return [marks.length ? -1 - Math.floor((marks[0] - t) / UNKNOWN_BEAT) : Math.floor(t / UNKNOWN_BEAT), t % UNKNOWN_BEAT, UNKNOWN_BEAT];
      const since = t - marks[k], gap = k + 1 < marks.length ? marks[k + 1] - marks[k] : UNKNOWN_BEAT;
      if (since >= gap || (gap > SLOW_BEAT && since >= UNKNOWN_BEAT)) return [k + 100000 + Math.floor(since / UNKNOWN_BEAT), since % UNKNOWN_BEAT, UNKNOWN_BEAT];
      return [k, since, gap > SLOW_BEAT ? Math.min(gap, UNKNOWN_BEAT) : gap];
    },
    startsBar: (k) => !strong.size || k < 0 || k >= marks.length || strong.has(whole(marks[k] * 1000)),
    /** How long a beat is around a second. */
    usual(t) {
      const k = Math.min(Math.max(last(t) + 1, 1), marks.length - 1);
      return marks.length > 1 ? Math.min(1, Math.max(0.25, marks[k] - marks[k - 1])) : 0.5;
    },
  };
}
/** Each moment without a share of the mean light of the `beat` moments up to it: light that stands gets darker, light that has just come does not. */
function less(data, size, beat, shares) {
  const cells = size / 3, count = data.length / size, out = data.slice(), sum = new Uint32Array(cells), tops = new Uint8Array(cells * count);
  for (let n = 0; n < count; n++) {
    const part = Math.floor((256 * shares[n]) / beat);
    for (let c = 0; c < cells; c++) {
      const at = n * size + c * 3, top = Math.max(data[at], data[at + 1], data[at + 2]);
      tops[n * cells + c] = top;
      sum[c] += top - (n >= beat ? tops[(n - beat) * cells + c] : 0);
      if (!part) continue;
      const left = Math.max(0, top - Math.min(255, (sum[c] * part) >> 8)), gain = left ? whole((STEPS * left) / top) : 0;
      for (let k = 0; k < 3; k++) out[at + k] = DIMMED[gain][data[at + k]];
    }
  }
  return out;
}
const lengthOf = (mode, seconds) => Math.min(KEEPS[1], Math.max(KEEPS[0], whole(seconds * mode.fps)));
/** The strips that the design lets stand while the room is open: through the whole song. */
function standing(mode, lights, size, open, beats) {
  const before = {}, left = {};
  for (const [first, last] of open) {
    const data = mode.data.subarray(first * size, last * size), new_ = less(data, size, lengthOf(mode, beats.usual(first / mode.fps)), new Array(last - first).fill(1));
    for (const { id, from, cells } of lights)
      for (let n = 0; n < last - first; n++)
        for (let i = n * size + from * 3; i < n * size + (from + cells) * 3; i++) {
          before[id] = (before[id] || 0) + data[i];
          left[id] = (left[id] || 0) + new_[i];
        }
  }
  return new Set(lights.filter((l) => l.kind !== "spot" && (left[l.id] || 0) < STANDS * (before[l.id] || 0)).map((l) => l.id));
}
/** How bright a wave is at place `x` of a strip, 0 to 1. 0 is its end at the curtain. It shoots out with the beat, gets slower and leaves with its end. */
function wave(x, way, tail) {
  const behind = (1 - (1 - LEAD - (1 - LEAD) * way) ** 3) * (1 + tail) - x;
  return behind >= 0 && behind < tail ? 1 - behind / tail : 0;
}
const waveAt = (light, run, cell, way, tail) => {
  const x = (cell + 0.5) / light.cells;
  return wave(run?.back ? 1 - x : x, way, tail);
};
/** The colour that one side of the curtain has most of in a part of the song, and the one that stands against it. In light. */
function partColours(pictures, start, end, side) {
  const count = Math.floor(pictures.length / PICTURE), first = whole(side * (20 - WIDE));
  for (const [from, to] of [[first, first + WIDE], [0, 20]]) {
    const weights = new Array(12).fill(0), sums = weights.map(() => [0, 0, 0]);
    for (let look = 0; look < LOOKS; look++) {
      const base = Math.min(count - 1, Math.max(0, whole((start + ((end - start) * (look + 0.5)) / LOOKS) * FPS))) * PICTURE;
      for (let row = base; row < base + PICTURE; row += 60)
        for (let column = from; column < to; column++) {
          const at = row + 3 * column, r = pictures[at], g = pictures[at + 1], b = pictures[at + 2], top = Math.max(r, g, b), clear = top - Math.min(r, g, b);
          if (top < FAINT) continue;
          const turn = !clear ? 0 : top === r ? mod((g - b) / clear, 6) : top === g ? (b - r) / clear + 2 : (r - g) / clear + 4, hue = whole(turn * 2) % 12, weight = 5 * clear + top;
          weights[hue] += weight;
          [r, g, b].forEach((v, c) => (sums[hue][c] += weight * v));
        }
    }
    const all = weights.reduce((a, b) => a + b, 0), most = (values) => values.reduce((best, v, n) => (v > values[best] ? n : best), 0);
    if (!all) continue;
    const main = most(weights), away = weights.map((v, hue) => (v > SECOND * all ? Math.min(mod(hue - main, 12), mod(main - hue, 12)) : 0)), other = most(weights.map((v, hue) => v * away[hue]));
    return [main, away[other] > 1 ? other : main].map((hue) => sums[hue].map((v) => v / Math.max(...sums[hue])));
  }
  return null;
}
/** The moments `first` to `last` while the room is open. */
function played(mode, lights, size, first, last, beats, share, runs_, stands) {
  if (last <= first) return new Uint8Array(0);
  const data = mode.data.subarray(first * size, last * size), low = 0.5 * (1 - share), places = Array.from({ length: last - first }, (_, n) => beats.at((first + n) / mode.fps + 1e-6));
  const shares = places.map(([k, since, gap]) => (beats.marks.length ? 1 - Math.sqrt(levelAt(since, gap, beats.startsBar(k), low)) : 0));
  const out = less(data, size, lengthOf(mode, beats.usual(first / mode.fps)), shares);
  if (beats.marks.length)
    for (const light of lights.filter((l) => stands.has(l.id)))
      places.forEach(([k, since, gap], n) => {
        const strong = beats.startsBar(k) ? 1 : Math.sqrt(WEAKER);
        for (let cell = 0; cell < light.cells; cell++) {
          const table = DIMMED[whole(STEPS * waveAt(light, runs_[light.id], cell, since / gap, TAIL) * strong)], at = n * size + (light.from + cell) * 3;
          for (let c = 0; c < 3; c++) out[at + c] = table[data[at + c]];
        }
      });
  return out;
}
/** The moments `first` to `last` while the room is dark: a short wave runs along the strips. `out`: what is left of the designed light. */
function quiet(mode, lights, size, first, last, beats, share, song, out, every, borders) {
  const full = 255 * Math.sqrt(0.5 - 0.3 * share), seen = new Map();
  const tones = (t, side) => {
    const n = Math.min(Math.max(0, borders.filter((b) => b <= t).length - 1), borders.length - 2), key = `${n} ${side}`;
    if (!seen.has(key)) seen.set(key, partColours(song.pictures, borders[n], borders[n + 1], side)?.map((one) => one.map((v) => full * Math.sqrt(v))) ?? null);
    return seen.get(key);
  };
  for (let n = first; n < last; n++) {
    const t = n / mode.fps + 1e-6, [k, since, gap] = beats.at(t), way = (mod(k, every) + since / gap) / every;
    for (const light of lights) {
      const run = song.runs?.[light.id], pair = light.kind === "spot" ? null : tones(t, run?.side ?? 0.5);
      if (!pair) continue;
      const tone = pair[beats.marks.length && beats.startsBar(k - mod(k, every)) ? 1 : 0];
      for (let cell = 0; cell < light.cells; cell++) {
        const gain = waveAt(light, run, cell, way, SMALL_TAIL), at = (n - first) * size + (light.from + cell) * 3;
        if (gain > 0) for (let c = 0; c < 3; c++) out[at + c] = Math.max(out[at + c], whole(tone[c] * gain));
      }
    }
  }
}

// ------------------------------------------------------------------ the light
function beatBefore(beats, t) {
  const n = beats.findIndex((b) => b >= t - 0.05);
  return n > 0 ? Math.min(1, Math.max(0.25, beats[n] - beats[n - 1])) : 0.5;
}
const darkBefore = (parts, n, beats) => Math.min(BEFORE, BEFORE_BEATS * beatBefore(beats, parts[n].start), (parts[n - 1].end - parts[n - 1].start) / 2);
function lampsOf(id, mode, lights, parts, song, darkness) {
  const share = darkness / 100, party = id === "party", size = lights.reduce((sum, l) => sum + l.cells, 0) * 3, left = GLOW * Math.max(0, 1 - share / BLACK[id]) ** 2, beats = beatsOf(song.beats, song.bars);
  const out = new Uint8Array(mode.data.length), at = (t) => Math.min(mode.moments, Math.max(0, whole(t * mode.fps)));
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
  const borders = [...(song.parts?.length > 1 ? [0, ...song.parts.slice(1).map(([start]) => start)] : parts.map((p) => p.start)), song.duration];
  const stands = party ? standing(mode, lights, size, parts.filter((p) => p.open).map((p) => [at(p.start), at(p.end)]), beats) : new Set();
  parts.forEach((part, n) => {
    let first = at(part.start);
    const last = at(part.end);
    if (!part.open) {
      if (n && !party) first = passOver(first, Math.min(last - first, whole(Math.min(2.5, 4 * beatBefore(song.beats, part.start)) * mode.fps)), false);
      const black = party && n + 1 < parts.length ? Math.max(first, last - whole(darkBefore(parts, n + 1, song.beats) * mode.fps)) : last;
      put(first, black, left);
      quiet(mode, lights, size, first, black, beats, share, song, out.subarray(first * size, black * size), party ? 1 : 2, borders);
      put(black, last, party ? 0 : left);
    } else if (party) out.set(played(mode, lights, size, first, last, beats, share, song.runs || {}, stands), first * size);
    else {
      if (n) first = passOver(first, Math.min(last - first, whole(beatBefore(song.beats, part.start) * mode.fps)), true);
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
/** The curtain's pictures for party: at their brightest on each beat, most of all on the first one of a bar, and darker right after it. */
export function pulsed(pictures, beats, bars, darkness) {
  const count = Math.floor(pictures.length / PICTURE), low = LOW + ((LOWEST - LOW) * darkness) / 100, out = pictures.slice(), strong = new Set(bars.map((b) => whole(b * 1000))), marks = pulseBeats(beats);
  let done = 0;
  marks.forEach((beat, n) => {
    const gap = n + 1 < marks.length ? marks[n + 1] - beat : SLOW_BEAT + 1, first = Math.max(done, Math.min(count, whole(beat * FPS))), last = Math.min(count, whole((beat + gap) * FPS));
    if (last <= first) return;
    const light = [];
    for (let k = first; k < last; k++) light.push(pictures.subarray(k * PICTURE, (k + 1) * PICTURE).reduce((sum, v) => sum + v, 0));
    const most = Math.max(...light);
    for (let k = first; k < last; k++) {
      const share = levelAt(Math.max(0, k / FPS - beat), gap, !strong.size || strong.has(whole(beat * 1000)), low);
      const step = light[k - first] ? whole(PULSE_STEPS * Math.min(1, (share * most) / light[k - first])) : PULSE_STEPS;
      if (step < PULSE_STEPS) for (let i = k * PICTURE; i < (k + 1) * PICTURE; i++) out[i] = Math.floor((pictures[i] * step + PULSE_STEPS / 2) / PULSE_STEPS);
    }
    done = last;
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
/** A mode of a lights file with a Darkness, like the mode itself. `lights`: those of the file. `song`: as for `stretches`. */
export function darkened(id, mode, lights, song, darkness) {
  const cells = lights.reduce((sum, l) => sum + l.cells, 0), shown = mode.curtain ? ownPictures(mode.curtain, Math.floor(song.pictures.length / PICTURE)) : song.pictures, own = { ...song, pictures: shown };
  const parts = darkness ? stretches(mode, cells, own, darkness) : [], data = darkness ? lampsOf(id, mode, lights, parts, own, darkness) : mode.data;
  if (id !== "party") return { ...mode, data };
  const dark = pulsed(darkness ? curtainOf(shown, parts, song.beats, darkness) : shown, song.beats, song.bars, darkness);
  return { ...mode, data, curtain: { fps: FPS, count: Math.floor(dark.length / PICTURE), pictures: dark } };
}

// ------------------------------------------------------------------ how bright
/** How much brighter the colours of calm get, because a strip at its full light would still show the dim design. */
export const lift = (brightness) => LIFT * clamp(brightness / 50 - 1);
/** Calm light with brighter colours, and with `white` of white in it, 0 to 1. `strips`, `spots`: from `lift`. */
export function fuller(mode, lights, strips, spots, white) {
  const size = lights.reduce((sum, l) => sum + l.cells, 0) * 3, out = mode.data.slice();
  for (const light of lights) {
    const way = light.kind === "spot" ? spots : strips, tops = Array.from({ length: 256 }, (_, top) => Math.floor(top ** (1 - way) * 255 ** way + 0.5));
    if (way)
      for (let at = light.from * 3; at < out.length; at += size)
        for (let i = at; i < at + light.cells * 3; i += 3) {
          const top = Math.max(out[i], out[i + 1], out[i + 2]);
          if (top) for (let c = 0; c < 3; c++) out[i + c] = Math.floor((out[i + c] * tops[top]) / top);
        }
  }
  return { ...mode, data: white ? out.map((v, i) => Math.floor(255 * Math.sqrt((1 - white) * (v / 255) ** 2 + white * WHITE[i % 3]) + 0.5)) : out };
}
/** How a strip lies to the curtain, from where its ends are (`whereIs`): party.run_of. */
export const runOf = ({ way, side }) => ({ back: way[1] < way[0] - 0.1, side: side[way[1] < way[0] - 0.1 ? 1 : 0] });
/** The most that a lamp gives at a Brightness. `most`: the same at 50. */
export const dimmed = (most, brightness) => (brightness <= 50 || !most ? most * (Math.max(0, brightness) / 50) ** 2.2 : most ** (1 - clamp(brightness / 50 - 1)));
/** The share of its light that a curtain gives at a Brightness. */
export const curtainShare = (brightness) => Math.max(0.03, Math.min(1, brightness / 100) ** 1.5);

/** A lights file as it plays with the owner's settings. `song`: from makeSong. `runs`: how the strips lie to the curtain, by id: { back, side }.
 *  What the settings leave alone stays the file's own. */
export function settled(file, song, levels = LEVELS, runs = {}) {
  if (!file) return file;
  const beats = song.beats || [], bars = (song.bars || []).map((n) => beats[n]), modes = { ...file.modes }, own = { pictures: song.pictures, beats, bars, duration: file.song.duration, parts: file.parts || [], runs };
  for (const [id, mode] of Object.entries(file.modes)) {
    const { strips, lamps, darkness, white } = levels[id];
    if (darkness || id === "party") modes[id] = darkened(id, mode, file.lights, own, darkness);
    else if (id === "calm" && (lift(strips) || lift(lamps) || white)) modes[id] = fuller(mode, file.lights, lift(strips), lift(lamps), white / 100);
  }
  return { ...file, modes, commands: {} };
}
