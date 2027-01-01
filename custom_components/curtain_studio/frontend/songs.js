// Curtain Studio – what plays with a song (docs/adr/017): the card of the playing song, the universal choreographies, a song's menu of
// choices, and the preview of a whole choreography; and what is known about the playing song (docs/adr/026). tabs_manage.js puts them on the page
// Music.
const V = new URL(import.meta.url).search;
const ui = await import(new URL(`./ui.js${V}`, import.meta.url).href);
const { LedGrid, W, H, esc } = ui;

export const songName = (song) => [song?.artist, song?.title].filter(Boolean).join(" – ");
const sentence = (text) => (/[.!?…]$/.test(text) ? text : text + ".");
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

/** Where a player is in its song, in seconds. Home Assistant reports the position now and then; the time since is added. */
export function playerPosition(state) {
  const a = state?.attributes || {};
  if (a.media_position == null) return null;
  const since = state.state === "playing" && a.media_position_updated_at ? (Date.now() - new Date(a.media_position_updated_at)) / 1000 : 0;
  return Math.max(0, Number(a.media_position) + Math.max(0, since));
}

const dayOf = (time) => new Date(time).toLocaleDateString(undefined, { day: "numeric", month: "short" });
/** One of several choreographies that were designed for a song: "Maker Name 5.6, 28 Dec", with the time if another one would be called the same. */
function versionName(version, all) {
  const name = (v) => [modelName(v.designer), dayOf(v.made)].filter(Boolean).join(", ");
  const time = new Date(version.made).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return name(version) + (all.some((v) => v !== version && name(v) === name(version)) ? `, ${time}` : "");
}

/** The choices for a song, in the words of the websocket API: "" is Automatic (null there). `why`: the reason one cannot play. A song can have several
 * choreographies of its own: "own" is the one that plays, and the ids of the others begin with "own-". */
export function choices(song, universal) {
  const reason = (pick) => song.unavailable?.[pick] || "", several = (song.versions?.length || 0) > 1;
  return [
    { pick: "", name: "Automatic", about: "The first one available: the song's own, a default one, the scene." },
    { pick: "own", name: several ? `Own: ${versionName(song.versions[0], song.versions)}` : "The song's own", about: "Made just for this song.", why: reason("own") },
    ...(several ? song.versions.slice(1).map((v) => ({ pick: v.id, name: `Own: ${versionName(v, song.versions)}`, about: "Made just for this song, too." })) : []),
    ...universal.map((u) => ({ pick: u.id, name: u.name, about: "Goes with any song.", why: reason(u.id) })),
    { pick: "scene", name: "Scene", about: "Shown when a song has no choreography." },
  ];
}
/** What a pick or `plays` is called. A choreography that the worker no longer has is known by its id only. */
export const choiceName = (pick, universal) =>
  ({ "": "Automatic", own: "The song's own", scene: "Scene" })[pick ?? ""] || (pick.startsWith("own-") ? "The song's own" : "") || universal.find((u) => u.id === pick)?.name || pick;

/** The model that designed a choreography, for people: "maker-name-5-6, medium, brief 18" is "Maker Name 5.6". */
export function modelName(designer) {
  const id = String(designer || "").split(",")[0].trim().replace(/(\d)-(?=\d{1,2}(?!\d))/g, "$1.");
  return id.split("-").filter(Boolean).map((word) => (/^[^aeiouy\d.]+$/i.test(word) ? word.toUpperCase() : word[0].toUpperCase() + word.slice(1))).join(" ");
}
/** The models that designed a song's own choreographies. */
export const modelsOf = (song) => [...new Set((song.versions?.length ? song.versions : [song.made]).map((one) => modelName(one?.designer)).filter(Boolean))];
/** The models of some songs' own choreographies, with the number of songs, the busiest first. */
export function models(songs) {
  const made = new Map();
  for (const name of songs.flatMap(modelsOf)) made.set(name, (made.get(name) || 0) + 1);
  return [...made].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}
/**
 * The songs of the page Custom in its parts: `doing` in groups by what a song waits for, `done`, `failed`, and `list`: the playlist in its order, or null
 * if there is none. A song that gets another choreography is in `doing` and in `done`. `listed`: the answer of curtain_studio/plays/songs.
 */
