// The room preview's version of darkness.py and of the setting Brightness, for tests/test_darkness.py: it plays the songs of tests/fixtures/darkness.json
// and answers with the same facts about them. It needs no browser.
import { readFileSync } from "node:fs";

const { curtainShare, darkened, dimmed, paleness, phrases, stretches, LEVELS } = await import(new URL("../../custom_components/curtain_studio/frontend/room_dark.js", import.meta.url));
const { songs, song } = JSON.parse(readFileSync(new URL("../fixtures/darkness.json", import.meta.url), "utf8"));
const { seconds, bar, fps, cells, refrains } = song, FPS = 15;
const beats = Array.from({ length: (seconds / bar) * 4 }, (_, n) => (n * bar) / 4), bars = beats.filter((_, n) => n % 4 === 0);
const loud = (t) => refrains.some(([a, b]) => t >= a && t < b);
const data = new Uint8Array(seconds * fps * cells * 3), pictures = new Uint8Array(seconds * FPS * 1200);
for (let n = 0; n < seconds * fps; n++) {
  const t = n / fps, level = 30 + ((Math.floor(t / bar) * 53) % 97) + (loud(t) ? 90 : 0), colour = Math.floor(t * 2) % 2 ? [level, 0, Math.floor(level * 0.7)] : [0, Math.floor(level / 2), level];
  for (let i = 0; i < cells * 3; i++) data[(n * cells * 3) + i] = colour[i % 3];
}
for (let n = 0; n < seconds * FPS; n++) pictures.fill(loud(n / FPS) ? 120 : 60, n * 1200, (n + 1) * 1200);
const mode = { fps, moments: seconds * fps, data, curtain: null };
const made = songs.map(({ mode: id, dark }) => {
  const parts = stretches(mode, cells, pictures, bars, seconds, dark), lit = darkened(id, mode, cells, pictures, beats, bars, seconds, dark), shown = lit.curtain?.pictures || pictures;
  const every = (step, count, value) => Array.from({ length: Math.ceil(count / step) }, (_, k) => value(k * step));
  return {
    mode: id, dark, parts: (id === "party" ? phrases(parts, bars) : parts).map((p) => [p.start, p.end, p.open]),
    lamps: every(23, mode.moments, (n) => [...lit.data.subarray(n * cells * 3, n * cells * 3 + 3)]), curtain: every(7, seconds * FPS, (n) => shown[n * 1200]),
  };
});
const at = [0, 10, 50, 75, 100];
console.log(JSON.stringify({ songs: made, levels: LEVELS, dimmed: at.map((b) => dimmed(0.1, b)), paleness: at.map(paleness), curtain: at.map(curtainShare) }));
