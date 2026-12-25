// Curtain Studio – tabs that make something to show: effects, gallery, text, image, draw, clock, home, built-in scenes.
const V = new URL(import.meta.url).search;
const ui = await import(new URL(`./ui.js${V}`, import.meta.url).href);
const {
  Tab, OFF, WHITE, W, H, BLANK, NAMED, LedGrid, thumb, animate, debounce, esc, title, css, chipsHtml, segHtml, wireControls,
  setSeg, movementSelect, rangeHtml, wireRange, MOVEMENT_LABELS, gridView, audienceFrame, asBytes,
} = ui;
// A drawing stays where it is drawn on a curtain with a visible area (docs/adr/009).
const AS_DRAWN = { size: "original", x: 0, y: 0 };

const clone = (o) => JSON.parse(JSON.stringify(o));
const { HomeTab } = await import(new URL(`./tabs_home.js${V}`, import.meta.url).href);

// ===================================================================== Effects
class EffectsTab extends Tab {
  static id = "effects";
  static label = "Effects";
  static icon = "mdi:creation";
  constructor(app) {
    super(app);
    this.filter = "all";
    this.sel = null;
    this.params = {};
    this.cache = {};
    this.preview = debounce(() => this.sel && this.app.previewAction(this.action(), { label: this.sel.name }), 300);
  }
  html() {
    return `<div class="filters" id="ef_f">
        <button class="fchip on" data-f="all">All</button>
        <button class="fchip" data-f="live" title="Drawn by Home Assistant, frame by frame">Animated</button>
        <button class="fchip" data-f="smooth" title="The curtain moves the picture itself – perfectly smooth">Smooth</button>
      </div>
      <div class="grid-cards" id="ef_grid"><div class="hint">Loading effects…</div></div>
      <div class="paramsbox inline hide" id="ef_params"></div>
      <p class="hint" style="margin-top:14px"><b>Animated</b> effects are drawn in Home Assistant and sent frame by frame (about 1 frame a second when much changes).
      <b>Smooth</b> effects send one picture and the curtain animates it by itself.</p>`;
  }
  async mount() {
    const cat = await this.app.catalogue;
    this.effects = cat.effects;
    this.palettes = cat.palettes;
    this.$("#ef_f").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-f]");
      if (!b) return;
      this.filter = b.dataset.f;
      this.$$("#ef_f .fchip").forEach((c) => c.classList.toggle("on", c === b));
      this._grid();
    });
    this._grid();
  }
  show() {
    if (this.sel) this.preview();
  }
  _grid() {
    const list = this.effects.filter((e) => this.filter === "all" || e.kind === this.filter);
    const grid = this.$("#ef_grid");
    grid.innerHTML = list
      .map(
        (e) => `<button class="tile ${this.sel?.id === e.id ? "on" : ""}" data-id="${e.id}">
          <canvas></canvas>
          <div class="corner">${e.kind === "smooth" ? `<span class="tag smooth">smooth</span>` : ""}</div>
          <div class="t"><ha-icon icon="${e.icon}"></ha-icon><span>${esc(e.name)}</span></div>
          <div class="d">${esc(e.description)}</div>
          ${e.params.length ? `<div class="tune"><ha-icon icon="mdi:tune-variant"></ha-icon>${e.params.length} setting${e.params.length > 1 ? "s" : ""}</div>` : ""}</button>`,
      )
      .join("");
    grid.querySelectorAll(".tile").forEach((tile) => {
      const e = this.effects.find((x) => x.id === tile.dataset.id);
      const canvas = tile.querySelector("canvas");
      this._thumb(e).then((res) => res && thumb(canvas, res.frames[Math.min(res.frames.length - 1, e.kind === "live" ? 8 : 0)]));
      let stop = null;
      tile.addEventListener("mouseenter", async () => {
        const res = await this._thumb(e);
        if (res) stop = animate(canvas._grid || thumb(canvas, res.frames[0]), res.frames, res.durations, 120);
      });
      tile.addEventListener("mouseleave", () => {
        stop?.();
        stop = null;
      });
      tile.addEventListener("click", () => this.select(e));
    });
    if (!this._ro) {
      // Keep the settings under the selected tile's row when the grid reflows.
      this._ro = new ResizeObserver(debounce(() => this._placeParams(false), 100));
      this._ro.observe(grid);
    }
    this._placeParams(false);
  }
  _placeParams(scroll) {
    const grid = this.$("#ef_grid");
    const box = this.$("#ef_params");
    const tile = this.sel && !this.paramsClosed && grid.querySelector(`.tile[data-id="${this.sel.id}"]`);
    if (!tile) {
      box.classList.add("hide");
      if (box.parentNode === grid) grid.after(box);
      return;
    }
    box.classList.remove("hide");
    // The last tile in the selected tile's row; the settings open right below it.
    const tiles = [...grid.querySelectorAll(".tile")];
    const top = tile.offsetTop;
    let last = tile;
    for (const t of tiles.slice(tiles.indexOf(tile) + 1)) {
      if (t.offsetTop !== top) break;
      last = t;
    }
    if (last.nextElementSibling !== box) last.after(box);
    const col = tile.offsetLeft + tile.offsetWidth / 2 - box.offsetLeft;
    box.style.setProperty("--arrow-x", `${Math.max(20, col)}px`);
    if (scroll) box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  _thumb(e) {
    if (!this.cache[e.id])
      this.cache[e.id] = this.app
        .ws({ type: "curtain_studio/preview_action", action: { type: "effect", effect: e.id }, frames: 24 }, { quiet: true })
        .catch(() => null);
    return this.cache[e.id];
  }
  select(e, params = null) {
    this.sel = e;
    this.paramsClosed = false;
    this.params = {};
    for (const p of e.params) this.params[p.key] = p.default;
    if (params) Object.assign(this.params, params);
    this.$$("#ef_grid .tile").forEach((t) => t.classList.toggle("on", t.dataset.id === e.id));
    this._paramsForm();
    this._placeParams(true);
    this.preview();
    this.changed();
  }
  _paramsForm() {
    const e = this.sel;
    const box = this.$("#ef_params");
    const field = (p) => {
      const v = this.params[p.key];
      let input;
      if (p.kind === "int") input = rangeHtml(`ep_${p.key}`, { min: p.min, max: p.max, value: v });
      else if (p.kind === "bool")
        input = `<label class="switch"><input type="checkbox" id="ep_${p.key}" ${v ? "checked" : ""}><span></span></label>`;
      else if (p.kind === "choice") input = segHtml(`ep_${p.key}`, p.options.map((o) => [o, title(o)]), v);
      else if (p.kind === "palette") {
        const pals = p.options.filter((o) => this.palettes[o]);
        const cols = p.options.filter((o) => !this.palettes[o]);
        input = `<div class="chips" data-pal="${p.key}">${pals
          .map((name) => {
            const stops = this.palettes[name].map((b) => css(b)).join(",");
            return `<button class="fchip ${v === name ? "on" : ""}" data-c="${name}" style="padding:4px 10px 4px 6px;display:inline-flex;gap:6px;align-items:center">
              <span style="width:28px;height:12px;border-radius:6px;background:linear-gradient(90deg,${stops})"></span>${title(name)}</button>`;
          })
          .join("")}</div><div style="margin-top:6px">${chipsHtml(`ep_${p.key}`, v, { colors: cols })}</div>`;
      } else if (p.kind === "color") input = chipsHtml(`ep_${p.key}`, v, { colors: p.options });
      return `<div class="field"><label>${esc(p.label)}</label><div>${input}</div></div>`;
    };
    box.innerHTML = `<h3><ha-icon icon="${e.icon}"></ha-icon>${esc(e.name)}
        <span class="tag ${e.kind === "smooth" ? "smooth" : ""}" style="margin-left:4px">${e.kind === "smooth" ? "smooth" : "animated"}</span>
        <span style="flex:1"></span><button class="link" id="ep_reset">Reset</button>
        <button class="iconbtn" id="ep_close" title="Close"><ha-icon icon="mdi:close"></ha-icon></button></h3>
      <div class="hint">${esc(e.description)}</div>
      ${e.params.length ? `<div class="pfields">${e.params.map(field).join("")}</div>` : `<div class="hint" style="margin-top:8px">This effect has no settings.</div>`}`;
    box.querySelector("#ep_close").addEventListener("click", () => {
      this.paramsClosed = true;
      this._placeParams(false);
    });
    const set = (key, value) => {
      this.params[key] = value;
      this.preview();
      this.changed();
    };
    for (const p of e.params) {
      if (p.kind === "int") wireRange(box, `ep_${p.key}`, (v) => set(p.key, v));
      if (p.kind === "bool") box.querySelector(`#ep_${p.key}`).addEventListener("change", (ev) => set(p.key, ev.target.checked));
    }
    wireControls(box, (name, value) => {
      const key = name.replace(/^ep_/, "");
      if (key === name) return;
      box.querySelectorAll(`[data-pal="${key}"] .fchip`).forEach((c) => c.classList.remove("on"));
      set(key, value);
    });
    box.querySelectorAll("[data-pal]").forEach((pal) =>
      pal.addEventListener("click", (ev) => {
        const b = ev.target.closest("[data-c]");
        if (!b) return;
        pal.querySelectorAll(".fchip").forEach((c) => c.classList.toggle("on", c === b));
        box.querySelectorAll(`[data-chips="ep_${pal.dataset.pal}"] .chip`).forEach((c) => c.classList.remove("on"));
        set(pal.dataset.pal, b.dataset.c);
      }),
    );
    box.querySelector("#ep_reset").addEventListener("click", () => this.select(e));
  }
  action() {
    return this.sel ? { type: "effect", effect: this.sel.id, params: { ...this.params } } : null;
  }
  describe() {
    return this.sel ? this.sel.name : "";
  }
  get emptyText() {
    return "Pick an effect";
  }
  load(action) {
    const e = this.effects?.find((x) => x.id === action.effect);
    if (e) this.select(e, action.params || {});
  }
}

