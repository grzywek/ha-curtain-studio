// Curtain Studio – how the lamps of the room are connected (docs/adr/033): the list under the 3D room in the tab Room.
//
// The room file says which lamps there are, where they are and how bright they get. The user only says here how each one is reached. What Curtain Studio
// saves (lamps.py) is made from both. So nothing has to be typed twice, and the preview and the real lamps agree.
const V = new URL(import.meta.url).search;
const load = (f) => import(new URL(`./${f}${V}`, import.meta.url).href);
const { add, cross, dot, length, mul, normalize, sub } = await load("room_scene.js");
const { STRENGTH, brightest } = await load("room_light.js");
const { esc } = await load("ui.js");

const PARTS = 14; // colours a metre along a strip, unless the room file says something else: one every 7 cm
const PIXELS = 70; // a metre, on the strips that are usual with WLED
const EDGE = 20 / 19; // the curtain's picture ends half an LED's distance beyond the first and the last LED
const short = (v) => Math.round(v * 1000) / 1000;

// ---------------------------------------------------------------- the room file -> the lamps
/** The strips and lamps of a room that take part in shows. */
export const partOf = (room) => (room?.lights || []).filter((l) => (l.kind === "strip" || l.kind === "spot") && l.show !== false);

/** How many colours a lamp has in a lights file. The worker counts the same, in Python, which rounds 10.5 to 10 and 11.5 to 12. */
export function cellsOf(light) {
  if (light.kind !== "strip") return 1;
  const exact = length(sub(light.to, light.from)) * (light.parts ?? PARTS), near = Math.round(exact);
  return Math.max(1, near - exact === 0.5 && near % 2 ? near - 1 : near);
}

/**
 * Where a lamp's first and last cell are, as seen from the curtain. `way`: the metres that light runs there, straight out of the curtain and then sideways.
 * `side`: which place of the curtain they continue, from 0 at its left edge to 1 at its right one.
 */
export function whereIs(light, curtain) {
  if (!curtain) return { way: [0, 0], side: [0.5, 0.5] }; // the same as in lamps.py
  const cells = cellsOf(light), along = (n) => add(light.from, mul(sub(light.to, light.from), n / cells));
  const wide = length(curtain.right), right = normalize(curtain.right), out = normalize(cross(curtain.down, curtain.right));
  const middle = add(curtain.at, mul(add(curtain.right, curtain.down), 0.5));
  const ends = (light.kind === "strip" ? [along(0.5), along(cells - 0.5)] : [light.at, light.at]).map((at) => {
    const from = sub(at, middle), across = dot(from, right);
    return [Math.hypot(dot(from, out), Math.max(0, Math.abs(across) - (wide / 2) * EDGE)), Math.max(0, Math.min(1, across / wide + 0.5))];
  });
  return { way: ends.map(([way]) => short(way)), side: ends.map(([, side]) => short(side)) };
}

const pixelsOf = (light) => Math.max(1, Math.round(length(sub(light.to, light.from)) * PIXELS));
const curtainOf = (room) => room.lights.find((l) => l.kind === "curtain");
const addressOf = ({ host, port = 80 }) => (port === 80 ? host : `${host}:${port}`);

/**
 * The lamps as the list shows them. `how`: "none", "light" or "wled". `saved`: the lamps that Curtain Studio has. `edited`: rows that the user has changed and
 * not saved yet; they stay. A lamp whose entity the room file knows is connected with it from the start.
 */
export function rowsOf(room, saved, edited = []) {
  return partOf(room).map((light) => {
    const id = String(light.id), name = light.name || id, kept = edited.find((r) => r.id === id), lamp = saved.find((l) => l.id === id), wled = lamp?.wled;
    if (kept) return { ...kept, name };
    const entity = lamp ? lamp.light : light.entity;
    return {
      id, name, kind: light.kind, how: wled ? "wled" : entity ? "light" : "none", light: lamp?.light || light.entity || "",
      address: wled ? addressOf(wled) : "", pixels: wled?.pixels ?? (light.kind === "strip" ? pixelsOf(light) : 1), first: wled?.first ?? 0, reversed: wled?.reversed ?? false,
      offset_ms: lamp?.offset_ms ?? 0, enabled: lamp?.enabled ?? true, television: lamp?.television ?? true, budget: lamp?.budget, edited: false,
    };
  });
}

