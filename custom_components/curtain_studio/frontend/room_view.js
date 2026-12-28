// Curtain Studio – the room in 3D with its lights (docs/adr/029): <curtain-room>, used by the panel's tab Room and by tools/room-preview.
//
// `room`: a room file (room_scene.js reads it). `songs`: [{id, title, artist, duration, load()}], where load() gives {song, audio}: the song as
// room_light.js wants it and the address of its sound. `live`: {curtain(fn), states()}, what really shines; without it there is only the preview.
// The event "room-changed" carries the room file with the lights as the user has set them.
const V = new URL(import.meta.url).search;
const load = (f) => import(new URL(`./${f}${V}`, import.meta.url).href);
const { readRoom, buildScene, pixelAt, normalize, sub, add, mul, length } = await load("room_scene.js");
const { RoomView3D } = await load("room_gl.js");
const { EYES, Fingers, between, clickTo, fits, lookOf, planOf, standNear, stepOf, stepTo, wayOf } = await load("room_walk.js");
const { IDEAS, LINKS, FPS, Follower, beatAt, demoSong, ideaAt, makeSong, pictureAt, placesOf, readChoreography } = await load("room_light.js");

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const linear = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
/** How much of its full light a light uses in a show, unless the user says otherwise: a GU10 gives far more light than the whole curtain. */
const STRENGTH = { curtain: 1, spot: 0.12, strip: 0.12, screen: 0.5 };
const ICONS = {
  play: '<path d="M8 5v14l11-7z"/>', pause: '<path d="M6 5h4v14H6zM14 5h4v14h-4z"/>', more: '<path d="M7 10l5 5 5-5z"/>', silent: '<path d="M4 9v6h4l5 5V4L8 9zm12.6 3l2.7-2.7-1.4-1.4-2.7 2.7-2.7-2.7-1.4 1.4 2.7 2.7-2.7 2.7 1.4 1.4 2.7-2.7 2.7 2.7 1.4-1.4z"/>', small: '<path d="M5 16h3v3h2v-5H5zM8 8H5v2h5V5H8zM14 19h2v-3h3v-2h-5zM16 8V5h-2v5h5V8z"/>', full: '<path d="M7 14H5v5h5v-2H7zM5 10h2V7h3V5H5zM17 17h-3v2h5v-5h-2zM14 5v2h3v3h2V5z"/>',
  ArrowUp: '<path d="M12 5l7 7-1.4 1.4L13 8.8V19h-2V8.8l-4.6 4.6L5 12z"/>', ArrowDown: '<path d="M12 19l-7-7 1.4-1.4 4.6 4.6V5h2v10.2l4.6-4.6L19 12z"/>',
  e: '<path d="M12 4l6 6-1.4 1.4L12 6.8l-4.6 4.6L6 10zM12 11l6 6-1.4 1.4-4.6-4.6-4.6 4.6L6 17z"/>', q: '<path d="M12 20l-6-6 1.4-1.4 4.6 4.6 4.6-4.6L18 14zM12 13L6 7l1.4-1.4 4.6 4.6 4.6-4.6L18 7z"/>',
  ArrowLeft: '<path d="M8.5 4.5L4 9l4.500 4.500V10.500H14a4 4 0 0 1 0 8h-3v2h3a6 6 0 0 0 0-12H8.500z"/>', ArrowRight: '<path d="M15.500 4.500L20 9l-4.500 4.500V10.500H10a4 4 0 0 0 0 8h3v2h-3a6 6 0 0 1 0-12h5.500z"/>',
};
const WALKS = [["ArrowLeft", "Turn left"], ["ArrowUp", "Walk forward"], ["ArrowRight", "Turn right"], ["q", "Move down (Q)"], ["ArrowDown", "Walk back"], ["e", "Move up (E)"]];
const icon = (name) => `<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true">${ICONS[name]}</svg>`;

const IMAGE_SIZE = 300000; // letters: more is not seen in the room
/** An image of the room file. A large one becomes a JPEG at most 1024 points wide. */
async function smaller(data) {
  if (data.length <= IMAGE_SIZE) return data;
  const picture = await createImageBitmap(await (await fetch(data)).blob()), share = Math.min(1, 1024 / Math.max(picture.width, picture.height));
  const canvas = Object.assign(document.createElement("canvas"), { width: Math.round(picture.width * share), height: Math.round(picture.height * share) });
  canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
  picture.close();
  return canvas.toDataURL("image/jpeg", 0.85);
}