// ===================================================================== Gallery
class GalleryTab extends Tab {
  static id = "gallery";
  static label = "Gallery";
  static icon = "mdi:image-multiple";
  constructor(app) {
    super(app);
    this.cat = "all";
    this.q = "";
    this.sel = null;
    this.movement = "still";
    this.speed = 40;
  }
  html() {
    return `<div class="filters" id="ga_f"></div>
      <div class="grid-thumbs" id="ga_grid"><div class="hint">Loading…</div></div>
      <div class="paramsbox hide" id="ga_opts"></div>`;
  }
  async mount() {
    const cat = await this.app.catalogue;
    this.entries = cat.gallery;
    this.categories = cat.categories;
    const count = (c) => this.entries.filter((e) => c === "all" || e.category === c).length;
    this.$("#ga_f").innerHTML =
      [["all", "All"], ...Object.entries(this.categories)]
        .map(([k, l]) => `<button class="fchip ${k === this.cat ? "on" : ""}" data-f="${k}">${esc(l)}<span class="n">${count(k)}</span></button>`)
        .join("") + `<input type="search" id="ga_q" placeholder="Search…" style="margin-left:auto;width:150px">`;
    this.$("#ga_f").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-f]");
      if (!b) return;
      this.cat = b.dataset.f;
      this.$$("#ga_f .fchip").forEach((c) => c.classList.toggle("on", c === b));
      this._grid();
    });
    this.$("#ga_q").addEventListener("input", (ev) => {
      this.q = ev.target.value.toLowerCase();
      this._grid();
    });
    this._grid();
  }
  show() {
    if (this.sel) this._preview();
  }
  _grid() {
    const list = this.entries.filter(
      (e) => (this.cat === "all" || e.category === this.cat) && (!this.q || e.name.toLowerCase().includes(this.q) || e.id.includes(this.q)),
    );
    const grid = this.$("#ga_grid");
    if (!list.length) {
      grid.innerHTML = `<div class="empty" style="grid-column:1/-1">Nothing matches “${esc(this.q)}”.</div>`;
      return;
    }
    grid.innerHTML = list
      .map(
        (e) => `<button class="tile ${this.sel?.id === e.id ? "on" : ""}" data-id="${e.id}" title="${esc(e.name)}"><canvas></canvas>
        ${e.frames.length > 1 ? `<div class="corner"><span class="tag anim">${e.frames.length}f</span></div>` : ""}
        <div class="t" style="font-size:12px">${esc(e.name)}</div></button>`,
      )
      .join("");
    grid.querySelectorAll(".tile").forEach((tile) => {
      const e = this.entries.find((x) => x.id === tile.dataset.id);
      const canvas = tile.querySelector("canvas");
      const g = thumb(canvas, e.frames[0]);
      if (e.frames.length > 1) {
        let stop = null;
        tile.addEventListener("mouseenter", () => (stop = animate(g, e.frames, e.durations)));
        tile.addEventListener("mouseleave", () => {
          stop?.();
          g.set(e.frames[0]);
        });
      }
      tile.addEventListener("click", () => this.select(e));
    });
  }
  select(e) {
    this.sel = e;
    this.$$("#ga_grid .tile").forEach((t) => t.classList.toggle("on", t.dataset.id === e.id));
    const box = this.$("#ga_opts");
    box.classList.remove("hide");
    const still = e.frames.length === 1;
    box.innerHTML = `<h3>${esc(e.name)} <span class="muted" style="font-weight:400;font-size:13px">· ${esc(this.categories[e.category] || "")}${still ? "" : ` · animation, ${e.frames.length} frames`}</span></h3>
      ${
        still
          ? `<div class="field"><label>Movement</label><div>${movementSelect("ga_move", this.app.info.movements, this.movement)}</div></div>
             <div class="field ${this.movement === "still" ? "hide" : ""}" id="ga_speedrow"><label>Speed</label>${rangeHtml("ga_speed", { min: 0, max: 100, value: this.speed })}</div>`
          : `<div class="hint">Animations are sent frame by frame.</div>`
      }
      <div class="row"><button class="sec" id="ga_edit"><ha-icon icon="mdi:draw"></ha-icon>Edit in Draw</button></div>`;
    box.querySelector("#ga_move")?.addEventListener("change", (ev) => {
      this.movement = ev.target.value;
      box.querySelector("#ga_speedrow").classList.toggle("hide", this.movement === "still");
      this._preview();
      this.changed();
    });
    if (still) wireRange(box, "ga_speed", (v) => (this.speed = v));
    box.querySelector("#ga_edit").addEventListener("click", () =>
      this.app.openTab("draw", { frames: e.frames, durations: e.durations, name: e.name }),
    );
    this._preview();
    this.changed();
  }
  _preview() {
    const e = this.sel;
    if (e.frames.length > 1 || this.movement === "still")
      this.app.previewFrames(e.frames, e.durations, { streamed: e.frames.length > 1, label: e.name });
    else this.app.previewAction(this.action(), { label: e.name });
  }
  action() {
    if (!this.sel) return null;
    const a = { type: "gallery", id: this.sel.id };
    if (this.sel.frames.length === 1 && this.movement !== "still") Object.assign(a, { movement: this.movement, speed: this.speed });
    return a;
  }
  describe() {
    return this.sel ? `${this.sel.name}${this.action().movement ? " · " + MOVEMENT_LABELS[this.movement] : ""}` : "";
  }
  get emptyText() {
    return "Pick a picture";
  }
}

