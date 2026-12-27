// Curtain Studio – what plays with a song (docs/adr/017): the card of the playing song, the universal choreographies, a song's menu of
// choices, and the preview of a whole choreography. tabs_manage.js puts them on the page Music → Songs & shows.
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

/** The choices for a song, in the words of the websocket API: "" is Automatic (null there). `why`: the reason one cannot play. */
export function choices(song, universal) {
  const reason = (pick) => song.unavailable?.[pick] || "";
  return [
    { pick: "", name: "Automatic", about: "The first one available: the song's own, a universal one, the scene." },
    { pick: "own", name: "The song's own", about: "Made just for this song.", why: reason("own") },
    ...universal.map((u) => ({ pick: u.id, name: u.name, about: "Goes with any song.", why: reason(u.id) })),
    { pick: "scene", name: "Scene", about: "Shown when a song has no choreography." },
  ];
}
/** What a pick or `plays` is called. A choreography that the worker no longer has is known by its id only. */
export const choiceName = (pick, universal) =>
  ({ "": "Automatic", own: "The song's own", scene: "Scene" })[pick ?? ""] || universal.find((u) => u.id === pick)?.name || pick;

/** What can be previewed for a song: its own choreography and the drawings of universal ones, what plays first. */
export function previews(song, universal) {
  const all = [...(song.made || (song.unavailable && !song.unavailable.own) ? ["own"] : []), ...(song.drawn || [])];
  return all.sort((a, b) => (b === song.plays) - (a === song.plays)).map((id) => ({ id, name: choiceName(id, universal) }));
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
  else if (!now.wired) text("No curtain here is connected by wire, so the scene plays.");
  else if (now.state === "show") text("Your saved show for this song plays instead of the choice below.");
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

/** The universal choreographies: what each is, whether it is on, and a preview with a song that has it. */
export function universalList(box, universal, { flip, preview }) {
  box.replaceChildren();
  if (!universal.length) {
    box.innerHTML = `<p class="hint">None yet. They appear when the worker on your computer runs.</p>`;
    return;
  }
  for (const u of universal) {
    const row = document.createElement("div");
    row.className = "row songrow";
    row.innerHTML = `<div class="songname">${esc(u.name)}<div class="hint">${u.songs ? `Drawn for ${u.songs} song${u.songs === 1 ? "" : "s"}.` : "Not drawn for any song yet."}</div>${
      u.idea ? `<details class="hint"><summary>The idea</summary><div style="white-space:pre-wrap">${esc(u.idea)}</div></details>` : ""}</div>
      <div class="songacts"><button class="sec" ${u.preview ? "" : "disabled"}>Preview</button>
      <label class="switch" title="On or off"><input type="checkbox" aria-label="${esc(u.name)}" ${u.on ? "checked" : ""} ${flip ? "" : "disabled"}><span></span></label></div>`;
    row.querySelector("button").onclick = () => preview(u);
    row.querySelector("input").onchange = (ev) => flip(u, ev.target.checked);
    box.append(row);
  }
}

// ------------------------------------------------------------------ the preview of a whole song
const PIECE = 450; // pictures in one answer: 30 seconds
const BYTES = W * H * 3;

async function unpack(text) {
  const packed = Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
  const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

/** The pictures of one choreography, fetched in pieces around the position. */
class Pictures {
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
    <div class="hint" role="status"></div><button class="sec hide" data-a="again">Try again</button></div>`;
  const $ = (sel) => bg.querySelector(sel);
  const [play, slider, time, note, again] = [$('[data-a="play"]'), $("input"), $("output"), $('[role="status"]'), $('[data-a="again"]')];
  const grid = new LedGrid($("canvas"));
  grid.onScreen = true;
  let pictures = null;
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
      if (note.textContent !== "The preview has no sound." && !pictures.failed) say("The preview has no sound.");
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