const STYLE = `
:host { display:block; container-type:inline-size; color:var(--primary-text-color, #e8e8ea); font:14px/1.45 var(--paper-font-body1_-_font-family, system-ui, sans-serif);
  --line:var(--divider-color, #34363c); --card:var(--card-background-color, #1b1c20); --soft:var(--secondary-background-color, #26282e); --muted:var(--secondary-text-color, #a3a6ad); --accent:var(--primary-color, #4db6ff); }
* { box-sizing:border-box; }
.room { display:grid; grid-template-columns:minmax(0,1fr) 340px; height:var(--room-height, min(78vh, 820px)); background:var(--card); border-radius:12px; overflow:hidden; }
:host([page]) .room, :host(:fullscreen) .room { height:100dvh; border-radius:0; }
.stage { position:relative; min-width:0; min-height:0; background:#000; }
canvas { position:absolute; inset:0; width:100%; height:100%; display:block; touch-action:none; cursor:grab; outline-offset:-3px; }
canvas:active { cursor:grabbing; }
.names { position:absolute; inset:0; pointer-events:none; overflow:hidden; }
.names button { position:absolute; transform:translate(-50%,-50%); pointer-events:auto; border:1px solid rgba(255,255,255,.35); border-radius:14px; background:rgba(0,0,0,.62); color:#fff; padding:3px 9px; font:12px/1.3 inherit; font-family:inherit; cursor:pointer; white-space:nowrap; }
.top { position:absolute; left:max(12px, env(safe-area-inset-left)); right:max(12px, env(safe-area-inset-right)); top:max(12px, env(safe-area-inset-top)); display:flex; flex-wrap:wrap; gap:6px; pointer-events:none; }
.top > * { pointer-events:auto; }
.chip { border:none; border-radius:16px; background:rgba(0,0,0,.55); color:#fff; padding:0 12px; height:32px; font:inherit; font-size:13px; cursor:pointer; }
.chip:hover { background:rgba(40,40,44,.8); }
.chip[aria-pressed=true] { background:#fff; color:#111; }
.mark { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }
.mark path { fill:rgba(255,255,255,.16); stroke:#fff; stroke-width:2; vector-effect:non-scaling-stroke; opacity:.85; }
/* From below: the song, above it the plan and the buttons for walking, and between those the hint. */
.low { position:absolute; left:max(12px, env(safe-area-inset-left)); right:max(12px, env(safe-area-inset-right)); bottom:max(12px, env(safe-area-inset-bottom)); display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:10px; align-items:end; pointer-events:none; }
.low > :not(.busy) { pointer-events:auto; }
.busy { grid-area:1 / 2; justify-self:center; background:rgba(0,0,0,.65); color:#fff; padding:6px 14px; border-radius:16px; font-size:13px; text-align:center; pointer-events:none; }
canvas.plan { position:static; grid-area:1 / 1; width:auto; height:auto; background:rgba(0,0,0,.55); border-radius:12px; cursor:pointer; }
.pad { grid-area:1 / 3; display:grid; grid-template-columns:repeat(3,44px); gap:4px; }
.pad button { display:grid; place-items:center; height:44px; border:none; border-radius:12px; background:rgba(0,0,0,.55); color:#fff; cursor:pointer; touch-action:none; user-select:none; -webkit-user-select:none; }
.pad button:hover { background:rgba(40,40,44,.8); } .pad button:active { background:var(--accent); color:#06121c; }
.bar { grid-area:2 / 1 / 3 / 4; display:flex; align-items:center; gap:10px; background:rgba(0,0,0,.6); color:#fff; border-radius:12px; padding:8px 12px; }
.bar button { flex:none; display:grid; place-items:center; width:38px; height:38px; border:none; border-radius:10px; background:rgba(255,255,255,.14); color:#fff; cursor:pointer; }
.bar button:hover { background:rgba(255,255,255,.26); }
.bar .song { min-width:0; flex:0 1 230px; }
.bar input { flex:1 1 80px; min-width:60px; }
.bar output { font-variant-numeric:tabular-nums; font-size:12px; white-space:nowrap; }
.silent { flex:none; display:grid; opacity:.7; }
.beat { flex:none; width:10px; height:10px; border-radius:50%; background:#fff; opacity:.15; }
select, .field { height:36px; min-width:0; max-width:100%; border-radius:10px; border:1px solid var(--line); background:var(--soft); color:inherit; padding:0 10px; font:inherit; }
.bar select { width:100%; background:rgba(255,255,255,.12); border:none; color:#fff; }
.bar select option { color:#111; background:#fff; }
.side { overflow-y:auto; padding:16px; border-left:1px solid var(--line); }
.side section + section { margin-top:22px; }
h3 { margin:0 0 8px; font-size:14px; font-weight:600; }
.seg { display:flex; background:var(--soft); border-radius:10px; padding:3px; }
.seg button { flex:1; height:32px; border:none; border-radius:8px; background:none; color:inherit; font:inherit; cursor:pointer; }
.seg button[aria-pressed=true] { background:var(--accent); color:#06121c; font-weight:600; }
.idea { display:block; width:100%; text-align:left; border:1px solid transparent; border-radius:10px; background:none; color:inherit; font:inherit; padding:8px 10px; cursor:pointer; }
.idea:hover { background:var(--soft); }
.idea[aria-checked=true] { background:var(--soft); border-color:var(--accent); }
.idea b { display:block; font-weight:600; } .idea span { color:var(--muted); font-size:13px; }
.light { border-bottom:1px solid var(--line); padding:8px 0; }
.light:last-child { border-bottom:none; }
.row { display:flex; align-items:center; gap:10px; }
.row .grow { flex:1; min-width:0; }
.row .name { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.muted { color:var(--muted); font-size:12.5px; }
.dot { flex:none; width:18px; height:18px; border-radius:50%; background:#222; box-shadow:inset 0 0 0 1px rgba(255,255,255,.18); }
.more { flex:none; width:32px; height:32px; border:none; border-radius:8px; background:none; color:inherit; cursor:pointer; display:grid; place-items:center; }
.more:hover { background:var(--soft); } .more[aria-expanded=true] svg { transform:rotate(180deg); }
.switch { flex:none; appearance:none; width:38px; height:22px; border-radius:11px; background:var(--line); position:relative; cursor:pointer; margin:0; transition:background .15s; }
.switch::after { content:""; position:absolute; left:3px; top:3px; width:16px; height:16px; border-radius:50%; background:#fff; transition:transform .15s; }
.switch:checked { background:var(--accent); } .switch:checked::after { transform:translateX(16px); }
.edit { display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:8px 10px; align-items:center; padding:10px 0 6px 28px; font-size:13px; }
.edit label { color:var(--muted); } .edit output { min-width:52px; text-align:right; font-variant-numeric:tabular-nums; }
.edit select { grid-column:2 / 4; } .edit .places { grid-column:2 / 4; display:flex; gap:6px; } .edit .places input { width:100%; padding:0 6px; }
input[type=range] { width:100%; accent-color:var(--accent); height:24px; margin:0; }
:is(button, select, input, canvas):focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.plain { border:1px solid var(--line); border-radius:10px; background:none; color:inherit; font:inherit; height:36px; padding:0 12px; cursor:pointer; }
.plain:hover { background:var(--soft); }
.buttons { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
.warn { color:var(--warning-color, #ffb74d); } .error { padding:24px; max-width:60ch; }
[hidden] { display:none !important; }
@container (max-width: 520px) { .bar { flex-wrap:wrap; } .bar .song { order:-1; flex:1 1 100%; } .busy { grid-area:1 / 1 / 2 / 4; } canvas.plan { grid-area:2 / 1; } .pad { grid-area:2 / 3; } .bar { grid-area:3 / 1 / 4 / 4; } }
@container (max-width: 860px) { .room, :host([page]) .room { grid-template-columns:1fr; grid-template-rows:auto auto; height:auto; } .stage { height:min(62vh, 110vw); } :host([page]) .stage { height:min(68dvh, 140vw); position:sticky; top:0; z-index:1; } .side { border-left:none; overflow:visible; } select, .field { font-size:16px; } }
/* Full screen on a phone: the picture alone. Safari on an iPhone gives it only to videos, so there the picture fills the page ("filled"). */
:host([filled]) { position:fixed; inset:0; z-index:100; }
:host([filled]) .room { display:block; height:100dvh; border-radius:0; } :host([filled]) .stage { position:relative; height:100%; } :host([filled]) .side { display:none; }
@container (max-width: 860px) { :host(:fullscreen) .room { display:block; height:100dvh; } :host(:fullscreen) .stage { position:relative; height:100%; } :host(:fullscreen) .side { display:none; } }
.top, .low { transition:opacity .4s, visibility 0s; }
:host([idle]) :is(.top, .low) { opacity:0; visibility:hidden; transition:opacity .4s, visibility 0s .4s; }
@media (prefers-reduced-motion: reduce) { .top, .low { transition:none !important; } .switch, .switch::after { transition:none; } }
`;