// ======================================================================== Text
class TextTab extends Tab {
  static id = "text";
  static label = "Text";
  static icon = "mdi:format-text";
  constructor(app) {
    super(app);
    this.s = { mode: "auto", font: "normal", scale: "1", color: "white", background: "off" };
    this.preview = debounce(() => this.action() && this.app.previewAction(this.action(), { label: "Text" }), 450);
  }
  html() {
    const fonts = this.app.info.fonts;
    return `<textarea id="tx_txt" placeholder="Type a message… Polish letters and ♥ → ← ° work" maxlength="500"></textarea>
      <div class="field"><label>Mode</label>${segHtml("tx_mode", [["auto", "Auto"], ["static", "Pages"], ["scroll", "Scroll"], ["native", "Curtain scroll"]], "auto")}</div>
      <div class="field"><label>Font</label><div class="row" style="margin:0">${segHtml("tx_font", fonts.map((f) => [f, title(f)]), "normal")}
        ${segHtml("tx_scale", [["1", "1×"], ["2", "2×"]], "1")}</div></div>
      <div class="field"><label>Colour</label>${chipsHtml("tx_color", "white", { extra: ["rainbow"] })}</div>
      <div class="field"><label>Background</label>${chipsHtml("tx_bg", "off", { extra: ["off"] })}</div>
      <div class="field" data-for="scroll"><label>Scroll step</label><div class="row" style="margin:0">${rangeHtml("tx_step", { min: 1, max: 6, value: 1 })}<span class="hint">columns per frame – higher is faster but jumpier</span></div></div>
      <div class="field" data-for="static"><label>Seconds per page</label><input type="number" id="tx_hold" min="0" step="0.5" value="3"></div>
      <div class="field" data-for="native"><label>Movement</label><div class="row" style="margin:0">${movementSelect("tx_move", this.app.info.movements, "loop_left")}${rangeHtml("tx_speed", { min: 0, max: 100, value: 40 })}</div></div>
      <div class="field"><label>Repeat</label><label class="switch"><input type="checkbox" id="tx_loop"><span></span></label></div>
      <p class="hint"><b>Auto</b> shows short text as one picture and scrolls longer text. <b>Curtain scroll</b> lets the curtain move one 20 px picture by itself – silky smooth, best for a short word or an icon.</p>`;
  }
  mount() {
    wireControls(this.pane, (name, v) => {
      const key = { tx_mode: "mode", tx_font: "font", tx_scale: "scale", tx_color: "color", tx_bg: "background" }[name];
      if (!key) return;
      this.s[key] = v;
      if (key === "mode") this._rows();
      this.preview();
      this.changed();
    });
    this.$("#tx_txt").addEventListener("input", () => {
      this.preview();
      this.changed();
    });
    for (const id of ["tx_hold", "tx_move", "tx_loop"]) this.$(`#${id}`).addEventListener("change", () => this.preview());
    wireRange(this.pane, "tx_step", () => this.preview());
    wireRange(this.pane, "tx_speed", () => {});
    this._rows();
  }
  show() {
    if (this.action()) this.preview();
  }
  _rows() {
    const m = this.s.mode;
    this.$$("[data-for]").forEach((r) => r.classList.toggle("hide", !(r.dataset.for === m || (m === "auto" && r.dataset.for !== "native"))));
  }
  action() {
    const text = this.$("#tx_txt")?.value || "";
    if (!text.trim()) return null;
    return {
      type: "text",
      text,
      mode: this.s.mode,
      font: this.s.font,
      scale: Number(this.s.scale),
      color: this.s.color,
      background: this.s.background,
      step: Number(this.$("#tx_step").value) || 1,
      hold: Number(this.$("#tx_hold").value) || 0,
      loops: this.$("#tx_loop").checked ? 0 : 1,
      movement: this.$("#tx_move").value,
      speed: Number(this.$("#tx_speed").value),
    };
  }
  describe() {
    const t = this.$("#tx_txt")?.value.trim() || "";
    return `“${t.length > 28 ? t.slice(0, 27) + "…" : t}”`;
  }
  suggestName() {
    return this.$("#tx_txt")?.value.trim().slice(0, 40);
  }
  get emptyText() {
    return "Type some text";
  }
  load(a) {
    this.$("#tx_txt").value = a.text || "";
    for (const [k, id] of [["mode", "tx_mode"], ["font", "tx_font"], ["scale", "tx_scale"]]) {
      if (a[k] !== undefined) {
        this.s[k] = String(a[k]);
        setSeg(this.pane, id, a[k]);
      }
    }
    this._rows();
    this.preview();
    this.changed();
  }
}

// ======================================================================= Image
const IMG_DEFAULTS = { fit: "contain", rotate: "0", mirror: false, zoom: 1, pan_x: 0, pan_y: 0, saturation: 1.6, black: 0.2, white: 0.25, hue_shift: 0, frame_step: 1 };

