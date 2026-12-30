// Curtain Studio – how the owner's settings Brightness and Darkness change the light that was designed for a song (docs/adr/034). The same as darkness.py,
// party.py, struck.py and lamps.py do for the real lamps; tests/fixtures/darkness.json holds both to the same result. The numbers are explained there.
const FPS = 15, PICTURE = 1200;

/** What each mode begins with, as in lighting.py. Calm has no Darkness, and only Calm has White. */
const LIGHTS = { curtain: 100, strips: 50, lamps: 50 };
export const LEVELS = { calm: { ...LIGHTS, white: 0 }, normal: { ...LIGHTS, darkness: 60 }, party: { ...LIGHTS, darkness: 70 } };
/** The settings as the owner sees them. */
export const LEVEL_NAMES = { curtain: "Curtain", strips: "LED strips", lamps: "Lamps", darkness: "Darkness", white: "White" };
const MOST_DARK = 0.85, GLOW = 0.3, BLACK = { normal: 0.9, party: 0.7 };
const LEAST = 6, LONGEST_DARK = 45, LEAVES = 12, AROUND = 40, WINDOW = 2, LONGEST_BAR = 6; // seconds
const WAKES = 4, BEFORE_BEATS = 2, BEFORE = 1.2, BEFORE_LEFT = 0.1, FADE = 0.15;
const KEEPS = [6, 30], FALL = 0.35, WEAKER = 0.8, SLOW_BEAT = 1.2, LEAST_GAP = 0.34, STEPS = 16; // party.py
const BREATHES = 0.85, MARKS = 0.6, DEEPER = 0.35, ALONE = 0.4, CARRIES = 0.4, WIDE = 7, DRIFTS = 1.2, EASES = 0.12, UNKNOWN_BEAT = 1, IN_PARTY = 0.4, CONTRAST = 0.6, PULSE_STEPS = 64;
const FROM = 50, STANDS = 0.17, LEAST_HIT = 20, STRONGEST = 0.9, SONG_LIGHT = 0.02, BENDS = Array.from({ length: 41 }, (_, n) => 1 + n / 10), EMBER = 0.02, FAINT = 18, GLOWS = 55, NEAR = 0.5; // struck.py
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
/** How much light changes within a beat between two seconds of the song, 0 to 1: the median of all beats there. */
function swing(light, rate, beats, start, end) {
  const found = [];
  for (let n = 0; n + 1 < beats.marks.length; n++) {
    const beat = beats.marks[n], next = beats.marks[n + 1];
    if (beat < start - 0.01 || next > end + 0.01) continue;
    const inside = light.slice(whole(beat * rate), whole(next * rate)), most = Math.max(0, ...inside);
    if (inside.length > 2 && most > 0) found.push(1 - Math.min(...inside) / most);
  }
  return found.sort((a, b) => a - b)[Math.floor(found.length / 2)] ?? 0;
}
/** Who marks the beat in each part of the song: how far standing light falls after a beat, on the curtain and on the lamps. party.roles */
function rolesOf(pieces, curtain, lamps, rate, beats, share, strongest) {
  const low = MARKS - DEEPER * share, decided = new Map(), quiet = new Map();
  let turns = 0;
  return pieces.map(([start, end, letter, open]) => {
    if (!open) {
      if (!quiet.has(letter)) quiet.set(letter, quiet.size % 2 === 1);
      return { start, end, curtain: quiet.get(letter) ? low + ALONE * (1 - low) : BREATHES, lamps: BREATHES };
    }
    if (!decided.has(letter)) {
      const ours = swing(curtain, FPS, beats, start, end), theirs = swing(lamps, rate, beats, start, end);
      if (letter === strongest) decided.set(letter, [low, low]);
      else if (Math.max(ours, theirs) > CARRIES) decided.set(letter, ours > theirs ? [1, BREATHES] : [BREATHES, 1]);
      else decided.set(letter, turns++ % 2 === 0 ? [low, BREATHES] : [BREATHES, low]);
    }
    return { start, end, curtain: decided.get(letter)[0], lamps: decided.get(letter)[1] };
  });
}
/** The moments `first` to `last` of a mode, whose standing light falls to `low` after each beat. What moves stays as it is. */
function beaten(mode, size, first, last, beats, low) {
  const data = mode.data.subarray(first * size, last * size);
  if (last <= first || low >= 1 || !beats.marks.length) return data;
  const shares = Array.from({ length: last - first }, (_, n) => {
    const [k, since, gap] = beats.at((first + n) / mode.fps + 1e-6);
    return 1 - Math.sqrt(levelAt(since, gap, beats.startsBar(k), low));
  });
  return less(data, size, lengthOf(mode, beats.usual(first / mode.fps)), shares);
}
/** The colours that one side of the curtain had, as light that comes slowly and goes slowly: party.Glow. */
function glowOf(pictures, side) {
  const count = Math.floor(pictures.length / PICTURE), from = 3 * whole(side * (20 - WIDE)), sums = [];
  for (let n = 0; n < count; n++) {
    const one = [0, 0, 0];
    for (let row = n * PICTURE; row < (n + 1) * PICTURE; row += 60) for (let i = 0; i < 3 * WIDE; i++) one[i % 3] += pictures[row + from + i];
    sums.push(one);
  }
  const most = sums.length ? sums.map((one) => Math.max(...one)).sort((a, b) => a - b)[Math.floor(0.95 * (sums.length - 1))] : 0;
  let now = [0, 0, 0];
  const values = sums.map((one) => (now = now.map((v, c) => v + ((most ? Math.min(1, one[c] / most) : 0) - v) * EASES)));
  return (t) => values[Math.min(values.length - 1, Math.max(0, whole(t * FPS)))] || [0, 0, 0];
}
/** The moments `first` to `last` while the room is dark: the strips get the end of the picture. `out`: what is left of the designed light. */
function glowing(id, mode, lights, size, first, last, share, song, glows, out) {
  const most = (0.5 - 0.3 * share) * (id === "party" ? IN_PARTY : 1);
  for (const light of lights) {
    if (light.kind === "spot") continue;
    const { back = false, side = 0.5 } = song.runs?.[light.id] || {}, glow = glows.get(side) || glowOf(song.pictures, side);
    glows.set(side, glow);
    for (let n = first; n < last; n++)
      for (let cell = 0; cell < light.cells; cell++) {
        const x = (cell + 0.5) / light.cells, at = (n - first) * size + (light.from + cell) * 3, colour = glow(n / mode.fps - DRIFTS * (back ? 1 - x : x));
        for (let c = 0; c < 3; c++) out[at + c] = Math.max(out[at + c], whole(255 * Math.sqrt(colour[c] * most)));
      }
  }
  return out;
}
/** How much of its light a place of a strip has while the room opens: the light fills it from the curtain. */
const spread = (x, way, back) => Math.min(1, Math.max(0, (1 - (1 - way) ** 2) * 1.3 - (back ? 1 - x : x)) / 0.3);