/** What Curtain Studio should save: `LAMP` in lamps.py for every connected lamp. A field that is empty goes as null, and the server says what it needs. */
export function lampsOf(room, rows) {
  return rows.filter((r) => r.how !== "none").map((r) => {
    const light = partOf(room).find((l) => String(l.id) === r.id), [, host, port] = r.address.trim().match(/^(.*?)(?::(\d+))?$/);
    return {
      id: r.id, name: r.name, ...(r.how === "light" ? { light: r.light } : { wled: { host, port: port ? Number(port) : 80, first: r.first, pixels: r.pixels, reversed: r.reversed } }),
      cells: cellsOf(light), ...whereIs(light, curtainOf(room)), strength: light.strength ?? STRENGTH[light.kind], party: light.party ?? null,
      offset_ms: r.offset_ms, enabled: r.enabled, television: r.television, ...(r.budget === undefined ? {} : { budget: r.budget }),
    };
  });
}

/** What the room file should say after saving: the entity of each lamp, for the live view of the room. A strip on WLED keeps the one it has. */
export function entitiesOf(room, rows) {
  return partOf(room).flatMap((light) => {
    const row = rows.find((r) => r.id === String(light.id)), entity = !row || row.how === "wled" ? light.entity || null : row.how === "light" ? row.light : null;
    return entity === (light.entity || null) ? [] : [{ id: light.id, entity }];
  });
}

const plain = (l) => JSON.stringify([l.id, l.name, l.light ?? null, l.wled ? [l.wled.host, l.wled.port ?? 80, l.wled.first ?? 0, l.wled.pixels, l.wled.reversed ?? false] : null, l.cells, l.way, l.side, l.strength, l.party ?? null, l.offset_ms, l.enabled, l.television ?? true]);
export const same = (lamps, saved) => lamps.length === saved.length && lamps.every((l, i) => plain(l) === plain(saved[i]));

// ---------------------------------------------------------------- words
const HOW = { none: "Not connected", light: "Light in Home Assistant", wled: "LED strip on WLED" };
const STATES = {
  off: "Switched off", idle: "Ready", playing: "Playing", not_reached: "Can't be reached", failed: "Not taking part",
  taken: "Used as normal light. Rejoins after you switch it off.",
};
/** What a lamp does now, from its `now` in the status. */
export function stateOf(now) {
  if (!now) return { text: "Not connected", bad: false };
  return { text: now.problem || STATES[now.state] || now.state, bad: now.state === "not_reached" || now.state === "failed" };
}

/** What the page says about a Hue bridge (`Bridges.status` in hue.py). `error`: what the last click brought. */
export function bridgeText({ lamps, connected, problem }, error = "") {
  if (error || problem) return { text: error || problem, bad: true };
  const those = lamps === 1 ? "Your Hue lamp" : `Your ${lamps} Hue lamps`;
  if (connected) return { text: `Connected. ${those} will react to the music without delay.`, bad: false };
  return { text: `${those} can react faster${lamps === 1 ? "" : " and in sync"}. Press the large round button on the bridge, then click Connect within 30 seconds.`, bad: false };
}

/** What is missing before the lamps can be saved at all. */
export function missingIn(rows) {
  for (const r of rows) {
    if (r.how === "light" && !r.light) return `${r.name}: choose its Home Assistant light.`;
    if (r.how === "wled" && !r.address.trim()) return `${r.name}: enter its WLED address.`;
  }
  return "";
}

const FIELDS = { host: "address", port: "address", pixels: "pixel count", first: "first pixel", light: "light", offset_ms: "delay" };
/** The server counts the lamps in its refusal (“2 → wled → host”). Here they have names. */
export function named(message, lamps) {
  return message.replace(/^(The lamps cannot be saved: )(\d+)((?: → \w+)*): /, (all, start, n, path) => {
    const lamp = lamps[n - 1], field = FIELDS[path.split(" → ").at(-1)];
    return lamp ? `${start}${lamp.name}${field ? `, ${field}` : ""}: ` : all;
  });
}

