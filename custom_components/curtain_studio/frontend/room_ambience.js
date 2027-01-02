// Curtain Studio – the card Ambience in the tab Room (docs/adr/050): light without music, in the mood that somebody chooses. The server says in `status.ambience` what there is (ambience.py).
const V = new URL(import.meta.url).search;
const { esc } = await import(new URL(`./ui.js${V}`, import.meta.url).href);

/** The colours of a mood on its button. */
export const gradient = (colours) => `linear-gradient(135deg, ${colours.join(", ")})`;

/** What is written below the buttons: what the lights do, or what the chosen mood looks like. */
export function says({ mood, moods, text }) {
  const chosen = moods.find((m) => m.id === mood);
  if (!chosen) return "Light without music for the curtain, strips and lamps. Music and the television come first.";
  return [chosen.about, text].filter(Boolean).join(" ");
}

export class AmbienceCard {
  /** `box`: the element to fill. `app`: the page, for its connection. */
  constructor(box, app) {
    this.box = box;
    this.app = app;
  }
  /** What the server says about all lights, again after every change. */
  update(status) {
    const now = status.ambience;
    if (!now) return;
    const shape = JSON.stringify(now.moods.map((m) => m.id));
    if (shape !== this.shape) {
      this.shape = shape;
      this._draw(now);
    }
    for (const b of this.box.querySelectorAll("[data-mood]")) b.setAttribute("aria-pressed", String(b.dataset.mood === (now.mood || "")));
    this.box.querySelector("#amb_says").textContent = says(now);
    const input = this.box.querySelector("#amb_level");
    if (input.matches(":active")) return; // somebody is moving it
    input.value = now.brightness;
    this.box.querySelector("#amb_level + output").textContent = `${now.brightness}%`;
  }
  _draw(now) {
    const button = (id, name, colours) => `<button class="mood" data-mood="${esc(id)}" aria-pressed="false"><i style="background:${esc(colours)}"></i><span>${esc(name)}</span></button>`;
    this.box.innerHTML = `<h3>Ambience</h3>
      <div class="moods" role="group" aria-label="Mood">${button("", "Off", "var(--divider-color)")}${now.moods.map((m) => button(m.id, m.name, gradient(m.colours))).join("")}</div>
      <p class="hint" id="amb_says" role="status"></p>
      <label class="slider level"><span>Brightness</span><input type="range" min="0" max="100" id="amb_level"><output></output></label>`;
    for (const b of this.box.querySelectorAll("[data-mood]")) b.onclick = () => this._set({ mood: b.dataset.mood || null });
    const input = this.box.querySelector("#amb_level");
    input.oninput = () => (this.box.querySelector("#amb_level + output").textContent = `${input.value}%`);
    input.onchange = () => this._set({ brightness: Number(input.value) });
  }
  async _set(changes) {
    try {
      this.app._showLighting(await this.app._hass.callWS({ type: "curtain_studio/ambience/set", ...changes }));
    } catch (e) {
      this.app.toast(e.message || String(e), true);
      if (this.app.lighting) this.update(this.app.lighting);
    }
  }
}