class ImageTab extends Tab {
  static id = "image";
  static label = "Image / GIF";
  static icon = "mdi:image-plus";
  constructor(app) {
    super(app);
    this.o = { ...IMG_DEFAULTS };
    this.image = null;
    this.result = null;
    this.reconvert = debounce(() => this._convert(), 250);
  }
  html() {
    return `<div class="drop" id="im_drop" tabindex="0"><ha-icon icon="mdi:image-plus"></ha-icon>
        <b>Drop an image or GIF</b>, click to choose, or paste with <kbd>Ctrl</kbd>+<kbd>V</kbd>
        <div class="hint">PNG · JPG · WebP · GIF · up to 8 MB – converted to 20×20 in Home Assistant</div></div>
      <input type="file" id="im_file" accept="image/*" class="hide">
      <div id="im_tools" class="hide">
        <div class="row" id="im_info"></div>
        <h3>Framing</h3>
        <div class="field"><label>Fit</label>${segHtml("im_fit", [["contain", "Whole picture"], ["cover", "Fill"], ["stretch", "Stretch"]], "contain")}</div>
        <div class="field"><label>Rotate</label><div class="row" style="margin:0">${segHtml("im_rot", [["0", "0°"], ["90", "90°"], ["180", "180°"], ["270", "270°"]], "0")}
          <label><input type="checkbox" id="im_mirror"> Mirror</label></div></div>
        <div class="field"><label>Zoom</label>${rangeHtml("im_zoom", { min: 1, max: 8, step: 0.25, value: 1, unit: "×" })}</div>
        <div class="field" data-pan><label>Move ↔</label>${rangeHtml("im_panx", { min: -1, max: 1, step: 0.05, value: 0 })}</div>
        <div class="field" data-pan><label>Move ↕</label>${rangeHtml("im_pany", { min: -1, max: 1, step: 0.05, value: 0 })}</div>
        <h3>Colours</h3>
        <div class="field"><label>Colour boost</label>${rangeHtml("im_sat", { min: 0, max: 3, step: 0.1, value: 1.6 })}</div>
        <div class="field"><label>Dark → off</label>${rangeHtml("im_black", { min: 0, max: 0.8, step: 0.05, value: 0.2 })}</div>
        <div class="field"><label>Pale → white</label>${rangeHtml("im_white", { min: 0, max: 1, step: 0.05, value: 0.25 })}</div>
        <div class="field"><label>Shift hue</label>${rangeHtml("im_hue", { min: -180, max: 180, step: 5, value: 0, unit: "°" })}</div>
        <div id="im_anim">
          <h3>Animation</h3>
          <div class="field"><label>Use every</label><div class="row" style="margin:0">${rangeHtml("im_step", { min: 1, max: 10, value: 1 })}<span class="hint">th frame – fewer frames play closer to real time</span></div></div>
          <div class="field"><label>Seconds per frame</label><div class="row" style="margin:0"><input type="number" id="im_int" min="0" max="60" step="0.1" placeholder="GIF"><span class="hint">empty = the GIF's own timing</span></div></div>
          <div class="field"><label>Repeat</label><label class="switch"><input type="checkbox" id="im_loop" checked><span></span></label></div>
        </div>
        <div id="im_still">
          <h3>Motion</h3>
          <div class="field"><label>Movement</label><div class="row" style="margin:0">${movementSelect("im_move", this.app.info.movements)}${rangeHtml("im_speed", { min: 0, max: 100, value: 40 })}</div></div>
        </div>
        <div class="row"><button class="sec" id="im_reset"><ha-icon icon="mdi:restore"></ha-icon>Reset</button>
          <button class="sec" id="im_draw"><ha-icon icon="mdi:draw"></ha-icon>Edit in Draw</button>
          <button class="sec" id="im_new"><ha-icon icon="mdi:image-plus"></ha-icon>Other image</button></div>
      </div>
      <p class="hint">Each LED is a vivid colour, white or off – there are no shades. Bold shapes, logos, emoji and pixel art work best; photos rarely do.</p>`;
  }
  mount() {
    const drop = this.$("#im_drop");
    drop.addEventListener("click", () => this.$("#im_file").click());
    drop.addEventListener("keydown", (ev) => ev.key === "Enter" && this.$("#im_file").click());
    drop.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      drop.classList.add("over");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (ev) => {
      ev.preventDefault();
      drop.classList.remove("over");
      const f = ev.dataTransfer.files[0];
      if (f) this._load(f);
    });
    this.$("#im_file").addEventListener("change", (ev) => ev.target.files[0] && this._load(ev.target.files[0]));
    this._paste = (ev) => {
      if (this.app.current !== this) return;
      const f = [...(ev.clipboardData?.files || [])].find((x) => x.type.startsWith("image/"));
      if (f) {
        ev.preventDefault();
        this._load(f);
      }
    };
    window.addEventListener("paste", this._paste);
    wireControls(this.pane, (name, v) => {
      if (name === "im_fit") this.o.fit = v;
      else if (name === "im_rot") this.o.rotate = v;
      else return;
      this._panRows();
      this.reconvert();
    });
    this.$("#im_mirror").addEventListener("change", (ev) => {
      this.o.mirror = ev.target.checked;
      this.reconvert();
    });
    const map = { im_zoom: "zoom", im_panx: "pan_x", im_pany: "pan_y", im_sat: "saturation", im_black: "black", im_white: "white", im_hue: "hue_shift", im_step: "frame_step" };
    for (const [id, key] of Object.entries(map))
      wireRange(this.pane, id, (v, final) => {
        this.o[key] = v;
        if (id === "im_zoom") this._panRows();
        if (final) this.reconvert();
      }, id === "im_zoom" ? "×" : id === "im_hue" ? "°" : "");
    wireRange(this.pane, "im_speed", () => {});
    this.$("#im_move").addEventListener("change", () => {
      this._previewResult();
      this.changed();
    });
    this.$("#im_int").addEventListener("change", () => this._previewResult());
    this.$("#im_reset").addEventListener("click", () => this._reset());
    this.$("#im_new").addEventListener("click", () => this.$("#im_file").click());
    this.$("#im_draw").addEventListener("click", () => {
      if (!this.result) return;
      this.app.openTab("draw", { frames: this.result.frames, durations: this._durations(), name: this.image?.name });
    });
    this._panRows();
  }
  show() {
    if (this.result) this._previewResult();
  }
  _panRows() {
    const show = this.o.zoom > 1 || this.o.fit === "cover";
    this.$$("[data-pan]").forEach((r) => r.classList.toggle("hide", !show));
  }
  _reset() {
    this.o = { ...IMG_DEFAULTS };
    setSeg(this.pane, "im_fit", "contain");
    setSeg(this.pane, "im_rot", "0");
    this.$("#im_mirror").checked = false;
    for (const [id, v] of [["im_zoom", 1], ["im_panx", 0], ["im_pany", 0], ["im_sat", 1.6], ["im_black", 0.2], ["im_white", 0.25], ["im_hue", 0], ["im_step", 1]]) {
      this.$(`#${id}`).value = v;
      this.$(`#${id}_o`).textContent = v + (id === "im_zoom" ? "×" : id === "im_hue" ? "°" : "");
    }
    this._panRows();
    this._convert();
  }
  _load(file) {
    if (file.size > 8 * 1024 * 1024) {
      this.app.toast("That image is larger than 8 MB", true);
      return;
    }
    const r = new FileReader();
    r.onload = () => {
      this.image = { name: file.name || "pasted image", data: r.result };
      this.$("#im_drop").classList.add("hide");
      this.$("#im_tools").classList.remove("hide");
      this._convert();
    };
    r.readAsDataURL(file);
  }
  async _convert() {
    if (!this.image) return;
    const serial = (this._serial = (this._serial || 0) + 1);
    this.$("#im_info").innerHTML = `<span class="hint">Converting ${esc(this.image.name)}…</span>`;
    try {
      const res = await this.app.ws(
        {
          type: "curtain_studio/convert",
          data: this.image.data,
          fit: this.o.fit,
          saturation: this.o.saturation,
          black: this.o.black,
          white: this.o.white,
          rotate: Number(this.o.rotate),
          zoom: this.o.zoom,
          pan_x: this.o.pan_x,
          pan_y: this.o.pan_y,
          hue_shift: this.o.hue_shift,
          frame_step: this.o.frame_step,
          mirror: this.o.mirror,
        },
        { quiet: true },
      );
      if (serial !== this._serial) return;
      this.result = res;
      const n = res.frames.length;
      this.$("#im_info").innerHTML = `<ha-icon icon="mdi:check-circle-outline" style="color:var(--success-color,#2e7d32)"></ha-icon>
        <span><b>${esc(this.image.name)}</b> · ${n > 1 ? `${n} frames` : "still picture"} – preview on the left, not sent yet</span>`;
      this.$("#im_anim").classList.toggle("hide", n < 2);
      this.$("#im_still").classList.toggle("hide", n > 1);
      this._previewResult();
      this.changed();
    } catch (e) {
      if (serial === this._serial) this.$("#im_info").innerHTML = `<div class="errbar">${esc(e.message)}</div>`;
    }
  }
  _durations() {
    const iv = this.$("#im_int").value;
    return iv === "" ? this.result.durations : this.result.frames.map(() => Number(iv) * 1000);
  }
  _previewResult() {
    const r = this.result;
    if (!r) return;
    if (r.frames.length > 1) this.app.previewFrames(r.frames, this._durations(), { label: "Image" });
    else if (this.$("#im_move").value !== "still") this.app.previewAction(this.action(), { label: "Image" });
    else this.app.previewFrames(r.frames, 1000, { streamed: false, label: "Image" });
  }
  action() {
    const r = this.result;
    if (!r) return null;
    if (r.frames.length === 1)
      return { type: "picture", frame: r.frames[0], movement: this.$("#im_move").value, speed: Number(this.$("#im_speed").value) };
    return { type: "animation", frames: r.frames, durations: this._durations(), loops: this.$("#im_loop").checked ? 0 : 1 };
  }
  describe() {
    return this.image ? this.image.name : "";
  }
  suggestName() {
    return (this.image?.name || "Image").replace(/\.[a-z0-9]+$/i, "");
  }
  get emptyText() {
    return "Add an image";
  }
}

