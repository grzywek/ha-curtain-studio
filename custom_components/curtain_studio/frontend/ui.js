// Curtain Studio – shared bits: LED canvases, colours, small UI helpers and styles.
export const OFF = 254;
export const WHITE = 255;
export const WARM_WHITE = 253;
export const W = 20;
export const H = 20;
export const BLANK = () => new Array(W * H).fill(OFF);

export const NAMED = {
  red: 0, orange: 15, amber: 20, gold: 24, yellow: 30, lime: 45, green: 60, mint: 75, cyan: 90,
  sky: 100, blue: 120, indigo: 135, purple: 140, violet: 145, magenta: 150, pink: 165, rose: 172,
};

export function byteToRgb(b) {
  if (b === OFF || b === undefined || b === null) return [0, 0, 0];
  if (b === WHITE) return [255, 255, 255];
  if (b === WARM_WHITE) return [255, 240, 205];
  const h = ((b * 2) % 360) / 60;
  const x = 1 - Math.abs((h % 2) - 1);
  const t = [[1, x, 0], [x, 1, 0], [0, 1, x], [0, x, 1], [x, 0, 1], [1, 0, x]][Math.floor(h) % 6];
  return t.map((v) => Math.round(v * 255));
}
/** Linear light, 0 to 255, as a screen value: a curtain by wire gets its pictures in light (docs/adr/014). */
const SCREEN = Array.from({ length: 256 }, (_, i) => {
  const v = i / 255;
  return Math.round(255 * (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055));
});
/** Whether a frame holds red, green and blue of every LED instead of one colour byte. */
export const isRgb = (frame) => frame?.length === W * H * 3;
/** A frame as colour bytes, for tools that know only those (Draw): each LED takes the nearest one. */
export function asBytes(frame) {
  if (!isRgb(frame)) return frame.slice();
  return Array.from({ length: W * H }, (_, i) => {
    const [r, g, b] = [0, 1, 2].map((c) => SCREEN[frame[i * 3 + c]]);
    const [most, least] = [Math.max(r, g, b), Math.min(r, g, b)];
    if (most < 51) return OFF;
    const spread = most - least;
    if (spread < most / 4) return most > 127 ? WHITE : OFF;
    const hue = most === r ? ((g - b) / spread + 6) % 6 : most === g ? (b - r) / spread + 2 : (r - g) / spread + 4;
    return Math.round(hue * 30) % 180;
  });
}
export const css = (b) => `rgb(${byteToRgb(b).join(",")})`;
export const colorCss = (name) =>
  name === "white" ? "#fff" : name === "off" ? "#111" : name === "rainbow" || name === "auto"
    ? "conic-gradient(red, yellow, lime, cyan, blue, magenta, red)"
    : NAMED[name] !== undefined ? css(NAMED[name]) : "#888";