export function customParts(songs, listed) {
  const at = (step) => songs.filter((song) => song.step === step), known = new Map(songs.map((song) => [song.key, song])), seen = new Set();
  const groups = [["Being designed", at("design")], ["Waiting for the worker", at("wait")], ["Play once in full, to be recorded", at("play")]];
  const list = listed?.songs?.map((one) => known.get(one.key) || { title: one.title, artist: one.artist, key: null })
    .filter((song) => song.key === null || (!seen.has(song.key) && seen.add(song.key)));
  return { doing: groups.filter(([, some]) => some.length), done: songs.filter((song) => song.made), failed: at("failed"), list: list || null };
}

/** What can be previewed for a song: its own choreography and the drawings of universal ones, what plays first. */
export function previews(song, universal) {
  const all = [...(song.made || (song.unavailable && !song.unavailable.own) ? ["own"] : []), ...(song.versions || []).slice(1).map((v) => v.id), ...(song.drawn || [])];
  const named = new Map(choices(song, universal).map((c) => [c.pick, c.name]));
  return all.sort((a, b) => (b === song.plays) - (a === song.plays)).map((id) => ({ id, name: named.get(id) || choiceName(id, universal) }));
}

/** A song's menu of choices, for the list. `choose(pick)` gets null for Automatic. */
export function choiceMenu(song, universal, name, choose) {
  const select = document.createElement("select");
  select.setAttribute("aria-label", "What plays with " + name);
  const list = choices(song, universal);
  if (song.pick && !list.some((c) => c.pick === song.pick)) list.push({ pick: song.pick, name: song.pick, why: song.why });
  for (const c of list) {
    const option = new Option(c.name + (c.why ? " · not available" : ""), c.pick);
    option.disabled = !!c.why;
    option.title = c.why || "";
    select.add(option);
  }
  select.value = song.pick || "";
  select.onchange = () => choose(select.value || null);
  return select;
}

/**
 * The card of the song that plays on a player. `now`: the answer of curtain_studio/choreographies for that player, or null.
 * `choose(pick)` changes what plays; without it the page is for looking only. `sync()` opens Sync with the music.
 */
export function playingCard(box, now, universal, { player, choose, preview, sync }) {
  box.replaceChildren();
  const text = (words, cls = "hint") => {
    const p = document.createElement("p");
    p.className = cls;
    p.textContent = words;
    box.append(p);
  };
  if (!now) return text(player ? `Nothing is playing on ${player}.` : "No Music Assistant player available.");
  const head = document.createElement("div");
  head.className = "row";
  head.innerHTML = `<div class="songname"><b>${esc(songName(now))}</b><div class="hint" role="status">${esc(now.line || "")}</div></div>`;
  if (previews(now, universal).length) {
    const btn = document.createElement("button");
    btn.className = "sec";
    btn.textContent = "Preview";
    btn.onclick = () => preview(now);
    head.append(btn);
  }
  box.append(head);
  if (!now.auto) text("Auto shows are off for this player, so the curtain shows nothing for its songs. Turn them on in Settings.");
  else if (now.reason) text(now.reason);
  if (now.why) text(`Your choice can't play: ${sentence(now.why)} Automatic plays instead.`);
  if (now.beat_note) text(now.beat_note);
  const group = document.createElement("div");
  group.className = "choices";
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", "What plays with this song");
  const shown = now.now || (now.auto && now.state !== "show" ? "scene" : null);
  for (const c of choices(now, universal)) {
    const on = (now.pick || "") === c.pick;
    const btn = document.createElement("button");
    btn.className = "choice" + (on ? " on" : "");
    btn.dataset.pick = c.pick;
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-checked", String(on));
    btn.disabled = !choose || (!!c.why && !on);
    btn.innerHTML = `<span class="t">${esc(c.name)}${c.pick && c.pick === shown ? '<span class="plays">Plays now</span>' : ""}</span><span class="d">${esc(c.why || c.about)}</span>`;
    btn.onclick = () => !on && choose(c.pick || null);
    group.append(btn);
  }
  box.append(group);
  if (!choose) text("Only an administrator can change what plays.");
  if (now.auto && sync) {
    const p = document.createElement("p");
    p.className = "hint";
    p.innerHTML = `Lights out of time with the music? <button class="link">Tap along to fix it</button>`;
    p.querySelector("button").onclick = sync;
    box.append(p);
  }
}