export class CurtainRoom extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.idea = IDEAS[0].id;
    this.mode = "preview";
    this._songs = [];
    this.song = null;
    this.at = 0;
    this.names = false;
    this.map = true;
    this.house = true; // a song often begins in the dark, so the room opens with its normal lights on
    this.houseLevel = this.waitLevel = 1;
    this.followers = {};
    this.audio = new Audio();
    this.audio.preload = "auto";
    // Whoever touches the picture while the buttons are gone wants them back, and does not want to walk.
    const used = (e) => {
      this.woke = e.type === "pointerdown" && this.hasAttribute("idle");
      this.usedAt = performance.now();
      this.removeAttribute("idle");
    };
    for (const type of ["pointerdown", "pointermove", "keydown"]) this.addEventListener(type, used, true);
    this._onFull = () => this._fullIcon();
  }
  set songs(list) {
    this._songs = list || [];
    if (this.view3d) this._songList();
  }
  set room(raw) {
    this.raw = raw && structuredClone(raw);
    if (this.isConnected) this._start();
  }
  get room() {
    return this.raw;
  }
  /** On the page for friends (tools/room-preview/publish.mjs) there is nothing to open and nothing to save. */
  get guest() {
    return this.hasAttribute("guest");
  }
  set live(adapter) {
    this._live = adapter;
    if (this.view3d) this._render();
  }
  connectedCallback() {
    document.addEventListener("fullscreenchange", this._onFull);
    if (this.raw) this._start();
  }
  disconnectedCallback() {
    document.removeEventListener("fullscreenchange", this._onFull);
    if (this.hasAttribute("filled")) this._full(false);
    this._stop();
  }
  $(sel) {
    return this.shadowRoot.querySelector(sel);
  }

  // ------------------------------------------------------------ start and stop
  _start() {
    this._stop();
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="room"><div class="stage"><canvas tabindex="0" aria-label="The room in 3D. Click where you want to stand, drag to look around, or walk with the arrow keys."></canvas><svg class="mark" viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true"><path/></svg><div class="names"></div>
      <div class="top"></div><div class="low"><div class="busy" role="status" hidden></div><canvas class="plan" title="Click a place on the plan to go there" aria-hidden="true"></canvas><div class="pad">${WALKS.map(([key, name]) => `<button data-walk="${key}" aria-label="${name}" title="${name}">${icon(key)}</button>`).join("")}</div><div class="bar"></div></div></div><div class="side"></div></div>`;
    try {
      this.data = readRoom(this.raw);
      this.view3d = new RoomView3D(this.$("canvas"), { onProgress: (p) => this._progress(p) });
      this.view3d.setScene(buildScene(this.data, matchMedia("(pointer: coarse)").matches ? 448 : 640));
    } catch (e) {
      this._broken(e);
      return;
    }
    this._images(this.view3d);
    for (const l of this.data.lights) l.strength ??= this.raw.lights.find((r) => r.id === l.id).strength ?? STRENGTH[l.kind];
    this.places = placesOf(this.data.lights);
    this.scale = Math.min(devicePixelRatio || 1, matchMedia("(pointer: coarse)").matches ? 1.25 : 2);
    this.way = this.plan = null;
    this._setView(this.data.views.find((v) => v.id === this.viewId) || this.data.views[0], true);
    this._render();
    this._pointer();
    this.sizes = new ResizeObserver(() => this._resize());
    this.sizes.observe(this.$(".stage"));
    this._resize();
    this.last = performance.now();
    const loop = (now) => {
      this.frame = requestAnimationFrame(loop);
      try {
        this._tick(now);
      } catch (e) {
        this._broken(e); // or the room would stay black without a word
      }
    };
    this.frame = requestAnimationFrame(loop);
    if (this.mode === "live") this._goLive();
    else if (!this.song) this._choose(this._songs[0]?.id || "demo");
  }
  /** Say why there is no room. */
  _broken(e) {
    console.error(e);
    this._stop();
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="error" role="alert">${esc(e.message)}</div>`;
  }
  _stop() {
    cancelAnimationFrame(this.frame);
    this.sizes?.disconnect();
    this.audio.pause();
    this._unlive?.();
    this._unlive = null;
    this.view3d?.dispose();
    this.view3d = null;
  }
  /** The room's images come after the first picture. Without them it is drawn in plain colours, and the page says why. */
  async _images(view) {
    const { images } = this.data;
    if (!images.length) return;
    try {
      const pictures = await Promise.all(images.map(async ({ name, data }) => {
        try {
          return await createImageBitmap(await (await fetch(data)).blob(), { resizeWidth: 512, resizeHeight: 512, resizeQuality: "high" });
        } catch (e) {
          throw new Error(`the image “${name}” cannot be read (${e.message})`);
        }
      }));
      if (view === this.view3d) view.setImages(pictures);
      for (const p of pictures) p.close();
    } catch (e) {
      console.error(e);
      const said = this.$("#fileerror");
      if (said) said.textContent = `The room is shown in plain colours, because ${e.message}.`;
    }
  }
  _progress(p) {
    const busy = this.$(".busy");
    if (!busy) return;
    this.baking = p.lost || p.share < 1;
    if (!this.baking) return this._hint();
    busy.hidden = false;
    busy.textContent = p.lost ? "The browser stopped the 3D graphics. Reload the page." : `Calculating the light… ${Math.round(p.share * 100)} %`;
  }
  _resize() {
    const stage = this.$(".stage"), canvas = this.$("canvas");
    if (!stage || !stage.clientWidth) return;
    canvas.width = Math.max(2, Math.round(stage.clientWidth * this.scale));
    canvas.height = Math.max(2, Math.round(stage.clientHeight * this.scale));
    this._makePlan();
  }

  // ------------------------------------------------------------ the controls
  _render() {
    const { views, lights, sockets } = this.data, live = this.mode === "live";
    this.$(".top").innerHTML = views.map((v) => `<button class="chip" data-view="${esc(v.id)}" aria-pressed="${v.id === this.viewId}">${esc(v.name)}</button>`).join("");
    for (const b of this.shadowRoot.querySelectorAll("[data-view]")) b.onclick = () => this._setView(views.find((v) => v.id === b.dataset.view));
    const shown = lights.filter((l) => l.show), used = sockets ? shown.filter((l) => l.group === sockets.group && l.on).length : 0;
    this.$(".side").innerHTML = `
      ${this._live ? `<section><div class="seg"><button data-mode="preview" aria-pressed="${!live}">Preview</button><button data-mode="live" aria-pressed="${live}">Live</button></div>
        <p class="muted" id="livenote" role="status"></p></section>` : ""}
      <section><h3 id="ideas">What the room lights do</h3><div role="radiogroup" aria-labelledby="ideas">${IDEAS.map((i) => `<button class="idea" role="radio" data-idea="${i.id}" aria-checked="${i.id === this.idea}"><b>${esc(i.name)}</b><span>${esc(i.about)}</span></button>`).join("")}</div>
        ${live ? `<p class="muted">Lamps in Home Assistant show their real state. The others play this idea in the curtain's colours, without the beat.</p>` : ""}</section>
      <section><h3>Lights</h3>${sockets ? `<p class="muted ${used > sockets.bulbs ? "warn" : ""}" id="sockets">${this._socketText(used)}</p>` : ""}
        <div>${shown.map((l) => this._lightHtml(l)).join("")}</div>
        ${lights.some((l) => !l.show) ? `<div class="light"><label class="row"><span class="grow"><span class="name">Normal room lights</span><span class="muted">Kitchen, ceiling and hanging lamps, for comparison</span></span><input type="checkbox" class="switch" id="house" ${this.house ? "checked" : ""}></label></div>` : ""}</section>
      <section><h3>Picture</h3><div class="edit" style="padding-left:0"><label for="exposure">Exposure</label><input type="range" id="exposure" min="-3" max="3" step="0.1" value="${this.view3d.exposure}"><output id="exposureout">${this._ev()}</output></div>
        <label class="row" style="padding:6px 0"><span class="grow">The eye gets used to the light</span><input type="checkbox" class="switch" id="adapt" ${this.view3d.adapt ? "checked" : ""}></label>
        <label class="row" style="padding:6px 0"><span class="grow">Plan of the room</span><input type="checkbox" class="switch" id="map" ${this.map ? "checked" : ""}></label>
        <label class="row" style="padding:6px 0"><span class="grow">Light names</span><input type="checkbox" class="switch" id="names" ${this.names ? "checked" : ""}></label></section>
      <section>${this.guest ? "" : `<h3>Files</h3><p class="muted">Open a choreography (.csch) with its recording, or another room (.json). You can also drop the files on the picture.</p>
        <div class="buttons"><button class="plain" id="open">Open files…</button><button class="plain" id="save">Save the room file</button></div><input type="file" id="files" multiple hidden accept=".csch,.json,audio/*">`}<p class="muted warn" id="fileerror" role="alert"></p>
        ${this.data.credits.map((c) => `<p class="muted">${esc(c)}</p>`).join("")}</section>`;
    this._wire();
    this._transport();
    this._labels();
    this._say();
  }
  _socketText(used) {
    const s = this.data.sockets, all = this.data.lights.filter((l) => l.group === s.group).length;
    return `${s.name}: ${used} of ${s.bulbs} placed, ${all} sockets.${used > s.bulbs ? ` You would need ${used - s.bulbs} more.` : ""}`;
  }
  _ev() {
    const e = this.view3d.exposure;
    return `${e > 0 ? "+" : ""}${e.toFixed(1)}`;
  }
  _lightHtml(l) {
    const open = this.openLight === l.id, spot = l.kind === "spot", strip = l.kind === "strip";
    const number = (key, v, name) => `<input class="field" type="number" step="0.05" data-place="${key}" value="${(+v).toFixed(2)}" aria-label="${name}" title="${name}">`;
    const range = (key, name, min, max, step, value, text) => `<label for="${key}-${esc(l.id)}">${name}</label><input type="range" id="${key}-${esc(l.id)}" data-set="${key}" min="${min}" max="${max}" step="${step}" value="${value}"><output>${text}</output>`;
    const tilt = spot ? [Math.round((Math.asin(Math.max(-1, Math.min(1, l.aim[0]))) * 180) / Math.PI), Math.round((Math.asin(Math.max(-1, Math.min(1, l.aim[2]))) * 180) / Math.PI)] : null;
    return `<div class="light" data-light="${esc(l.id)}"><div class="row"><span class="dot"></span><span class="grow"><span class="name" title="${esc(l.name)}">${esc(l.name)}</span><span class="muted about">${esc(this._about(l, null))}</span></span>
      ${l.kind === "curtain" ? "" : `<button class="more" aria-expanded="${open}" aria-label="Settings for ${esc(l.name)}">${icon("more")}</button>`}<input type="checkbox" class="switch" data-on aria-label="${esc(l.name)} takes part" ${l.on ? "checked" : ""}></div>
      ${open ? `<div class="edit">${range("strength", "Brightness", 0, 100, 1, Math.round(l.strength * 100), `${Math.round(l.strength * 100)} %`)}
        ${range("lumens", "Full light", 50, strip ? 3000 : 1000, 10, l.lumens, `${Math.round(l.lumens)} lm`)}
        ${spot ? range("beam", "Beam", 15, 120, 1, l.beam, `${l.beam}°`) + range("tiltx", "Tilt, window", -45, 45, 1, tilt[0], `${tilt[0]}°`) + range("tiltz", "Tilt, side", -45, 45, 1, tilt[1], `${tilt[1]}°`) : ""}
        ${spot ? `<label>Place, m</label><div class="places">${number("at.0", l.at[0], "Along the room")}${number("at.1", l.at[1], "Height")}${number("at.2", l.at[2], "Across the room")}</div>` : ""}
        ${strip ? `<label>From, m</label><div class="places">${[0, 1, 2].map((i) => number(`from.${i}`, l.from[i], ["Along the room", "Height", "Across the room"][i])).join("")}</div><label>To, m</label><div class="places">${[0, 1, 2].map((i) => number(`to.${i}`, l.to[i], ["Along the room", "Height", "Across the room"][i])).join("")}</div>` : ""}
        <label for="link-${esc(l.id)}">Connection</label><select id="link-${esc(l.id)}" data-link>${Object.entries(LINKS).map(([k, v]) => `<option value="${k}" ${k === l.link ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select>
        ${this._live ? `<label for="entity-${esc(l.id)}">Lamp</label><select id="entity-${esc(l.id)}" data-entity><option value="">Not in Home Assistant yet</option>${this._entities(l)}</select>` : ""}</div>` : ""}</div>`;
  }
  /** The line under a light's name: what it is, or live, what it does. */
  _about(l, states) {
    if (!states || l.kind === "curtain") return l.note || LINKS[l.link]?.name || "";
    if (!l.entity) return "Not in Home Assistant yet: plays the idea";
    const state = states[l.entity];
    if (!state) return `Home Assistant has no ${l.entity}`;
    if (state.state !== "on") return state.state === "off" ? "Off" : "Home Assistant cannot reach this light";
    return state.attributes?.brightness == null ? "On" : `On, ${Math.max(1, Math.round((state.attributes.brightness / 255) * 100))} %`;
  }
  _entities(l) {
    const all = Object.values(this._live.states() || {}).filter((s) => s.entity_id?.startsWith("light.")).map((s) => [s.entity_id, s.attributes?.friendly_name || s.entity_id]);
    if (l.entity && !all.some(([id]) => id === l.entity)) all.push([l.entity, `${l.entity} (missing)`]);
    return all.sort((a, b) => a[1].localeCompare(b[1])).map(([id, name]) => `<option value="${esc(id)}" ${id === l.entity ? "selected" : ""}>${esc(name)}</option>`).join("");
  }
  _wire() {
    const all = (sel) => [...this.shadowRoot.querySelectorAll(sel)];
    for (const b of all("[data-mode]")) b.onclick = () => this._setMode(b.dataset.mode);
    for (const b of all("[data-idea]"))
      b.onclick = () => {
        this.idea = b.dataset.idea;
        this._anew();
        for (const o of all("[data-idea]")) o.setAttribute("aria-checked", o === b);
      };
    for (const box of all("[data-light]")) {
      const light = this.data.lights.find((l) => l.id === box.dataset.light);
      box.querySelector("[data-on]").onchange = (e) => {
        light.on = e.target.checked;
        this._keep(light, { on: light.on });
        const note = this.$("#sockets");
        if (note) {
          const used = this.data.lights.filter((l) => l.group === this.data.sockets.group && l.on).length;
          note.textContent = this._socketText(used);
          note.classList.toggle("warn", used > this.data.sockets.bulbs);
        }
      };
      const more = box.querySelector(".more");
      if (more) more.onclick = () => this._openLight(this.openLight === light.id ? null : light.id);
      for (const input of box.querySelectorAll("[data-set]")) {
        const set = (done) => this._change(light, input.dataset.set, Number(input.value), input.nextElementSibling, done);
        input.oninput = () => set(false);
        input.onchange = () => set(true);
      }
      for (const input of box.querySelectorAll("[data-place]"))
        input.onchange = () => {
          const [key, i] = input.dataset.place.split("."), before = light[key][i];
          if (!Number.isFinite(input.valueAsNumber)) return void (input.value = before.toFixed(2));
          light[key][i] = input.valueAsNumber;
          if (light.kind === "strip" && length(sub(light.to, light.from)) < 0.05) return void ((light[key][i] = before), (input.value = before.toFixed(2)));
          this._keep(light, { [key]: light[key] });
          this._moved(light);
        };
      const link = box.querySelector("[data-link]");
      if (link)
        link.onchange = () => {
          light.link = link.value;
          delete this.followers[light.id];
          this._keep(light, { link: light.link });
        };
      const entity = box.querySelector("[data-entity]");
      if (entity) entity.onchange = () => this._keep(light, { entity: (light.entity = entity.value || null) });
    }
    this.$("#exposure").oninput = (e) => {
      this.view3d.exposure = Number(e.target.value);
      this.$("#exposureout").textContent = this._ev();
    };
    this.$("#adapt").onchange = (e) => (this.view3d.adapt = e.target.checked);
    this.$("#map").onchange = (e) => {
      this.map = e.target.checked;
      this.plan = null;
      this._makePlan();
    };
    this.$("#names").onchange = (e) => {
      this.names = e.target.checked;
      this._labels();
    };
    if (this.$("#house")) this.$("#house").onchange = (e) => {
      this.house = e.target.checked;
      this.houseChosen = true;
    };
    if (!this.guest) {
      this.$("#open").onclick = () => this.$("#files").click();
      this.$("#files").onchange = (e) => this._files([...e.target.files]);
      this.$("#save").onclick = () => this._saveFile();
    }
    const stage = this.$(".stage");
    stage.ondragover = (e) => e.preventDefault();
    stage.ondrop = (e) => {
      e.preventDefault();
      if (!this.guest) this._files([...e.dataTransfer.files]);
    };
  }
  _openLight(id) {
    this.openLight = id;
    const top = this.$(".side").scrollTop;
    this._render();
    this.$(".side").scrollTop = top;
    if (id) this.shadowRoot.querySelector(`[data-light="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
  }
  /** In a paused song the time stands still, and the lamps with it. After a change they have to begin anew, or it would not be seen. */
  _anew() {
    if (this.mode !== "live" && !this.running) this.followers = {};
  }
  /** A slider of a light. Its light on the walls is worked out again only when the slider is let go. */
  _change(light, key, value, output, done) {
    if (key === "strength") {
      light.strength = value / 100;
      this._anew();
      output.textContent = `${value} %`;
      if (done) this._keep(light, { strength: light.strength });
      return;
    }
    if (key === "tiltx" || key === "tiltz") {
      const x = key === "tiltx" ? Math.sin((value * Math.PI) / 180) : light.aim[0], z = key === "tiltz" ? Math.sin((value * Math.PI) / 180) : light.aim[2];
      light.aim = normalize([x, -Math.sqrt(Math.max(0.05, 1 - x * x - z * z)), z]);
      output.textContent = `${value}°`;
      if (done) this._keep(light, { aim: light.aim.map((v) => +v.toFixed(4)) });
    } else {
      light[key] = value;
      output.textContent = key === "beam" ? `${value}°` : `${value} lm`;
      if (done) this._keep(light, { [key]: value });
    }
    if (done) this._moved(light);
  }
  _moved(light) {
    if (light.kind === "strip") light.w = Math.max(2, Math.min(400, Math.round(length(sub(light.to, light.from)) * (this.raw.lights.find((l) => l.id === light.id).parts || 14))));
    this.view3d.pixels[light.id] = new Float32Array(light.w * light.h * 3);
    this.view3d.partsChanged(light);
    this.places = placesOf(this.data.lights);
    delete this.followers[light.id];
    this._labels();
  }
  _keep(light, changes) {
    Object.assign(this.raw.lights.find((l) => l.id === light.id), changes);
    this.dispatchEvent(new CustomEvent("room-changed", { detail: structuredClone(this.raw) }));
  }
  _saveFile() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(this.raw, null, 1)], { type: "application/json" }));
    a.download = `${this.raw.name || "room"}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  async _files(files) {
    const error = this.$("#fileerror");
    error.textContent = "";
    try {
      const room = files.find((f) => /\.json$/i.test(f.name)), pictures = files.find((f) => /\.csch$/i.test(f.name)), sound = files.find((f) => f.type.startsWith("audio/") || /\.(flac|mp3|m4a|wav|ogg)$/i.test(f.name));
      if (!room && !pictures && !sound) throw new Error("None of these files is a room, a choreography or a recording.");
      if (room) {
        const raw = JSON.parse(await room.text());
        readRoom(raw); // says what is wrong before the old room goes
        for (const name of Object.keys(raw.images || {})) raw.images[name] = await smaller(raw.images[name]);
        this.room = raw;
        this.dispatchEvent(new CustomEvent("room-changed", { detail: structuredClone(raw) }));
      }
      if (pictures) this._use(await readChoreography(await pictures.arrayBuffer()), sound ? URL.createObjectURL(sound) : null);
      else if (sound) {
        if (!this.song) throw new Error("Open the choreography for this recording too.");
        this._use(this.song, URL.createObjectURL(sound));
      }
    } catch (e) {
      const said = e instanceof SyntaxError ? "This room file is not valid JSON." : e.message;
      (this.$("#fileerror") || error).textContent = said;
    }
  }

  // ------------------------------------------------------------ songs
  _songList() {
    if (this.mode === "live") return;
    this._transport();
    if (!this.song || (this.song.demo && this._songs.length && !this.touched)) this._choose(this._songs[0]?.id || "demo");
  }
  _transport() {
    const bar = this.$(".bar");
    if (!bar) return;
    bar.hidden = this.mode === "live";
    const known = this._songs.length ? [...this._songs] : [{ id: "demo", title: "Test loop", artist: "" }];
    if (this.song && !known.some((s) => s.id === this.songId)) known.unshift({ id: this.songId || "file", title: this.song.title, artist: this.song.artist });
    bar.innerHTML = `<button id="play" aria-label="Play">${icon("play")}</button><span class="beat" title="Beat"></span><span class="song"><select id="song" aria-label="Song">${known.map((s) => `<option value="${esc(s.id)}" ${s.id === this.songId ? "selected" : ""}>${esc([s.artist, s.title].filter(Boolean).join(" – "))}</option>`).join("")}</select></span>
      <input type="range" id="seek" min="0" max="1000" value="0" aria-label="Position in the song"><output id="time">0:00</output><span class="silent" role="img" aria-label="No sound" title="There is no recording of this song here, so it plays without sound.${this.guest ? "" : " You can open one under Files."}" ${this.silent ? "" : "hidden"}>${icon("silent")}</span><button id="full"></button>`;
    this.$("#play").onclick = () => this.toggle();
    this.$("#song").onchange = (e) => {
      this.touched = true;
      this._choose(e.target.value, true);
    };
    this.$("#seek").oninput = (e) => this.seek((Number(e.target.value) / 1000) * (this.song?.duration || 0));
    this.$("#full").onclick = () => this._full(!this._isFull());
    this._fullIcon();
    this._playIcon();
  }
  // ------------------------------------------------------------ full screen
  _isFull() {
    return this.hasAttribute("filled") || !!document.fullscreenElement;
  }
  _full(on) {
    if (document.fullscreenEnabled) {
      if (on) this.requestFullscreen().catch((e) => console.warn("The room preview could not fill the screen:", e));
      else document.exitFullscreen();
      return; // the event "fullscreenchange" follows
    }
    this.toggleAttribute("filled", on);
    document.documentElement.style.overflow = on ? "hidden" : ""; // the page behind would move with every drag
    this._fullIcon();
  }
  _fullIcon() {
    const b = this.$("#full"), on = this._isFull(), name = on ? "Exit full screen" : "Full screen";
    if (!b) return;
    b.innerHTML = icon(on ? "small" : "full");
    b.title = name;
    b.setAttribute("aria-label", name);
  }
  /** On the full screen, the buttons go away while the song plays and nobody touches anything. */
  _rest(now) {
    this.toggleAttribute("idle", this._isFull() && this.running && !this.held?.size && now - (this.usedAt || 0) > 4000);
  }
  async _choose(id, play = false) {
    const wanted = (this.wanted = {}), entry = this._songs.find((s) => s.id === id);
    this.songId = id;
    const say = (text) => {
      this.waits = text;
      this._hint();
    };
    const slow = setTimeout(say, 400, "Loading the song…");
    try {
      const { song, audio } = entry ? await entry.load() : { song: demoSong(), audio: await demoSound() };
      if (wanted !== this.wanted) return; // another song was chosen meanwhile
      this._use(song, audio, id, play);
    } catch (e) {
      const said = this.$("#fileerror");
      if (said) said.textContent = `Could not open the song: ${e.message}`;
      console.error(e);
    } finally {
      clearTimeout(slow);
      if (wanted === this.wanted) say(null);
    }
  }
  _use(song, audio, id = "file", play = false) {
    this.song = song;
    this.songId = id;
    this.followers = {};
    this.at = 0;
    this.audio.pause();
    if (audio) this.audio.src = audio;
    this.silent = !audio;
    this.running = false;
    this._house(true);
    this._transport();
    if (play) this.toggle();
  }
  /** The normal lights go out when the song starts, unless the user has decided about them. */
  _house(on) {
    if (this.houseChosen) return;
    this.house = on;
    if (this.$("#house")) this.$("#house").checked = on;
  }
  /** Stop the song, for a page that is left. */
  pause() {
    if (this.running) this.toggle();
  }
  /** Change what the room file says about a light, from outside. */
  changeLight(id, changes) {
    this._keep({ id }, changes);
    if (this.mode === "live") this._goLive();
  }
  toggle() {
    if (!this.song) return;
    this.running = !this.running;
    this._house(!this.running && !this.at);
    if (!this.silent) {
      if (this.running) this.audio.play().catch((e) => ((this.running = false), this._playIcon(), this._house(!this.at), console.warn("The room preview could not play the sound:", e)));
      else this.audio.pause();
    }
    this._playIcon();
  }
  seek(t) {
    this.at = Math.max(0, Math.min(this.song?.duration || 0, t));
    if (!this.silent) this.audio.currentTime = this.at;
    this.followers = {};
    this._house(false);
  }
  _playIcon() {
    const b = this.$("#play");
    if (!b) return;
    b.innerHTML = icon(this.running ? "pause" : "play");
    b.setAttribute("aria-label", this.running ? "Pause" : "Play");
  }

  // ------------------------------------------------------------ live
  _setMode(mode) {
    this.mode = mode;
    this._unlive?.();
    this._unlive = null;
    this.followers = {};
    if (mode === "live") {
      if (this.running) this.toggle();
      this._goLive();
    } else if (!this.song) this._choose(this._songs[0]?.id || "demo");
    this._render();
  }
  _goLive() {
    this._house(false);
    this._unlive?.();
    this.recent = [];
    this.now = null;
    this.liveSong = null;
    this.liveNote = "Asking the curtain what it is showing…";
    this._unlive = this._live?.curtain(({ picture, note }) => {
      this.now = picture;
      this.liveNote = note;
      this._say();
    });
    this._say();
  }
  _say() {
    const note = this.$("#livenote");
    if (note) note.textContent = this.mode === "live" ? this.liveNote || "This curtain shows the same as the real one." : "";
  }
  /** The last seconds of the curtain as a song without beats, for lights that are not connected yet. */
  _liveSong(now) {
    if (this.now && (!this.recent.length || now - this.recent.at(-1).at >= 1000 / FPS)) this.recent.push({ at: now, picture: this.now });
    while (this.recent.length > 8 * FPS) this.recent.shift();
    if (this.recent.length && (!this.liveSong || now - this.liveSong.at > 500)) {
      const pictures = new Uint8Array(this.recent.length * 1200);
      this.recent.forEach((r, i) => pictures.set(r.picture.map((v) => Math.round(v * 255)), i * 1200));
      this.liveSong = { at: now, song: makeSong({ duration: this.recent.length / FPS, pictures }) };
    }
    return this.liveSong?.song || null;
  }

  // ------------------------------------------------------------ a frame
  _tick(now) {
    const seconds = Math.min(0.25, (now - this.last) / 1000);
    this.last = now;
    if (!this.view3d || !this.$(".stage").clientWidth) return; // in a tab that is not open
    this._pace(seconds);
    this._walk(seconds);
    if (this.mode === "live") this._showLive(now);
    else if (this.song) this._showSong(seconds);
    this.houseLevel += Math.max(-seconds / 0.8, Math.min(seconds / 0.8, (this.house ? 1 : 0) - this.houseLevel));
    // Until the song starts, the lamps of the show that are on are normal lamps too.
    const waits = this.house && !this.running && !this.at && this.mode !== "live";
    this.waitLevel += Math.max(-seconds / 0.8, Math.min(seconds / 0.8, (waits ? 1 : 0) - this.waitLevel));
    for (const l of this.data.lights) if (!l.show) this._shine(l, mul(l.white || [1, 1, 1], this.houseLevel));
    else if (l.kind === "spot" && l.on && this.waitLevel > 0.1) this._shine(l, mul(l.white || [1, 1, 1], this.waitLevel));
    this.view3d.resting = this.waitLevel > 0.1;
    this.view3d.draw(this.camera, seconds);
    this._placeLabels();
    this._rest(now);
    if ((this.dots = (this.dots || 0) + 1) % 6 === 0) this._dots();
  }
  /** Fewer pixels when the device cannot keep up. When that does not help, something else is slow (a page in the background), and the pixels come back. */
  _pace(seconds) {
    this.slow = (this.slow ?? 0.016) * 0.97 + seconds * 0.03;
    if (this.view3d.baking || this.last < (this.paceAgain || 0)) return;
    const tried = this.tried;
    this.tried = null;
    if (tried && this.slow > tried.slow * 0.9) {
      this.scale = tried.scale;
      this.paceAgain = this.last + 60000;
    } else if (this.slow > 0.034 && this.scale > 0.6) {
      this.tried = { scale: this.scale, slow: this.slow };
      this.scale *= 0.8;
      this.paceAgain = this.last + 3000;
    } else return;
    this._resize();
  }
  _showSong(seconds) {
    if (this.running) {
      this.at += seconds;
      if (!this.silent) {
        const off = this.audio.currentTime - this.at; // the player reports its place in steps
        this.at = Math.abs(off) > 0.12 ? this.audio.currentTime : this.at + off * 0.08;
        if (this.audio.ended) this.running = false;
      } else if (this.at >= this.song.duration) this.running = false;
      if (!this.running) this._playIcon();
    }
    const beat = beatAt(this.song, this.at), curtain = this.data.lights.find((l) => l.kind === "curtain");
    if (curtain) this._put(curtain, curtain.on ? pictureAt(this.song, this.at) : new Float32Array(1200));
    this._idea(this.song, this.at, beat);
    const seek = this.$("#seek"), dot = this.$(".beat");
    if (seek && this.shadowRoot.activeElement !== seek) seek.value = Math.round((this.at / this.song.duration) * 1000);
    const time = `${clock(this.at)} / ${clock(this.song.duration)}`;
    if (this.$("#time").textContent !== time) this.$("#time").textContent = time;
    dot.style.opacity = beat ? 0.15 + 0.85 * Math.exp(-beat.since / 0.12) * (beat.first ? 1 : 0.55) : 0.15;
  }
  _showLive(now) {
    const curtain = this.data.lights.find((l) => l.kind === "curtain"), states = this._live.states() || {}, song = this._liveSong(now);
    if (curtain && this.now) this._put(curtain, this.now);
    for (const place of this.places) {
      const l = place.light, state = l.entity && states[l.entity];
      if (state) this._shine(l, stateColour(state));
      else if (song && l.on) this._put(l, (this.followers[l.id] ||= new Follower(l.link)).follow(scaled(ideaAt(this.idea, song, Math.max(0, song.duration - 0.25), place), l.strength), now / 1000));
      else this._shine(l, [0, 0, 0]);
    }
  }
  _idea(song, t, beat) {
    for (const place of this.places) {
      const l = place.light;
      if (!l.on) {
        this._shine(l, [0, 0, 0]);
        continue;
      }
      const wanted = scaled(ideaAt(this.idea, song, t, place), l.strength);
      this._put(l, (this.followers[l.id] ||= new Follower(l.link)).follow(wanted, t, beat?.index ?? null));
    }
  }
  _put(light, pixels) {
    this.view3d.setPixels(light.id, pixels);
  }
  _shine(light, colour) {
    const key = colour.join(), was = (this.plain ||= {});
    if (was[light.id] === key && this.view3d.pixels[light.id]?.plain) return;
    was[light.id] = key;
    const p = new Float32Array(light.w * light.h * 3);
    for (let i = 0; i < p.length; i++) p[i] = colour[i % 3];
    p.plain = true;
    this._put(light, p);
  }
  _dots() {
    const states = this.mode === "live" ? this._live.states() || {} : null;
    for (const box of this.shadowRoot.querySelectorAll("[data-light]")) {
      const about = box.querySelector(".about"), text = this._about(this.data.lights.find((l) => l.id === box.dataset.light), states);
      if (about.textContent !== text) about.textContent = text;
      const p = this.view3d.pixels[box.dataset.light], sum = [0, 0, 0];
      if (!p) continue;
      let lit = 0;
      for (let i = 0; i < p.length; i += 3) {
        if (p[i] + p[i + 1] + p[i + 2] > 0.02) lit++;
        for (let c = 0; c < 3; c++) sum[c] += p[i + c];
      }
      const top = Math.max(...sum, 1e-6), level = Math.min(1, (top / Math.max(1, lit) / (this.data.lights.find((l) => l.id === box.dataset.light).strength || 1)) * 1.4) ** 0.5;
      box.querySelector(".dot").style.background = `rgb(${sum.map((v) => Math.round(255 * (v / top) ** 0.45 * level)).join()})`;
    }
  }

  // ------------------------------------------------------------ names on the picture
  _labels() {
    const box = this.$(".names");
    if (!box) return;
    box.innerHTML = this.names ? this.data.lights.filter((l) => l.show && l.kind !== "curtain").map((l) => `<button data-name="${esc(l.id)}">${esc(l.name.split(" · ")[0])}</button>`).join("") : "";
    for (const b of box.children) b.onclick = () => this._openLight(b.dataset.name);
  }
  _placeLabels() {
    if (!this.names) return;
    const high = this.$(".stage").clientHeight, top = (this.$(".top").offsetHeight + 30) / high, below = (this.$(".low").offsetHeight + 26) / high; // not under the buttons
    for (const b of this.$(".names").children) {
      const l = this.data.lights.find((o) => o.id === b.dataset.name), at = this.view3d.project(pixelAt(l, (l.w - 1) / 2, (l.h - 1) / 2));
      const seen = at && at[0] > 0 && at[0] < 1 && at[1] > top && at[1] < 1 - below;
      b.hidden = !seen;
      if (seen) (b.style.left = `${at[0] * 100}%`), (b.style.top = `${at[1] * 100}%`);
    }
  }

  // ------------------------------------------------------------ the camera
  /** Go to a view. The camera glides there, so that one sees where it is. `now`: without the way. */
  _setView(v, now = false) {
    this.viewId = v.id;
    const camera = { eye: v.eye.slice(), look: v.look.slice(), fov: v.fov, up: v.up, outside: v.outside };
    if (now || !this.camera) this.camera = camera;
    else this._glide(camera);
    this._showView();
  }
  _showView() {
    for (const b of this.shadowRoot.querySelectorAll("[data-view]")) b.setAttribute("aria-pressed", b.dataset.view === this.viewId);
  }
  _glide(camera) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) this.camera = camera;
    else this.way = { from: this.camera, to: camera, done: 0, seconds: Math.max(0.45, Math.min(1.1, 0.35 + 0.16 * length(sub(camera.eye, this.camera.eye)))) };
  }
  /** Whoever moves by themselves leaves the view, and the hint has done its work. */
  _walked() {
    this.way = null;
    if (this.viewId) {
      this.viewId = null;
      this._showView();
    }
    if (!this.knowsHow) {
      this.knowsHow = true;
      this._hint();
    }
  }
  /** Walk to a place on the floor, at the height that the user chose. The head keeps its direction and rises to look straight on. */
  _goTo(place) {
    if (!place) return;
    this._walked();
    const { yaw, pitch } = lookOf(this.camera), own = [place[0], this.high ?? EYES, place[1]], eye = fits(this.data, own) ? own : [place[0], EYES, place[1]];
    this._glide({ eye, look: add(eye, mul(wayOf(yaw, Math.max(-0.2, Math.min(0.2, pitch))), 2)), fov: this.camera.outside ? 66 : this.camera.fov, up: [0, 1, 0], outside: false });
  }
  /** Inside, a drag turns the head; from outside it turns the room. */
  _turn(dx, dy) {
    const c = this.camera, from = c.outside ? sub(c.eye, c.look) : sub(c.look, c.eye), far = length(from);
    let yaw = Math.atan2(from[0], from[2]), pitch = Math.asin(Math.max(-1, Math.min(1, from[1] / far)));
    const k = ((c.outside ? 180 : c.fov) * Math.PI) / 180 / this.$(".stage").clientHeight;
    yaw += (c.outside ? -1 : 1) * dx * k;
    pitch = Math.max(c.outside ? 0.05 : -1.45, Math.min(1.45, pitch + dy * k));
    const to = mul(wayOf(yaw, pitch), far);
    if (c.outside) c.eye = add(c.look, to);
    else c.look = add(c.eye, to);
  }
  /** Walk along the floor, wherever the head looks: metres ahead, to the right and up. From outside, `ahead` comes nearer. */
  _move(ahead, aside = 0, up = 0) {
    const c = this.camera;
    if (c.outside) {
      if (up) this._turn(0, up * 260);
      const to = normalize(sub(c.look, c.eye));
      c.eye = sub(c.look, mul(to, Math.max(2, Math.min(14, length(sub(c.eye, c.look)) - 2 * ahead))));
      return;
    }
    const eye = stepTo(this.data, c.eye, stepOf(c, ahead, aside, up));
    c.look = add(c.look, sub(eye, c.eye));
    c.eye = eye;
    if (up) this.high = eye[1];
  }
  _zoom(by) {
    if (this.camera.outside) this._move(-by * 0.6);
    else this.camera.fov = Math.max(26, Math.min(95, this.camera.fov * Math.exp(by * 0.6)));
  }
  _pointer() {
    const canvas = this.$("canvas"), fingers = new Map(), wheel = new Fingers(/Mac|iP/.test(navigator.platform));
    let pinch = 0, press = null;
    const place = (e) => {
      const r = canvas.getBoundingClientRect();
      return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, r.width / r.height];
    };
    this.push = { walk: 0, turn: 0 };
    canvas.onpointerdown = (e) => {
      canvas.setPointerCapture(e.pointerId);
      fingers.set(e.pointerId, [e.clientX, e.clientY]);
      press = fingers.size === 1 && e.button === 0 && !this.woke ? { x: e.clientX, y: e.clientY, at: e.timeStamp } : null;
      pinch = 0;
      this._mark(null);
    };
    canvas.onpointermove = (e) => {
      const was = fingers.get(e.pointerId);
      if (!was) {
        if (e.pointerType === "mouse") this.pointsAt = place(e);
        return;
      }
      if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) < 6) return; // still a click
      if (press) this._walked();
      press = null;
      fingers.set(e.pointerId, [e.clientX, e.clientY]);
      if (fingers.size === 1) this._turn(e.clientX - was[0], e.clientY - was[1]);
      else {
        const [a, b] = [...fingers.values()], apart = Math.hypot(a[0] - b[0], a[1] - b[1]);
        if (pinch) this._zoom((pinch - apart) * 0.008);
        pinch = apart;
      }
    };
    canvas.onpointerup = canvas.onpointercancel = (e) => {
      fingers.delete(e.pointerId);
      pinch = 0;
      if (press && e.type === "pointerup" && e.timeStamp - press.at < 600) this._goTo(clickTo(this.data, this.camera, ...place(e)));
      press = null;
    };
    canvas.onpointerleave = () => this._mark((this.pointsAt = null));
    canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      const { walk = 0, turn = 0, zoom = 0 } = wheel.read(e);
      if (walk || turn || zoom) this._walked();
      this.push.walk += walk;
      this.push.turn += turn;
      if (zoom) this._zoom(Math.max(-0.2, Math.min(0.2, zoom * 0.015)));
    }, { passive: false });
    this.keys = new Set();
    canvas.onkeydown = (e) => {
      if (e.key === " ") {
        e.preventDefault();
        if (this.mode !== "live") this.toggle();
      } else if (/^(Arrow(Up|Down|Left|Right)|[wasdqe])$/i.test(e.key) && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        this._walked();
        this.keys.add(e.key.length === 1 ? e.key.toLowerCase() : e.key);
      }
    };
    canvas.onkeyup = (e) => this.keys.delete(e.key.length === 1 ? e.key.toLowerCase() : e.key);
    canvas.onblur = () => this.keys.clear();
    // The buttons walk as long as they are held. The keyboard and a screen reader press them without holding: one step.
    // Pressing one takes the focus from the picture, which forgets its keys, so the buttons have a list of their own.
    this.held = new Set();
    for (const b of this.shadowRoot.querySelectorAll("[data-walk]")) {
      const key = b.dataset.walk;
      b.onpointerdown = (e) => {
        b.setPointerCapture(e.pointerId);
        this._walked();
        this.held.add(key);
      };
      b.onpointerup = b.onpointercancel = b.onlostpointercapture = () => this.held.delete(key);
      b.oncontextmenu = (e) => e.preventDefault(); // a long press on a phone
      b.onclick = (e) => {
        if (e.detail) return;
        this._walked();
        if (key === "e" || key === "q") this._move(0, 0, key === "e" ? 0.2 : -0.2);
        else if (key === "ArrowUp" || key === "ArrowDown") this.push.walk += key === "ArrowUp" ? 0.4 : -0.4;
        else this.push.turn += key === "ArrowRight" ? 90 : -90;
      };
    }
  }
  _walk(seconds) {
    if (this.way) {
      this.way.done = Math.min(1, this.way.done + seconds / this.way.seconds);
      this.camera = this.way.done < 1 ? between(this.way.from, this.way.to, this.way.done) : this.way.to;
      if (this.way.done === 1) this.way = null;
    }
    // What the fingers asked for comes over a few frames, so that the picture glides instead of jumping.
    const share = 1 - Math.exp(-seconds * 14), { push } = this;
    if (push && Math.abs(push.walk) + Math.abs(push.turn) > 1e-3) {
      this._move(push.walk * share);
      this._turn(-push.turn * share, 0);
      push.walk *= 1 - share;
      push.turn *= 1 - share;
    }
    if (this.keys?.size || this.held?.size) {
      const on = (...k) => (k.some((key) => this.keys.has(key) || this.held.has(key)) ? 1 : 0), step = 1.5 * seconds;
      this._move((on("w", "ArrowUp") - on("s", "ArrowDown")) * step, (on("d") - on("a")) * step, (on("e") - on("q")) * step * 0.6);
      const turn = on("ArrowLeft") - on("ArrowRight");
      if (turn) this._turn(turn * seconds * 420, 0);
    }
    if (this.pointsAt) {
      const said = [...this.pointsAt, ...this.camera.eye, ...this.camera.look].join();
      if (said !== this.pointed) {
        this.pointed = said;
        this._mark(this.way ? null : clickTo(this.data, this.camera, ...this.pointsAt));
      }
    }
    this._drawPlan();
  }
  /** The ring on the floor where a click would lead. */
  _mark(place) {
    const line = this.$(".mark path");
    if (!line) return;
    if (!place) this.pointed = null;
    const ring = place && Array.from({ length: 28 }, (_, k) => this.view3d.project([place[0] + 0.2 * Math.cos((k * Math.PI) / 14), 0.02, place[1] + 0.2 * Math.sin((k * Math.PI) / 14)]));
    line.setAttribute("d", ring && ring.every(Boolean) ? `M${ring.map((p) => `${(p[0] * 1000).toFixed(1)} ${(p[1] * 1000).toFixed(1)}`).join("L")}Z` : "");
  }
  /** What to do, until somebody has done it. The place is that of "Calculating the light", which goes first. */
  _hint() {
    const busy = this.$(".busy");
    if (!busy || this.baking) return;
    busy.hidden = !!this.knowsHow && !this.waits;
    busy.textContent = this.waits || (matchMedia("(pointer: coarse)").matches ? "Tap where you want to stand. Drag to look around." : "Click where you want to stand. Drag to look around.");
  }

  // ------------------------------------------------------------ the plan in the corner
  _makePlan() {
    const canvas = this.$(".plan"), width = this.$(".stage").clientWidth < 560 ? 112 : 172, sharp = Math.min(3, devicePixelRatio || 1);
    canvas.hidden = !this.map;
    if (!this.map || this.plan?.width === width) return;
    this.plan = planOf(this.data, width);
    canvas.width = Math.round(width * sharp);
    canvas.height = Math.round(this.plan.height * sharp);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${this.plan.height}px`;
    canvas.onclick = (e) => {
      const r = canvas.getBoundingClientRect(), [x, z] = this.plan.back(e.clientX - r.left, e.clientY - r.top);
      this._goTo(standNear(this.data, [x, 0, z]));
    };
    this.planShows = null;
  }
  _drawPlan() {
    if (!this.map || !this.plan) return;
    const { eye, outside, fov } = this.camera, { yaw } = lookOf(this.camera), lights = this.data.lights.filter((l) => l.show && l.on);
    const shows = [...eye, yaw, fov, outside, ...lights.map((l) => l.id), ...lights.flatMap((l) => l.at || l.from)].join();
    if (shows === this.planShows) return;
    this.planShows = shows;
    const canvas = this.$(".plan"), g = canvas.getContext("2d"), { at, k, floors, things } = this.plan;
    g.setTransform(canvas.width / this.plan.width, 0, 0, canvas.width / this.plan.width, 0, 0);
    g.clearRect(0, 0, this.plan.width, this.plan.height);
    g.fillStyle = "#4a4c53";
    for (const [x, y, w, h] of floors) g.fillRect(x, y, w, h);
    for (const { corners, high } of things) {
      g.fillStyle = `hsl(220 6% ${Math.round(42 + 20 * Math.min(1, high))}%)`;
      g.beginPath();
      corners.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.fill();
    }
    g.strokeStyle = g.fillStyle = "#ffd58a";
    g.lineWidth = 2;
    g.lineCap = "round";
    for (const l of lights) {
      const [from, to] = l.kind === "strip" ? [l.from, l.to] : l.right ? [l.at, add(l.at, l.right)] : [l.at, null];
      g.beginPath();
      if (to) (g.moveTo(...at(from[0], from[2])), g.lineTo(...at(to[0], to[2])), g.stroke());
      else (g.arc(...at(from[0], from[2]), 2.2, 0, 7), g.fill());
    }
    if (outside) return;
    const [x, y] = at(eye[0], eye[2]), half = Math.min(1.2, Math.atan(Math.tan((fov * Math.PI) / 360) * Math.max(1, this.$(".stage").clientWidth / this.$(".stage").clientHeight))), ahead = Math.PI / 2 - yaw;
    g.fillStyle = "rgba(77,182,255,.35)";
    g.beginPath();
    g.moveTo(x, y);
    g.arc(x, y, 1.1 * k, ahead - half, ahead + half);
    g.fill();
    g.fillStyle = "#4db6ff";
    g.strokeStyle = "#fff";
    g.lineWidth = 1.5;
    g.beginPath();
    g.arc(x, y, 4.2, 0, 7);
    g.fill();
    g.stroke();
  }
}

const scaled = (pixels, k) => pixels.map((v) => v * k);

/** The colour of a Home Assistant light in linear light, 0 to 1 of what the lamp can give. */
export function stateColour(state) {
  if (state.state !== "on") return [0, 0, 0];
  const a = state.attributes || {}, level = a.brightness == null ? 1 : (a.brightness / 255) ** 1.8; // lamps dim by what the eye sees
  let rgb = Array.isArray(a.rgb_color) ? a.rgb_color : null;
  if (!rgb && a.color_temp_kelvin) {
    const t = a.color_temp_kelvin / 100, c = (v) => Math.max(0, Math.min(255, v));
    rgb = [t <= 66 ? 255 : c(329.7 * (t - 60) ** -0.1332), c(t <= 66 ? 99.47 * Math.log(t) - 161.12 : 288.12 * (t - 60) ** -0.0755), t >= 66 ? 255 : t <= 19 ? 0 : c(138.52 * Math.log(t - 10) - 305.04)];
  }
  const c = (rgb || [255, 217, 160]).map((v) => linear(v / 255) * level);
  return c;
}

/** The sound of the test loop: a drum on each beat, a bass and a soft chord, quieter in the quiet parts. */
async function demoSound() {
  if (demoSound.made) return demoSound.made;
  const rate = 32000, seconds = 64, ctx = new OfflineAudioContext(1, rate * seconds, rate);
  const tone = (at, from, to, long, loud, type = "sine") => {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = type;
    o.frequency.setValueAtTime(from, at);
    o.frequency.exponentialRampToValueAtTime(to, at + long);
    g.gain.setValueAtTime(0.0001, at);
    g.gain.exponentialRampToValueAtTime(loud, at + 0.006);
    g.gain.exponentialRampToValueAtTime(0.0001, at + long);
    o.connect(g).connect(ctx.destination);
    o.start(at);
    o.stop(at + long + 0.02);
  };
  const chords = [[220, 261.6, 329.6], [174.6, 220, 261.6], [196, 246.9, 293.7], [164.8, 196, 246.9]];
  for (let b = 0; b < 128; b++) {
    const at = b * 0.5, loud = Math.floor(at / 16) % 2, chord = chords[Math.floor(b / 4) % 4];
    if (loud || b % 4 === 0) tone(at, 140, 45, 0.22, loud ? 0.7 : 0.35);
    if (loud) {
      tone(at + 0.25, 7000, 5000, 0.05, 0.05, "square");
      if (b % 2) tone(at, 900, 300, 0.09, 0.16, "triangle");
      tone(at, chord[0] / 4, chord[0] / 4, 0.42, 0.28, "triangle");
    }
    if (b % 4 === 0) for (const f of chord) tone(at, f, f, 1.95, 0.07, "triangle");
    if (!loud) tone(at + 0.25, chord[b % 3] * 2, chord[b % 3] * 2, 0.4, 0.05);
  }
  const samples = (await ctx.startRendering()).getChannelData(0), wav = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (at, s) => [...s].forEach((c, i) => wav.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  wav.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVEfmt ");
  [[16, 16, 4], [20, 1, 2], [22, 1, 2], [24, rate, 4], [28, rate * 2, 4], [32, 2, 2], [34, 16, 2]].forEach(([at, v, n]) => (n === 4 ? wav.setUint32(at, v, true) : wav.setUint16(at, v, true)));
  text(36, "data");
  wav.setUint32(40, samples.length * 2, true);
  samples.forEach((v, i) => wav.setInt16(44 + i * 2, Math.max(-1, Math.min(1, v)) * 32000, true));
  return (demoSound.made = URL.createObjectURL(new Blob([wav.buffer], { type: "audio/wav" })));
}

if (!customElements.get("curtain-room")) customElements.define("curtain-room", CurtainRoom);