// ======================================================================== Draw
class DrawTab extends Tab {
  static id = "draw";
  static label = "Draw";
  static icon = "mdi:draw";
  constructor(app) {
    super(app);
    this.frames = [BLANK()];
    this.cur = 0;
    this.color = 0;
    this.tool = "pen";
    this.ms = 500;
    this.onion = false;
    this.undo = [];
    this.redo = [];
    this.editing = null; // {id, name} of a library item being edited
    app.on((what) => (what === "view" || what === "curtain") && this.grid && this._syncView());
  }
  html() {
    return `<div class="editor">
      <div>
        <canvas class="grid" id="dr_canvas"></canvas>
        <div class="row" style="justify-content:space-between;margin-top:8px">
          <span class="hint" id="dr_pos">&nbsp;</span>
          <span><button class="iconbtn small" id="dr_undo" title="Undo (Ctrl+Z)"><ha-icon icon="mdi:undo"></ha-icon></button>
          <button class="iconbtn small" id="dr_redo" title="Redo (Ctrl+Y)"><ha-icon icon="mdi:redo"></ha-icon></button></span>
        </div>
        <div class="hint" id="dr_editing"></div>
        <div class="hint hide" id="dr_area"></div>
      </div>
      <div>
        <div class="row" style="margin-top:0">${segHtml("dr_tool", [["pen", "✎ Pen"], ["line", "╱ Line"], ["rect", "▭ Box"], ["fill", "◧ Fill"], ["pick", "⌖ Pick"]], "pen")}</div>
        <div class="row">${chipsHtml("dr_color", "red", { extra: ["off"] })}</div>
        <div class="row"><span class="lbl">Any hue</span><input type="range" id="dr_hue" min="0" max="180" value="0" style="flex:1;max-width:240px">
          <span class="chip on" id="dr_swatch" style="cursor:default"></span></div>
        <div class="row">
          <button class="iconbtn small" data-op="left" title="Move left"><ha-icon icon="mdi:arrow-left"></ha-icon></button>
          <button class="iconbtn small" data-op="right" title="Move right"><ha-icon icon="mdi:arrow-right"></ha-icon></button>
          <button class="iconbtn small" data-op="up" title="Move up"><ha-icon icon="mdi:arrow-up"></ha-icon></button>
          <button class="iconbtn small" data-op="down" title="Move down"><ha-icon icon="mdi:arrow-down"></ha-icon></button>
          <button class="iconbtn small" data-op="fliph" title="Flip ↔"><ha-icon icon="mdi:flip-horizontal"></ha-icon></button>
          <button class="iconbtn small" data-op="flipv" title="Flip ↕"><ha-icon icon="mdi:flip-vertical"></ha-icon></button>
          <button class="iconbtn small" data-op="rot" title="Rotate 90°"><ha-icon icon="mdi:rotate-right"></ha-icon></button>
          <button class="iconbtn small" data-op="clear" title="Clear"><ha-icon icon="mdi:eraser"></ha-icon></button>
          <button class="iconbtn small" data-op="grab" title="Copy what the curtain shows"><ha-icon icon="mdi:content-copy"></ha-icon></button>
        </div>
        <h3>Frames</h3>
        <div class="row" id="dr_strip" style="gap:6px"></div>
        <div class="row">
          <button class="sec" id="dr_add"><ha-icon icon="mdi:plus"></ha-icon>New</button>
          <button class="sec" id="dr_dup"><ha-icon icon="mdi:content-duplicate"></ha-icon>Copy</button>
          <button class="iconbtn small" id="dr_ml" title="Move frame earlier"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
          <button class="iconbtn small" id="dr_mr" title="Move frame later"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
          <button class="iconbtn small" id="dr_del" title="Delete frame"><ha-icon icon="mdi:delete-outline"></ha-icon></button>
        </div>
        <div class="row" id="dr_animrow">
          <span class="lbl">Each frame</span><input type="number" id="dr_ms" min="0" max="60000" step="100" value="500"><span class="lbl">ms</span>
          <label><input type="checkbox" id="dr_onion"> Onion skin</label>
          <button class="sec" id="dr_play"><ha-icon icon="mdi:play-circle-outline"></ha-icon>Preview</button>
        </div>
        <div class="row" id="dr_moverow"><span class="lbl">Movement</span>${movementSelect("dr_move", this.app.info.movements)}${rangeHtml("dr_speed", { min: 0, max: 100, value: 40 })}</div>
        <div class="row"><label><input type="checkbox" id="dr_live"> Live – send to the curtain after every stroke</label></div>
        <p class="hint">Shortcuts: <kbd>Ctrl</kbd>+<kbd>Z</kbd> undo · right-click picks a colour · Shift-click with Pen erases.</p>
      </div></div>`;
  }
  mount() {
    this.grid = new LedGrid(this.$("#dr_canvas"), {
      editable: true,
      onPaint: (x, y, start, ev) => this._paint(x, y, start, ev),
      onStrokeEnd: () => this._strokeEnd(),
      onHover: (p) => (this.$("#dr_pos").textContent = p ? `x ${p[0] + 1} · y ${p[1] + 1}` : " "),
    });
    this.$("#dr_canvas").addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      const p = this.grid._cellAt(ev);
      if (p) this._setColor(this.frame[p[1] * W + p[0]]);
    });
    wireControls(this.pane, (name, v) => {
      if (name === "dr_tool") this.tool = v;
      if (name === "dr_color") this._setColor(v === "off" ? OFF : v === "white" ? WHITE : NAMED[v], false);
    });
    this.$("#dr_hue").addEventListener("input", (ev) => this._setColor(Number(ev.target.value)));
    this.$$("[data-op]").forEach((b) => b.addEventListener("click", () => this._op(b.dataset.op)));
    this.$("#dr_add").addEventListener("click", () => this._addFrame(BLANK()));
    this.$("#dr_dup").addEventListener("click", () => this._addFrame(this.frame.slice()));
    this.$("#dr_del").addEventListener("click", () => this._delFrame());
    this.$("#dr_ml").addEventListener("click", () => this._moveFrame(-1));
    this.$("#dr_mr").addEventListener("click", () => this._moveFrame(1));
    this.$("#dr_ms").addEventListener("change", (ev) => (this.ms = Math.max(0, Number(ev.target.value) || 0)));
    this.$("#dr_onion").addEventListener("change", (ev) => {
      this.onion = ev.target.checked;
      this._draw();
    });
    this.$("#dr_play").addEventListener("click", () => this.app.previewFrames(this.frames, this.ms, { label: "Animation", place: AS_DRAWN }));
    this.$("#dr_move").addEventListener("change", () => this.changed());
    wireRange(this.pane, "dr_speed", () => {});
    this.$("#dr_undo").addEventListener("click", () => this._undo());
    this.$("#dr_redo").addEventListener("click", () => this._redo());
    this.pane.tabIndex = -1;
    this.pane.addEventListener("keydown", (ev) => {
      if (!(ev.ctrlKey || ev.metaKey) || ev.target.tagName === "INPUT") return;
      if (ev.key.toLowerCase() === "z") {
        ev.preventDefault();
        ev.shiftKey ? this._redo() : this._undo();
      } else if (ev.key.toLowerCase() === "y") {
        ev.preventDefault();
        this._redo();
      }
    });
    this._setColor(0);
    this._strip();
    this._syncView();
    this._draw();
  }
  /** Dim what the audience of the curtain the stage follows cannot see. */
  _syncView() {
    const view = this.app.curtainView;
    this.grid.setView(gridView(view, { area: true }));
    const note = this.$("#dr_area");
    const part = view && (view.width < W || view.height < H);
    note.textContent = part ? `The dimmed part is outside ${this.app.curtainName(this.app.viewCurtain)}'s visible area. Drawings appear exactly where you draw them.` : "";
    note.classList.toggle("hide", !part);
  }
  get frame() {
    return this.frames[this.cur];
  }
  show(payload) {
    if (payload?.frames) {
      this._snapshotUndo();
      this.frames = payload.frames.map((f) => f.slice());
      this.cur = 0;
      if (payload.durations?.length) {
        this.ms = Math.round(payload.durations.reduce((a, b) => a + b, 0) / payload.durations.length);
        this.$("#dr_ms").value = this.ms;
      }
      this.editing = payload.itemId ? { id: payload.itemId, name: payload.name } : null;
      this.$("#dr_editing").innerHTML = this.editing
        ? `Editing library item <b>${esc(this.editing.name)}</b> – Save updates it.`
        : payload.name ? `Copied from ${esc(payload.name)}.` : "";
      this._strip();
      this.app.toast(`Loaded ${payload.name || "picture"} into Draw`);
    }
    this.app.stopPreview();
    requestAnimationFrame(() => this._draw());
    this.changed();
  }
  _draw() {
    this.grid.frame = this.frame;
    this.grid.ghost = this.onion && this.cur > 0 ? this.frames[this.cur - 1] : null;
    this.grid.draw();
    const c = this.$(`#dr_strip canvas[data-i="${this.cur}"]`);
    if (c) thumb(c, this.frame);
  }
  _setColor(b, clearChips = true) {
    this.color = b;
    this.$("#dr_swatch").style.background = b === OFF ? "#111" : css(b);
    if (clearChips) this.$$('[data-chips="dr_color"] .chip').forEach((c) => c.classList.remove("on"));
    if (b !== OFF && b !== WHITE) this.$("#dr_hue").value = b;
  }
  _snapshotUndo() {
    this.undo.push({ frames: this.frames.map((f) => f.slice()), cur: this.cur });
    if (this.undo.length > 60) this.undo.shift();
    this.redo = [];
  }
  _undo() {
    const s = this.undo.pop();
    if (!s) return;
    this.redo.push({ frames: this.frames.map((f) => f.slice()), cur: this.cur });
    this.frames = s.frames;
    this.cur = Math.min(s.cur, this.frames.length - 1);
    this._strip();
    this._draw();
    this.changed();
  }
  _redo() {
    const s = this.redo.pop();
    if (!s) return;
    this.undo.push({ frames: this.frames.map((f) => f.slice()), cur: this.cur });
    this.frames = s.frames;
    this.cur = Math.min(s.cur, this.frames.length - 1);
    this._strip();
    this._draw();
    this.changed();
  }
  _paint(x, y, start, ev) {
    const f = this.frame;
    const i = y * W + x;
    const color = ev?.shiftKey && this.tool === "pen" ? OFF : this.color;
    if (this.tool === "pick") {
      if (start) this._setColor(f[i]);
      return;
    }
    if (start) {
      this._snapshotUndo();
      this._base = f.slice();
      this._start = [x, y];
    }
    if (this.tool === "fill") {
      if (!start) return;
      const target = f[i];
      if (target === color) return;
      const stack = [[x, y]];
      while (stack.length) {
        const [cx, cy] = stack.pop();
        if (cx < 0 || cy < 0 || cx >= W || cy >= H) continue;
        const j = cy * W + cx;
        if (f[j] !== target) continue;
        f[j] = color;
        stack.push([cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]);
      }
    } else if (this.tool === "line" || this.tool === "rect") {
      const g = this._base.slice();
      const [x0, y0] = this._start;
      if (this.tool === "line") {
        const n = Math.max(Math.abs(x - x0), Math.abs(y - y0), 1);
        for (let k = 0; k <= n; k++) g[Math.round(y0 + ((y - y0) * k) / n) * W + Math.round(x0 + ((x - x0) * k) / n)] = color;
      } else {
        for (let xx = Math.min(x0, x); xx <= Math.max(x0, x); xx++) {
          g[y0 * W + xx] = color;
          g[y * W + xx] = color;
        }
        for (let yy = Math.min(y0, y); yy <= Math.max(y0, y); yy++) {
          g[yy * W + x0] = color;
          g[yy * W + x] = color;
        }
      }
      this.frames[this.cur] = g;
    } else f[i] = color;
    this._draw();
  }
  _strokeEnd() {
    if (this.tool === "pick") return;
    this.changed();
    if (this.$("#dr_live").checked) this._liveSend();
  }
  _op(op) {
    if (op === "grab") {
      if (!this.app.snapshot) return;
      this._snapshotUndo();
      // The LEDs' picture as the audience sees it, like everything drawn here.
      this.frames[this.cur] = asBytes(audienceFrame(this.app.snapshot.frame, this.app.curtainView));
    } else {
      this._snapshotUndo();
      const f = this.frame;
      const at = (x, y) => f[((y + H) % H) * W + ((x + W) % W)];
      const map = {
        left: (x, y) => at(x + 1, y),
        right: (x, y) => at(x - 1, y),
        up: (x, y) => at(x, y + 1),
        down: (x, y) => at(x, y - 1),
        fliph: (x, y) => at(W - 1 - x, y),
        flipv: (x, y) => at(x, H - 1 - y),
        rot: (x, y) => at(y, H - 1 - x),
        clear: () => OFF,
      }[op];
      this.frames[this.cur] = Array.from({ length: W * H }, (_, i) => map(i % W, Math.floor(i / W)));
    }
    this._draw();
    this.changed();
    if (this.$("#dr_live").checked) this._liveSend();
  }
  _addFrame(f) {
    if (this.frames.length >= 120) return this.app.toast("At most 120 frames", true);
    this._snapshotUndo();
    this.frames.splice(this.cur + 1, 0, f);
    this.cur += 1;
    this._strip();
    this._draw();
    this.changed();
  }
  _delFrame() {
    this._snapshotUndo();
    if (this.frames.length === 1) this.frames = [BLANK()];
    else {
      this.frames.splice(this.cur, 1);
      this.cur = Math.min(this.cur, this.frames.length - 1);
    }
    this._strip();
    this._draw();
    this.changed();
  }
  _moveFrame(d) {
    const j = this.cur + d;
    if (j < 0 || j >= this.frames.length) return;
    this._snapshotUndo();
    [this.frames[this.cur], this.frames[j]] = [this.frames[j], this.frames[this.cur]];
    this.cur = j;
    this._strip();
    this._draw();
  }
  _strip() {
    const s = this.$("#dr_strip");
    s.innerHTML = this.frames
      .map((_, i) => `<button class="tile ${i === this.cur ? "on" : ""}" data-i="${i}" style="width:54px;padding:3px;gap:2px">
        <canvas data-i="${i}"></canvas><div class="d" style="text-align:center">${i + 1}</div></button>`)
      .join("");
    s.querySelectorAll("canvas").forEach((c) => thumb(c, this.frames[Number(c.dataset.i)]));
    s.querySelectorAll(".tile").forEach((t) =>
      t.addEventListener("click", () => {
        this.cur = Number(t.dataset.i);
        s.querySelectorAll(".tile").forEach((x) => x.classList.toggle("on", x === t));
        this.app.stopPreview();
        this._draw();
      }),
    );
    const anim = this.frames.length > 1;
    this.$("#dr_moverow").classList.toggle("hide", anim);
    this.$("#dr_play").disabled = !anim;
  }
  async _liveSend() {
    if (this._busy) {
      this._dirty = true;
      return;
    }
    this._busy = true;
    try {
      await this.app.ws({
        type: "curtain_studio/play_action",
        curtain: this.app.curtain,
        action: { type: "picture", frame: this.frame.slice(), place: AS_DRAWN },
        name: "Drawing (live)",
      });
    } catch {}
    await new Promise((r) => {
      const t0 = Date.now();
      const poll = () => (this.app.snapshot?.status.state !== "playing" || Date.now() - t0 > 15000 ? r() : setTimeout(poll, 150));
      setTimeout(poll, 200);
    });
    this._busy = false;
    if (this._dirty) {
      this._dirty = false;
      this._liveSend();
    }
  }
  action() {
    if (this.frames.length === 1)
      return { type: "picture", frame: this.frame.slice(), movement: this.$("#dr_move")?.value || "still", speed: Number(this.$("#dr_speed")?.value || 40), place: AS_DRAWN };
    return { type: "animation", frames: this.frames.map((f) => f.slice()), durations: this.frames.map(() => this.ms), loops: 0, place: AS_DRAWN };
  }
  describe() {
    return this.frames.length > 1 ? `Drawing · ${this.frames.length} frames` : "Drawing";
  }
  suggestName() {
    return this.editing?.name || "My drawing";
  }
  editingId() {
    return this.editing?.id || null;
  }
}

