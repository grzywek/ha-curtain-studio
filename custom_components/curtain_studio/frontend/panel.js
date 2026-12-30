// Curtain Studio – main page: the stage (what the curtain shows), tabs, and the shared action bar.
const V = new URL(import.meta.url).search;
const load = (f) => import(new URL(`./${f}${V}`, import.meta.url).href);
const ui = await load("ui.js");
const { CREATE_TABS } = await load("tabs_create.js");
const { MANAGE_TABS } = await load("tabs_manage.js");
const { editView } = await load("view_editor.js");
const { esc, LedGrid, STYLE, DURATIONS, animate, TYPE_LABELS, MOVEMENT_LABELS, scheduleEnabledFor, scheduleFallbackFor, gridView, plainView } = ui;

const ORIGIN = { page: "from Curtain Studio", manual: "by a service / automation", schedule: "by the schedule", show: "by a music show" };
const PREF = "curtain_studio.prefs";
/** docs/adr/033 */
const LIGHT_MODES = [
  ["calm", "Calm", "Slow, soft background light, for talking"],
  ["normal", "Normal", "Light as designed for each song"],
  ["party", "Party", "Full light. The room can flash"],
];
// The settings of the mode that is on (docs/adr/034).
const LIGHT_LEVELS = [
  ["curtain", "Curtain", "How bright the curtains are in this mode"],
  ["strips", "LED strips", "How bright the LED strips are in this mode. At 50 %, each has the brightness that is set for it"],
  ["lamps", "Lamps", "How bright the other lamps are in this mode. At 50 %, each has the brightness that is set for it"],
  ["darkness", "Darkness", "How much of a song plays in a dark room, with only a small light on the strips"],
  ["white", "White", "How much white is mixed into the colours of the strips and lamps"],
];
const LIVE_LABEL = "Live beats (first play)";

/** CSS colour of a Home Assistant light: rgb, hs or colour temperature (Tanner Helland's approximation). */
function lightSwatch(a, on) {
  if (!on) return "#333";
  if (Array.isArray(a.rgb_color)) return `rgb(${a.rgb_color.join(",")})`;
  if (Array.isArray(a.hs_color)) return `hsl(${a.hs_color[0]}, ${a.hs_color[1]}%, 55%)`;
  const k = a.color_temp_kelvin || (a.color_temp ? 1e6 / a.color_temp : null);
  if (!k) return "#ffd9a0";
  const t = k / 100;
  const r = t <= 66 ? 255 : 329.7 * Math.pow(t - 60, -0.1332);
  const g = t <= 66 ? 99.47 * Math.log(t) - 161.12 : 288.12 * Math.pow(t - 60, -0.0755);
  const b = t >= 66 ? 255 : t <= 19 ? 0 : 138.52 * Math.log(t - 10) - 305.04;
  const c = (v) => Math.round(Math.max(0, Math.min(255, v)));
  return `rgb(${c(r)},${c(g)},${c(b)})`;
}
function lightChip(id, st) {
  if (!st) return `<span class="lchip off" title="${esc(id)}"><i style="background:#333"></i>${esc(id)} · unavailable</span>`;
  const a = st.attributes || {};
  const on = st.state === "on";
  const level = on ? (a.brightness != null ? `${Math.round(a.brightness / 2.55)} %` : "on") : "off";
  return `<span class="lchip ${on ? "" : "off"}" title="${esc(id)}"><i style="background:${lightSwatch(a, on)}"></i>${esc(a.friendly_name || id)} · ${level}</span>`;
}

function prefs() {
  try {
    return { realSpeed: true, tab: "effects", duration: "", ...JSON.parse(localStorage.getItem(PREF) || "{}") };
  } catch {
    return { realSpeed: true, tab: "effects", duration: "" };
  }
}

function hhmm(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const t = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return t;
  const tomorrow = new Date(now.getTime() + 86400000);
  if (d.toDateString() === tomorrow.toDateString()) return `tomorrow ${t}`;
  return `${d.toLocaleDateString([], { weekday: "short" })} ${t}`;
}

class CurtainStudioPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.prefs = prefs();
    this.tabs = {};
    this.library = { items: [], playlists: [] };
    this.schedule = null;
    this._listeners = new Set();
    // HA may set these before the element is upgraded; the own properties
    // would then hide the setters below, so re-apply them through the class.
    for (const key of ["narrow", "panel", "route", "hass"]) {
      if (Object.prototype.hasOwnProperty.call(this, key)) {
        const value = this[key];
        delete this[key];
        this[key] = value;
      }
    }
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._init();
    else if (this._shows && !this._lightsQueued) {
      // Light chips follow hass.states; at most one redraw a frame.
      this._lightsQueued = true;
      requestAnimationFrame(() => {
        this._lightsQueued = false;
        this._renderLights();
      });
    }
  }
  get hass() {
    return this._hass;
  }
  set narrow(v) {
    this._narrow = v;
  }
  get isAdmin() {
    return !!this._hass?.user?.is_admin;
  }

  savePrefs(patch) {
    Object.assign(this.prefs, patch);
    try {
      localStorage.setItem(PREF, JSON.stringify(this.prefs));
    } catch {}
  }

  $(id) {
    return this.shadowRoot.getElementById(id);
  }

  // ------------------------------------------------------------------ setup
  async _init() {
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <div class="top"><ha-menu-button></ha-menu-button><h1>Curtain Studio</h1></div>
      <div id="body"><div class="layout"><div class="card stage">Loading…</div></div></div>
      <div class="toast" id="toast"></div>`;
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    menu.hass = this._hass;
    menu.narrow = this._narrow;
    try {
      this.info = await this._hass.callWS({ type: "curtain_studio/info" });
    } catch (e) {
      this.$("body").innerHTML = `<div class="layout"><div class="card stage"><div class="errbar">${esc(e.message)}</div></div></div>`;
      return;
    }
    if (!this.info.curtains.length) {
      this.$("body").innerHTML = `<div class="layout"><div class="card stage"><div class="empty"><ha-icon icon="mdi:string-lights-off"></ha-icon>
        No curtain yet. Add the <b>Curtain Studio</b> integration in Settings → Devices &amp; services.</div></div></div>`;
      return;
    }
    this.catalogue = this._hass.callWS({ type: "curtain_studio/catalogue" });
    this._render();
    this._selectCurtain(this.info.curtains[0].address);
    this._subscribeShared();
    this._startShowPoll();
  }

  disconnectedCallback() {
    for (const k of ["_unsub", "_unsubLib", "_unsubSched", "_unsubLight"]) {
      this[k]?.then((u) => u()).catch(() => {});
      this[k] = null;
    }
    this._stopAnim?.();
    this._stopMotion();
    clearInterval(this._showTimer);
    this._showTimer = null;
  }
  connectedCallback() {
    if (this._hass && this.curtain && !this._unsub) {
      this._selectCurtain(this.curtain);
      this._subscribeShared();
      this._startShowPoll();
    }
  }

  // ------------------------------------------------------------- the lighting mode of the home
  /** Every open page shows the mode that was chosen last, whoever chose it. */
  _showLighting(status) {
    this.lighting = status;
    this.$("moderow")?.classList.remove("hide");
    this.shadowRoot.querySelectorAll("#lightmode button").forEach((b) => {
      b.classList.toggle("on", b.dataset.mode === status.mode);
      b.setAttribute("aria-pressed", String(b.dataset.mode === status.mode));
    });
    const levels = status.levels?.[status.mode] || {}, there = { strips: status.lamps?.some((l) => l.wled), lamps: status.lamps?.some((l) => l.light) };
    this.shadowRoot.querySelectorAll("[data-level]").forEach((row) => {
      const value = levels[row.dataset.level], input = row.querySelector("input");
      row.classList.toggle("hide", value === undefined || (row.dataset.level in there && !there[row.dataset.level])); // Calm has no Darkness
      if (value === undefined || input.matches(":active")) return; // somebody is moving it
      input.value = value;
      row.querySelector("output").textContent = `${value}%`;
    });
    this.emit("lighting");
  }
  async setLightLevel(level, value) {
    try {
      this._showLighting(await this._hass.callWS({ type: "curtain_studio/lighting/levels", mode: this.lighting.mode, [level]: value }));
    } catch (e) {
      this.toast(e.message || String(e), true);
    }
  }
  async setLighting(mode) {
    if (mode === this.lighting?.mode) return;
    const ask = (more) => this._hass.callWS({ type: "curtain_studio/lighting/mode", mode, ...more });
    try {
      this._showLighting(await ask({}));
    } catch (e) {
      if (e.code !== "warning") return this.toast(e.message || String(e), true);
      if (!confirm(`${e.message}\n\nSwitch to Party?`)) return;
      try {
        this._showLighting(await ask({ accept_warning: true }));
      } catch (again) {
        this.toast(again.message || String(again), true);
      }
    }
  }

  // ------------------------------------------------------------- shows on the stage
  /** Running shows and the lights they use: polled every 2 s while the page is visible; the card counts down in between. */
  _startShowPoll() {
    clearInterval(this._showTimer);
    let tick = 0;
    this._showTimer = setInterval(() => {
      if (document.hidden) return;
      if (tick++ % 2 === 0) this._pollShows();
      else this._renderShowCard();
    }, 1000);
    this._pollShows();
  }
  async _pollShows() {
    try {
      this._shows = await this.ws({ type: "curtain_studio/shows/status" }, { quiet: true });
      this._showsAt = Date.now();
    } catch {
      return;
    }
    this._renderShowCard();
    this._renderLights();
    this.emit("shows");
  }
  _currentRun() {
    const runs = this._shows?.running || [];
    return runs.find((r) => (r.fixtures || []).includes(this.viewCurtain)) || runs[0] || null;
  }
  _renderShowCard() {
    const card = this.$("showcard");
    if (!card) return;
    const run = this._currentRun();
    card.classList.toggle("hide", !run);
    if (!run) return;
    const since = this._showsAt ? (Date.now() - this._showsAt) / 1000 : 0;
    const next = run.next_cue_in != null ? Math.max(0, run.next_cue_in - (run.state === "playing" ? since : 0)) : null;
    const beats = run.label === LIVE_LABEL ? "live beats" : run.beat_source === "milkdrop" ? "exact beats (MilkDrop)" : run.beat_source === "fitted" ? "beats estimated from the tempo" : "";
    const part = { low: "quiet part", mid: "medium part", high: "loud part" }[run.section] || "";
    const facts = [
      part,
      beats,
      next != null ? `next cue in ${Math.round(next)} s` : "",
      run.late_count ? `${run.late_count} late cue${run.late_count > 1 ? "s" : ""}` : "",
      run.state !== "playing" ? run.state : "",
    ].filter(Boolean);
    card.innerHTML = `<ha-icon icon="mdi:music-note"></ha-icon><div class="grow"><b>${esc(run.label || "Show")}</b> · ${esc(run.song || run.name)}<br><span class="muted">${esc(facts.join(" · "))}</span></div>
      <button class="iconbtn small" id="showstop" title="Stop the show"><ha-icon icon="mdi:stop"></ha-icon></button>`;
    card.querySelector("#showstop").addEventListener("click", () =>
      this.ws({ type: "curtain_studio/shows/stop", show_id: run.show }).then(() => {
        this.toast("Show stopped");
        this._pollShows();
      }),
    );
  }
  _renderLights() {
    const box = this.$("lchips");
    if (!box) return;
    const runs = this._shows?.running || [];
    const ids = runs.length ? [...new Set(runs.flatMap((r) => r.lights || []))] : this._shows?.auto_lights || [];
    box.innerHTML = ids.map((id) => lightChip(id, this._hass?.states?.[id])).join("");
    box.classList.toggle("hide", !ids.length);
  }
  _inShow(snap = this.snapshot) {
    return snap?.status?.origin === "show" && snap?.status?.state === "playing";
  }
  /** The curtain as the page can show it: the uploaded picture, or the native look, dimmed by its brightness. */
  _drawSnapshot(snap) {
    const n = snap.native;
    const m = !n && snap.motion;
    if (!m) this._stopMotion();
    if (n?.type === "color") this.stage.set(new Array(400).fill(n.fill));
    else if (n) this.stage.set(new Array(400).fill(254));
    else if (m) this._showMotion(snap);
    else this.stage.set(snap.frame);
    const note = this.$("stagenote");
    const v = snap.view;
    const hidden = v && (v.width < 20 || v.height < 20) ? " · crosses the hidden part" : "";
    const label = n && n.type !== "color"
      ? n.label
      : m ? `${MOVEMENT_LABELS[m.movement] || m.movement}, speed ${m.speed}${snap.capabilities?.moves === false ? "" : " · moved by the curtain"}${hidden}` : "";
    note.textContent = label;
    note.classList.toggle("hide", !label);
    const level = typeof snap.level === "number" ? snap.level : 100;
    this.$("stage").style.filter = n?.type === "off" ? "" : `brightness(${(0.25 + (0.75 * level) / 100).toFixed(3)})`;
  }

  /** A picture the curtain moves by itself (Loop left…): the stage plays the same imitation as the preview. */
  _showMotion(snap) {
    const m = snap.motion;
    const key = `${m.movement}|${m.speed}|${snap.frame.join(",")}`;
    if (key === this._motionKey) return;
    this._stopMotion();
    this._motionKey = key;
    this.stage.set(snap.frame);
    const action = { type: "picture", frame: snap.frame, movement: m.movement, speed: m.speed };
    this.ws({ type: "curtain_studio/preview_action", action, frames: 60 }, { quiet: true })
      .then((res) => {
        if (this._motionKey !== key) return;
        if (this.previewing) {
          this._motionKey = null; // a preview took the stage: start again when it ends
          return;
        }
        if (res?.frames?.length) this._stopMotionAnim = animate(this.stage, res.frames, res.durations, 0);
      })
      .catch((e) => console.warn("Curtain Studio: the stage shows the moving picture still:", e));
  }
  _stopMotion() {
    this._stopMotionAnim?.();
    this._stopMotionAnim = null;
    this._motionKey = null;
  }

  _subscribeShared() {
    this._unsubLib = this._hass.connection.subscribeMessage((lib) => {
      this.library = lib;
      this.emit("library");
    }, { type: "curtain_studio/library/subscribe" });
    this._unsubSched = this._hass.connection.subscribeMessage((s) => {
      this.schedule = s;
      this._renderSched();
      this.emit("schedule");
    }, { type: "curtain_studio/schedule/subscribe" });
    this._unsubLight = this._hass.connection.subscribeMessage((status) => this._showLighting(status), { type: "curtain_studio/lighting/subscribe" });
  }

  /** Tabs listen to shared data changes ("library", "schedule", "snapshot", "shows", "lighting"). */
  on(fn) {
    this._listeners.add(fn);
  }
  emit(what) {
    for (const fn of this._listeners) {
      try {
        fn(what);
      } catch (e) {
        console.error(e);
      }
    }
  }

  /**
   * `curtain` is where actions go: one address or "all".
   * `viewCurtain` is the one curtain the stage, the stats and the speed test follow;
   * with "all" it stays on the curtain that was picked before.
   */
  _selectCurtain(address) {
    this.curtain = address;
    const view = address === "all" ? this.viewCurtain || this.info.curtains[0].address : address;
    const resubscribe = view !== this.viewCurtain || !this._unsub;
    this.viewCurtain = view;
    const hint = this.$("curtainhint");
    if (hint) {
      hint.textContent = address === "all" ? `Shows go to every curtain. The preview follows ${this.curtainName(view)}.` : "";
      hint.classList.toggle("hide", address !== "all");
    }
    if (resubscribe) {
      this._unsub?.then((u) => u()).catch(() => {});
      this._unsub = this._hass.connection.subscribeMessage((snap) => this._onSnapshot(snap), {
        type: "curtain_studio/subscribe",
        curtain: view,
      });
    }
    this._showWhatItCan();
    this._renderSched();
    this.emit("curtain");
  }
  /**
   * Whether a curtain can do something ("scenes", "music", "profiles", "speed_test", "brightness_test"; docs/adr/014).
   * `which`: an address or a list of them; for a list, one that can is enough. Without it: any curtain.
   */
  can(what, which = this.info.curtains.map((c) => c.address)) {
    return [which].flat().some((a) => this.info.curtains.find((c) => c.address === a)?.capabilities?.[what] !== false);
  }
  /** Leave out what the chosen curtains cannot do. */
  _showWhatItCan() {
    const builtin = this.can("scenes", this.targetCurtains);
    this.$("tabbar").querySelector('[data-tab="builtin"]')?.classList.toggle("hide", !builtin);
    this._fitTabs?.();
    if (!builtin && this.current?.constructor.id === "builtin") this.openTab("effects");
    this.$("s_prof").parentElement.classList.toggle("hide", !this.can("profiles", this.viewCurtain));
  }
  get multi() {
    return this.info.curtains.length > 1;
  }
  curtainName(address) {
    return this.info.curtains.find((c) => c.address === address)?.name || address;
  }
  /** The curtains the current choice covers. */
  get targetCurtains() {
    return this.curtain === "all" ? this.info.curtains.map((c) => c.address) : [this.curtain];
  }

  _render() {
    const all = [...CREATE_TABS, null, ...MANAGE_TABS];
    for (const T of all) if (T) this.tabs[T.id] = new T(this);
    const multi = this.info.curtains.length > 1;
    this.$("body").innerHTML = `
    <div class="layout">
      <div class="card stage">
        ${multi ? `<select id="curtain" title="Which curtain">${this.info.curtains.map((c) => `<option value="${esc(c.address)}">${esc(c.name)}</option>`).join("")}<option value="all">All curtains</option></select>
        <div class="hint hide" id="curtainhint"></div>` : ""}
        <div class="screen">
          <canvas class="grid" id="stage"></canvas>
          <button class="pill live" id="pill"><span class="dot"></span><span id="pilltext">Live</span></button>
          <div class="stagenote hide" id="stagenote"></div>
        </div>
        <div class="viewrow"><ha-icon icon="mdi:crop"></ha-icon><span class="grow" id="viewtext"></span>
          <button class="link hide" id="seen" title="The curtain is mirrored: show it as seen from outside or from the room"></button>
          ${this.isAdmin ? `<button class="link" id="vedit" title="Visible area and mirror"></button>` : ""}</div>
        <div class="lchips hide" id="lchips"></div>
        <div class="now">
          <div class="what"><div class="name" id="nowname">–</div><div class="sub" id="nowsub"></div></div>
          <button class="iconbtn" id="stop" title="Stop (keep the last picture)"><ha-icon icon="mdi:stop"></ha-icon></button>
          <button class="iconbtn" id="off" title="Turn the curtain off"><ha-icon icon="mdi:power"></ha-icon></button>
        </div>
        <div class="moderow hide" id="moderow"><span class="lbl" id="modelabel">Lighting mode</span>
          <div class="seg" id="lightmode" role="group" aria-labelledby="modelabel">${LIGHT_MODES.map(([id, name, about]) => `<button data-mode="${id}" title="${about}">${name}</button>`).join("")}</div>
          ${LIGHT_LEVELS.map(([id, name, about]) => `<label class="slider level hide" data-level="${id}" title="${about}"><span>${name}</span><input type="range" min="0" max="100"><output></output></label>`).join("")}</div>
        <div class="showcard hide" id="showcard"></div>
        <label class="slider level" title="How bright this curtain is, whatever it shows"><span>This curtain</span><input type="range" id="brightness" min="1" max="100"><output id="bval"></output></label>
        <div class="errbar hide" id="error"><ha-icon icon="mdi:alert-circle-outline"></ha-icon><span id="errtext"></span></div>
        <div class="schedbox" id="sched"></div>
        <details class="stats"><summary>Connection details ▾</summary>
          <div class="statgrid">
            <div class="stat"><b id="s_up">–</b>last upload s</div>
            <div class="stat"><b id="s_avg">–</b>average s</div>
            <div class="stat"><b id="s_fps">–</b>frames / s</div>
            <div class="stat"><b id="s_frames">–</b>frames sent</div>
            <div class="stat"><b id="s_prof">–</b>speed profile</div>
            <div class="stat"><b id="s_state">–</b>engine</div>
          </div>
        </details>
      </div>
      <div class="card work">
        <nav class="tabbar" id="tabbar"><div class="tabs" id="tabs">${all
          .filter((T) => !T || T.id !== "settings")
          .map((T) => (T ? `<button data-tab="${T.id}" title="${esc(T.label)}"><ha-icon icon="${T.icon}"></ha-icon><span>${esc(T.label)}</span></button>` : `<div class="sep"></div>`))
          .join("")}</div>${
          this.tabs.settings ? `<button class="gear" data-tab="settings" title="Settings"><ha-icon icon="mdi:cog-outline"></ha-icon></button>` : ""
        }</nav>
        ${Object.values(this.tabs).map((t) => `<section class="pane hide" data-pane="${t.constructor.id}"></section>`).join("")}
        <div class="dock hide" id="dock">
          <canvas class="mini" id="dockmini" title="Back to the big preview"></canvas>
          <div class="grow" id="docktext"></div>
          <select id="dur" title="How long">${DURATIONS.map(([v, l]) => `<option value="${v}" ${v === this.prefs.duration ? "selected" : ""}>${l}</option>`).join("")}</select>
          <button class="sec" id="save" title="Save to library"><ha-icon icon="mdi:bookmark-plus-outline"></ha-icon><span class="wide">Save</span></button>
          <button class="act" id="show"><ha-icon icon="mdi:play"></ha-icon>Show<span class="wide">&nbsp;on curtain</span></button>
        </div>
      </div>
    </div>`;

    this.stage = new LedGrid(this.$("stage"));
    // Phones: a small copy of the stage in the bottom bar, since the big one scrolls away.
    const mini = new LedGrid(this.$("dockmini"), { mini: true });
    const setStage = this.stage.set.bind(this.stage);
    this.stage.set = (frame) => {
      setStage(frame);
      mini.view = this.stage.view;
      if (this.$("dockmini").offsetWidth) mini.set(frame);
    };
    this.$("seen").addEventListener("click", () => {
      this.savePrefs({ room: !this.prefs.room });
      this._applyView();
    });
    this.$("vedit")?.addEventListener("click", () => editView(this));
    this.$("dockmini").addEventListener("click", () => this.$("stage").scrollIntoView({ behavior: "smooth", block: "center" }));
    this.$("curtain")?.addEventListener("change", (ev) => this._selectCurtain(ev.target.value));
    this.$("pill").addEventListener("click", () => this.previewing && this.stopPreview());
    this.$("stop").addEventListener("click", () => this.call("stop", {}).then(() => this.toast("Stopped")));
    this.$("off").addEventListener("click", () => this.play({ type: "off" }, null, "Curtain off"));
    const br = this.$("brightness");
    br.addEventListener("input", () => (this.$("bval").textContent = br.value + "%"));
    br.addEventListener("change", () => this.call("settings", { brightness: Number(br.value) }));
    this.$("lightmode").addEventListener("click", (ev) => {
      const mode = ev.target.closest("button[data-mode]")?.dataset.mode;
      if (mode) this.setLighting(mode);
    });
    this.shadowRoot.querySelectorAll("[data-level]").forEach((row) => {
      const input = row.querySelector("input");
      input.addEventListener("input", () => (row.querySelector("output").textContent = `${input.value}%`));
      input.addEventListener("change", () => this.setLightLevel(row.dataset.level, Number(input.value)));
    });
    this.$("tabbar").addEventListener("click", (ev) => {
      const t = ev.target.closest("button[data-tab]")?.dataset.tab;
      if (t) this.openTab(t);
    });
    // One row of tabs: labels drop to icons (the open tab keeps its label) when they don't fit.
    const bar = this.$("tabbar");
    const strip = this.$("tabs");
    this._fitTabs = () => {
      bar.classList.remove("compact");
      if (strip.scrollWidth > strip.clientWidth + 1) bar.classList.add("compact");
      const on = strip.querySelector("button.on");
      if (on) {
        const left = on.offsetLeft - strip.offsetLeft;
        if (left < strip.scrollLeft) strip.scrollLeft = left - 8;
        else if (left + on.offsetWidth > strip.scrollLeft + strip.clientWidth)
          strip.scrollLeft = left + on.offsetWidth - strip.clientWidth + 8;
      }
    };
    new ResizeObserver(() => this._fitTabs()).observe(bar);
    strip.addEventListener(
      "wheel",
      (ev) => {
        if (strip.scrollWidth <= strip.clientWidth || Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) return;
        strip.scrollLeft += ev.deltaY;
        ev.preventDefault();
      },
      { passive: false }
    );
    this.$("dur").addEventListener("change", (ev) => this.savePrefs({ duration: ev.target.value }));
    this.$("show").addEventListener("click", () => this._dockShow());
    this.$("save").addEventListener("click", () => this._dockSave());
    this.shadowRoot.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && this.previewing) this.stopPreview();
    });

    for (const t of Object.values(this.tabs)) {
      const pane = this.shadowRoot.querySelector(`[data-pane="${t.constructor.id}"]`);
      t.pane = pane;
    }
    this.openTab(this.tabs[this.prefs.tab] ? this.prefs.tab : "effects");
  }

  openTab(id, payload) {
    const tab = this.tabs[id];
    if (!tab) return;
    if (this.current && this.current !== tab) this.current.hide?.();
    this.current = tab;
    this.savePrefs({ tab: id });
    if (!tab._mounted) {
      tab._mounted = true;
      tab.pane.innerHTML = tab.html();
      tab.mount();
    }
    this.$("tabbar").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.tab === id));
    this._fitTabs?.();
    this.shadowRoot.querySelectorAll("[data-pane]").forEach((p) => p.classList.toggle("hide", p !== tab.pane));
    tab.show?.(payload);
    this.updateDock();
  }

  // ---------------------------------------------------------------- the dock
  updateDock() {
    const tab = this.current;
    const dock = this.$("dock");
    const has = tab && tab.constructor.dock !== false;
    dock.classList.toggle("hide", !has);
    if (!has) return;
    const action = tab.action?.();
    this.$("show").disabled = !action;
    this.$("save").disabled = !action || !this.isAdmin || ["off", "playlist", "item"].includes(action?.type);
    this.$("save").classList.toggle("hide", tab.constructor.noSave === true);
    this.$("docktext").textContent = action ? tab.describe?.() || TYPE_LABELS[action.type] : tab.emptyText || "Pick something to show";
  }
  async _dockShow() {
    const action = this.current?.action?.();
    if (!action) return;
    const v = this.$("dur").value;
    await this.play(action, v ? Number(v) : null, this.current.describe?.());
  }
  async _dockSave() {
    const action = this.current?.action?.();
    if (!action) return;
    await this.saveToLibrary(action, this.current.suggestName?.() || this.current.describe?.() || "My design", {
      id: this.current.editingId?.() || null,
    });
  }

  // ------------------------------------------------------------------ actions
  async ws(msg, { quiet = false } = {}) {
    try {
      return await this._hass.callWS(msg);
    } catch (e) {
      if (!quiet) this.toast(e.message || String(e), true);
      throw e;
    }
  }
  async call(service, data, returnResponse = false) {
    try {
      return await this._hass.callService("curtain_studio", service, { curtain: this.curtain, ...data }, undefined, true, returnResponse);
    } catch (e) {
      this.toast(e.message || String(e), true);
      throw e;
    }
  }
  async play(action, duration = null, label = null) {
    this.stopPreview();
    try {
      await this.ws({
        type: "curtain_studio/play_action",
        curtain: this.curtain,
        action,
        ...(duration ? { duration } : {}),
        ...(label ? { name: String(label).slice(0, 80) } : {}),
      });
      const what = label || TYPE_LABELS[action.type] || "it";
      this.toast(action.type === "off" ? "Curtain off" : `Showing ${what}${duration ? ` for ${DURATIONS.find(([v]) => Number(v) === duration)?.[1] || duration + " s"}` : ""}`);
      return true;
    } catch {
      return false;
    }
  }
  async saveToLibrary(action, name, { id = null } = {}) {
    const res = await ui.dialog(this.shadowRoot, {
      heading: id ? "Update library item" : "Save to library",
      fields: [
        { key: "name", label: "Name", value: name },
        { key: "favorite", label: "Favourite ★", type: "checkbox", value: false },
        ...(id ? [{ key: "copy", label: "Save as a new copy instead", type: "checkbox", value: false }] : []),
      ],
      ok: "Save",
    });
    if (!res || !res.name) return null;
    try {
      const out = await this.ws({ type: "curtain_studio/library/save", name: res.name, action, ...(id && !res.copy ? { item_id: id } : {}), favorite: res.favorite });
      this.toast(`Saved “${res.name}” to the library`);
      return out.item_id;
    } catch {
      return null;
    }
  }

  toast(text, err = false) {
    const t = this.$("toast");
    if (!t) return;
    t.textContent = text;
    t.classList.toggle("err", !!err);
    t.classList.add("show");
    clearTimeout(this._toastT);
    this._toastT = setTimeout(() => t.classList.remove("show"), err ? 5000 : 2400);
  }

  // ---------------------------------------------------------------- preview
  /** Minimum ms per streamed frame so previews match what the curtain can do. */
  get curtainMs() {
    if (!this.prefs.realSpeed) return 0;
    if (!this.can("profiles", this.viewCurtain)) return 250; // by wire, effects take a step every 0.25 s (wired_player.py)
    const avg = this.snapshot?.status?.avg_upload_s;
    return Math.min(3500, Math.max(300, (avg || 0.6) * 1000));
  }
  _previewFrames(frames, durations, { streamed = true, label = "Preview" } = {}) {
    this._stopAnim?.();
    if (!frames?.length) return;
    if (this._inShow()) {
      // During a show the stage mirrors the curtain.
      if (!this._showToastAt || Date.now() - this._showToastAt > 30000) this.toast("A show is running. The stage shows the curtain until it ends.");
      this._showToastAt = Date.now();
      return;
    }
    this._stopMotion();
    this.previewing = true;
    this.$("stage").style.filter = "";
    this.$("stagenote").classList.add("hide");
    this._pill(label);
    this._stopAnim = animate(this.stage, frames, durations, streamed ? this.curtainMs : 0);
  }
  /** The curtain the stage follows: its visible area and mirror (docs/adr/009), or null for the whole curtain. */
  get curtainView() {
    return plainView(this.snapshot?.view) ? null : this.snapshot.view;
  }
  /** The stage shows the LEDs as the audience sees them, the hidden part dimmed; "from the room" keeps the LEDs' left and right. */
  _applyView() {
    const v = this.snapshot?.view;
    const key = JSON.stringify([v, !!this.prefs.room]);
    const part = v && (v.width < 20 || v.height < 20);
    const seen = this.$("seen");
    seen.classList.toggle("hide", !v?.mirror);
    seen.textContent = this.prefs.room ? "Show from outside" : "Show from the room";
    this.$("viewtext").textContent = `${part ? `Visible area ${v.width}×${v.height}` : "Whole curtain"}${v?.mirror ? ", mirrored" : ""}${
      v?.flip_vertical ? ", upside down" : ""}${v?.mirror ? (this.prefs.room ? " · seen from the room" : " · seen from outside") : ""}`;
    const edit = this.$("vedit");
    if (edit) edit.textContent = this.curtainView ? "Change" : "Set a visible area";
    if (key === this._viewKey) return;
    this._viewKey = key;
    this.stage.setView(gridView(v, { room: !!this.prefs.room }));
    this.emit("view");
  }
  /** Frames a tab made itself. With a visible area or mirror the server places them first, as the curtain would. */
  previewFrames(frames, durations, opts = {}) {
    if (!frames?.length || !this.curtainView) return this._previewFrames(frames, durations, opts);
    const action = frames.length === 1
      ? { type: "picture", frame: frames[0] }
      : { type: "animation", frames, durations: frames.map((_, i) => (Array.isArray(durations) ? durations[i] : durations) || 500), loops: 0 };
    if (opts.place) action.place = opts.place;
    return this.previewAction(action, { label: opts.label, count: Math.min(200, frames.length) });
  }
  async previewAction(action, { label = "Preview", place = null, count = 60 } = {}) {
    const serial = (this._pv = (this._pv || 0) + 1);
    try {
      const msg = { type: "curtain_studio/preview_action", action, frames: count, curtain: this.viewCurtain };
      if (place) msg.place = place;
      const res = await this.ws(msg, { quiet: true });
      if (serial !== this._pv) return res;
      if (res.native) {
        this.stopPreview();
        if (!this._inShow()) this._pill("Plays on the curtain only", true);
      } else this._previewFrames(res.frames, res.durations, { streamed: ["prelude", "choreography"].includes(action.type) ? false : res.streamed, label });
      return res;
    } catch (e) {
      if (serial === this._pv) this._pill(e.message || "Preview failed", true);
      return null;
    }
  }
  stopPreview() {
    this._pv = (this._pv || 0) + 1;
    this._stopAnim?.();
    this._stopAnim = null;
    this.previewing = false;
    this._pill();
    if (this.snapshot) this._drawSnapshot(this.snapshot);
  }
  _pill(label, note = false) {
    const pill = this.$("pill");
    if (!pill) return;
    if (!this.previewing && !note) {
      pill.className = "pill live";
      this.$("pilltext").textContent = this._inShow() ? "Live on curtain · show" : "Live on curtain";
      pill.title = "";
      return;
    }
    pill.className = "pill preview";
    this.$("pilltext").textContent = `${label} · not sent  ✕`;
    pill.title = "Back to what the curtain shows";
    if (note) this.previewing = true;
  }

  // --------------------------------------------------------------- snapshot
  _onSnapshot(snap) {
    const wasInShow = this._inShow();
    this.snapshot = snap;
    this._applyView();
    if (this._inShow() && this.previewing) {
      // A show took the curtain: the stage follows it instead of the preview.
      this._stopAnim?.();
      this._stopAnim = null;
      this.previewing = false;
    }
    if (this._inShow() !== wasInShow) {
      this._pill();
      this._pollShows();
    }
    if (!this.previewing) this._drawSnapshot(snap);
    const s = snap.status;
    const showing = s.item || s.job;
    this.$("nowname").textContent = showing ? showing : s.state === "idle" ? "Nothing running" : s.state;
    const parts = [];
    if (s.state === "playing") parts.push("Playing");
    else if (s.state === "testing") parts.push("Speed test");
    else parts.push(showing ? "Finished – last picture stays" : "Idle");
    if (s.origin && ORIGIN[s.origin] && showing) parts.push(ORIGIN[s.origin]);
    this.$("nowsub").textContent = parts.join(" · ");
    const trouble = s.error || (s.state === "playing" && s.skipped?.length ? `Skipped: ${s.skipped.join("; ")}` : "");
    this.$("error").classList.toggle("hide", !trouble);
    this.$("errtext").textContent = trouble;
    const br = this.$("brightness");
    if (this.shadowRoot.activeElement !== br) br.value = snap.brightness;
    this.$("bval").textContent = snap.brightness + "%";
    const set = (id, v) => (this.$(id).textContent = v ?? "–");
    set("s_up", s.last_upload_s);
    set("s_avg", s.avg_upload_s);
    set("s_fps", s.fps);
    set("s_frames", s.frames_sent);
    set("s_prof", snap.profile);
    set("s_state", s.state);
    this._renderSched();
    this.emit("snapshot");
  }

  _renderSched() {
    const box = this.$("sched");
    if (!box) return;
    const sc = this.schedule;
    if (!sc) {
      box.innerHTML = "";
      return;
    }
    const cfg = sc.config;
    const view = this.viewCurtain;
    // One curtain: its own state. "All curtains": on only when every curtain follows the schedule.
    const on = this.targetCurtains.every((a) => scheduleEnabledFor(sc, a));
    const st = (this.curtain !== "all" && sc.status?.curtains?.[view]) || sc.status || {};
    const origin = this.snapshot?.status?.origin;
    let text;
    if (!sc.config.rules.length) text = `<b>Schedule</b><br><span class="muted">No rules yet</span>`;
    else if (!on) text = `<b>Schedule is off</b><br><span class="muted">${sc.config.rules.length} rule${sc.config.rules.length > 1 ? "s" : ""} waiting</span>`;
    else {
      const now = st.active ? `Now: <b>${esc(st.active)}</b>${st.until ? ` until ${hhmm(st.until)}` : ""}` : "Nothing scheduled right now";
      const next = st.next ? `<br><span class="muted">Next: ${esc(st.next)} · ${hhmm(st.next_at)}</span>` : "";
      text = now + next;
    }
    const override = on && origin && origin !== "schedule" && (st.active || scheduleFallbackFor(sc, view));
    box.innerHTML = `<ha-icon icon="mdi:calendar-clock"></ha-icon><div class="grow">${text}${
      override ? `<br><span class="muted">Paused by a manual show · </span><button class="link" id="resume">Resume</button>` : ""
    }</div>${
      sc.config.rules.length
        ? `<label class="switch" title="Schedule on/off"><input type="checkbox" id="schedon" ${on ? "checked" : ""} ${this.isAdmin ? "" : "disabled"}><span></span></label>`
        : `<button class="link" id="schedgo">Set up</button>`
    }`;
    box.querySelector("#resume")?.addEventListener("click", () =>
      this.ws({ type: "curtain_studio/schedule/resume", curtain: this.curtain }).then(() => this.toast("Schedule resumed")),
    );
    box.querySelector("#schedgo")?.addEventListener("click", () => this.openTab("schedule"));
    box.querySelector("#schedon")?.addEventListener("change", (ev) => this.setScheduleEnabled(ev.target.checked));
  }
  /** curtain: an address, or "all"/undefined for the default every curtain follows. */
  async setScheduleEnabled(enabled, curtain = this.multi ? this.curtain : "all") {
    try {
      await this.ws({ type: "curtain_studio/schedule/set_enabled", enabled, curtain });
      const who = curtain && curtain !== "all" && this.multi ? ` on ${this.curtainName(curtain)}` : "";
      this.toast((enabled ? "Schedule on" : "Schedule off") + who);
    } catch {
      this._renderSched();
    }
  }
}

if (!customElements.get("curtain-studio-panel")) customElements.define("curtain-studio-panel", CurtainStudioPanel);