// ------------------------------------------------------------------ what is heard, and what the choreography makes of it
const STRENGTH = { own: "Colourful", cover_light: "Cover, light", cover_medium: "Cover, medium", cover_strong: "Cover, strong" };
const HEARD = { bass: "Bass", middle: "Middle", high: "Treble", drums: "Drums", voice: "Singing", busy: "Notes" };
const swatches = (colours) => `<span class="swatches">${colours.map((c) => `<i style="background:${esc(c)}"></i>`).join("")}</span>`;
const meter = (key) => `<span class="meter" data-m="${key}"><i></i></span>`;
const percent = (v) => `${Math.round(100 * v)}%`;

/**
 * The facts under the card: `told` is the answer of curtain_studio/playing, `analysis` what it said about this song's analysis. The page asks every
 * second, so the frame is built once for each song and only what changed is written.
 */
export function heardFacts(box, told, analysis) {
  const { playing: now, story, listener } = told;
  if (!now?.auto) return box.replaceChildren();
  const live = story?.from === "live" ? story : null;
  const frame = JSON.stringify([now.title, now.artist, now.now, story?.from, story?.variant, story?.palette, told.cover, told.colours, !!analysis]);
  if (box._frame !== frame) {
    box._frame = frame;
    const row = (key, what) => `<div class="fact"><div class="k">${what}</div><div class="v" data-v="${key}"></div><div class="w" data-w="${key}"></div></div>`;
    box.innerHTML = `<h3>What it hears and what it does</h3>
      <div class="facts"><div class="fact headrow"><div>Heard</div><div></div><div>So the choreography…</div></div>
      ${row("colours", "Album cover")}${row("beat", "Beat")}${live ? row("loud", "Loudness") + row("energy", "Energy") : ""}${analysis ? row("part", "Part of the song") : ""}</div>
      ${live ? `<div class="also">${Object.entries(HEARD).map(([key, name]) => `<span>${name}${meter(key)}</span>`).join("")}<span>Key <b data-v="mood"></b></span></div>` : ""}
      ${analysis?.sections?.length ? `<div class="parts" role="img" aria-label="Parts of the song"></div>` : ""}
      <h3>Diary</h3><ol class="diary"></ol>`;
    if (analysis?.sections?.length) {
      const end = analysis.sections.at(-1).end || 1;
      box.querySelector(".parts").innerHTML = analysis.sections.map((s) => `<span style="flex:${Math.max(0.01, (s.end - s.start) / end)}" title="${clock(s.start)} ${esc(s.label)}">${esc(s.label)}</span>`).join("")
        + `<i class="needle"></i>`;
    }
    for (const el of box.querySelectorAll('[data-v="loud"], [data-v="energy"]')) el.innerHTML = meter(el.dataset.v);
    const colours = box.querySelector('[data-v="colours"]');
    if (told.cover?.length) colours.innerHTML = swatches(told.cover);
    else colours.textContent = told.cover ? "No colours on the cover" : story?.from_cover ? "Read" : "Not read";
    if (story?.palette.length) {
      box.querySelector('[data-w="colours"]').innerHTML = `${story.from_cover ? "uses" : "uses its own colours:"} ${swatches(story.palette)}
        <span class="hint">${story.from_cover ? `Setting: ${esc(STRENGTH[told.colours] || told.colours)}` : ""}</span>`;
    }
  }
  const set = (kind, key, words) => {
    const el = box.querySelector(`[data-${kind}="${key}"]`);
    if (el && el.textContent !== words) el.textContent = words;
  };
  const tempo = live ? live.tempo : analysis?.bpm;
  set("v", "beat", tempo ? `${tempo} BPM` : listener && !listener.in_time ? "Not found yet" : listener ? "Found" : "Not known");
  set("w", "beat", !story ? (now.beat_note || "") : !tempo ? "follows single notes with its light" : live?.every === 2 ? "gets brighter on every second beat, because the song is fast" : "gets brighter on every beat");
  if (live) {
    set("w", "loud", live.light == null ? "" : `shines at ${percent(Math.min(1, live.light))} brightness`);
    set("w", "energy", [live.does && `shows ${live.does}`, live.pace != null && `moves at ${percent(live.pace)} of its usual speed`].filter(Boolean).join(" and "));
    const mood = live.heard.mood;
    set("v", "mood", mood == null ? "–" : mood < 0.35 ? "minor" : mood > 0.65 ? "major" : "not clear");
    for (const el of box.querySelectorAll("[data-m]")) {
      const v = live.heard[el.dataset.m];
      el.firstElementChild.style.width = percent(v || 0);
      el.title = v == null ? "" : percent(v);
    }
  }
  const at = live?.at ?? told.at;
  const parts = analysis?.sections || [];
  const here = parts.findIndex((s) => at != null && at >= s.start && at < s.end);
  if (parts.length) {
    set("v", "part", parts[here]?.label || "–");
    set("w", "part", now.now ? "was drawn with the whole song known" : "");
    box.querySelectorAll(".parts span").forEach((el, i) => el.classList.toggle("on", i === here));
    box.querySelector(".needle").style.left = percent(Math.min(1, (at || 0) / (parts.at(-1).end || 1)));
  }
  const diary = box.querySelector(".diary");
  const events = (story?.events || []).filter(([t]) => at == null || t <= at + 0.5);
  if (diary._n !== events.length || !events.length) {
    diary._n = events.length;
    const first = story?.variant ? [[live?.since || 0, `This time: ${story.variant}.`]] : [];
    const lines = [...first, ...events].reverse();
    diary.innerHTML = lines.map(([t, words]) => `<li><time>${clock(t)}</time><span>${esc(words)}</span></li>`).join("")
      || `<li><span class="hint">${esc(now.now ? "This choreography doesn't keep a diary." : listener?.line || "Nothing yet.")}</span></li>`;
  }
}