// ======================================================================= Clock
const TEMPLATES = [
  ["Time", "{{ now().strftime('%H:%M') }}"],
  ["Date", "{{ now().strftime('%d.%m') }}"],
  ["Day", "{{ now().strftime('%a') }}"],
  ["Outside", "{{ state_attr('weather.forecast_home', 'temperature') | round(0) }}°"],
  ["Sun", "{{ 'Day' if is_state('sun.sun', 'above_horizon') else 'Night' }}"],
  ["Christmas", "{{ ((as_datetime(now().year ~ '-12-24') - now()).days + 1) }} days"],
];
const CLOCK_STYLES = [
  ["big", "Big", "Hours over minutes"],
  ["small", "Small", "One line"],
  ["analog", "Analog", "Hands on a dial"],
  ["binary", "Binary", "Each digit in bits"],
  ["date", "Date", "Weekday, day, month"],
  ["time_date", "Time + date", "Time, weekday, date"],
  ["countdown", "Countdown", "Days or hours left"],
  ["weather", "Weather", "Time, weather icon, temperature"],
];
const BORDER = ["big", "small", "time_date", "weather"];
const TICK = ["analog", "binary"];
const LANG = ["date", "time_date", "countdown"];
const STYLE_HINT = {
  big: "Sends only the digits that change, once a minute.",
  small: "Sends only the digits that change, once a minute.",
  analog: "Hour and minute hands; the accent colour marks the hours. With seconds, a white dot runs round the dial.",
  binary: "Read each column bottom-up: 1, 2, 4, 8. Hours, minutes and (optionally) seconds.",
  date: "Changes once a day.",
  time_date: "Time on top, the weekday and the date below.",
  countdown: "Shows days left; on the last day hours and minutes, in the last hour minutes and seconds.",
  weather: "Time on top; the weather entity gives the icon, the temperature is coloured from cold blue to hot red.",
};
const TARGETS = [["Christmas", "12-24"], ["New Year", "01-01"], ["Tonight 18:00", "18:00"]];