export const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const title = (s) => String(s ?? "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

/** True when a curtain's view (docs/adr/009) shows the whole curtain unmirrored. */
export const plainView = (v) => !v || (v.x === 0 && v.y === 0 && v.width === W && v.height === H && !v.mirror && !v.flip_vertical);

/**
 * How a grid shows a curtain's LEDs: as the audience sees them (the mirror undone; `room` keeps the LEDs'
 * own left and right) with the hidden part dimmed. `area` only: a drawing, already as the audience sees it.
 * The placing rule itself is on the server (view.py); this only turns the picture around for display.
 */
export function gridView(view, { room = false, area = false } = {}) {
  if (plainView(view)) return null;
  return { x: view.x, y: view.y, width: view.width, height: view.height, mirror: !area && view.mirror, flip_vertical: !area && view.flip_vertical, room };
}

/** The LEDs' picture as the audience sees it (Draw's "Copy what the curtain shows"). */
export function audienceFrame(frame, view) {
  if (!view) return frame.slice();
  const size = isRgb(frame) ? 3 : 1;
  const out = new Array(frame.length);
  for (let y = 0; y < H; y++)
    for (let x = 0; x < W; x++) {
      const from = (view.flip_vertical ? H - 1 - y : y) * W + (view.mirror ? W - 1 - x : x);
      for (let c = 0; c < size; c++) out[(y * W + x) * size + c] = frame[from * size + c];
    }
  return out;
}

/** A 20×20 LED canvas. mini = flat dots, cheap enough for dozens of thumbnails. `view`: see gridView. */
export class LedGrid {
  constructor(canvas, { editable = false, mini = false, onPaint = null, onStrokeEnd = null, onHover = null } = {}) {
    this.canvas = canvas;
    this.frame = BLANK();
    this.view = null;
    this.mini = mini;
    this.onScreen = false; // the frames' red, green and blue are screen values already, not light
    this.onPaint = onPaint;
    this.onStrokeEnd = onStrokeEnd;
    this.onHover = onHover;
    this.ghost = null; // onion skin: previous frame, drawn faintly
    this.ctx = canvas.getContext("2d");
    if (editable) this._bindPointer();
    if (!mini) new ResizeObserver(() => this.draw()).observe(canvas);
  }
  set(frame) {
    this.frame = (frame || BLANK()).slice();
    this.draw();
  }
  setView(view) {
    this.view = view;
    this.draw();
  }
  /** The screen colour at display cell x, y as [r, g, b], or null for a dark LED. The view turns the LEDs' picture around. */
  _at(x, y) {
    const v = this.view;
    const fx = v && v.mirror && !v.room;
    const i = (v?.flip_vertical ? H - 1 - y : y) * W + (fx ? W - 1 - x : x);
    if (!isRgb(this.frame)) return this.frame[i] === OFF ? null : byteToRgb(this.frame[i]);
    const light = this.frame.slice(i * 3, i * 3 + 3);
    return light.some((c) => c > 0) ? (this.onScreen ? light : light.map((c) => SCREEN[c])) : null;
  }
  /** Dim what the audience cannot see and outline the visible area. */
  _drawArea(ctx, cell, size) {
    const v = this.view;
    if (!v) return;
    // From the room, the area of a mirrored curtain is on the other side.
    const ax = v.mirror && v.room ? W - v.x - v.width : v.x;
    const [x0, y0, x1, y1] = [ax * cell, v.y * cell, (ax + v.width) * cell, (v.y + v.height) * cell];
    ctx.fillStyle = "rgba(7,8,11,0.72)";
    ctx.fillRect(0, 0, size, y0);
    ctx.fillRect(0, y1, size, size - y1);
    ctx.fillRect(0, y0, x0, y1 - y0);
    ctx.fillRect(x1, y0, size - x1, y1 - y0);
    if (this.mini) return;
    ctx.strokeStyle = "rgba(255,255,255,.45)";
    ctx.setLineDash([4, 3]);
    ctx.lineWidth = 1;
    ctx.strokeRect(x0 + 0.5, y0 + 0.5, x1 - x0 - 1, y1 - y0 - 1);
    ctx.setLineDash([]);
  }
  draw() {
    const c = this.canvas;
    const size = Math.max(40, Math.floor(c.clientWidth || (this.mini ? 80 : 300)));
    const dpr = window.devicePixelRatio || 1;
    if (c.width !== Math.round(size * dpr)) {
      c.width = Math.round(size * dpr);
      c.height = Math.round(size * dpr);
    }
    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#07080b";
    ctx.fillRect(0, 0, size, size);
    const cell = size / W;
    if (this.mini) {
      for (let i = 0; i < W * H; i++) {
        const color = this._at(i % W, Math.floor(i / W));
        if (!color) continue;
        ctx.fillStyle = `rgb(${color.join(",")})`;
        ctx.fillRect((i % W) * cell + cell * 0.08, Math.floor(i / W) * cell + cell * 0.08, cell * 0.84, cell * 0.84);
      }
      this._drawArea(ctx, cell, size);
      return;
    }
    const r = cell * 0.34;
    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        const color = this._at(x, y);
        const cx = x * cell + cell / 2;
        const cy = y * cell + cell / 2;
        if (!color) {
          const g = this.ghost?.[y * W + x];
          if (g !== undefined && g !== OFF) {
            const [R, G, B] = byteToRgb(g);
            ctx.fillStyle = `rgba(${R},${G},${B},0.28)`;
          } else ctx.fillStyle = "#1b1e25";
          ctx.beginPath();
          ctx.arc(cx, cy, r * (g !== undefined && g !== OFF ? 0.8 : 0.55), 0, Math.PI * 2);
          ctx.fill();
          continue;
        }
        const [R, G, B] = color;
        const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, cell * 0.62);
        g.addColorStop(0, `rgba(${R},${G},${B},0.55)`);
        g.addColorStop(1, `rgba(${R},${G},${B},0)`);
        ctx.fillStyle = g;
        ctx.fillRect(cx - cell, cy - cell, cell * 2, cell * 2);
        ctx.fillStyle = `rgb(${R},${G},${B})`;
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    this._drawArea(ctx, cell, size);
    if (this.cursor) {
      const [x, y] = this.cursor;
      ctx.strokeStyle = "rgba(255,255,255,.55)";
      ctx.lineWidth = 1;
      ctx.strokeRect(x * cell + 0.5, y * cell + 0.5, cell - 1, cell - 1);
    }
  }
  _cellAt(ev) {
    const rect = this.canvas.getBoundingClientRect();
    const x = Math.floor(((ev.clientX - rect.left) / rect.width) * W);
    const y = Math.floor(((ev.clientY - rect.top) / rect.height) * H);
    if (x < 0 || y < 0 || x >= W || y >= H) return null;
    return [x, y];
  }
  _bindPointer() {
    let down = false;
    let last = null;
    this.canvas.style.touchAction = "none";
    this.canvas.style.cursor = "crosshair";
    this.canvas.addEventListener("pointerdown", (ev) => {
      down = true;
      this.canvas.setPointerCapture(ev.pointerId);
      const p = this._cellAt(ev);
      if (p) {
        last = p;
        this.onPaint?.(p[0], p[1], true, ev);
      }
    });
    this.canvas.addEventListener("pointermove", (ev) => {
      const p = this._cellAt(ev);
      if (this.onHover) this.onHover(p, down);
      if (!down || !p) return;
      if (last && (last[0] !== p[0] || last[1] !== p[1])) {
        const steps = Math.max(Math.abs(p[0] - last[0]), Math.abs(p[1] - last[1]));
        for (let i = 1; i <= steps; i++) {
          const x = Math.round(last[0] + ((p[0] - last[0]) * i) / steps);
          const y = Math.round(last[1] + ((p[1] - last[1]) * i) / steps);
          this.onPaint?.(x, y, false, ev);
        }
      }
      last = p;
    });
    this.canvas.addEventListener("pointerleave", () => this.onHover?.(null, down));
    const end = (ev) => {
      if (!down) return;
      down = false;
      const p = ev && this._cellAt(ev);
      last = null;
      this.onStrokeEnd?.(p);
    };
    this.canvas.addEventListener("pointerup", end);
    this.canvas.addEventListener("pointercancel", () => end(null));
  }
}

/** Draw one frame into a small canvas (thumbnails). */
export function thumb(canvas, frame) {
  const g = canvas._grid || (canvas._grid = new LedGrid(canvas, { mini: true }));
  g.set(frame);
  return g;
}

/** Loops frames on a grid; returns a stop() function. */
export function animate(grid, frames, durations, minMs = 0) {
  let i = 0;
  let timer = null;
  let stopped = false;
  const step = () => {
    if (stopped) return;
    grid.set(frames[i]);
    const ms = Array.isArray(durations) ? durations[i] : durations;
    i = (i + 1) % frames.length;
    if (frames.length > 1) timer = setTimeout(step, Math.max(60, minMs, ms || 0));
  };
  if (frames?.length) step();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

export function debounce(fn, ms = 250) {
  let t;
  return (...a) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...a), ms);
  };
}

/** Colour chips. `extra` adds rainbow/off/auto at the start. */
export function chipsHtml(name, value, { extra = [], colors = ["white", ...Object.keys(NAMED)] } = {}) {
  const all = [...extra, ...colors];
  return `<div class="chips" data-chips="${name}">${all
    .map((c) => {
      const cls = c === "rainbow" || c === "auto" ? "chip rainbow" : c === "off" ? "chip offc" : "chip";
      const style = c === "rainbow" || c === "auto" || c === "off" ? "" : `style="background:${colorCss(c)}"`;
      return `<button class="${cls}${String(value) === c ? " on" : ""}" data-c="${c}" ${style} title="${c}" aria-label="${c}"></button>`;
    })
    .join("")}</div>`;
}