/** The lights that can be chosen: those that can be dimmed. `lights`: what the server offers, without the curtains' own. */
export function dimmable(lights, states) {
  return lights.filter(({ entity_id }) => (states[entity_id]?.attributes?.supported_color_modes || []).some((m) => m !== "onoff"));
}

// ---------------------------------------------------------------- the list
export class RoomLamps {
  /**
   * `box`: where the list goes. `room()`: the room file, or null while there is only the example. `curtain()`: the address of the curtain in this room.
   * `change(id, changes)`: writes what the room file says about a light.
   */
  constructor(box, app, { room, curtain, change }) {
    Object.assign(this, { box, app, room, curtain, change, rows: [], saved: null, now: {}, lights: [], open: new Set(), message: "", bad: false, busy: false });
    box.addEventListener("input", (ev) => this._edit(ev.target, false));
    box.addEventListener("change", (ev) => this._edit(ev.target, true));
    box.addEventListener("click", (ev) => {
      const hue = ev.target.closest("[data-hue]");
      if (ev.target.closest("#rl_save")) this._save();
      else if (hue) this._hue(hue.dataset.hue, hue.dataset.does);
    });
    box.addEventListener("toggle", (ev) => this.open[ev.target.open ? "add" : "delete"](ev.target.dataset.more), true);
  }
  /** Ask which lights there are. New ones may have come since the last time. */
  async refresh() {
    if (!this.app.isAdmin) return;
    try {
      this.lights = (await this.app.ws({ type: "curtain_studio/shows/settings" }, { quiet: true })).available.lights;
      this.lightsError = "";
    } catch (e) {
      this.lightsError = `Couldn't load the lights from Home Assistant: ${e.message || e}`;
    }
    this._draw();
  }
  /** The mode, the lamps or what they do has changed. Rows that the user is changing stay as they are. */
  update(status) {
    const saved = status.lamps.map(({ now, ...lamp }) => lamp), other = !this.saved || !same(saved, this.saved) || status.curtain !== this.savedCurtain;
    this.now = Object.fromEntries(status.lamps.map((l) => [l.id, l.now]));
    this.hue = status.hue || [];
    [this.saved, this.savedCurtain] = [saved, status.curtain];
    if (other) this.changed();
    else this._states();
  }
  /** The room has changed: other lamps, places or brightness, or another entity chosen in the room itself. */
  changed() {
    if (!this.saved) return;
    const room = this.room(), entities = Object.fromEntries(partOf(room).map((l) => [String(l.id), l.entity || ""]));
    for (const row of this.rows)
      if (this.entities && row.id in entities && entities[row.id] !== this.entities[row.id] && row.how !== "wled" && entities[row.id] !== (row.how === "light" ? row.light : ""))
        Object.assign(row, { light: entities[row.id], how: entities[row.id] ? "light" : "none", edited: true });
    this.entities = entities;
    this.rows = rowsOf(room, this.saved, this.rows.filter((r) => r.edited));
    this._draw();
  }