/** The default choreographies: a moving picture, the idea, whether each is on, and a preview with a song that has it. Returns a stop function. */
export function defaultCards(app, box, universal, { flip, preview }) {
  box.replaceChildren();
  if (!universal.length) {
    box.innerHTML = `<p class="hint">None yet. They appear when the worker on your computer runs.</p>`;
    return () => {};
  }
  let stopped = false;
  const stops = [];
  for (const u of universal) {
    const card = document.createElement("article");
    card.className = "piece" + (u.on ? "" : " off");
    const [first, ...rest] = (u.idea || "").split(/\n\s*\n/).map((p) => p.trim()).filter((p) => p && !p.startsWith("# "));
    card.innerHTML = `<button class="shot" aria-label="Preview ${esc(u.name)}" ${u.preview ? "" : "disabled"}><canvas></canvas></button>
      <div class="about"><div class="head"><h4>${esc(u.name)}</h4>
        <label class="switch" title="On or off"><input type="checkbox" aria-label="${esc(u.name)}" ${u.on ? "checked" : ""} ${flip ? "" : "disabled"}><span></span></label></div>
        ${first ? `<p>${esc(first)}</p>` : ""}${rest.length ? `<details class="hint"><summary>More about it</summary>${rest.map((p) => `<p>${esc(p)}</p>`).join("")}</details>` : ""}
        <div class="hint">${u.songs ? `Drawn for ${u.songs} analysed song${u.songs === 1 ? "" : "s"}.` : "Not drawn for any analysed song yet."}</div></div>`;
    card.querySelector(".shot").onclick = () => preview(u);
    card.querySelector("input").onchange = (ev) => flip(u, ev.target.checked);
    box.append(card);
    if (!u.preview) continue;
    app.ws({ type: "curtain_studio/choreographies/pictures", song_key: u.preview.song_key, universal_id: u.id, start: 60 * 15, count: 150 }, { quiet: true })
      .then(async (got) => {
        const bytes = await unpack(got.pictures);
        const frames = Array.from({ length: got.count }, (_, i) => bytes.subarray(i * BYTES, (i + 1) * BYTES));
        if (!frames.length || stopped) return;
        const grid = new LedGrid(card.querySelector("canvas"), { mini: true });
        grid.onScreen = true;
        if (matchMedia("(prefers-reduced-motion: reduce)").matches) grid.set(frames[0]);
        else stops.push(ui.animate(grid, [...frames, ...frames.slice(1, -1).reverse()], 1000 / got.fps));
      })
      .catch(() => (card.querySelector(".shot").title = "Thumbnail unavailable"));
  }
  return () => {
    stopped = true;
    stops.splice(0).forEach((stop) => stop());
  };
}

