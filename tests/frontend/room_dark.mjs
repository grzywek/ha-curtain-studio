// The room preview's version of darkness.py and of the setting Brightness, for tests/test_darkness.py: it plays the songs of tests/fixtures/darkness.json
// and answers with the same facts about them. It needs no browser.
import { readFileSync } from "node:fs";

const { curtainShare, darkened, dimmed, fuller, lift, phrases, stretches, LEVELS } = await import(new URL("../../custom_components/curtain_studio/frontend/room_dark.js", import.meta.url));
const { songs, song } = JSON.parse(readFileSync(new URL("../fixtures/darkness.json", import.meta.url), "utf8"));
const { seconds, bar, fps, lights, refrains } = song, FPS = 15;
let cells = 0;
for (const light of lights) [light.from, cells] = [cells, cells + light.cells];
const beats = Array.from({ length: (seconds / bar) * 4 }, (_, n) => (n * bar) / 4), bars = beats.filter((_, n) => n % 4 === 0);
const loud = (t) => refrains.some(([a, b]) => t >= a && t < b);
const data = new Uint8Array(seconds * fps * cells * 3), pictures = new Uint8Array(seconds * FPS * 1200);
for (let n = 0; n < seconds * fps; n++) {
  const t = n / fps, level = 30 + ((Math.floor(t / bar) * 53) % 97) + (loud(t) ? 90 : 0);
  for (const light of lights)
    for (let cell = 0; cell < light.cells; cell++) {
      const on = light.id !== "stripes" || (cell + Math.floor(t * 6)) % 4 < 2, colour = !on ? [0, 0, 0] : (Math.floor(t * 2) + cell) % 2 ? [level, 0, Math.floor(level * 0.7)] : [0, Math.floor(level / 2), level];
      data.set(colour, (n * cells + light.from + cell) * 3);
    }
}
for (let n = 0; n < seconds * FPS; n++) pictures.fill(loud(n / FPS) ? 120 : 60, n * 1200, (n + 1) * 1200);
const mode = { fps, moments: seconds * fps, data, curtain: null };
const made = songs.map(({ mode: id, dark }) => {
  const parts = stretches(mode, cells, pictures, bars, seconds, dark), lit = darkened(id, mode, lights, pictures, beats, bars, seconds, dark), shown = lit.curtain?.pictures || pictures;
  const every = (step, count, value) => Array.from({ length: Math.ceil(count / step) }, (_, k) => value(k * step));
  return {
    mode: id, dark, parts: (id === "party" ? phrases(parts, bars) : parts).map((p) => [p.start, p.end, p.open]),
    lamps: every(23, mode.moments, (n) => [...lit.data.subarray(n * cells * 3, (n + 1) * cells * 3)]), curtain: every(7, seconds * FPS, (n) => shown[n * 1200]),
  };
});
const at = [0, 10, 50, 75, 100];
console.log(JSON.stringify({ songs: made, levels: LEVELS, dimmed: at.map((b) => dimmed(0.1, b)), lift: at.map(lift), fuller: [...fuller({ fps, moments: 1, data: Uint8Array.from({ length: cells * 3 }, (_, i) => (i * 37) % 200) }, lights, 0.7, 0.35, 0.2).data], curtain: at.map(curtainShare) }));