export function segHtml(id, options, value) {
  return `<div class="seg" id="${id}">${options
    .map(([v, label]) => `<button data-v="${esc(v)}" class="${String(v) === String(value) ? "on" : ""}">${label}</button>`)
    .join("")}</div>`;
}

/** Wire chips/seg controls inside root; onChange(name, value). */
export function wireControls(root, onChange) {
  root.querySelectorAll("[data-chips]").forEach((box) =>
    box.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-c]");
      if (!b) return;
      box.querySelectorAll("[data-c]").forEach((c) => c.classList.toggle("on", c === b));
      onChange(box.dataset.chips, b.dataset.c);
    }),
  );
  root.querySelectorAll(".seg[id]").forEach((seg) =>
    seg.addEventListener("click", (ev) => {
      const b = ev.target.closest("button[data-v]");
      if (!b) return;
      seg.querySelectorAll("button").forEach((c) => c.classList.toggle("on", c === b));
      onChange(seg.id, b.dataset.v);
    }),
  );
}
export function setSeg(root, id, value) {
  root.querySelector(`#${id}`)?.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === String(value)));
}

export const MOVEMENT_LABELS = {
  still: "Still", up: "Slide up", down: "Slide down", left: "Slide left", right: "Slide right",
  blink: "Blink", breathe: "Breathe", loop_up: "Loop up", loop_down: "Loop down", loop_left: "Loop left", loop_right: "Loop right",
};
export const movementSelect = (id, movements, value = "still") =>
  `<select id="${id}">${movements.map((m) => `<option value="${m}" ${m === value ? "selected" : ""}>${MOVEMENT_LABELS[m] || title(m)}</option>`).join("")}</select>`;

export const TYPE_LABELS = {
  picture: "Picture", animation: "Animation", text: "Text", clock: "Clock", live: "Live text", effect: "Effect",
  gallery: "Gallery", scene: "Scene", music: "Music", item: "Library item", playlist: "Playlist", off: "Off", home: "Home screen",
  ground: "Flowing colours",
};
export const TYPE_ICONS = {
  picture: "mdi:image", animation: "mdi:filmstrip", text: "mdi:format-text", clock: "mdi:clock-digital", live: "mdi:code-braces",
  effect: "mdi:creation", gallery: "mdi:image-multiple", scene: "mdi:palette", music: "mdi:music", item: "mdi:bookshelf",
  playlist: "mdi:playlist-play", off: "mdi:power", home: "mdi:home-analytics", ground: "mdi:palette",
};

/** Mirrors Scheduler.enabled_for / fallback_for in scheduler.py. */
export function scheduleEnabledFor(sc, address) {
  const own = sc.config.curtains?.[address];
  return own && "enabled" in own ? own.enabled : !!sc.config.enabled;
}
export function scheduleFallbackFor(sc, address) {
  const own = sc.config.curtains?.[address];
  return own && "fallback" in own ? own.fallback : sc.config.fallback;
}

export const DURATIONS = [
  ["", "until stopped"], ["30", "30 s"], ["60", "1 min"], ["300", "5 min"], ["900", "15 min"], ["1800", "30 min"], ["3600", "1 h"], ["7200", "2 h"],
];