class ClockTab extends Tab {
  static id = "clock";
  static label = "Clock & live";
  static icon = "mdi:clock-digital";
  constructor(app) {
    super(app);
    this.sub = "clock";
    this.s = {
      style: "big", hours: "white", minutes: "yellow", accent: "cyan", seconds: "off", lang: "auto",
      target: "12-24", label: "XMAS", weather: "", temp: "", lcolor: "white", lmode: "auto",
    };
    this.preview = debounce(() => this.action() && this.app.previewAction(this.action(), { label: this.sub === "clock" ? "Clock" : "Live text" }), 400);
  }
  html() {
    return `<div class="row" style="margin-top:0">${segHtml("ck_sub", [["clock", "Clock"], ["live", "Live text"]], "clock")}</div>
      <div data-sub="clock">
        <div class="grid-thumbs" id="ck_styles" style="grid-template-columns:repeat(auto-fill,minmax(96px,1fr))">${CLOCK_STYLES.map(
          ([v, n, d]) => `<button class="tile ${v === "big" ? "on" : ""}" data-st="${v}" title="${esc(d)}"><canvas></canvas><div class="t">${esc(n)}</div></button>`,
        ).join("")}</div>
        <div id="ck_form"></div>
      </div>
      <div data-sub="live" class="hide">
        <textarea id="ck_tpl" placeholder="{{ states('sensor.outdoor_temperature') }}°"></textarea>
        <div class="filters" style="margin-top:6px"><span class="lbl">Examples:</span>${TEMPLATES.map(([l], i) => `<button class="fchip" data-tpl="${i}">${l}</button>`).join("")}</div>
        <div class="field"><label>Mode</label>${segHtml("ck_lmode", [["auto", "Auto"], ["static", "Still"], ["scroll", "Scroll"]], "auto")}</div>
        <div class="field"><label>Refresh every</label><div class="row" style="margin:0"><input type="number" id="ck_int" min="1" value="30"><span class="lbl">seconds</span></div></div>
        <div class="field"><label>Colour</label>${chipsHtml("ck_lc", "white", { extra: ["rainbow"] })}</div>
        <p class="hint">Any Home Assistant template. Unchanged text is not re-sent. For sensors drawn nicely – icons, graphs, colours – use the <b>Home</b> tab.</p>
      </div>`;
  }
  mount() {
    const states = this.app.hass?.states || {};
    this.s.weather = Object.keys(states).find((e) => e.startsWith("weather.")) || "";
    wireControls(this.pane.querySelector("[data-sub=live]"), (name, v) => {
      if (name === "ck_lc") this.s.lcolor = v;
      if (name === "ck_lmode") this.s.lmode = v;
      this.preview();
      this.changed();
    });
    wireControls(this.pane.querySelector(".row"), (name, v) => {
      this.sub = v;
      this.$$("[data-sub]").forEach((s) => s.classList.toggle("hide", s.dataset.sub !== v));
      this.preview();
      this.changed();
    });
    this.$$("#ck_styles .tile").forEach((t) =>
      t.addEventListener("click", () => {
        this.s.style = t.dataset.st;
        this.$$("#ck_styles .tile").forEach((x) => x.classList.toggle("on", x === t));
        this._form();
        this.preview();
        this.changed();
      }),
    );
    this.$("#ck_tpl").addEventListener("input", () => {
      this.preview();
      this.changed();
    });
    this.$$("[data-tpl]").forEach((b) =>
      b.addEventListener("click", () => {
        this.$("#ck_tpl").value = TEMPLATES[Number(b.dataset.tpl)][1];
        this.preview();
        this.changed();
      }),
    );
    this._form();
    this._thumbs();
  }
  _thumbs() {
    this.$$("#ck_styles .tile").forEach((t) => {
      const action = this._clock(t.dataset.st);
      this.app
        .ws({ type: "curtain_studio/thumbnail", action }, { quiet: true })
        .then((r) => thumb(t.querySelector("canvas"), r.frame))
        .catch(() => {});
    });
  }
  _form() {
    const s = this.s;
    const st = s.style;
    const states = this.app.hass?.states || {};
    const weathers = Object.keys(states).filter((e) => e.startsWith("weather.")).sort();
    const temps = Object.values(states)
      .filter((x) => x.entity_id.startsWith("sensor.") && x.attributes.device_class === "temperature")
      .sort((a, b) => (a.attributes.friendly_name || "").localeCompare(b.attributes.friendly_name || ""));
    const handsLabel = st === "analog" ? ["Hour hand", "Minute hand"] : st === "date" ? ["Day", "Month"] : st === "countdown" ? ["Number", "Second part"] : ["Hours", "Minutes"];
    const secOpts = TICK.includes(st) ? [["off", "Off"], ["dot", "Show"]] : [["off", "Off"], ["dot", "Running dot"], ["fill", "Filling border"]];
    this.$("#ck_form").innerHTML = `
      <div class="field"><label>${handsLabel[0]}</label>${chipsHtml("ck_h", s.hours)}</div>
      <div class="field"><label>${handsLabel[1]}</label>${chipsHtml("ck_m", s.minutes)}</div>
      ${st === "big" || st === "small" ? "" : `<div class="field"><label>Accent</label>${chipsHtml("ck_a", s.accent)}</div>`}
      ${BORDER.includes(st) || TICK.includes(st) ? `<div class="field"><label>Seconds</label>${segHtml("ck_sec", secOpts, s.seconds === "fill" && TICK.includes(st) ? "dot" : s.seconds)}</div>` : ""}
      ${LANG.includes(st) ? `<div class="field"><label>Language</label>${segHtml("ck_lang", [["auto", "Auto"], ["en", "English"], ["pl", "Polski"]], s.lang)}</div>` : ""}
      ${st === "countdown" ? `<div class="field"><label>Count down to</label><div><input type="text" id="ck_target" value="${esc(s.target)}" placeholder="12-24 · 2026-12-24 18:00 · 18:30" style="width:100%">
          <div class="filters" style="margin:6px 0 0">${TARGETS.map(([l, v]) => `<button class="fchip" data-tg="${esc(v)}">${esc(l)}</button>`).join("")}</div></div></div>
        <div class="field"><label>Label</label><input type="text" id="ck_label" maxlength="5" value="${esc(s.label)}" placeholder="e.g. XMAS" style="width:110px"></div>` : ""}
      ${st === "weather" ? `<div class="field"><label>Weather</label><select id="ck_weather"><option value="">–</option>${weathers.map((e) => `<option value="${esc(e)}" ${e === s.weather ? "selected" : ""}>${esc(states[e].attributes.friendly_name || e)}</option>`).join("")}</select></div>
        <div class="field"><label>Temperature from</label><select id="ck_temp"><option value="">The weather entity</option>${temps.map((x) => `<option value="${esc(x.entity_id)}" ${x.entity_id === s.temp ? "selected" : ""}>${esc(x.attributes.friendly_name || x.entity_id)}</option>`).join("")}</select></div>` : ""}
      <p class="hint">${STYLE_HINT[st] || ""}</p>`;
    const form = this.$("#ck_form");
    const upd = (thumbs = false) => {
      if (thumbs) this._thumbs();
      this.preview();
      this.changed();
    };
    wireControls(form, (name, v) => {
      const key = { ck_h: "hours", ck_m: "minutes", ck_a: "accent", ck_sec: "seconds", ck_lang: "lang" }[name];
      if (key) s[key] = v;
      upd(["ck_h", "ck_m", "ck_a"].includes(name));
    });
    form.querySelector("#ck_target")?.addEventListener("input", debounce((ev) => ((s.target = ev.target.value.trim()), upd()), 400));
    form.querySelector("#ck_label")?.addEventListener("input", debounce((ev) => ((s.label = ev.target.value.trim().toUpperCase()), upd()), 400));
    form.querySelectorAll("[data-tg]").forEach((b) =>
      b.addEventListener("click", () => {
        s.target = b.dataset.tg;
        form.querySelector("#ck_target").value = s.target;
        upd();
      }),
    );
    form.querySelector("#ck_weather")?.addEventListener("change", (ev) => ((s.weather = ev.target.value), upd()));
    form.querySelector("#ck_temp")?.addEventListener("change", (ev) => ((s.temp = ev.target.value), upd()));
  }
  show() {
    this.preview();
  }
  _clock(style = this.s.style) {
    const s = this.s;
    const a = { type: "clock", style, hours_color: s.hours, minutes_color: s.minutes, accent_color: s.accent };
    if (BORDER.includes(style) || TICK.includes(style)) a.seconds = TICK.includes(style) && s.seconds === "fill" ? "dot" : s.seconds;
    if (LANG.includes(style)) a.lang = s.lang;
    if (style === "countdown") Object.assign(a, { target: s.target || "12-24", label: s.label });
    if (style === "weather") {
      if (s.weather) a.weather_entity = s.weather;
      if (s.temp) a.temperature_entity = s.temp;
    }
    return a;
  }
  action() {
    if (this.sub === "clock") return this._clock();
    const template = this.$("#ck_tpl")?.value.trim();
    if (!template) return null;
    return { type: "live", template, mode: this.s.lmode, interval: Number(this.$("#ck_int").value) || 30, color: this.s.lcolor };
  }
  describe() {
    if (this.sub !== "clock") return "Live text";
    const name = CLOCK_STYLES.find(([v]) => v === this.s.style)?.[1] || this.s.style;
    return this.s.style === "countdown" && this.s.label ? `Countdown · ${this.s.label}` : `Clock (${name.toLowerCase()})`;
  }
  get emptyText() {
    return "Write a template";
  }
  load(action) {
    const sub = action.type === "live" ? "live" : "clock";
    this.sub = sub;
    setSeg(this.pane, "ck_sub", sub);
    this.$$("[data-sub]").forEach((x) => x.classList.toggle("hide", x.dataset.sub !== sub));
    if (sub === "live") {
      this.$("#ck_tpl").value = action.template || "";
      this.$("#ck_int").value = action.interval || 30;
      this.s.lmode = action.mode || "auto";
      this.s.lcolor = action.color || "white";
      setSeg(this.pane, "ck_lmode", this.s.lmode);
    } else {
      const s = this.s;
      Object.assign(s, {
        style: action.style || "big",
        hours: action.hours_color ?? "white",
        minutes: action.minutes_color ?? "yellow",
        accent: action.accent_color ?? "cyan",
        seconds: action.seconds || "off",
        lang: action.lang || "auto",
        target: action.target || s.target,
        label: action.label ?? s.label,
        weather: action.weather_entity || s.weather,
        temp: action.temperature_entity || "",
      });
      this.$$("#ck_styles .tile").forEach((x) => x.classList.toggle("on", x.dataset.st === s.style));
      this._form();
      this._thumbs();
    }
    this.preview();
    this.changed();
  }
}

