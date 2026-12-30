// Curtain Studio – the room in 3D with its lights (docs/adr/029): <curtain-room>, used by the panel's tab Room and by tools/room-preview.
//
// `room`: a room file (room_scene.js reads it). The event "room-changed" carries it with the lights as the user has set them.
// `songs`: [{id, title, artist, sound, rate, offset, choreographies: [{id, name, lights, load()}]}]. load() gives {song, audio}: the song as room_light.js wants
//   it and the address of its sound. `lights`: [{name, designed, load()}], the lights files made for it, the best one first; their load() gives what
//   readLights gives. `rate` and `offset`: room_songs.js. `sound`: whether there is a recording, as far as that is known. A song with one
//   choreography can have `lights` and `load` itself.
// `lighting`: the lighting mode, "calm", "normal" or "party" (docs/adr/033). It can be set at any time. The event "lighting-changed" says that the user has
//   chosen another one here.
// `live`: {curtain(fn), states()}, what really shines; without it there is only the preview.
const V = new URL(import.meta.url).search;
const load = (f) => import(new URL(`./${f}${V}`, import.meta.url).href);
const { readRoom, buildScene, pixelAt, normalize, sub, add, mul, length } = await load("room_scene.js");
const { RoomView3D } = await load("room_gl.js");
const { EYES, Fingers, between, clickTo, fits, lookOf, planOf, standNear, stepOf, stepTo, wayOf } = await load("room_walk.js");
const { LEVELS, LEVEL_NAMES, curtainShare, dimmed, runOf, settled } = await load("room_dark.js");
const { CALM, FPS, Follower, IDEAS, LINKS, MODES, PARTY, SLOW, STRENGTH, beatAt, brightest, commandAt, commandsOf, demoSong, ideaAt, ideaFile, lightsAt, makeSong, passOver, pictureAt, placesOf, readChoreography, readLights, speaksFor } = await load("room_light.js");
const { choreographiesOf, findSongs, timingOf } = await load("room_songs.js");

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const linear = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const ICONS = {
  sound: '<path d="M4 9v6h4l5 5V4L8 9zm12.500 3A4.500 4.500 0 0 0 14 8v8a4.500 4.500 0 0 0 2.500-4zM14 3.200v2.100a7 7 0 0 1 0 13.400v2.100a9 9 0 0 0 0-17.600z"/>', close: '<path d="M18.300 7.100l-1.400-1.400L12 10.600 7.100 5.700 5.700 7.100l4.900 4.900-4.900 4.900 1.400 1.400 4.900-4.900 4.900 4.900 1.400-1.400-4.900-4.900z"/>',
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
.bar .song { min-width:0; flex:0 1 230px; display:flex; gap:6px; } .bar .song:has(select) { flex-basis:320px; }
.bar #song { display:block; place-items:normal; width:auto; flex:1 1 auto; min-width:0; padding:0 10px; text-align:left; font:inherit; line-height:1.25; }
#song > * { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; } #song span { font-size:12px; opacity:.75; }
.bar #version { flex:0 1 110px; width:auto; }
.modes { flex:none; display:flex; gap:2px; padding:3px; border-radius:11px; background:rgba(255,255,255,.14); }
.bar .modes button { display:block; width:auto; flex:1 1 auto; height:32px; padding:0 12px; border-radius:8px; background:none; font:inherit; font-size:14px; }
.bar .modes button:hover { background:rgba(255,255,255,.16); } .bar .modes button[aria-pressed=true] { background:#fff; color:#111; font-weight:600; }
.songs { position:absolute; z-index:2; left:max(12px, env(safe-area-inset-left)); bottom:76px; width:min(400px, calc(100% - 24px)); max-height:calc(100% - 96px); display:flex; flex-direction:column; border-radius:12px; background:#16171b; color:#fff; box-shadow:0 8px 32px rgba(0,0,0,.5); overflow:hidden; }
.songs .row { padding:10px 10px 8px 12px; } .songs input { flex:1; min-width:0; height:38px; border:none; border-radius:10px; background:rgba(255,255,255,.12); color:inherit; padding:0 12px; font:inherit; font-size:16px; }
.songs .more { color:inherit; } .songs .more:hover { background:rgba(255,255,255,.16); }
.found { flex:1; min-height:0; overflow-y:auto; overscroll-behavior:contain; padding:0 6px; }
.found [role=option] { display:flex; align-items:center; gap:10px; min-height:44px; padding:4px 8px; border-radius:8px; cursor:pointer; }
.found [role=option].at, .found [role=option]:hover { background:rgba(255,255,255,.12); } .found [aria-selected=true] b { color:var(--accent); }
.found .grow { flex:1; min-width:0; } .found b, .found .artist { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-weight:500; } .found .artist { font-size:12.5px; font-weight:400; opacity:.7; }
.found svg { flex:none; width:18px; height:18px; display:block; } .found .none { opacity:.35; }
.tag { flex:none; border-radius:6px; padding:1px 7px; font-size:12px; background:#fff; color:#111; } .tag.made { background:rgba(255,255,255,.14); color:#fff; }
.songs p { margin:0; padding:8px 14px 10px; font-size:12.5px; opacity:.7; }
.bar input { flex:1 1 80px; min-width:60px; }
.bar output { font-variant-numeric:tabular-nums; font-size:12px; white-space:nowrap; }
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
.idea b { display:block; font-weight:600; } .idea span { color:var(--muted); font-size:13px; display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:4; overflow:hidden; }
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
.edit .hint { grid-column:1 / 4; margin:-4px 0 2px; } .edit select { grid-column:2 / 4; } .edit .places { grid-column:2 / 4; display:flex; gap:6px; } .edit .places input { width:100%; padding:0 6px; }
input[type=range] { width:100%; accent-color:var(--accent); height:24px; margin:0; }
:is(button, select, input, canvas):focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.plain { border:1px solid var(--line); border-radius:10px; background:none; color:inherit; font:inherit; height:36px; padding:0 12px; cursor:pointer; }
.plain:hover { background:var(--soft); }
.buttons { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
.warn { color:var(--warning-color, #ffb74d); } .error { padding:24px; max-width:60ch; }
[hidden] { display:none !important; }
@container (max-width: 1080px) { .bar { flex-wrap:wrap; } .bar .modes { order:1; flex:1 1 100%; } }
@container (max-width: 520px) { .bar .song { order:-1; flex:1 1 100%; } .songs { top:12px; bottom:12px; right:12px; width:auto; max-height:none; } .busy { grid-area:1 / 1 / 2 / 4; } canvas.plan { grid-area:2 / 1; } .pad { grid-area:2 / 3; } .bar { grid-area:3 / 1 / 4 / 4; } }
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
    this.mode = "preview"; // or "live"
    this._lighting = "normal";
    this._levels = structuredClone(LEVELS);
    this.shares = { calm: 0, normal: 1, party: 0 }; // of the light, while one mode passes over into another
    this._songs = [];
    this.song = null;
    this.at = 0; // seconds of the recording
    this.timing = timingOf();
    this.versions = []; // the choreographies of the song
    this.sources = []; // the lights files of the choreography
    this.source = this.file = null; // the chosen one, and what is in it
    this.wish = {}; // the names of the `version` and the `light` that the user has chosen: each song that has them begins with them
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
    this.shadowRoot.addEventListener("pointerdown", (e) => {
      if (!e.composedPath().some((o) => o.id === "song" || o.classList?.contains("songs"))) this._openSongs(false);
    });
  }
  set songs(list) {
    this.setSongs(list);
  }
  /** The same, and one of them is opened: `{id, choreography, at, play}`, with the `id` of one of its choreographies and the second to begin at. */
  setSongs(list, open = null) {
    this._songs = list || [];
    this.first = open || this.first;
    if (this.view3d) this._songList();
  }
  set room(raw) {
    this.raw = raw && structuredClone(raw);
    if (this.isConnected) this._start();
  }
  get room() {
    return this.raw;
  }
  set lighting(mode) {
    if (!MODES.some(({ id }) => id === mode)) throw new Error(`There is no lighting mode “${mode}”.`);
    if (mode === this._lighting) return;
    this._lighting = mode;
    if (this.view3d) this._showLighting();
  }
  get lighting() {
    return this._lighting;
  }
  /** The settings Brightness and Darkness of each mode (docs/adr/034), as lighting.py has them. */
  set levels(levels) {
    if (JSON.stringify(levels) === JSON.stringify(this._levels)) return;
    this._levels = structuredClone(levels);
    if (!this.view3d) return;
    this._settle();
    this._showLighting();
  }
  get levels() {
    return this._levels;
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
      <div class="top"></div><div class="low"><div class="busy" role="status" hidden></div><canvas class="plan" title="Click a place on the plan to go there" aria-hidden="true"></canvas><div class="pad">${WALKS.map(([key, name]) => `<button data-walk="${key}" aria-label="${name}" title="${name}">${icon(key)}</button>`).join("")}</div><div class="bar"></div></div>
      <div class="songs" role="dialog" aria-label="Songs" hidden><div class="row"><input id="search" type="search" role="combobox" aria-expanded="true" aria-controls="found" aria-autocomplete="list" aria-label="Find a song" placeholder="Find a song" autocomplete="off" spellcheck="false"><button class="more" id="closesongs" aria-label="Close the list">${icon("close")}</button></div><div class="found" id="found" role="listbox" aria-label="Songs"></div><p role="status"></p></div></div><div class="side"></div></div>`;
    try {
      this.data = readRoom(this.raw);
      this.view3d = new RoomView3D(this.$("canvas"), { onProgress: (p) => this._progress(p) });
      this.view3d.setScene(buildScene(this.data, matchMedia("(pointer: coarse)").matches ? 448 : 640));
    } catch (e) {
      this._broken(e);
      return;
    }
    this._images(this.view3d);
    for (const l of this.data.lights) l.strength ??= STRENGTH[l.kind];
    this._places();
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
      <section><h3 id="ideas">What the room lights do</h3><div class="edit" id="levels" style="padding-left:0"></div><div role="radiogroup" aria-labelledby="ideas" id="choices"></div><p class="muted" id="lightsnote" role="status"></p></section>
      <section><h3>Lights</h3>${sockets ? `<p class="muted ${used > sockets.bulbs ? "warn" : ""}" id="sockets">${this._socketText(used)}</p>` : ""}
        <div>${shown.map((l) => this._lightHtml(l)).join("")}</div>
        ${lights.some((l) => !l.show) ? `<div class="light"><label class="row"><span class="grow"><span class="name">Normal room lights</span><span class="muted">Kitchen, ceiling and hanging lamps, for comparison</span></span><input type="checkbox" class="switch" id="house" ${this.house ? "checked" : ""}></label></div>` : ""}</section>
      <section><h3>Picture</h3><div class="edit" style="padding-left:0"><label for="exposure">Exposure</label><input type="range" id="exposure" min="-3" max="3" step="0.1" value="${this.view3d.exposure}"><output id="exposureout">${this._ev()}</output></div>
        <label class="row" style="padding:6px 0"><span class="grow">The eye gets used to the light</span><input type="checkbox" class="switch" id="adapt" ${this.view3d.adapt ? "checked" : ""}></label>
        <label class="row" style="padding:6px 0"><span class="grow">Plan of the room</span><input type="checkbox" class="switch" id="map" ${this.map ? "checked" : ""}></label>
        <label class="row" style="padding:6px 0"><span class="grow">Light names</span><input type="checkbox" class="switch" id="names" ${this.names ? "checked" : ""}></label></section>
      <section>${this.guest ? "" : `<h3>Files</h3><p class="muted">Open a choreography (.csch) with its recording and light (.cslt), or another room (.json). You can also drop the files on the picture.</p>
        <div class="buttons"><button class="plain" id="open">Open files…</button><button class="plain" id="save">Save the room file</button></div><input type="file" id="files" multiple hidden accept=".csch,.cslt,.json,audio/*">`}<p class="muted warn" id="fileerror" role="alert"></p>
        ${this.data.credits.map((c) => `<p class="muted">${esc(c)}</p>`).join("")}</section>`;
    this._wire();
    this._choices();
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
      ${open ? `<div class="edit">${this._brightness(l, range)}
        ${range("lumens", "Full light", 50, strip ? 3000 : 1000, 10, l.lumens, `${Math.round(l.lumens)} lm`)}
        ${spot ? range("beam", "Beam", 15, 120, 1, l.beam, `${l.beam}°`) + range("tiltx", "Tilt, window", -45, 45, 1, tilt[0], `${tilt[0]}°`) + range("tiltz", "Tilt, side", -45, 45, 1, tilt[1], `${tilt[1]}°`) : ""}
        ${spot ? `<label>Place, m</label><div class="places">${number("at.0", l.at[0], "Along the room")}${number("at.1", l.at[1], "Height")}${number("at.2", l.at[2], "Across the room")}</div>` : ""}
        ${strip ? `<label>From, m</label><div class="places">${[0, 1, 2].map((i) => number(`from.${i}`, l.from[i], ["Along the room", "Height", "Across the room"][i])).join("")}</div><label>To, m</label><div class="places">${[0, 1, 2].map((i) => number(`to.${i}`, l.to[i], ["Along the room", "Height", "Across the room"][i])).join("")}</div>` : ""}
        <label for="link-${esc(l.id)}">Connection</label><select id="link-${esc(l.id)}" data-link>${Object.entries(LINKS).map(([k, v]) => `<option value="${k}" ${k === l.link ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select>
        ${this._live ? `<label for="entity-${esc(l.id)}">Lamp</label><select id="entity-${esc(l.id)}" data-entity><option value="">Not in Home Assistant yet</option>${this._entities(l)}</select>` : ""}</div>` : ""}</div>`;
  }
  /** The slider for the brightness that the current mode uses. Calm has none of its own. */
  _brightness(l, range) {
    const party = this._lighting === "party", share = Math.round((party ? brightest(l, "party") : l.strength) * 100);
    const hint = this._lighting === "calm" ? `Calm uses ${CALM * 100} % of this.` : party && l.party === null ? `Not set yet. Party uses ${PARTY} times the Normal brightness.` : "";
    return range(party ? "party" : "strength", `Brightness in ${party ? "Party" : "Normal"}`, 0, 100, 1, share, `${share} %`) + (hint && `<p class="muted hint">${hint}</p>`);
  }
  /** The line under a light's name: what it is, or live, what it does. */
  _about(l, states) {
    if (!states && this.file && l.kind !== "curtain" && !this.file.lights.some((o) => o.id === l.id)) return `Not in “${this.source.name}”: plays “${IDEAS[0].name}”`;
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
    for (const box of all("[data-light]")) this._wireLight(box);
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
    this._wireSongs();
    const stage = this.$(".stage");
    stage.ondragover = (e) => e.preventDefault();
    stage.ondrop = (e) => {
      e.preventDefault();
      if (!this.guest) this._files([...e.dataTransfer.files]);
    };
  }
  _wireLight(box) {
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
    if (key === "strength" || key === "party") {
      light[key] = value / 100;
      this._anew();
      output.textContent = `${value} %`;
      if (key === "party") output.parentElement.querySelector(".hint")?.remove(); // now it is set
      if (done) this._keep(light, { [key]: light[key] });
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
    this._places();
    delete this.followers[light.id];
    this._labels();
  }
  _places() {
    this.places = placesOf(this.data.lights);
    this.wide = Object.fromEntries(this.places.map((p) => [p.light.id, p.pixels.length]));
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
      const lights = await Promise.all(files.filter((f) => /\.cslt$/i.test(f.name)).map(async (f) => {
        const file = await readLights(await f.arrayBuffer());
        return { name: f.name.replace(/\.cslt$/i, ""), designed: file.designer !== "automatic", load: async () => file };
      }));
      if (!room && !pictures && !sound && !lights.length) throw new Error("None of these files is a room, a choreography, a recording or light for a song.");
      if (room) {
        const raw = JSON.parse(await room.text());
        readRoom(raw); // says what is wrong before the old room goes
        for (const name of Object.keys(raw.images || {})) raw.images[name] = await smaller(raw.images[name]);
        this.room = raw;
        this.dispatchEvent(new CustomEvent("room-changed", { detail: structuredClone(raw) }));
      }
      if (pictures) this._use(await readChoreography(await pictures.arrayBuffer()), sound ? URL.createObjectURL(sound) : null, "file");
      else if (sound) {
        if (!this.song) throw new Error("Open the choreography for this recording too.");
        this._use(this.song, URL.createObjectURL(sound), "file", { sources: this.sources });
      }
      if (lights.length) {
        this.sources = pictures ? lights : [...lights, ...this.sources];
        await this._play(lights[0]);
      }
    } catch (e) {
      const said = e instanceof SyntaxError ? "This room file is not valid JSON." : e.message;
      (this.$("#fileerror") || error).textContent = said;
    }
  }

  // ------------------------------------------------------------ songs
  _songList() {
    const first = this.first, song = first && this._songs.find((s) => s.id === first.id);
    this.first = null;
    if (song) return void this._openAt(song, first);
    if (this.mode === "live") return;
    this._transport();
    if (!this.song || (this.song.demo && this._songs.length && !this.touched)) this._choose(this._songs[0]?.id || "demo");
  }
  /** Open what somebody chose outside the room. */
  async _openAt(song, { choreography, at = 0, play = false }) {
    this.touched = true;
    if (this.mode === "live") this._setMode("preview");
    if (!(await this._choose(song.id, false, false, choreographiesOf(song).find((v) => v.id === choreography)?.name))) return;
    if (at) this.seek(at);
    if (play && !this.running) this.toggle();
  }
  _transport() {
    const bar = this.$(".bar");
    if (!bar) return;
    bar.hidden = this.mode === "live";
    const { title, artist } = this._songs.find((s) => s.id === this.songId) || this.song || { title: "Loading…" };
    bar.innerHTML = `<button id="play" aria-label="Play">${icon("play")}</button><span class="beat" title="Beat"></span><span class="song"><button id="song" aria-haspopup="dialog" aria-expanded="false" title="${this.silent ? `This song has no recording here, so it plays without sound.${this.guest ? "" : " You can open one under Files."}` : "Choose a song"}"><b>${esc(title)}</b><span>${esc([this.silent ? "No recording" : "", artist].filter(Boolean).join(" · ")) || "Choose a song"}</span></button>
      ${this.versions.length > 1 ? `<select id="version" aria-label="Choreography">${this.versions.map((v, i) => `<option value="${i}" ${v.name === this.version ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select>` : ""}</span>
      <input type="range" id="seek" min="0" max="1000" value="0" aria-label="Position in the song"><output id="time">0:00</output><div class="modes" role="group" aria-label="Lighting mode">${MODES.map((m) => `<button data-lighting="${m.id}" title="${esc(m.about)}" aria-pressed="${m.id === this._lighting}">${esc(m.name)}</button>`).join("")}</div><button id="full"></button>`;
    this.$("#play").onclick = () => this.toggle();
    this.$("#song").onclick = () => this._openSongs(this.$(".songs").hidden);
    if (this.$("#version")) this.$("#version").onchange = (e) => {
      this.wish.version = this.versions[e.target.value].name;
      this._choose(this.songId, false, true);
    };
    for (const b of bar.querySelectorAll("[data-lighting]")) b.onclick = () => {
      this.lighting = b.dataset.lighting;
      this.dispatchEvent(new CustomEvent("lighting-changed", { detail: this._lighting }));
    };
    this.$("#seek").oninput = (e) => this.seek((Number(e.target.value) / 1000) * this.long);
    this.$("#full").onclick = () => this._full(!this._isFull());
    this._fullIcon();
    this._playIcon();
  }
  // ------------------------------------------------------------ the list of songs
  _wireSongs() {
    const search = this.$("#search");
    search.oninput = () => this._find();
    search.onkeydown = (e) => {
      const rows = [...this.$("#found").children], at = rows.findIndex((r) => r.classList.contains("at"));
      if (e.key === "ArrowDown" || e.key === "ArrowUp") this._point(rows[Math.max(0, Math.min(rows.length - 1, at + (e.key === "ArrowDown" ? 1 : -1)))]);
      else if (e.key === "Enter" && at >= 0) rows[at].click();
      else if (e.key === "Escape") this._openSongs(false);
      else return;
      e.preventDefault();
      e.stopPropagation();
    };
    this.$("#closesongs").onclick = () => this._openSongs(false);
    this.$("#found").onclick = (e) => {
      const row = e.target.closest("[data-song]");
      if (!row) return;
      this.touched = true;
      this._openSongs(false);
      this._choose(row.dataset.song, true);
    };
  }
  _openSongs(open) {
    const box = this.$(".songs"), button = this.$("#song");
    if (!box || box.hidden === !open) return;
    box.hidden = !open;
    button?.setAttribute("aria-expanded", open);
    if (!open) return void (box.contains(this.shadowRoot.activeElement) && button?.focus());
    this.$("#search").value = "";
    this._find();
    if (!matchMedia("(pointer: coarse)").matches) this.$("#search").focus(); // a phone would cover the list with its keyboard
  }
  /** The songs that have what is typed. A mark says what each one has: a recording, and light that somebody designed or a program made. */
  _find() {
    const all = this._songs.length ? this._songs : [{ id: "demo", title: "Test loop", artist: "" }], shown = findSongs(all, this.$("#search").value), heard = all.some((s) => s.sound), box = this.$("#found");
    box.innerHTML = shown.map((s, i) => {
      const versions = choreographiesOf(s), lights = versions.flatMap((v) => v.lights || []), about = [s.artist, versions.length > 1 ? `${versions.length} choreographies` : ""].filter(Boolean).join(" · ");
      return `<div role="option" id="found-${i}" data-song="${esc(s.id)}" aria-selected="${s.id === this.songId}"><span class="grow"><b>${esc(s.title)}</b><span class="artist">${esc(about)}</span></span>
        ${lights.length ? `<span class="tag ${lights.some((l) => l.designed) ? "" : "made"}" title="${lights.some((l) => l.designed) ? "Light designed for this song" : "Light made by a program"}">${lights.some((l) => l.designed) ? "Designed" : "Automatic"}</span>` : ""}${heard ? `<span role="img" class="${s.sound ? "" : "none"}" aria-label="${s.sound ? "With sound" : "Without sound"}" title="${s.sound ? "With sound" : "Without sound"}">${icon(s.sound ? "sound" : "silent")}</span>` : ""}</div>`;
    }).join("");
    this.$(".songs p").textContent = !shown.length ? "No song matches all of these words." : shown.length < all.length ? `${shown.length} of ${all.length} songs` : `${all.length} ${all.length === 1 ? "song" : "songs"}`;
    this._point(box.querySelector("[aria-selected=true]") || box.firstElementChild);
  }
  /** The row that the arrow keys have reached. */
  _point(row) {
    for (const r of this.$("#found").children) r.classList.toggle("at", r === row);
    if (row) (this.$("#search").setAttribute("aria-activedescendant", row.id), row.scrollIntoView({ block: "nearest" }));
    else this.$("#search").removeAttribute("aria-activedescendant");
  }

  // ------------------------------------------------------------ where the lights' light comes from
  /** What the lamps can play: the lights files of the song first, then the ideas. Live, only the ideas are left. */
  _choices() {
    const box = this.$("#choices");
    if (!box) return;
    this._drawLevels();
    const live = this.mode === "live", sources = live ? [] : this.sources, chosen = live ? null : this.source;
    const about = (s) => (s === chosen && this.file?.idea) || (s.designed ? "Made for this song and these lamps." : "Made by a program from the pictures and beats.");
    const row = (more, name, text, on) => `<button class="idea" role="radio" ${more} aria-checked="${on}"><b>${esc(name)}</b><span>${esc(text)}</span></button>`;
    box.innerHTML = sources.map((s, i) => row(`data-source="${i}"`, s.name, about(s), s === chosen)).join("") + IDEAS.map((i) => row(`data-idea="${i.id}"`, i.name, i.about, !chosen && i.id === this.idea)).join("");
    for (const b of box.children)
      b.onclick = () => {
        if (b.dataset.idea) this.idea = b.dataset.idea;
        else this.wish.light = sources[b.dataset.source].name;
        this._play(b.dataset.source ? sources[b.dataset.source] : null);
      };
    const note = [];
    if (live) note.push("Lamps in Home Assistant show their real state. The others play this idea in the curtain's colours, without following the beat. They use the lighting mode chosen under Preview.");
    else if (this.lost) note.push(`“${chosen.name}” could not be opened. The lamps play “${IDEAS[0].name}” instead. Reason: ${this.lost}`);
    else if (this.file && !this.file.modes[this._lighting]) note.push(`“${chosen.name}” has no light for ${this._modeName()}. The lamps play “${IDEAS[0].name}” instead.`);
    if (!live && this.file && this.song?.made && this.file.choreography !== this.song.made) note.push("This light was made for another version of the choreography, so it may not match the pictures.");
    if (this._lighting === "party") note.push("Party flashes. This can trigger seizures in people with photosensitive epilepsy.");
    this.$("#lightsnote").textContent = note.join(" ");
  }
  /** The sliders of the mode that is on. */
  _drawLevels() {
    const box = this.$("#levels"), kinds = new Set(this.data.lights.filter((l) => l.show && l.on).map((l) => l.kind));
    const levels = Object.fromEntries(Object.entries(this._levels[this._lighting]).filter(([key]) => (key !== "strips" || kinds.has("strip")) && (key !== "lamps" || kinds.has("spot"))));
    box.hidden = this.mode === "live";
    if (box.contains(this.shadowRoot.activeElement) && box.dataset.mode === this._lighting) return; // somebody is moving one
    box.dataset.mode = this._lighting;
    box.innerHTML = Object.entries(levels).map(([key, value]) => `<label for="level-${key}">${LEVEL_NAMES[key]}</label><input type="range" id="level-${key}" min="0" max="100" value="${value}"><output>${value} %</output>`).join("");
    for (const key of Object.keys(levels)) {
      const input = this.$(`#level-${key}`);
      input.oninput = () => (input.nextElementSibling.textContent = `${input.value} %`);
      input.onchange = () => {
        this._levels = { ...this._levels, [box.dataset.mode]: { ...this._levels[box.dataset.mode], [key]: Number(input.value) } };
        this._settle();
      };
    }
  }
  _modeName() {
    return MODES.find((m) => m.id === this._lighting).name;
  }
  /** Let the lamps play one of the song's lights files, or, with null, the idea. The old light goes on until the new one is there. */
  async _play(source) {
    const wanted = (this.wantedLight = {}), read = await this._read(source);
    if (wanted !== this.wantedLight) return; // something else was chosen meanwhile
    this._light(source, read);
    this._choices();
  }
  /** What is in a lights file, or why that is not known. */
  async _read(source) {
    try {
      return { file: source && (await source.load()), lost: "" };
    } catch (e) {
      console.error(e);
      return { file: null, lost: e.message };
    }
  }
  _light(source, { file, lost }) {
    [this.source, this.designed, this.lost] = [source, file, lost];
    this._settle();
  }
  /** The song's light with the settings of the modes. */
  _settle() {
    const runs = Object.fromEntries((this.places || []).filter((p) => p.light.kind === "strip").map(({ light, pixels }) => [light.id, runOf({ way: [pixels[0].far, pixels.at(-1).far], side: [pixels[0].side, pixels.at(-1).side].map((s) => Math.max(0, Math.min(1, s))) })]));
    this.file = this.song && settled(this.designed, this.song, this._levels, runs);
    this._anew();
  }
  /** The mode has changed: its button, the note and the slider of the open light. */
  _showLighting() {
    for (const b of this.shadowRoot.querySelectorAll("[data-lighting]")) b.setAttribute("aria-pressed", b.dataset.lighting === this._lighting);
    this._choices();
    if (this.openLight) this._drawLight(this.openLight);
  }
  /** Draw a light in the list again. */
  _drawLight(id) {
    const box = () => this.shadowRoot.querySelector(`[data-light="${CSS.escape(id)}"]`);
    if (!box()) return;
    box().outerHTML = this._lightHtml(this.data.lights.find((l) => l.id === id));
    this._wireLight(box());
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
    this.toggleAttribute("idle", this._isFull() && this.running && !this.held?.size && this.$(".songs").hidden && now - (this.usedAt || 0) > 4000);
  }
  /** Open a song. `stay`: it is the same one with another choreography, so it goes on where it is. True: it is open now. */
  async _choose(id, play = false, stay = false, name = this.wish.version) {
    const wanted = (this.wanted = {}), entry = this._songs.find((s) => s.id === id);
    this.songId = id;
    const say = (text) => {
      this.waits = text;
      this._hint();
    };
    const slow = setTimeout(say, 400, "Loading the song…");
    try {
      const versions = entry ? choreographiesOf(entry) : [], version = versions.find((v) => v.name === name) || versions[0], sources = version?.lights || [];
      const source = sources.find((s) => s.name === this.wish.light) || sources[0] || null, timing = timingOf(entry);
      const [{ song, audio }, read] = await Promise.all([version ? version.load() : demoSound().then((audio) => ({ song: demoSong(), audio })), this._read(source)]);
      if (wanted !== this.wanted) return; // another song was chosen meanwhile
      this._use(song, audio, id, { play, stay, versions, version: version?.name, sources, source, read, timing });
      return true;
    } catch (e) {
      const said = this.$("#fileerror");
      if (said) said.textContent = `Could not open the song: ${e.message}`;
      console.error(e);
    } finally {
      clearTimeout(slow);
      if (wanted === this.wanted) say(null);
    }
  }
  _use(song, audio, id, { play = false, stay = false, versions = [], version = this.version, sources = [], source = null, read = { file: null, lost: "" }, timing = timingOf() } = {}) {
    Object.assign(this, { song, songId: id, versions, version, sources, timing, wantedLight: null, followers: {} });
    this._light(source, read);
    if (!stay) {
      this.at = 0;
      this.audio.pause();
      if (audio) this.audio.src = audio;
      this.silent = !audio;
      this.running = false;
      this._house(true);
    }
    this._transport();
    this._choices();
    if (play) this.toggle();
  }
  /** How long the song plays here: as long as its recording, and without one as long as the choreography. */
  get long() {
    const { duration } = this.audio;
    return this.silent || !(duration > 0 && duration < Infinity) ? this.timing.long(this.song?.duration || 0) : duration;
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
  /** Change what the room file says about a light, from outside: its `strength` or `party`, its `entity`, or the `curtain` that it is. */
  changeLight(id, changes) {
    const light = this.data?.lights.find((l) => l.id === id);
    if (light) {
      Object.assign(light, changes);
      this._anew();
      this._drawLight(id);
    }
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
    this.at = Math.max(0, Math.min(this.long, t));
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
    if (this.shares[this._lighting] < 1) {
      this.shares = passOver(this.shares, this._lighting, seconds);
      this._anew();
    }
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
      } else if (this.at >= this.long) this.running = false;
      if (!this.running) this._playIcon();
    }
    const at = this.timing.at(this.at), long = this.long, beat = beatAt(this.song, at), seek = this.$("#seek"), dot = this.$(".beat");
    this._room(this.song, at, this.at, this.file);
    if (seek && this.shadowRoot.activeElement !== seek) seek.value = Math.round((this.at / long) * 1000);
    const time = `${clock(this.at)} / ${clock(long)}`;
    if (this.$("#time").textContent !== time) this.$("#time").textContent = time;
    dot.style.opacity = beat ? 0.15 + 0.85 * Math.exp(-beat.since / 0.12) * (beat.first ? 1 : 0.55) : 0.15;
  }
  _showLive(now) {
    const curtain = this.data.lights.find((l) => l.kind === "curtain"), states = this._live.states() || {}, song = this._liveSong(now);
    if (curtain && this.now) this._put(curtain, this.now);
    this._lamps(song, song && Math.max(0, song.duration - 0.25), now / 1000, null, states);
  }
  /** The curtain and the lamps at a second of the choreography. `now`: a clock for the lamps, in seconds. `file`: the light made for the song. */
  _room(song, t, now, file) {
    const curtain = this.data.lights.find((l) => l.kind === "curtain"), picture = new Float32Array(1200), modes = this._modes(), light = {};
    for (const mode of modes) {
      if (file) light[mode] = lightsAt(file, mode, t, this.wide);
      if (!curtain?.on) continue;
      const shown = light[mode]?.curtain || pictureAt(song, t);
      const share = this.shares[mode] * curtainShare(this._levels[mode].curtain);
      for (let i = 0; i < 1200; i++) picture[i] += shown[i] * share;
    }
    if (curtain) this._put(curtain, picture);
    this._lamps(song, t, now, file && light, {});
  }
  /** The modes that the light is made of now: one, and while it passes over, the others too. */
  _modes() {
    return MODES.map(({ id }) => id).filter((id) => this.shares[id] > 0);
  }
  /** `light`: what the song's lights file has for this moment, by mode. A lamp that it does not name, or a mode, gets the first idea. */
  _lamps(song, t, now, light, states) {
    const modes = this._modes(), beat = song && beatAt(song, t), live = this.mode === "live";
    for (const place of this.places) {
      const l = place.light, state = l.entity && states[l.entity];
      if (state || !song || !l.on) {
        this._shine(l, state ? stateColour(state) : [0, 0, 0]);
        continue;
      }
      const link = LINKS[l.link] || LINKS.direct, wanted = new Float32Array(place.pixels.length * 3);
      let first = null; // the moment that goes first
      for (const mode of modes) {
        const chosen = mode === this._lighting, share = this.shares[mode] * this._brightest(l, mode);
        const own = light && speaksFor(this.file, mode, l.id), idea = this.source && !live ? IDEAS[0].id : this.idea, slow = link.every >= SLOW;
        let colours, moment = null;
        // A lamp that takes only a few commands a second gets them chosen from the whole song. In calm and normal, an idea does without.
        if (slow && (own || (mode === "party" && song.beats.length && !live))) {
          const command = commandAt(commandsOf(own ? this.file : this._planned(idea, song, place), mode, l.id, link.every, song.beats), t, place.pixels.length);
          [colours, moment] = [command.colours, `${mode} ${command.index}`];
        } else if (own) colours = light[mode].lights[l.id];
        else [colours, moment] = [ideaAt(idea, song, t, place, mode), beat?.index ?? null];
        if (chosen) first = moment;
        for (let i = 0; i < wanted.length; i++) wanted[i] += colours[i] * share;
      }
      this._put(l, (this.followers[l.id] ||= new Follower(l.link)).follow(wanted, now, first));
    }
  }
  /** An idea in party for one lamp and the whole song. It is worked out once for each song, idea and place of the lamp. */
  _planned(idea, song, place) {
    const all = (this.plans ||= new WeakMap()), known = all.get(place) || {};
    if (known.song !== song || known.idea !== idea) all.set(place, Object.assign(known, { song, idea, file: ideaFile(idea, song, place, "party") }));
    return known.file;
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
  _most(id) {
    const light = this.data.lights.find((l) => l.id === id);
    return light.kind === "curtain" ? light.strength : this._brightest(light, this._lighting);
  }
  /** How bright a lamp gets in a mode at most, with the mode's Brightness. */
  _brightest(light, mode) {
    return dimmed(brightest(light, mode), this._levels[mode][light.kind === "strip" ? "strips" : "lamps"]);
  }
  /** The colours and the lines in the list of lights. */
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
      const top = Math.max(...sum, 1e-6), level = Math.min(1, (top / Math.max(1, lit) / (this._most(box.dataset.light) || 1)) * 1.4) ** 0.5;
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