  // ---------------------------------------------------------------- drawing
  _draw() {
    if (!this.saved) return;
    const focus = this.box.getRootNode().activeElement?.id, room = this.room(), gone = this.saved.filter((l) => !this.rows.some((r) => r.id === l.id)), admin = this.app.isAdmin;
    const lost = gone.map((l) => `<div class="rlamp"><div class="who"><b>${esc(l.name)}</b><span class="hint">No longer in this room.${admin && room ? " Save to remove it." : ""}</span></div></div>`).join("");
    this.box.innerHTML = `<h3>Connect your lamps</h3>
      ${room ? "" : `<p class="hint">Open your own room file first.</p>`}
      ${room && !this.rows.length ? `<p class="hint">This room has no lamps.</p>` : ""}
      ${this.lightsError ? `<p class="hint bad">${esc(this.lightsError)}</p>` : ""}
      <div class="rlamps">${this.rows.map((r, i) => (admin ? this._row(r, i, room) : this._line(r))).join("")}${lost}</div>
      ${admin && room && (this.rows.length || lost) ? `<div class="row"><button class="act" id="rl_save">Save lamps</button><span class="hint" id="rl_note" role="status"></span></div>` : ""}
      <div id="rl_hue"></div>`;
    this._states();
    if (focus?.startsWith("rl_")) this.box.querySelector(`#${CSS.escape(focus)}`)?.focus();
  }
  /** A lamp for somebody who cannot change it. */
  _line(r) {
    const lamp = this.saved.find((l) => l.id === r.id);
    return `<div class="rlamp"><div class="who"><b>${esc(r.name)}</b><span class="hint" data-now="${esc(r.id)}"></span></div>${lamp ? `<span class="hint">${HOW[lamp.wled ? "wled" : "light"]}</span>` : ""}</div>`;
  }
  _row(r, i, room) {
    const light = partOf(room).find((l) => String(l.id) === r.id), id = (key) => `rl_${i}_${key}`;
    const number = (key, name, value, more = "") => `<label>${name}<input type="number" inputmode="numeric" id="${id(key)}" data-set="${key}" value="${value ?? ""}" step="1" ${more}></label>`;
    const tick = (key, name) => `<label class="tick"><input type="checkbox" id="${id(key)}" data-set="${key}" ${r[key] ? "checked" : ""}> ${name}</label>`;
    const range = (key, name, value, text) => `<label>${name}<span class="rng"><input type="range" id="${id(key)}" data-set="${key}" min="0" max="100" value="${value}"><output>${text}</output></span></label>`;
    const kinds = ["none", "light", ...(r.kind === "strip" || r.how === "wled" ? ["wled"] : [])];
    const lit = { strength: light.strength ?? STRENGTH[light.kind], party: light.party ?? null }, share = (mode) => Math.round(brightest(lit, mode) * 100);
    const reach = r.how === "light" ? `<label class="wide">Light<select id="${id("light")}" data-set="light">${this._options(r.light)}</select></label>`
      : `<label class="wide">Address<input type="text" id="${id("address")}" data-set="address" value="${esc(r.address)}" placeholder="192.0.2.10" inputmode="url" autocapitalize="off" autocorrect="off" spellcheck="false"></label>
        ${number("pixels", "Pixel count", r.pixels, 'min="1"')}${number("first", "First pixel (from 0)", r.first, 'min="0"')}${tick("reversed", "Reversed")}`;
    return `<div class="rlamp" data-lamp="${esc(r.id)}"><div class="who"><b>${esc(r.name)}</b><span class="hint" data-now="${esc(r.id)}"></span></div>
      <select id="${id("how")}" data-set="how" aria-label="Connection of ${esc(r.name)}">${kinds.map((k) => `<option value="${k}" ${k === r.how ? "selected" : ""}>${HOW[k]}</option>`).join("")}</select>
      ${r.how === "none" ? "" : `<div class="set">${reach}${tick("television", "Follows the television")}</div>
        <details data-more="${esc(r.id)}" ${this.open.has(r.id) ? "open" : ""}><summary id="${id("more")}">More</summary><div class="set">
          ${range("strength", "Brightness in Normal", share("normal"), `${share("normal")} %`)}${range("party", "Brightness in Party", share("party"), `${share("party")} %`)}
          ${number("offset_ms", "Delay, ms", r.offset_ms)}${tick("enabled", "Plays in shows")}</div></details>`}</div>`;
  }
  _options(chosen) {
    const all = dimmable(this.lights, this.app._hass.states || {}).map((l) => [l.entity_id, l.name]);
    if (chosen && !all.some(([id]) => id === chosen)) all.push([chosen, this.app._hass.states?.[chosen]?.attributes?.friendly_name || `${chosen} (missing)`]);
    return `<option value="">Choose…</option>${all.map(([id, name]) => `<option value="${esc(id)}" ${id === chosen ? "selected" : ""}>${esc(name)}</option>`).join("")}`;
  }
  /** What each lamp does, and whether something is not saved. The fields stay as they are, so this never disturbs somebody who types. */
  _states() {
    this._bridges();
    for (const el of this.box.querySelectorAll("[data-now]")) {
      const now = this.now[el.dataset.now], { text, bad } = now || !this.app.isAdmin ? stateOf(now) : { text: "", bad: false }; // the choice beside it says “Not connected”
      if (el.textContent !== text) el.textContent = text;
      el.classList.toggle("bad", bad);
    }
    const note = this.box.querySelector("#rl_note");
    if (!note) return;
    const lamps = lampsOf(this.room(), this.rows), other = !same(lamps, this.saved) || (lamps.length > 0 && this.curtain() !== this.savedCurtain);
    const text = this.bad || this.busy || !other ? this.message : "Not saved yet";
    if (note.textContent !== text) note.textContent = text;
    note.classList.toggle("bad", this.bad);
  }
  /** The Hue bridges of the saved lamps, and whether they play in the bridge's fast mode. */
  _bridges() {
    const box = this.box.querySelector("#rl_hue");
    if (!box) return;
    const html = this.hue.map((b) => {
      const { text, bad } = bridgeText(b, this.hueSays?.[b.bridge]);
      const button = this.app.isAdmin ? `<button class="act" data-hue="${esc(b.bridge)}" data-does="${b.connected ? "forget" : "connect"}" ${this.hueBusy ? "disabled" : ""}>${b.connected ? "Disconnect" : "Connect"}</button>` : "";
      return `<div class="rlamp"><div class="who"><b>Hue bridge</b><span class="hint${bad ? " bad" : ""}" role="status">${esc(text)}</span></div>${button}</div>`;
    }).join("");
    if (html !== this.hueShown || !box.firstChild) box.innerHTML = this.hueShown = html;
  }
  async _hue(bridge, does) {
    [this.hueBusy, this.hueSays] = [true, {}];
    this._bridges();
    try {
      this.update(await this.app.ws({ type: `curtain_studio/lighting/hue/${does}`, bridge }, { quiet: true }));
    } catch (e) {
      this.hueSays = { [bridge]: e.message || String(e) };
    }
    this.hueBusy = false;
    this._bridges();
  }
  _say(message, bad = false) {
    [this.message, this.bad] = [message, bad];
    this._states();
  }

