// Curtain Studio – the card Television in the tab Room (docs/adr/044): the lights follow the picture of the projector. The server says in `status.television` how it goes (tv.py).
const V = new URL(import.meta.url).search;
const { esc } = await import(new URL(`./ui.js${V}`, import.meta.url).href);

const LEVELS = [["curtain", "Curtain"], ["strips", "LED strips"], ["lamps", "Lamps"]];

export class TelevisionCard {
  /** `box`: the element to fill. `app`: the page, for its connection. */
  constructor(box, app) {
    this.box = box;
    this.app = app;
  }
  /** What the server says about all lights, again after every change. */
  update(status) {
    const tv = status.television;
    if (!tv) return;
    const follow = status.lamps.filter((l) => l.enabled && l.television), there = { curtain: true, strips: follow.some((l) => l.wled), lamps: follow.some((l) => l.light) };
    const shape = JSON.stringify([tv.on, tv.address, tv.asks, tv.server, tv.port, there]);
    if (shape !== this.shape) {
      this.shape = shape;
      this._draw(tv, there);
    }
    this.box.querySelector("#tv_on").checked = tv.on;
    const says = this.box.querySelector("#tv_says");
    if (says) says.textContent = tv.text;
    says?.classList.toggle("bad", tv.state === "broken");
    for (const row of this.box.querySelectorAll("[data-tv]")) {
      const input = row.querySelector("input"), value = tv.levels[row.dataset.tv];
      if (input.matches(":active")) continue; // somebody is moving it
      input.value = value;
      row.querySelector("output").textContent = `${value}%`;
    }
  }
  _draw(tv, there) {
    const setUp = `<ol class="hint"><li>On the projector, install <b>Universal Ambient Light</b> from Google Play.</li><li>In the app, choose <b>Hyperion</b> as the output.</li><li>If the app does not find Curtain Studio by itself, enter the address ${esc(tv.server || "of Home Assistant")} and the port ${esc(tv.port)}.</li></ol>`;
    this.box.innerHTML = `<h3>Television</h3>
      <p class="hint">While you watch, the curtain, strips and lamps glow in the colours of the picture. When music plays, they follow the music instead.</p>
      <div class="field"><label for="tv_on">Light with television</label><label class="switch"><input type="checkbox" id="tv_on"><span></span></label></div>
      ${tv.on ? `<p class="hint" id="tv_says" role="status"></p>
        ${tv.address ? "" : setUp}
        ${tv.asks ? `<p class="hint">A device at ${esc(tv.asks)} wants to send its picture. ${this.app.isAdmin ? `If it is your projector, <button class="link" id="tv_allow">use this device</button>.` : "Only an administrator can allow it."}</p>` : ""}
        ${LEVELS.filter(([kind]) => there[kind]).map(([kind, name]) => `<label class="slider level" data-tv="${kind}"><span>${name}</span><input type="range" min="0" max="100"><output></output></label>`).join("")}` : ""}`;
    this.box.querySelector("#tv_on").onchange = (ev) => this._set({ on: ev.target.checked });
    const allow = this.box.querySelector("#tv_allow");
    if (allow) allow.onclick = () => this._ask({ type: "curtain_studio/television/allow", address: tv.asks });
    for (const row of this.box.querySelectorAll("[data-tv]")) {
      const input = row.querySelector("input");
      input.oninput = () => (row.querySelector("output").textContent = `${input.value}%`);
      input.onchange = () => this._set({ [row.dataset.tv]: Number(input.value) });
    }
  }
  _set(changes) {
    return this._ask({ type: "curtain_studio/television/set", ...changes });
  }
  async _ask(message) {
    try {
      this.app._showLighting(await this.app._hass.callWS(message));
    } catch (e) {
      this.app.toast(e.message || String(e), true);
      this.shape = null; // the switch shows again what is true
      if (this.app.lighting) this.update(this.app.lighting);
    }
  }
}