// ------------------------------------------------------------------ the preview of a whole song
const PIECE = 450; // pictures in one answer: 30 seconds
const BYTES = W * H * 3;
const PREVIEW = "This preview shows only the curtain, without sound.";

async function unpack(text) {
  const packed = Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
  const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

/** The pictures of one choreography, fetched in pieces around the position. */
export class Pictures {
  static PIECE = PIECE;
  constructor(app, song_key, id) {
    this.app = app;
    this.ask = { type: "curtain_studio/choreographies/pictures", song_key, ...(id === "own" ? {} : { universal_id: id }) };
    this.pieces = new Map(); // number of the piece → its bytes
    this.coming = new Map(); // number of the piece → the request for it
    this.total = 0;
    this.fps = 15;
  }
  get seconds() {
    return this.total / this.fps;
  }
  /** Whether a piece still has to be asked for. */
  lacks(piece) {
    return !this.pieces.has(piece) && !this.coming.has(piece) && !(this.total && piece * PIECE >= this.total);
  }
  load(piece) {
    if (this.lacks(piece)) this.coming.set(piece, this._fetch(piece).finally(() => this.coming.delete(piece)));
    return this.coming.get(piece);
  }
  async _fetch(piece) {
    const got = await this.app.ws({ ...this.ask, start: piece * PIECE, count: PIECE }, { quiet: true });
    const bytes = await unpack(got.pictures);
    this.total = got.total;
    this.fps = got.fps;
    this.pieces.set(piece, bytes);
  }
  /** The picture at a second of the song, or null if it is not here yet. */
  at(second) {
    const n = Math.min(this.total - 1, Math.max(0, Math.round(second * this.fps)));
    const piece = this.pieces.get(Math.floor(n / PIECE));
    const start = (n % PIECE) * BYTES;
    return piece ? piece.subarray(start, start + BYTES) : null;
  }
}

/**
 * Plays a song's choreography in a window, without sound: `versions` are the ones to choose from (see previews), the first one opens.
 * `position` is where it starts, in seconds. Escape and the close button end it.
 */
export function previewSong(app, { song_key, name, versions, position = 0 }) {
  const opener = app.shadowRoot.activeElement;
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal wide songplayer" role="dialog" aria-modal="true" aria-label="Preview of ${esc(name)}">
    <div class="head"><h2>${esc(name)}</h2><button class="iconbtn ghost" data-a="close" title="Close" aria-label="Close"><ha-icon icon="mdi:close"></ha-icon></button></div>
    ${versions.length > 1 ? `<select aria-label="Choreography">${versions.map((v) => `<option value="${esc(v.id)}">${esc(v.name)}</option>`).join("")}</select>`
      : `<div class="hint">${esc(versions[0].name)}</div>`}
    <canvas class="grid"></canvas>
    <div class="bar"><button class="iconbtn" data-a="play" disabled><ha-icon></ha-icon></button>
      <input type="range" min="0" max="1" step="0.1" value="0" aria-label="Position in the song" disabled><output>0:00</output></div>
    <div class="hint" role="status"></div><button class="sec hide" data-a="again">Try again</button>
    ${app.tabs.room ? '<button class="sec" data-a="room">Show it in the 3D room, with the lights</button>' : ""}</div>`;
  const $ = (sel) => bg.querySelector(sel);
  const [play, slider, time, note, again] = [$('[data-a="play"]'), $("input"), $("output"), $('[role="status"]'), $('[data-a="again"]')];
  const grid = new LedGrid($("canvas"));
  grid.onScreen = true;
  let pictures = null;
  let choreography = versions[0].id;
  let at = position;
  let playing = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  let last = 0;
  let shown = null;
  let closed = false;

  const controls = () => {
    play.querySelector("ha-icon").setAttribute("icon", playing ? "mdi:pause" : "mdi:play");
    play.title = playing ? "Pause" : "Play";
    play.setAttribute("aria-label", play.title);
  };
  const say = (words, failed = false) => {
    note.textContent = words;
    again.classList.toggle("hide", !failed);
  };
  /** The piece at the position, then the one after it. A failure stops the preview until "Try again". */
  const fetchPieces = async () => {
    const mine = pictures;
    const piece = Math.floor((at * mine.fps) / PIECE);
    try {
      await mine.load(piece);
      if (mine !== pictures || closed) return;
      at = Math.min(at, mine.seconds);
      slider.max = String(mine.seconds);
      slider.disabled = play.disabled = false;
      if (piece * PIECE >= mine.total) await mine.load(Math.floor((mine.total - 1) / PIECE)); // the player was past the end of the pictures
      await mine.load(piece + 1);
    } catch (e) {
      if (mine !== pictures || closed) return;
      mine.failed = true;
      say(`Couldn't load the pictures: ${sentence(e.message || String(e))}`, true);
    }
  };
  const open = (id) => {
    choreography = id;
    pictures = new Pictures(app, song_key, id);
    shown = null;
    say("Loading pictures…");
    fetchPieces();
  };
  const step = (now) => {
    if (closed) return;
    const passed = last ? Math.min(0.25, (now - last) / 1000) : 0; // a page that was in the background goes on where it was
    last = now;
    const frame = pictures.total ? pictures.at(at) : null;
    if (!frame) {
      if (!pictures.failed) {
        if (note.textContent !== "Loading pictures…") say("Loading pictures…");
        if (pictures.lacks(Math.floor((at * pictures.fps) / PIECE))) fetchPieces();
      }
    } else {
      if (frame !== shown && (!shown || frame.byteOffset !== shown.byteOffset || frame.buffer !== shown.buffer)) grid.set((shown = frame));
      if (note.textContent !== PREVIEW && !pictures.failed) say(PREVIEW);
      if (playing) {
        at += passed;
        if (at >= pictures.seconds) {
          at = pictures.seconds;
          playing = false;
          controls();
        }
        if (!pictures.failed && pictures.lacks(Math.floor((at * pictures.fps) / PIECE) + 1)) fetchPieces();
      }
      slider.value = String(at);
      const words = `${clock(at)} / ${clock(pictures.seconds)}`;
      if (time.textContent !== words) {
        time.textContent = words;
        slider.setAttribute("aria-valuetext", words);
      }
    }
    requestAnimationFrame(step);
  };
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", keys, true);
    bg.remove();
    opener?.focus?.();
  };
  const keys = (ev) => {
    if (ev.key !== "Escape") return;
    ev.stopPropagation();
    close();
  };
  document.addEventListener("keydown", keys, true);
  bg.addEventListener("click", (ev) => {
    if (ev.target === bg) close();
  });
  $('[data-a="close"]').onclick = close;
  if ($('[data-a="room"]')) $('[data-a="room"]').onclick = () => {
    close();
    app.openTab("room", { song_key, id: choreography, at, play: playing });
  };
  play.onclick = () => {
    if (!playing && at >= pictures.seconds) at = 0;
    playing = !playing;
    controls();
  };
  slider.oninput = () => (at = Number(slider.value));
  again.onclick = () => {
    pictures.failed = false;
    say("Loading pictures…");
    fetchPieces();
  };
  if (versions.length > 1) $("select").onchange = (ev) => open(ev.target.value);
  controls();
  app.shadowRoot.append(bg);
  $('[data-a="close"]').focus();
  if (typeof DecompressionStream === "undefined") {
    say("This browser can't open the preview. Update it, then try again.");
    return close;
  }
  open(versions[0].id);
  requestAnimationFrame(step);
  return close;
}