  // ---------------------------------------------------------------- changing and saving
  _edit(el, done) {
    const key = el.dataset?.set, row = key && this.rows.find((r) => r.id === el.closest("[data-lamp]").dataset.lamp);
    if (!row) return;
    [this.message, this.bad] = ["", false];
    if (key === "strength" || key === "party") {
      // The room file has the brightness, so the preview shows the change at once.
      if (!done) el.nextElementSibling.textContent = `${el.value} %`;
      else this.change(partOf(this.room()).find((l) => String(l.id) === row.id).id, { [key]: Number(el.value) / 100 });
      return;
    }
    row[key] = el.type === "checkbox" ? el.checked : el.type === "number" ? (el.value === "" ? null : Number(el.value)) : el.value;
    row.edited = true;
    if (key === "how" && done) this._draw();
    else this._states();
  }
  async _save() {
    const room = this.room(), lamps = lampsOf(room, this.rows), missing = missingIn(this.rows);
    if (missing) return this._say(missing, true);
    this.box.inert = this.busy = true; // what somebody types meanwhile would be lost
    this._say("Saving…");
    try {
      const status = await this.app.ws({ type: "curtain_studio/lighting/lamps", lamps, curtain: this.curtain() }, { quiet: true }), entities = entitiesOf(room, this.rows);
      for (const row of this.rows) row.edited = false;
      [this.message, this.busy] = ["Saved", false];
      this.app._showLighting(status);
      this.rows = rowsOf(room, this.saved);
      for (const { id, entity } of entities) this.change(id, { entity });
      this._draw();
    } catch (e) {
      this._say(named(e.message || String(e), lamps), true);
    } finally {
      this.box.inert = this.busy = false;
    }
  }
}