// ------------------------------------------------------------------ the light
function beatBefore(beats, t) {
  const n = beats.findIndex((b) => b >= t - 0.05);
  return n > 0 ? Math.min(1, Math.max(0.25, beats[n] - beats[n - 1])) : 0.5;
}
const darkBefore = (parts, n, beats) => Math.min(BEFORE, BEFORE_BEATS * beatBefore(beats, parts[n].start), (parts[n - 1].end - parts[n - 1].start) / 2);
/** The parts of the song: [start, end, letter, open]. Where nobody named them, each stretch is one. */
function piecesOf(parts, song) {
  if (!(song.parts?.length > 1)) return parts.map((part, n) => [part.start, part.end, String(n), part.open]);
  const edges = [0, ...song.parts.slice(1).map(([start]) => start), song.duration];
  return song.parts.map(([, letter], n) => [edges[n], edges[n + 1], letter, parts.some((p) => p.open && p.start <= (edges[n] + edges[n + 1]) / 2 && (edges[n] + edges[n + 1]) / 2 < p.end)]);
}
function rolesIn(mode, size, parts, song, darkness) {
  const pieces = piecesOf(parts, song), lamps = [], curtain = [];
  for (let n = 0; n < mode.moments; n++) lamps.push(mode.data.subarray(n * size, (n + 1) * size).reduce((sum, v) => sum + Math.floor((v * v + 127) / 255), 0));
  for (let at = 0; at < song.pictures.length; at += PICTURE) curtain.push(song.pictures.subarray(at, at + PICTURE).reduce((sum, v) => sum + v, 0));
  const light = lightIn(mode, size / 3, song, [pieces[0][0], ...pieces.map(([, end]) => end)]), strongest = pieces[light.indexOf(Math.max(...light))][2];
  return rolesOf(pieces, curtain, lamps, mode.fps, beatsOf(song.beats, song.bars), darkness / 100, strongest);
}
function lampsOf(id, mode, lights, parts, song, darkness) {
  const share = darkness / 100, party = id === "party", size = lights.reduce((sum, l) => sum + l.cells, 0) * 3, left = GLOW * Math.max(0, 1 - share / BLACK[id]) ** 2, beats = beatsOf(song.beats, song.bars), glows = new Map();
  const out = new Uint8Array(mode.data.length), at = (t) => Math.min(mode.moments, Math.max(0, whole(t * mode.fps))), roles = party ? rolesIn(mode, size, parts, song, darkness) : [];
  const dimmedTo = (v, gate) => (gate >= 1 ? v : Math.floor(v * Math.sqrt(gate) + 0.5));
  const closed = (first, last) => {
    const own = new Uint8Array(Math.max(0, last - first) * size);
    for (const light of lights)
      for (let n = 0; n < last - first; n++)
        for (let i = light.from * 3; i < (light.from + light.cells) * 3; i++) own[n * size + i] = dimmedTo(mode.data[(first + n) * size + i], left);
    return glowing(id, mode, lights, size, first, last, share, song, glows, own);
  };
  const opened = (first, last) => {
    if (!party) return mode.data.subarray(first * size, last * size);
    const own = new Uint8Array(Math.max(0, last - first) * size);
    for (const role of roles) {
      const a = Math.max(first, at(role.start)), b = Math.min(last, at(role.end));
      if (b > a) own.set(beaten(mode, size, a, b, beats, role.lamps), (a - first) * size);
    }
    return own;
  };
  const between = (first, steps, up) => {
    if (steps <= 0) return;
    const under = closed(first, first + steps), high = opened(first, first + steps);
    for (let n = 0; n < steps; n++) {
      const way = (n + 1) / (steps + 1), to = up ? way : 1 - way;
      for (const light of lights)
        for (let cell = 0; cell < light.cells; cell++) {
          const root = Math.sqrt(light.kind === "spot" ? to ** 2 : spread((cell + 0.5) / light.cells, to, song.runs?.[light.id]?.back)), i = n * size + (light.from + cell) * 3;
          for (let c = 0; c < 3; c++) out[first * size + i + c] = Math.max(Math.floor(high[i + c] * root + 0.5), under[i + c]);
        }
    }
  };
  parts.forEach((part, n) => {
    let first = at(part.start);
    const last = at(part.end), beat = beatBefore(song.beats, part.start);
    if (part.open) {
      const steps = n ? Math.min(last - first, whole((party ? 1 : 2) * beat * mode.fps)) : 0;
      between(first, steps, true);
      out.set(opened(first + steps, last), (first + steps) * size);
      return;
    }
    const steps = n ? Math.min(last - first, whole(Math.min(2.5, 4 * beat) * mode.fps)) : 0;
    between(first, steps, false);
    first += steps;
    const black = party && n + 1 < parts.length ? Math.max(first, last - whole(darkBefore(parts, n + 1, song.beats) * mode.fps)) : last;
    out.set(closed(first, black), first * size);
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
/** The curtain's pictures for party: brightest on each beat, and darker right after it, as far as the role in that part of the song says. */
export function pulsed(pictures, beats, bars, roles) {
  const count = Math.floor(pictures.length / PICTURE), out = pictures.slice(), strong = new Set(bars.map((b) => whole(b * 1000))), marks = pulseBeats(beats);
  let done = 0;
  marks.forEach((beat, n) => {
    const low = (roles.filter((role) => role.start <= beat + 0.05).at(-1) || roles[0]).curtain;
    const gap = n + 1 < marks.length ? marks[n + 1] - beat : SLOW_BEAT + 1, first = Math.max(done, Math.min(count, whole(beat * FPS))), last = Math.min(count, whole((beat + gap) * FPS));
    if (last <= first) return;
    const light = [];
    for (let k = first; k < last; k++) light.push(pictures.subarray(k * PICTURE, (k + 1) * PICTURE).reduce((sum, v) => sum + v, 0));
    const most = Math.max(...light);
    for (let k = first; k < last; k++) {
      const share = levelAt(Math.max(0, k / FPS - beat), gap, low >= 1 || !strong.size || strong.has(whole(beat * 1000)), low);
      const step = light[k - first] && low < 1 ? whole(PULSE_STEPS * Math.min(1, (share * most) / light[k - first])) : PULSE_STEPS;
      if (step < PULSE_STEPS) for (let i = k * PICTURE; i < (k + 1) * PICTURE; i++) out[i] = Math.floor((pictures[i] * step + PULSE_STEPS / 2) / PULSE_STEPS);
    }
    done = last;
  });
  return out;
}
// ------------------------------------------------------------------ party with Darkness above the middle: struck.py
const struckShare = (darkness) => Math.max(0, (darkness - FROM) / (100 - FROM));
/** How often a lamp's cells have each brightness: as designed, and what is left of it when standing light is gone. */
function hitsOf(tops, left, much) {
  const designed = new Float64Array(256), kept = new Float64Array(256), least = LEAST_HIT * much;
  for (const v of tops) designed[v]++;
  for (const v of left) kept[v]++;
  let behind = Math.trunc(STRONGEST * (kept.slice(LEAST_HIT + 1).reduce((sum, n) => sum + n, 0) - 1)), most = 255;
  for (let v = LEAST_HIT + 1; v < 256; v++) {
    if (kept[v] && behind < kept[v]) {
      most = v;
      break;
    }
    behind -= kept[v];
  }
  const top = 255 ** much * most ** (1 - much), light = (often, curve) => often.reduce((sum, n, v) => sum + n * (curve[v] / 255) ** 2, 0) / Math.max(1, tops.length);
  const curve = (bend) => Array.from({ length: 256 }, (_, v) => (v > least ? Math.min(255, whole(top * ((v - least) / (most - least)) ** bend)) : 0));
  return { curve, designed: light(designed, Array.from({ length: 256 }, (_, v) => v)), with: (bend) => light(kept, curve(bend)) };
}
/** The light of a mode with only its hits. `there`: the lamps that the room has, or nothing for all of the file. */
function struckLamps(mode, lights, darkness, there) {
  const much = struckShare(darkness);
  if (!much) return mode.data;
  const size = lights.reduce((sum, l) => sum + l.cells, 0) * 3, count = mode.data.length / size, out = mode.data.slice(), stands = Math.max(2, whole(STANDS * mode.fps));
  const faint = whole(FAINT + GLOWS * (1 - much)), ember = Array.from({ length: 256 }, (_, v) => (v > LEAST_HIT ? Math.min(v, Math.max(faint, whole(v * Math.sqrt(EMBER)))) : 0));
  const found = lights.map((light) => {
    const tops = new Uint8Array(count * light.cells), left = new Uint8Array(count * light.cells);
    for (let cell = 0; cell < light.cells; cell++) {
      let before = 0;
      for (let n = 0; n < count; n++) {
        const at = n * size + (light.from + cell) * 3, here = cell * count + n, top = Math.max(mode.data[at], mode.data[at + 1], mode.data[at + 2]);
        tops[here] = top;
        left[here] = Math.max(0, whole(top - (much * before) / stands));
        before += top - (n >= stands ? tops[here - stands] : 0);
      }
    }
    return { light, tops, left, hits: hitsOf(tops, left, much) };
  });
  const near = found.filter(({ light }) => there?.includes(light.id)), counts = (near.length ? near : found).map(({ hits }) => hits), mean = (value) => counts.reduce((sum, one) => sum + value(one), 0) / counts.length;
  const designed = mean((one) => one.designed), enough = designed ** (1 - much) * Math.min(designed, SONG_LIGHT) ** much, bend = BENDS.find((b) => mean((one) => one.with(b)) <= enough) ?? BENDS.at(-1);
  for (const { light, tops, left, hits } of found) {
    const curve = hits.curve(bend);
    for (let cell = 0; cell < light.cells; cell++)
      for (let n = 0; n < count; n++) {
        const at = n * size + (light.from + cell) * 3, here = cell * count + n, now = light.kind === "spot" ? curve[left[here]] : Math.max(curve[left[here]], ember[tops[here]]);
        for (let c = 0; c < 3; c++) out[at + c] = tops[here] ? Math.floor((mode.data[at + c] * now) / tops[here]) : 0;
      }
  }
  return out;
}
/** The curtain's pictures, darker the further their light is below that of the brightest one around them. */
function struckCurtain(pictures, darkness) {
  const much = struckShare(darkness), count = Math.floor(pictures.length / PICTURE), out = pictures.slice(), near = whole(NEAR * FPS);
  if (!much) return pictures;
  const light = Array.from({ length: count }, (_, n) => pictures.subarray(n * PICTURE, (n + 1) * PICTURE).reduce((sum, v) => sum + v, 0));
  for (let n = 0; n < count; n++) {
    const most = Math.max(...light.slice(Math.max(0, n - near), n + near + 1)), gate = most ? (light[n] / most) ** much : 1;
    if (gate <= 0.995) for (let i = n * PICTURE; i < (n + 1) * PICTURE; i++) out[i] = Math.floor(pictures[i] * gate + 0.5);
  }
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
  const party = id === "party", upTo = party ? Math.min(darkness, FROM) : darkness, shown = mode.curtain ? ownPictures(mode.curtain, Math.floor(song.pictures.length / PICTURE)) : song.pictures;
  const withCurtain = (data, pictures) => ({ ...mode, data: struckLamps({ ...mode, data }, lights, darkness, song.there), curtain: { fps: FPS, count: Math.floor(pictures.length / PICTURE), pictures: struckCurtain(pictures, darkness) } });
  if (song.as_designed) {
    const way = (-CONTRAST * (upTo - 50)) / 50, lit = way ? { ...mode, data: fuller(mode, lights, way, way, 0).data } : mode;
    return party && darkness > FROM ? withCurtain(lit.data, shown) : lit;
  }
  const cells = lights.reduce((sum, l) => sum + l.cells, 0), own = { ...song, pictures: shown };
  const parts = stretches(mode, cells, own, upTo), data = upTo ? lampsOf(id, mode, lights, parts, own, upTo) : mode.data;
  if (!party) return { ...mode, data };
  const low = MARKS - (DEEPER * upTo) / 100, roles = Object.keys(song.runs || {}).length ? rolesIn(mode, cells * 3, parts, own, upTo) : [{ start: 0, curtain: low }];
  return withCurtain(data, pulsed(upTo ? curtainOf(shown, parts, song.beats, upTo) : shown, song.beats, song.bars, roles));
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
  const beats = song.beats || [], bars = (song.bars || []).map((n) => beats[n]), modes = { ...file.modes }, own = { pictures: song.pictures, beats, bars, duration: file.song.duration, parts: file.parts || [], as_designed: !!file.as_designed, runs };
  for (const [id, mode] of Object.entries(file.modes)) {
    const { strips, lamps, darkness, white } = levels[id];
    if (id !== "calm" && (darkness || id === "party" || own.as_designed)) modes[id] = darkened(id, mode, file.lights, own, darkness);
    else if (id === "calm" && (lift(strips) || lift(lamps) || white)) modes[id] = fuller(mode, file.lights, lift(strips), lift(lamps), white / 100);
  }
  return { ...file, modes, commands: {} };
}