// ==================================================================== Built-in
const MUSIC_MODES = [
  [1, "Auto", "Colours chosen by the curtain"],
  [2, "Pulse", "Pattern 2"],
  [3, "Wave", "Pattern 3"],
  [4, "Spectrum", "Pattern 4"],
];

class BuiltinTab extends Tab {
  static id = "builtin";
  static label = "Scenes & music";
  static icon = "mdi:palette";
  constructor(app) {
    super(app);
    this.sub = "scenes";
    this.scene = null;
    this.speed = 50;
    this.named = false;
    this.music = { mode: 1, sensitivity: 60, color: "auto" };
  }
  html() {
    return `<div class="row" style="margin-top:0">${segHtml("bi_sub", [["scenes", "Scenes"], ["music", "Music"]], "scenes")}</div>
      <div data-sub="scenes">
        <div class="filters">
          <button class="fchip on" data-n="0">All 106</button><button class="fchip" data-n="1">Named</button>
          <span style="flex:1"></span>
          <label class="lbl"><input type="checkbox" id="bi_click" checked> Play on click</label>
        </div>
        <div id="bi_grid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(64px,1fr));gap:6px"></div>
        <div class="field" style="margin-top:14px"><label>Scene speed</label>${rangeHtml("bi_speed", { min: 0, max: 100, value: 50 })}</div>
        <p class="hint">The curtain's own built-in scenes. They run inside the curtain – perfectly smooth, no Bluetooth traffic – so this page cannot preview them; with <b>Play on click</b> on, just click through and watch the curtain.</p>
      </div>
      <div data-sub="music" class="hide">
        <div class="grid-cards" id="bi_modes" style="grid-template-columns:repeat(auto-fill,minmax(130px,1fr))">${MUSIC_MODES.map(
          ([m, n, d]) => `<button class="tile ${m === 1 ? "on" : ""}" data-m="${m}"><div class="t"><ha-icon icon="mdi:music-note"></ha-icon> ${n}</div><div class="d">${d}</div></button>`,
        ).join("")}</div>
        <div class="field" style="margin-top:14px"><label>Sensitivity</label>${rangeHtml("bi_sens", { min: 1, max: 100, value: 60 })}</div>
        <div class="field"><label>Colour</label>${chipsHtml("bi_mc", "auto", { extra: ["auto"] })}</div>
        <p class="hint">Uses the microphone in the curtain's controller – play some music near it. If nothing reacts, try a higher sensitivity.</p>
      </div>`;
  }
  mount() {
    this.names = this.app.info.scene_names || {};
    wireControls(this.pane, (name, v) => {
      if (name === "bi_sub") {
        this.sub = v;
        this.$$("[data-sub]").forEach((s) => s.classList.toggle("hide", s.dataset.sub !== v));
      }
      if (name === "bi_mc") this.music.color = v;
      this.changed();
    });
    this.$$("[data-n]").forEach((b) =>
      b.addEventListener("click", () => {
        this.named = b.dataset.n === "1";
        this.$$("[data-n]").forEach((x) => x.classList.toggle("on", x === b));
        this._grid();
      }),
    );
    wireRange(this.pane, "bi_speed", (v, final) => {
      this.speed = v;
      if (final && this.scene && this.$("#bi_click").checked) this.app.play(this.action(), null, this.describe());
    });
    wireRange(this.pane, "bi_sens", (v) => (this.music.sensitivity = v));
    this.$$("#bi_modes .tile").forEach((t) =>
      t.addEventListener("click", () => {
        this.music.mode = Number(t.dataset.m);
        this.$$("#bi_modes .tile").forEach((x) => x.classList.toggle("on", x === t));
        this.changed();
      }),
    );
    this._grid();
  }
  show() {
    this.app.stopPreview();
  }
  _grid() {
    const nums = Array.from({ length: this.app.info.scenes || 106 }, (_, i) => i + 1).filter((n) => !this.named || this.names[n]);
    const g = this.$("#bi_grid");
    g.innerHTML = nums
      .map((n) => `<button class="tile ${n === this.scene ? "on" : ""}" data-s="${n}" style="align-items:center;justify-content:center;min-height:52px;padding:4px" title="${esc(this.names[n] || "Scene " + n)}">
        <div class="t" style="font-size:16px">${n}</div>${this.names[n] ? `<div class="d" style="text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%">${esc(this.names[n])}</div>` : ""}</button>`)
      .join("");
    g.querySelectorAll("[data-s]").forEach((b) =>
      b.addEventListener("click", () => {
        this.scene = Number(b.dataset.s);
        g.querySelectorAll("[data-s]").forEach((x) => x.classList.toggle("on", x === b));
        this.changed();
        if (this.$("#bi_click").checked) this.app.play(this.action(), null, this.describe());
      }),
    );
  }
  action() {
    if (this.sub === "music") return { type: "music", mode: this.music.mode, sensitivity: this.music.sensitivity, color: this.music.color };
    return this.scene ? { type: "scene", scene: this.scene, speed: this.speed } : null;
  }
  describe() {
    if (this.sub === "music") return `Music · ${MUSIC_MODES[this.music.mode - 1][1]}`;
    return this.scene ? `Scene ${this.scene}${this.names[this.scene] ? " · " + this.names[this.scene] : ""}` : "";
  }
  get emptyText() {
    return "Pick a scene";
  }
}

export const CREATE_TABS = [EffectsTab, GalleryTab, TextTab, ImageTab, DrawTab, ClockTab, HomeTab, BuiltinTab];