export const STYLE = `
:host { display:block; min-height:100%; background: var(--primary-background-color); color: var(--primary-text-color);
  font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); --fe-gap:16px; --fe-r:12px;
  /* one shape for every control: buttons, fields, chips, tabs */ --fe-ctl-r:10px; --fe-ctl-h:36px; --fe-box-r:12px; }
* { box-sizing: border-box; }
ha-icon { --mdc-icon-size: 20px; }
.top { display:flex; align-items:center; gap:12px; height:56px; padding:0 16px; background: var(--app-header-background-color, var(--primary-color));
  color: var(--app-header-text-color, #fff); }
.top h1 { font-size:20px; font-weight:400; margin:0; flex:1; }
.top select { background:transparent; color:inherit; border:1px solid rgba(255,255,255,.4); border-radius:var(--fe-ctl-r); height:var(--fe-ctl-h); padding:0 10px; }
:host([embedded]) .top { display:none; }
.layout { display:grid; grid-template-columns: minmax(280px, 400px) minmax(0, 1fr); gap:var(--fe-gap); padding:var(--fe-gap); max-width:1500px; margin:0 auto; align-items:start; }
@media (max-width: 920px) { .layout { grid-template-columns: 1fr; padding:10px; gap:10px; } }
.card { background: var(--card-background-color); border-radius: var(--ha-card-border-radius, var(--fe-r));
  box-shadow: var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.2)); border: var(--ha-card-border-width, 0) solid var(--divider-color); }
.stage { position:sticky; top:12px; padding:14px; display:flex; flex-direction:column; gap:12px; }
@media (max-width: 920px) { .stage { position:static; } }
.screen { position:relative; }
canvas.grid { width:100%; aspect-ratio:1; display:block; border-radius:var(--fe-box-r); }
.pill { position:absolute; top:8px; left:8px; display:flex; align-items:center; gap:6px; padding:3px 10px 3px 8px; border-radius:20px;
  font-size:12px; font-weight:500; background:rgba(0,0,0,.6); color:#fff; backdrop-filter: blur(4px); border:none; }
.pill .dot { width:8px; height:8px; border-radius:50%; background:#777; }
.pill.live .dot { background:#4caf50; box-shadow:0 0 6px #4caf50; }
.pill.preview { background: rgba(2,136,209,.85); cursor:pointer; }
.pill.preview .dot { background:#fff; }
.now { display:flex; align-items:center; gap:10px; min-height:40px; }
.stagenote { position:absolute; left:8px; right:8px; bottom:8px; padding:6px 10px; border-radius:10px; font-size:12px; background:rgba(0,0,0,.65); color:#fff; text-align:center; }
.lchips { display:flex; flex-wrap:wrap; gap:6px; }
.lchip { display:inline-flex; align-items:center; gap:6px; padding:3px 9px 3px 5px; border-radius:14px; font-size:12px; background: var(--secondary-background-color); color: var(--primary-text-color); }
.lchip i { width:14px; height:14px; border-radius:50%; display:inline-block; box-shadow: inset 0 0 0 1px rgba(0,0,0,.3); }
.lchip.off { opacity:.6; }
.showcard { border-radius:var(--fe-box-r); padding:10px 12px; background: var(--secondary-background-color); font-size:13px; display:flex; gap:10px; align-items:flex-start; }
.showcard .grow { flex:1; min-width:0; line-height:1.45; }
.showcard b { font-weight:500; }
.clickbox { height:150px; border-radius:var(--fe-box-r); display:flex; align-items:center; justify-content:center; font-size:72px; font-weight:600;
  background: var(--secondary-background-color); color: var(--secondary-text-color); margin:8px 0; user-select:none; }
.clickbox.beat1 { background:#ff5722; color:#fff; }
button.act.tapbtn { width:100%; height:auto; min-height:88px; font-size:18px; white-space:normal; touch-action:manipulation; user-select:none; -webkit-user-select:none; }
.now .what { flex:1; min-width:0; }
.now .name { font-size:16px; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.now .sub { font-size:12px; color: var(--secondary-text-color); }
.iconbtn { display:inline-flex; align-items:center; justify-content:center; width:var(--fe-ctl-h); height:var(--fe-ctl-h); border-radius:var(--fe-ctl-r); padding:0; border:none; cursor:pointer;
  background: var(--secondary-background-color); color: var(--primary-text-color); flex:none; }
.iconbtn:hover { filter: brightness(1.15); }
.iconbtn.danger { background: var(--error-color, #c62828); color:#fff; }
.iconbtn.small { width:30px; height:30px; border-radius:8px; } .iconbtn.small ha-icon { --mdc-icon-size:17px; }
.iconbtn.ghost { background:none; }
.moderow { display:flex; flex-wrap:wrap; align-items:center; gap:6px 10px; font-size:13px; color: var(--secondary-text-color); }
.moderow .seg { flex:1 1 210px; } .moderow .seg button { flex:1; }
.slider { display:flex; align-items:center; gap:10px; font-size:13px; color: var(--secondary-text-color); }
.slider input { flex:1; }
.level span { flex:0 0 78px; } .level input { min-width:0; } .level output { flex:0 0 36px; text-align:right; } .moderow .level { flex:1 1 100%; }
.schedbox { border-radius:var(--fe-box-r); padding:10px 12px; background: var(--secondary-background-color); font-size:13px; display:flex; gap:10px; align-items:center; }
.schedbox .grow { flex:1; min-width:0; line-height:1.4; }
.schedbox b { font-weight:500; }
details.stats summary { cursor:pointer; font-size:12px; color: var(--secondary-text-color); list-style:none; }
details.stats summary::-webkit-details-marker { display:none; }
.statgrid { display:grid; grid-template-columns: repeat(3, 1fr); gap:6px; margin-top:8px; }
.stat { background: var(--secondary-background-color); border-radius:var(--fe-ctl-r); padding:6px 8px; font-size:11px; color: var(--secondary-text-color); }
.stat b { display:block; font-size:15px; color: var(--primary-text-color); font-weight:500; }
.errbar { background: rgba(198,40,40,.12); color: var(--error-color, #c62828); border-radius:var(--fe-ctl-r); padding:8px 10px; font-size:13px; display:flex; gap:8px; align-items:flex-start; }
.work { display:flex; flex-direction:column; min-height:520px; min-width:0; }
.tabbar { display:flex; align-items:center; gap:8px; border-bottom:1px solid var(--divider-color); padding:8px 10px; }
.tabbar .tabs { display:flex; align-items:center; gap:4px; flex:1; min-width:0; overflow-x:auto; scrollbar-width:none; }
.tabbar .tabs::-webkit-scrollbar { display:none; }
.tabbar button { display:inline-flex; align-items:center; gap:6px; height:var(--fe-ctl-h); padding:0 12px; background:none; border:none; font-size:14px; white-space:nowrap;
  color: var(--secondary-text-color); cursor:pointer; border-radius:var(--fe-ctl-r); font-family:inherit; flex:none; }
.tabbar button:hover { background: var(--secondary-background-color); color: var(--primary-text-color); }
.tabbar button.on { color: var(--primary-color); background: rgba(var(--rgb-primary-color, 3, 169, 244), .14); font-weight:500; }
.tabbar .sep { width:1px; height:20px; background: var(--divider-color); margin:0 4px; flex:none; }
/* Too many tabs for one row: icons only, the open tab keeps its label. */
.tabbar.compact .tabs button { padding:0 10px; }
.tabbar.compact .tabs button span { display:none; }
.tabbar.compact .tabs button.on span { display:inline; }
/* Settings sits apart, at the far end, as an icon button. */
.tabbar .gear { width:var(--fe-ctl-h); padding:0; justify-content:center; border:1px solid var(--divider-color); }
.tabbar .gear.on { border-color: transparent; }
.pane { padding:16px; flex:1; }
.pane.hide { display:none; }
.dock { position:sticky; bottom:0; z-index:2; display:flex; flex-wrap:wrap; align-items:center; gap:8px; border-top:1px solid var(--divider-color);
  padding:10px 14px calc(10px + var(--safe-area-inset-bottom, 0px));
  background: var(--card-background-color); border-radius: 0 0 var(--fe-r) var(--fe-r); }
.dock canvas.mini { display:none; width:40px; height:40px; border-radius:8px; flex:none; cursor:pointer; }
@media (max-width: 600px) {
  .dock { flex-wrap:nowrap; gap:6px; padding:8px 10px calc(8px + var(--safe-area-inset-bottom, 0px)); border-radius:0; }
  .dock canvas.mini { display:block; }
  .dock .grow { display:none; }
  .dock select { flex:1; min-width:0; }
  .dock #save { width:var(--fe-ctl-h); padding:0; }
  .dock .wide { display:none; }
  .grid-cards .tile .d { display:none; }
  .grid-cards { grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); }
  .pane { padding:12px; }
}
.dock .grow { flex:1; min-width:120px; font-size:13px; color: var(--secondary-text-color); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.dock.hide { display:none; }
button.act, button.sec, button.warn { display:inline-flex; align-items:center; justify-content:center; gap:6px; border:none; border-radius:var(--fe-ctl-r);
  height:var(--fe-ctl-h); padding:0 14px; font-size:14px; font-family:inherit; white-space:nowrap;
  cursor:pointer; font-weight:500; }
button.act { background: var(--primary-color); color: var(--text-primary-color, #fff); }
button.sec { background: var(--secondary-background-color); color: var(--primary-text-color); }
button.warn { background: var(--error-color, #c62828); color:#fff; }
button.act ha-icon, button.sec ha-icon, button.warn ha-icon { --mdc-icon-size:18px; }
button:disabled { opacity:.45; cursor:default; }
button.link { background:none; border:none; color: var(--primary-color); cursor:pointer; padding:0; font: inherit; }
textarea, input[type=text], input[type=number], input[type=time], input[type=search], select { font: inherit; font-size:14px; color: var(--primary-text-color);
  background: var(--secondary-background-color); border:1px solid var(--divider-color); border-radius:var(--fe-ctl-r); height:var(--fe-ctl-h); padding:0 10px; }
textarea { width:100%; height:auto; min-height:72px; padding:8px 10px; resize:vertical; line-height:1.4; }
textarea:focus, input:focus, select:focus { outline:none; border-color: var(--primary-color); }
input[type=number] { width:76px; }
input[type=range] { accent-color: var(--primary-color); }
input[type=checkbox] { accent-color: var(--primary-color); width:16px; height:16px; vertical-align:middle; }
.field { display:grid; grid-template-columns: 130px 1fr; gap:8px 12px; align-items:center; margin:10px 0; }
.field > label, .lbl { font-size:13px; color: var(--secondary-text-color); }
@media (max-width: 600px) { .field { grid-template-columns: 1fr; gap:4px; } }
.row { display:flex; flex-wrap:wrap; align-items:center; gap:8px 12px; margin:10px 0; }
.rng { display:flex; align-items:center; gap:10px; } .rng input { flex:1; max-width:260px; } .rng output { min-width:44px; font-size:13px; font-variant-numeric: tabular-nums; }
.chips { display:flex; flex-wrap:wrap; gap:6px; }
.moods { display:grid; grid-template-columns:repeat(auto-fill, minmax(96px, 1fr)); gap:8px; }
.mood { display:flex; flex-direction:column; gap:6px; padding:6px; border:2px solid var(--divider-color); border-radius:12px; background:none; color:var(--primary-text-color); font:inherit; font-size:13px; text-align:left; cursor:pointer; }
.mood i { display:block; height:36px; border-radius:7px; }
.mood[aria-pressed=true] { border-color:var(--primary-color); font-weight:600; }
.mood:focus-visible { outline:2px solid var(--primary-color); outline-offset:2px; }
.chip { width:26px; height:26px; border-radius:50%; border:2px solid rgba(127,127,127,.25); cursor:pointer; padding:0; transition: transform .1s; }
.chip.on { border-color: var(--primary-text-color); transform: scale(1.15); box-shadow: 0 0 0 2px var(--card-background-color) inset; }
.chip.rainbow { background: conic-gradient(red, yellow, lime, cyan, blue, magenta, red); }
.chip.offc { background: #111; border:2px dashed #666; }
.chip.offc.on { border-style:solid; border-color: var(--primary-text-color); }
.seg { display:inline-flex; flex-wrap:wrap; border:1px solid var(--divider-color); border-radius:var(--fe-ctl-r); overflow:hidden; }
.seg button { background:none; border:none; height:calc(var(--fe-ctl-h) - 2px); padding:0 13px; cursor:pointer; color: var(--primary-text-color); font-size:14px; font-family:inherit; }
.seg button + button { border-left:1px solid var(--divider-color); }
.seg button.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
.filters { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:12px; align-items:center; }
.fchip { display:inline-flex; align-items:center; gap:4px; border:1px solid var(--divider-color); background:none; color: var(--primary-text-color); border-radius:var(--fe-ctl-r);
  height:var(--fe-ctl-h); padding:0 12px; font-size:14px; font-family:inherit; cursor:pointer; }
.fchip.on { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
.fchip .n { opacity:.6; margin-left:4px; font-size:11px; }
.hint { font-size:12px; color: var(--secondary-text-color); line-height:1.5; }
.muted { color: var(--secondary-text-color); }
h3 { font-size:15px; font-weight:500; margin:18px 0 8px; }
h3:first-child { margin-top:0; }
.grid-cards { display:grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap:10px; }
.grid-thumbs { display:grid; grid-template-columns: repeat(auto-fill, minmax(92px, 1fr)); gap:8px; }
.tile { position:relative; border-radius:var(--fe-box-r); background: var(--secondary-background-color); border:2px solid transparent; cursor:pointer; padding:6px;
  display:flex; flex-direction:column; gap:6px; text-align:left; color: inherit; font: inherit; transition: border-color .12s, transform .12s; }
.tile:hover { transform: translateY(-1px); }
.tile.on { border-color: var(--primary-color); }
.tile canvas { width:100%; aspect-ratio:1; border-radius:6px; display:block; }
.tile .t { display:flex; align-items:center; gap:6px; font-size:13px; font-weight:500; line-height:18px; min-width:0; }
.tile .t ha-icon { --mdc-icon-size:16px; flex:none; display:flex; opacity:.7; }
.tile .t span { min-width:0; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.tile .d { font-size:11px; color: var(--secondary-text-color); line-height:1.35; display:-webkit-box; -webkit-box-orient:vertical; -webkit-line-clamp:3; overflow:hidden; }
.tile .tune { margin-top:auto; display:flex; align-items:center; gap:4px; font-size:11px; color: var(--primary-color); }
.tile .tune ha-icon { --mdc-icon-size:14px; display:flex; }
.tile .corner { position:absolute; top:10px; right:10px; display:flex; gap:4px; }
.tag { font-size:10px; padding:2px 6px; border-radius:6px; background: rgba(0,0,0,.55); color:#fff; text-transform:uppercase; letter-spacing:.04em; }
.tag.smooth { background: rgba(46,125,50,.85); }
.tag.anim { background: rgba(2,136,209,.85); }
.paramsbox { margin-top:14px; padding:14px; border-radius:var(--fe-box-r); background: var(--secondary-background-color); }
.paramsbox h3 { margin-top:0; display:flex; align-items:center; gap:8px; }
.paramsbox.inline { grid-column:1 / -1; margin:2px 0 6px; position:relative; border:2px solid var(--primary-color); }
.paramsbox.inline::before { content:""; position:absolute; top:-9px; left:calc(var(--arrow-x, 40px) - 8px); width:14px; height:14px;
  background: var(--secondary-background-color); border-left:2px solid var(--primary-color); border-top:2px solid var(--primary-color); transform:rotate(45deg); }
.paramsbox .pfields { display:grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap:4px 22px; margin-top:6px; }
.paramsbox .iconbtn { background:none; border:none; color:inherit; cursor:pointer; padding:4px; display:flex; opacity:.7; }
.paramsbox .iconbtn:hover { opacity:1; }
.paramsbox .field { grid-template-columns: 110px 1fr; }
.paramsbox .seg { border:none; border-radius:0; overflow:visible; gap:6px; }
.paramsbox .seg button { border:1px solid var(--divider-color); border-radius:var(--fe-ctl-r); padding:0 12px; }
.paramsbox .seg button + button { border-left:1px solid var(--divider-color); }
.paramsbox .seg button.on { border-color: var(--primary-color); }
@media (max-width: 600px) { .paramsbox .field { grid-template-columns: 1fr; } }
.empty { text-align:center; padding:36px 12px; color: var(--secondary-text-color); }
.empty ha-icon { --mdc-icon-size:40px; opacity:.5; display:block; margin:0 auto 8px; }
.drop { border:2px dashed var(--divider-color); border-radius:var(--fe-box-r); padding:26px; text-align:center; cursor:pointer; color: var(--secondary-text-color); transition: border-color .15s, background .15s; }
.drop.over { border-color: var(--primary-color); background: rgba(3,169,244,.06); }
.drop ha-icon { --mdc-icon-size:36px; display:block; margin:0 auto 6px; opacity:.7; }
.toast { position:fixed; left:50%; bottom:calc(80px + var(--safe-area-inset-bottom, 0px)); transform: translateX(-50%) translateY(20px); opacity:0; transition: all .2s; z-index:20;
  background:#323232; color:#fff; padding:10px 18px; border-radius:8px; font-size:14px; box-shadow:0 3px 10px rgba(0,0,0,.3); pointer-events:none; max-width:90vw; }
.toast { border-radius:var(--fe-ctl-r); }
.toast.show { opacity:1; transform: translateX(-50%) translateY(0); }
.toast.err { background: var(--error-color, #c62828); }
.modal-bg { position:fixed; inset:0; background: rgba(0,0,0,.45); z-index:30; display:flex; align-items:center; justify-content:center;
  padding:16px 16px calc(16px + var(--safe-area-inset-bottom, 0px)); }
.modal { background: var(--card-background-color); border-radius:16px; padding:20px; width:min(420px, 100%); box-shadow: 0 10px 30px rgba(0,0,0,.4); }
.modal h2 { margin:0 0 12px; font-size:18px; font-weight:500; }
.modal .btns { display:flex; justify-content:flex-end; gap:8px; margin-top:16px; }
.modal input[type=text] { width:100%; }
.modal.wide { width:min(620px, 100%); max-height:calc(100vh - 32px); overflow:auto; }
.vedit { display:grid; grid-template-columns: minmax(180px, 250px) minmax(0, 1fr); gap:16px; align-items:start; margin-top:12px; }
.vedit input[type=number] { width:64px; }
@media (max-width: 560px) { .vedit { grid-template-columns: 1fr; } .vedit canvas.grid { max-width:260px; margin:0 auto; } }
.viewrow { display:flex; align-items:center; gap:8px; font-size:12px; color: var(--secondary-text-color); margin-top:-4px; }
.viewrow ha-icon { --mdc-icon-size:16px; }
.viewrow .grow { flex:1; min-width:0; }
.viewrow .link { font-size:12px; }
.list { display:flex; flex-direction:column; gap:6px; }
.li { display:flex; align-items:center; gap:10px; padding:8px; border-radius:var(--fe-box-r); background: var(--secondary-background-color); border:2px solid transparent; }
.li.on { border-color: var(--primary-color); }
.li.off { opacity:.55; }
.li canvas { width:42px; height:42px; border-radius:6px; flex:none; }
.li .grow { flex:1; min-width:0; }
.li .t { font-size:14px; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.li .d { font-size:12px; color: var(--secondary-text-color); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.swatch { width:12px; height:12px; border-radius:3px; flex:none; }
.switch { position:relative; width:40px; height:22px; flex:none; display:inline-block; }
.switch input { opacity:0; width:0; height:0; }
.switch span { position:absolute; inset:0; border-radius:11px; background: var(--disabled-color, #888); cursor:pointer; transition:.15s; }
.switch span::before { content:""; position:absolute; width:16px; height:16px; left:3px; top:3px; border-radius:50%; background:#fff; transition:.15s; }
.switch input:checked + span { background: var(--primary-color); }
.switch input:checked + span::before { transform: translateX(18px); }
.plgrid { display:grid; grid-template-columns: minmax(180px, 240px) minmax(0, 1fr); gap:14px; }
/* A step keeps its name readable: on a narrow card its controls wrap under it. */
#pl_steps .li { flex-wrap:wrap; }
#pl_steps .li .grow { min-width:120px; }
@media (max-width: 700px) { .plgrid { grid-template-columns: 1fr; } }
.editor { display:grid; grid-template-columns: minmax(220px, 420px) 1fr; gap:16px; }
@media (max-width: 1100px) { .editor { grid-template-columns: 1fr; } .editor canvas.grid { max-width:420px; } }
/* Music (songs.js) */
.piece { display:grid; grid-template-columns: 132px minmax(0, 1fr); gap:14px; padding:12px; border-radius:var(--fe-box-r); background: var(--secondary-background-color); }
.pieces { display:grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap:12px; margin:10px 0 18px; }
.piece .shot { padding:0; border:0; border-radius:8px; background:#07080b; cursor:pointer; align-self:start; aspect-ratio:1; overflow:hidden; }
.piece .shot canvas { width:100%; height:100%; display:block; }
.piece .shot:disabled { cursor:default; opacity:1; background:#07080b; }
.piece.off .shot, .piece.off p { opacity:.45; }
.piece .head { display:flex; align-items:center; gap:10px; }
.piece h4 { flex:1; margin:0; font-size:15px; min-width:0; overflow-wrap:anywhere; }
.piece p { margin:6px 0; font-size:13px; line-height:1.45; }
@media (max-width: 420px) { .pieces { grid-template-columns: minmax(0, 1fr); } .piece { grid-template-columns: 96px minmax(0, 1fr); } }
.facts { display:grid; gap:0; }
.fact { display:grid; grid-template-columns: 130px minmax(110px, 180px) minmax(0, 1fr); gap:12px; align-items:center; padding:9px 0; border-bottom:1px solid var(--divider-color); font-size:14px; min-height:24px; }
.fact.headrow { font-size:12px; color: var(--secondary-text-color); padding:4px 0; }
.fact .k { font-weight:500; }
.fact .v { font-variant-numeric: tabular-nums; }
@media (max-width: 560px) { .fact { grid-template-columns: 96px minmax(0, 1fr); gap:4px 10px; } .fact .w { grid-column: 1 / -1; color: var(--secondary-text-color); } .fact.headrow { display:none; } }
.swatches { display:inline-flex; gap:3px; vertical-align:middle; margin:0 6px 0 2px; }
.swatches i { width:16px; height:16px; border-radius:4px; }
.meter { display:inline-block; vertical-align:middle; width:100%; max-width:160px; height:8px; border-radius:4px; background: var(--divider-color); overflow:hidden; }
.meter i { display:block; height:100%; width:0; border-radius:4px; background: var(--primary-color); transition: width .9s linear; }
.also { display:flex; flex-wrap:wrap; gap:8px 18px; margin:10px 0 4px; font-size:12px; color: var(--secondary-text-color); }
.also .meter { width:56px; margin-left:6px; }
.parts { position:relative; display:flex; gap:2px; margin:12px 0 4px; }
.parts span { min-width:0; padding:4px 5px; font-size:11px; border-radius:4px; background: var(--secondary-background-color); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.parts span.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
.parts .needle { position:absolute; top:-3px; bottom:-3px; width:2px; background: var(--primary-text-color); }
.diary { list-style:none; margin:0; padding:0; max-height:320px; overflow:auto; }
.diary li { display:flex; gap:12px; padding:7px 0; border-bottom:1px solid var(--divider-color); font-size:14px; line-height:1.4; }
.diary time { flex:none; width:38px; font-variant-numeric: tabular-nums; color: var(--secondary-text-color); }
@media (prefers-reduced-motion: reduce) { .meter i { transition:none; } }
/* Sync (sync.js): green, amber and red only say fine, take a look and problem, always with their own icon */
#mu_step h3 { margin:24px 0 6px; }
.lamp { flex:none; line-height:0; --mdc-icon-size:22px; color: var(--secondary-text-color); }
.lamp.ok { color: var(--success-color, #43a047); } .lamp.warn { color: var(--warning-color, #ffa600); } .lamp.bad { color: var(--error-color, #db4437); }
.verdict { display:flex; align-items:center; gap:14px; padding:14px; margin:12px 0; border-radius:var(--fe-box-r); background: var(--secondary-background-color); border-left:4px solid var(--divider-color); }
.verdict.ok { border-left-color: var(--success-color, #43a047); } .verdict.warn { border-left-color: var(--warning-color, #ffa600); } .verdict.bad { border-left-color: var(--error-color, #db4437); }
.verdict .say { font-size:17px; font-weight:500; line-height:1.35; }
.verdict .big { flex:none; font-size:26px; font-weight:600; font-variant-numeric: tabular-nums; white-space:nowrap; }
.verdict .grow, .advice .grow { flex:1; min-width:0; }
.stepchart { position:relative; padding-left:84px; margin:4px 0 14px; font-size:11px; color: var(--secondary-text-color); }
.stepchart svg { display:block; width:100%; height:96px; }
.stepchart .axis { position:absolute; left:0; top:0; height:96px; width:78px; display:flex; flex-direction:column; justify-content:space-between; text-align:right; }
.stepchart .when { display:flex; justify-content:space-between; margin-top:2px; }
.stepchart .band { fill: var(--divider-color); opacity:.45; }
.stepchart .zero { stroke: var(--secondary-text-color); stroke-width:1; vector-effect:non-scaling-stroke; }
.stepchart polyline { fill:none; stroke: var(--primary-color); stroke-width:2; vector-effect:non-scaling-stroke; }
.stepchart .dot { stroke: var(--primary-color); stroke-width:8; stroke-linecap:round; vector-effect:non-scaling-stroke; }
.stepchart .hit { fill:transparent; }
.advice { list-style:none; margin:0 0 8px; padding:0; }
.advice li { display:flex; align-items:center; flex-wrap:wrap; gap:8px 12px; padding:10px 0; border-bottom:1px solid var(--divider-color); font-size:14px; line-height:1.4; }
.advice .grow { min-width:200px; }
.part, .dev { display:grid; gap:4px 12px; align-items:start; padding:10px 0; border-bottom:1px solid var(--divider-color); font-size:14px; line-height:1.4; }
.part { grid-template-columns: 22px minmax(110px, 170px) minmax(0, 1fr); }
.dev { grid-template-columns: 22px minmax(120px, 210px) minmax(0, 1fr) 180px; align-items:center; }
.part .who, .dev .who { min-width:0; overflow-wrap:anywhere; }
.dev .who .hint { display:block; margin:0; }
.part .what .hint { margin:2px 0 0; }
.dev .num { font-variant-numeric: tabular-nums; }
.pings { width:100%; height:26px; display:block; border-bottom:1px solid var(--divider-color); }
.pings rect { fill: var(--primary-color); } .pings rect.lost { fill: var(--error-color, #db4437); }
.happened time { width:64px; }
.happened ha-icon { flex:none; --mdc-icon-size:18px; color: var(--secondary-text-color); }
.happened .warn ha-icon { color: var(--warning-color, #ffa600); } .happened .bad ha-icon { color: var(--error-color, #db4437); }
@media (max-width: 640px) {
  .part, .dev { grid-template-columns: 22px minmax(0, 1fr); } .part .what, .dev .num, .dev .pings { grid-column:2; }
  .verdict { flex-wrap:wrap; } .verdict .grow { flex-basis:200px; } .verdict .big { margin-left:36px; } .stepchart .dot { stroke-width:5; }
}
.songrow { border-bottom:1px solid var(--divider-color); padding:10px 0; margin:0; }
.songname { flex:1 1 160px; min-width:0; overflow-wrap:anywhere; }
.songacts { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.songacts select { max-width:100%; }
.choices { display:grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap:8px; margin:8px 0 4px; }
.choice { display:flex; flex-direction:column; gap:2px; text-align:left; padding:9px 12px; border-radius:var(--fe-box-r); border:2px solid transparent; cursor:pointer;
  background: var(--secondary-background-color); color:inherit; font:inherit; min-width:0; overflow-wrap:anywhere; }
.choice.on { border-color: var(--primary-color); }
.choice:disabled { opacity:1; }
.choice:disabled .t { opacity:.55; }
.choice .t { display:flex; flex-wrap:wrap; align-items:center; gap:4px 8px; font-size:14px; font-weight:500; }
.choice .d { font-size:12px; line-height:1.4; color: var(--secondary-text-color); }
.choice .plays { font-size:11px; padding:1px 7px; border-radius:6px; background: var(--primary-color); color: var(--text-primary-color, #fff); }
.songplayer { display:flex; flex-direction:column; gap:10px; }
.songplayer .head { display:flex; align-items:center; gap:8px; }
.songplayer h2 { flex:1; margin:0; min-width:0; overflow-wrap:anywhere; }
.songplayer canvas.grid { width:min(100%, 62vh); margin:0 auto; }
.songplayer .bar { display:flex; align-items:center; gap:10px; }
.songplayer .bar input { flex:1; min-width:0; }
.songplayer output { font-size:13px; font-variant-numeric: tabular-nums; }
/* the lamps of the room (room_lamps.js) */
.rlamps { border-top:1px solid var(--divider-color); }
.rlamp { display:grid; grid-template-columns: minmax(0, 1fr) minmax(0, 230px); gap:8px 12px; align-items:center; padding:10px 0; border-bottom:1px solid var(--divider-color); }
.rlamp .who { min-width:0; overflow-wrap:anywhere; } .rlamp .who b { font-weight:500; } .rlamp .who .hint { display:block; }
.rlamp .set, .rlamp details { grid-column:1 / -1; }
.rlamp .set { display:flex; flex-wrap:wrap; gap:8px 14px; align-items:end; }
.rlamp .set label { display:flex; flex-direction:column; gap:3px; font-size:13px; color: var(--secondary-text-color); }
.rlamp .set .wide { flex:1 1 200px; max-width:360px; }
.rlamp .set .tick { flex-direction:row; align-items:center; gap:7px; min-height:var(--fe-ctl-h); }
.rlamp input[type=text], .rlamp input[type=number], .rlamp select { font-size:16px; width:100%; min-width:0; } .rlamp .set input[type=number] { width:96px; }
.rlamp .rng input { width:150px; }
.rlamp summary { cursor:pointer; font-size:13px; color: var(--secondary-text-color); padding:4px 0; }
#roomlamps { margin-top:18px; } #roomlamps .bad { color: var(--error-color, #c62828); }
@media (max-width: 600px) { .rlamp { grid-template-columns: 1fr; } .rlamp .set .wide { max-width:none; } }
.hide { display:none !important; }
kbd { font-size:11px; padding:1px 5px; border-radius:4px; border:1px solid var(--divider-color); background: var(--secondary-background-color); }
`;

