// What the page Custom makes of the list of songs, as JSON for tests/test_songs_page.py. It needs no browser.
globalThis.HTMLElement = class {};
globalThis.customElements = { define() {}, get() {} };
const { choices, customParts, modelName, models, previews } = await import(new URL("../../custom_components/curtain_studio/frontend/songs.js", import.meta.url));

const made = (designer) => ({ designer });
const songs = [
  { key: "a", title: "Ready", made: made("maker-opal-5-6, medium, brief 18"), step: null },
  { key: "b", title: "Once more", made: made("other-6.3-star, high, brief 18"), step: "design" },
  { key: "c", title: "Queued", made: null, step: "wait" },
  { key: "d", title: "Silent", made: null, step: "play" },
  { key: "e", title: "Without words", made: null, step: "failed" },
  { key: "f", title: "Only analysed", made: null, step: null },
  { key: "g", title: "Older", made: made("maker-opal-5-6"), step: null },
];
const names = (some) => some?.map((song) => song.title) ?? null, out = {};
const listed = { songs: [{ title: "New", artist: "Somebody", key: null }, { title: "x", key: "d" }, { title: "x", key: "a" }, { title: "The same on an album", key: "a" }, { title: "Gone", artist: "", key: "z" }] };
const parts = customParts(songs, listed);
out.parts = { doing: parts.doing.map(([name, some]) => [name, names(some)]), done: names(parts.done), failed: names(parts.failed), list: names(parts.list), unknown: parts.list[0] };
out.without = [customParts(songs, null).list, customParts(songs, { songs: null, error: null }).list, customParts([], { songs: [] })];
out.names = ["maker-opal-5-6, medium, brief 18", "gpt-6.3-star, high", "maker-pearl-5-20270101", "automatic", "", undefined].map(modelName);
out.models = models(songs);
const several = { key: "h", title: "Twice", made: made("maker-opal-5-6"), plays: "own", drawn: ["tide"], versions: [
  { id: "own", designer: "maker-opal-5-6, medium", made: "2026-12-28T12:00:00+00:00" }, { id: "own-20261230120000", designer: "other-6.3-star, high", made: "2026-12-30T12:00:00+00:00" }] };
const universal = [{ id: "tide", name: "Tide" }];
out.several = { choices: choices(several, universal).map(({ pick, name }) => [pick, name.replace(/, .*/, ", …")]), previews: previews(several, universal).map(({ id }) => id),
  models: models([several, songs[0]]), one: choices({ versions: several.versions.slice(0, 1) }, universal)[1].name };
const sameDay = several.versions.map((v, n) => ({ ...v, designer: "maker-opal-5-6", made: `2026-12-28T1${n}:30:00+00:00` }));
out.sameDay = choices({ versions: sameDay }, universal).slice(1, 3).map(({ name }) => name);
console.log(JSON.stringify(out));