/** Small modal dialog. fields: [{key,label,type,value}] → resolves to values or null. */
export function dialog(root, { heading, body = "", fields = [], ok = "OK", danger = false }) {
  return new Promise((resolve) => {
    const bg = document.createElement("div");
    bg.className = "modal-bg";
    bg.innerHTML = `<div class="modal" role="dialog"><h2>${esc(heading)}</h2>${body ? `<div class="hint" style="font-size:14px">${body}</div>` : ""}
      ${fields
        .map((f) =>
          f.type === "checkbox"
            ? `<div class="row"><label><input type="checkbox" data-k="${f.key}" ${f.value ? "checked" : ""}> ${esc(f.label)}</label></div>`
            : f.type === "select"
              ? `<div style="margin-top:12px"><div class="lbl" style="margin-bottom:4px">${esc(f.label)}</div><select data-k="${f.key}" style="width:100%">${f.options
                  .map(([v, l]) => `<option value="${esc(v)}" ${v === f.value ? "selected" : ""}>${esc(l)}</option>`)
                  .join("")}</select></div>`
              : f.type === "number"
                ? `<div style="margin-top:12px"><div class="lbl" style="margin-bottom:4px">${esc(f.label)}</div><input type="number" data-k="${f.key}" value="${esc(f.value ?? "")}" min="${f.min ?? ""}" max="${f.max ?? ""}"></div>`
                : `<div style="margin-top:12px"><div class="lbl" style="margin-bottom:4px">${esc(f.label)}</div><input type="text" data-k="${f.key}" value="${esc(f.value ?? "")}" maxlength="${f.maxlength ?? 80}"></div>`,
        )
        .join("")}
      <div class="btns"><button class="sec" data-r="0">Cancel</button><button class="${danger ? "warn" : "act"}" data-r="1">${esc(ok)}</button></div></div>`;
    const done = (yes) => {
      const out = {};
      bg.querySelectorAll("[data-k]").forEach((i) => (out[i.dataset.k] = i.type === "checkbox" ? i.checked : i.value.trim()));
      bg.remove();
      resolve(yes ? out : null);
    };
    bg.addEventListener("click", (ev) => {
      if (ev.target === bg) done(false);
      const r = ev.target.closest("[data-r]");
      if (r) done(r.dataset.r === "1");
    });
    bg.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") done(false);
      if (ev.key === "Enter" && ev.target.tagName === "INPUT") done(true);
    });
    root.appendChild(bg);
    (bg.querySelector("input[type=text]") || bg.querySelector("[data-r='1']")).focus();
  });
}

/** Base for the page's tabs. A tab draws its pane, and may offer an action for the shared bar. */
export class Tab {
  static id = "";
  static label = "";
  static icon = "mdi:circle";
  static dock = true;
  constructor(app) {
    this.app = app;
  }
  $(sel) {
    return this.pane.querySelector(sel);
  }
  $$(sel) {
    return [...this.pane.querySelectorAll(sel)];
  }
  html() {
    return "";
  }
  mount() {}
  show() {}
  hide() {}
  action() {
    return null;
  }
  describe() {
    return "";
  }
  changed() {
    if (this.app.current === this) this.app.updateDock();
  }
}

export function rangeHtml(id, { min, max, step = 1, value, unit = "" }) {
  return `<div class="rng"><input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${value}"><output id="${id}_o">${value}${unit}</output></div>`;
}
export function wireRange(root, id, onInput, unit = "", fmt = (v) => v) {
  const el = root.querySelector(`#${id}`);
  const out = root.querySelector(`#${id}_o`);
  el.addEventListener("input", () => {
    out.textContent = fmt(el.value) + unit;
    onInput(Number(el.value), false);
  });
  el.addEventListener("change", () => onInput(Number(el.value), true));
  return el;
}
