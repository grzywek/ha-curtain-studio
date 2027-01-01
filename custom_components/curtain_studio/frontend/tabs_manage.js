// Curtain Studio – library + playlists, weekly schedule, settings.
const V = new URL(import.meta.url).search;
const ui = await import(new URL(`./ui.js${V}`, import.meta.url).href);
const { Tab, thumb, animate, debounce, esc, title, segHtml, wireControls, rangeHtml, wireRange, TYPE_LABELS, TYPE_ICONS, dialog, scheduleEnabledFor } = ui;
const { choiceMenu, choiceName, customParts, defaultCards, heardFacts, modelName, models, modelsOf, playerPosition, playingCard, previewSong, previews, songName } = await import(new URL(`./songs.js${V}`, import.meta.url).href);
const { RoomTab } = await import(new URL(`./tabs_room.js${V}`, import.meta.url).href);
const { syncPage } = await import(new URL(`./sync.js${V}`, import.meta.url).href);
const { editPlace, placeText } = await import(new URL(`./view_editor.js${V}`, import.meta.url).href);

const clone = (o) => JSON.parse(JSON.stringify(o));
const OPENINGS = [
  ["auto", "Auto"], ["prism", "Tunnel"], ["drift", "Drift"],
  ["vortex", "Vortex"], ["resonance", "Resonance"], ["shear", "Offset"], ["spectrum", "Spectrum"],
  ["kaleidoscope", "Kaleidoscope"], ["cascade", "Cascade"],
];
const PARTS = [["doing", "In progress"], ["done", "Done"], ["failed", "Not made"], ["list", "Playlist"]]; // of the page Custom
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const RULE_COLORS = ["#ef5350", "#ffa726", "#d4e157", "#66bb6a", "#26c6da", "#42a5f5", "#7e57c2", "#ec407a", "#8d6e63", "#26a69a"];

/** Who designed a choreography, and when: the model, its effort and the version of the brief. Files from before 2026-12-28 name only the model. */
function designedBy(made) {
  if (!made.designer) return "";
  const day = new Date(made.made);
  return `<div class="hint" style="margin-top:6px">Designed by ${esc(made.designer)}${isNaN(day) ? "" : ` on ${day.toLocaleDateString()}`}</div>`;
}
function fmtTime(s) {
  return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}
function fmtSeconds(s) {
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.round((s / 60) * 10) / 10} min`;
  return `${Math.round((s / 3600) * 10) / 10} h`;
}

// ------------------------------------------------------------ action helpers
async function actionLabel(app, a) {
  if (!a) return "Keep what is showing";
  const cat = await app.catalogue;
  switch (a.type) {
    case "item":
      return app.library.items.find((i) => i.id === a.id)?.name || "Missing library item";
    case "playlist":
      return `Playlist · ${app.library.playlists.find((p) => p.id === a.id)?.name || "missing"}`;
    case "effect":
      return cat.effects.find((e) => e.id === a.effect)?.name || a.effect;
    case "gallery":
      return cat.gallery.find((g) => g.id === a.id)?.name || a.id;
    case "scene":
      return `Scene ${a.scene}${app.info.scene_names?.[a.scene] ? " · " + app.info.scene_names[a.scene] : ""}`;
    case "clock":
      return a.style === "countdown" ? `Countdown${a.label ? " · " + a.label : ""}` : `Clock (${String(a.style || "big").replace("_", " + ")})`;
    case "home": {
      const st = app.hass?.states?.[a.screens?.[0]?.entity];
      const n = a.screens?.length || 0;
      return `Home · ${st?.attributes?.friendly_name || a.screens?.[0]?.entity || "?"}${n > 1 ? ` +${n - 1}` : ""}`;
    }
    case "music":
      return `Music · mode ${a.mode || 1}`;
    case "off":
      return "Turn the curtain off";
    case "text":
      return `Text “${String(a.text || "").slice(0, 24)}”`;
    default:
      return TYPE_LABELS[a.type] || a.type;
  }
}
function keyOf(a) {
  if (!a) return "none";
  switch (a.type) {
    case "prelude":
      return `prelude:${a.style || "auto"}`;
    case "item":
      return `item:${a.id}`;
    case "playlist":
      return `playlist:${a.id}`;
    case "effect":
      return a.params && Object.keys(a.params).length ? "custom" : `effect:${a.effect}`;
    case "gallery":
      return a.movement && a.movement !== "still" ? "custom" : `gallery:${a.id}`;
    case "scene":
      return `scene:${a.scene}`;
    case "clock":
      return a.style === "countdown" || a.style === "weather" || (a.seconds && a.seconds !== "off")
        ? "custom"
        : `clock:${a.style || "big"}`;
    case "music":
      return `music:${a.mode || 1}`;
    case "off":
      return "off";
    default:
      return "custom";
  }
}
function actionFromKey(key, current) {
  if (key === "none") return null;
  if (key === "custom") return current;
  if (key === "off") return { type: "off" };
  const [t, v] = key.split(":");
  if (t === "item" || t === "playlist") return { type: t, id: v };
  if (t === "prelude") return { type: t, style: v };
  if (t === "effect") return { type: "effect", effect: v, params: {} };
  if (t === "gallery") return { type: "gallery", id: v };
  if (t === "scene") return { type: "scene", scene: Number(v), speed: 50 };
  if (t === "clock") return { type: "clock", style: v, hours_color: "white", minutes_color: "yellow" };
  if (t === "music") return { type: "music", mode: Number(v), sensitivity: 60, color: "auto" };
  return current;
}
async function pickerHtml(app, id, current, { allowNone = false, inherit = null, openings = false } = {}) {
  const cat = await app.catalogue;
  // inherit: {label, on}: an extra first choice "use the shared setting", selected when on.
  const key = inherit?.on ? "inherit" : keyOf(current);
  const opt = (v, l) => `<option value="${esc(v)}" ${v === key ? "selected" : ""}>${esc(l)}</option>`;
  const lib = app.library;
  const names = app.info.scene_names || {};
  let html = `<select id="${id}" style="max-width:100%">`;
  if (inherit) html += opt("inherit", inherit.label);
  if (openings) {
    html += `<optgroup label="Scenes">${OPENINGS.map(([v, l]) => opt("prelude:" + v, l)).join("")}</optgroup>`;
  }
  if (allowNone) html += opt("none", "Keep whatever is showing");
  if (key === "custom") html += opt("custom", `This design: ${await actionLabel(app, current)}`);
  if (lib.items.length) html += `<optgroup label="Library">${lib.items.map((i) => opt(`item:${i.id}`, (i.favorite ? "★ " : "") + i.name)).join("")}</optgroup>`;
  if (lib.playlists.length) html += `<optgroup label="Playlists">${lib.playlists.map((p) => opt(`playlist:${p.id}`, p.name)).join("")}</optgroup>`;
  html += `<optgroup label="Basics">${opt("clock:big", "Clock (big)")}${opt("clock:small", "Clock (small)")}${opt("clock:analog", "Clock (analog)")}${opt("clock:binary", "Clock (binary)")}${opt("clock:date", "Date")}${opt("clock:time_date", "Time + date")}${app.can("music") ? opt("music:1", "Music (microphone)") : ""}${opt("off", "Turn the curtain off")}</optgroup>`;
  html += `<optgroup label="Effects">${cat.effects.map((e) => opt(`effect:${e.id}`, e.name)).join("")}</optgroup>`;
  html += `<optgroup label="Gallery">${cat.gallery.map((g) => opt(`gallery:${g.id}`, g.name)).join("")}</optgroup>`;
  if (app.can("scenes")) html += `<optgroup label="Built-in scenes">${Array.from({ length: app.info.scenes || 106 }, (_, i) => opt(`scene:${i + 1}`, `Scene ${i + 1}${names[i + 1] ? " · " + names[i + 1] : ""}`)).join("")}</optgroup>`;
  return html + `</select>`;
}

// ===================================================================== Library
class LibraryTab extends Tab {
  static id = "library";
  static label = "Library";
  static icon = "mdi:bookshelf";
  static noSave = true;
  constructor(app) {
    super(app);
    this.sub = "items";
    this.filter = "all";
    this.q = "";
    this.sel = null;
    this.pl = null; // playlist draft
    this.prev = {};
    app.on((what) => what === "library" && this._mounted && this._refresh());
  }
  html() {
    return `<div class="row" style="margin-top:0">${segHtml("lb_sub", [["items", "Saved designs"], ["playlists", "Playlists"]], "items")}
        <span style="flex:1"></span>
        ${this.app.isAdmin ? `<button class="sec" id="lb_import" title="Copy the designs saved in the Hello Fairy studio"><ha-icon icon="mdi:import"></ha-icon>Import from Hello Fairy</button>` : ""}</div>
      <div data-sub="items">
        <div class="filters" id="lb_f"></div>
        <div class="grid-thumbs" id="lb_grid" style="grid-template-columns:repeat(auto-fill,minmax(110px,1fr))"></div>
        <div class="paramsbox hide" id="lb_detail"></div>
      </div>
      <div data-sub="playlists" class="hide">
        <div class="plgrid">
          <div><div class="list" id="pl_list"></div><button class="sec" id="pl_new" style="margin-top:8px"><ha-icon icon="mdi:playlist-plus"></ha-icon>New playlist</button></div>
          <div id="pl_edit"></div>
        </div>
      </div>`;
  }
  mount() {
    wireControls(this.pane, (name, v) => {
      if (name !== "lb_sub") return;
      this.sub = v;
      this.$$("[data-sub]").forEach((s) => s.classList.toggle("hide", s.dataset.sub !== v));
      this.app.stopPreview();
      this.changed();
    });
    this.$("#lb_import")?.addEventListener("click", async () => {
      try {
        const r = await this.app.ws({ type: "curtain_studio/library/import_hello_fairy" });
        this.app.toast(r.added ? `Imported ${r.added} design${r.added > 1 ? "s" : ""}` : "Nothing new to import");
      } catch {}
    });
    this.$("#pl_new").addEventListener("click", () => this._editPlaylist(null));
    this._refresh();
  }
  show() {
    if (this.sel) this.app.previewAction({ type: "item", id: this.sel }, { label: this._item(this.sel)?.name });
  }
  _item(id) {
    return this.app.library.items.find((i) => i.id === id);
  }
  _refresh() {
    const items = this.app.library.items;
    if (this._openWhenListed && this.app.library.playlists.some((p) => p.id === this._openWhenListed)) {
      const id = this._openWhenListed;
      this._openWhenListed = null;
      this.pl = clone(this.app.library.playlists.find((p) => p.id === id));
      this.plDirty = false;
    }
    if (this.sel && !this._item(this.sel)) this.sel = null;
    // filters
    const types = [...new Set(items.map((i) => i.action.type))];
    const fs = [["all", "All", items.length], ["fav", "★ Favourites", items.filter((i) => i.favorite).length], ...types.map((t) => [t, TYPE_LABELS[t] || t, items.filter((i) => i.action.type === t).length])];
    if (!fs.some(([k]) => k === this.filter)) this.filter = "all";
    this.$("#lb_f").innerHTML =
      fs.map(([k, l, n]) => `<button class="fchip ${k === this.filter ? "on" : ""}" data-f="${k}">${esc(l)}<span class="n">${n}</span></button>`).join("") +
      `<input type="search" id="lb_q" placeholder="Search…" value="${esc(this.q)}" style="margin-left:auto;width:150px">`;
    this.$("#lb_f").onclick = (ev) => {
      const b = ev.target.closest("[data-f]");
      if (!b) return;
      this.filter = b.dataset.f;
      this._refresh();
    };
    this.$("#lb_q").oninput = (ev) => {
      this.q = ev.target.value.toLowerCase();
      this._grid();
    };
    this._grid();
    this._detail();
    this._plList();
    if (this.pl) {
      const saved = this.pl.id && this.app.library.playlists.find((p) => p.id === this.pl.id);
      if (this.pl.id && !saved) this.pl = null;
      this._plEditor();
    }
    this.changed();
  }
  _grid() {
    const list = this.app.library.items
      .filter((i) => this.filter === "all" || (this.filter === "fav" ? i.favorite : i.action.type === this.filter))
      .filter((i) => !this.q || i.name.toLowerCase().includes(this.q))
      .sort((a, b) => (b.favorite - a.favorite) || String(b.updated || "").localeCompare(String(a.updated || "")));
    const grid = this.$("#lb_grid");
    if (!this.app.library.items.length) {
      grid.innerHTML = `<div class="empty" style="grid-column:1/-1"><ha-icon icon="mdi:bookmark-outline"></ha-icon>Nothing saved yet.<br>
        Make something in any tab and press <b>Save</b> – it lands here, ready for playlists and the schedule.</div>`;
      return;
    }
    if (!list.length) {
      grid.innerHTML = `<div class="empty" style="grid-column:1/-1">No matches.</div>`;
      return;
    }
    grid.innerHTML = list
      .map(
        (i) => `<button class="tile ${i.id === this.sel ? "on" : ""}" data-id="${i.id}"><canvas></canvas>
        <div class="corner">${i.favorite ? `<span class="tag" style="background:rgba(255,193,7,.9);color:#000">★</span>` : ""}<span class="tag"><ha-icon icon="${TYPE_ICONS[i.action.type] || "mdi:circle"}" style="--mdc-icon-size:11px"></ha-icon></span></div>
        <div class="t" style="font-size:12px">${esc(i.name)}</div></button>`,
      )
      .join("");
    grid.querySelectorAll(".tile").forEach((tile) => {
      const item = this._item(tile.dataset.id);
      const canvas = tile.querySelector("canvas");
      const g = thumb(canvas, item.thumb);
      let stop = null;
      tile.addEventListener("mouseenter", async () => {
        const res = await this._prev(item);
        if (res?.frames?.length > 1 && tile.matches(":hover")) stop = animate(g, res.frames, res.durations, 120);
      });
      tile.addEventListener("mouseleave", () => {
        stop?.();
        g.set(item.thumb);
      });
      tile.addEventListener("click", () => this._select(item.id));
      tile.addEventListener("dblclick", () => this.app.play({ type: "item", id: item.id }, null, item.name));
    });
  }
  _prev(item) {
    const k = `${item.id}:${item.updated}`;
    if (!this.prev[k])
      this.prev[k] = this.app
        .ws({ type: "curtain_studio/preview_action", action: { type: "item", id: item.id }, frames: 24 }, { quiet: true })
        .catch(() => null);
    return this.prev[k];
  }
  _select(id) {
    this.sel = id;
    this.$$("#lb_grid .tile").forEach((t) => t.classList.toggle("on", t.dataset.id === id));
    this._detail();
    const item = this._item(id);
    this.app.previewAction({ type: "item", id }, { label: item.name });
    this.changed();
  }
  async _detail() {
    const box = this.$("#lb_detail");
    const item = this.sel && this._item(this.sel);
    box.classList.toggle("hide", !item);
    if (!item) return;
    const t = item.action.type;
    const editable = ["picture", "animation", "effect", "text", "gallery", "clock", "live", "home"].includes(t);
    const admin = this.app.isAdmin;
    const info = [TYPE_LABELS[t] || t];
    if (t === "animation") info.push(`${item.action.frame_count} frames`);
    if (t !== "item") info.push(await actionLabel(this.app, item.action));
    box.innerHTML = `<h3 style="gap:6px"><ha-icon icon="${TYPE_ICONS[t]}"></ha-icon>${esc(item.name)}</h3>
      <div class="hint">${esc([...new Set(info)].join(" · "))}${item.updated ? ` · saved ${new Date(item.updated).toLocaleDateString()}` : ""}</div>
      <div class="row">
        <button class="act" data-a="play"><ha-icon icon="mdi:play"></ha-icon>Show now</button>
        ${editable ? `<button class="sec" data-a="edit"><ha-icon icon="mdi:pencil-outline"></ha-icon>Open in editor</button>` : ""}
        ${admin ? `<button class="sec" data-a="fav"><ha-icon icon="${item.favorite ? "mdi:star" : "mdi:star-outline"}"></ha-icon>${item.favorite ? "Unfavourite" : "Favourite"}</button>
        <button class="sec" data-a="rename"><ha-icon icon="mdi:rename-outline"></ha-icon>Rename</button>
        <button class="sec" data-a="pl"><ha-icon icon="mdi:playlist-plus"></ha-icon>Add to playlist</button>
        <button class="sec" data-a="del" style="color:var(--error-color,#c62828)"><ha-icon icon="mdi:delete-outline"></ha-icon>Delete</button>` : ""}
      </div>
      <div class="hint">Automation: <code>curtain_studio.play</code> with <code>item: "${esc(item.name)}"</code></div>`;
    box.querySelectorAll("[data-a]").forEach((b) => b.addEventListener("click", () => this._do(b.dataset.a, item)));
  }
  async _do(a, item) {
    const app = this.app;
    if (a === "play") return app.play({ type: "item", id: item.id }, null, item.name);
    if (a === "fav") return app.ws({ type: "curtain_studio/library/update", item_id: item.id, favorite: !item.favorite });
    if (a === "rename") {
      const r = await dialog(app.shadowRoot, { heading: "Rename", fields: [{ key: "name", label: "Name", value: item.name }], ok: "Rename" });
      if (r?.name) await app.ws({ type: "curtain_studio/library/update", item_id: item.id, name: r.name });
      return;
    }
    if (a === "del") {
      const used = app.library.playlists.filter((p) => p.steps.some((s) => s.item === item.id)).length;
      const r = await dialog(app.shadowRoot, {
        heading: `Delete “${item.name}”?`,
        body: used ? `It is also removed from ${used} playlist${used > 1 ? "s" : ""}. Schedule rules that use it stop working.` : "This cannot be undone.",
        ok: "Delete",
        danger: true,
      });
      if (r) {
        await app.ws({ type: "curtain_studio/library/delete", item_id: item.id });
        app.toast("Deleted");
      }
      return;
    }
    if (a === "pl") {
      if (!app.library.playlists.length) {
        this.pl = { id: null, name: "My playlist", steps: [{ item: item.id, seconds: 60 }], loop: true, shuffle: false };
        this._openPlaylists();
        return;
      }
      const r = await dialog(app.shadowRoot, {
        heading: `Add “${item.name}” to a playlist`,
        fields: [
          { key: "pl", label: "Playlist", type: "select", options: app.library.playlists.map((p) => [p.id, p.name]), value: app.library.playlists[0].id },
          { key: "sec", label: "Show it for (seconds)", type: "number", value: 60, min: 3, max: 86400 },
        ],
        ok: "Add",
      });
      if (!r) return;
      const p = app.library.playlists.find((x) => x.id === r.pl);
      if (!p) return;
      try {
        await app.ws({
          type: "curtain_studio/playlist/save",
          playlist_id: p.id,
          name: p.name,
          loop: p.loop,
          shuffle: p.shuffle,
          steps: [...p.steps, { item: item.id, seconds: Math.max(3, Number(r.sec) || 60) }],
        });
        app.toast(`Added to “${p.name}”`);
      } catch {}
      return;
    }
    if (a === "edit") {
      const full = await app.ws({ type: "curtain_studio/library/get", item_id: item.id });
      const act = full.action;
      if (act.type === "picture") app.openTab("draw", { frames: [act.frame], itemId: item.id, name: item.name });
      else if (act.type === "animation") app.openTab("draw", { frames: act.frames, durations: act.durations, itemId: item.id, name: item.name });
      else if (act.type === "effect") {
        app.openTab("effects");
        await app.catalogue;
        app.tabs.effects.load(act);
      } else if (act.type === "text") {
        app.openTab("text");
        app.tabs.text.load(act);
      } else if (act.type === "clock" || act.type === "live") {
        app.openTab("clock");
        app.tabs.clock.load(act);
      } else if (act.type === "home") {
        app.openTab("home");
        app.tabs.home.load(act);
      } else if (act.type === "gallery") {
        app.openTab("gallery");
        await app.catalogue;
        const e = app.tabs.gallery.entries?.find((g) => g.id === act.id);
        if (e) app.tabs.gallery.select(e);
      }
    }
  }
  _openPlaylists() {
    this.sub = "playlists";
    ui.setSeg(this.pane, "lb_sub", "playlists");
    this.$$("[data-sub]").forEach((s) => s.classList.toggle("hide", s.dataset.sub !== "playlists"));
    this._plList();
    this._plEditor();
    this.changed();
  }

  // ---- playlists
  _plList() {
    const list = this.$("#pl_list");
    const pls = this.app.library.playlists;
    list.innerHTML = pls.length
      ? pls
          .map((p) => {
            const total = p.steps.reduce((a, s) => a + s.seconds, 0);
            return `<div class="li ${this.pl?.id === p.id ? "on" : ""}" data-id="${p.id}" style="cursor:pointer">
            <ha-icon icon="mdi:playlist-play"></ha-icon><div class="grow"><div class="t">${esc(p.name)}</div>
            <div class="d">${p.steps.length} step${p.steps.length === 1 ? "" : "s"} · ${fmtSeconds(total)}${p.loop ? " · loops" : ""}${p.shuffle ? " · shuffle" : ""}</div></div>
            ${this.app.isAdmin ? `<button class="iconbtn small ghost" data-dup="${p.id}" title="Duplicate this playlist"><ha-icon icon="mdi:content-duplicate"></ha-icon></button>` : ""}</div>`;
          })
          .join("")
      : `<div class="hint">No playlists yet.</div>`;
    list.querySelectorAll(".li").forEach((li) => li.addEventListener("click", () => this._editPlaylist(li.dataset.id)));
    list.querySelectorAll("[data-dup]").forEach((b) =>
      b.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const p = this.app.library.playlists.find((x) => x.id === b.dataset.dup);
        try {
          const res = await this.app.ws({ type: "curtain_studio/playlist/duplicate", playlist_id: b.dataset.dup });
          this.app.toast(`Duplicated “${p?.name || "playlist"}”`);
          // The copy opens once the library update brings it.
          this._openWhenListed = res.playlist_id;
          this._refresh();
        } catch {}
      }),
    );
  }
  _editPlaylist(id) {
    const p = id && this.app.library.playlists.find((x) => x.id === id);
    this.pl = p ? clone(p) : { id: null, name: "New playlist", steps: [], loop: true, shuffle: false };
    this.plDirty = !p;
    this._plList();
    this._plEditor();
    this.changed();
  }
  _plEditor() {
    const box = this.$("#pl_edit");
    const pl = this.pl;
    if (!pl) {
      box.innerHTML = `<div class="empty"><ha-icon icon="mdi:playlist-music-outline"></ha-icon>A playlist plays saved designs one after another –<br>e.g. a tree, then snow, then the clock, round and round.</div>`;
      return;
    }
    const items = this.app.library.items;
    const admin = this.app.isAdmin;
    const total = pl.steps.reduce((a, s) => a + Number(s.seconds || 0), 0);
    box.innerHTML = `<div class="row" style="margin-top:0"><input type="text" id="pl_name" value="${esc(pl.name)}" maxlength="80" style="flex:1;font-size:16px">
        ${this.plDirty ? `<span class="tag" style="background:var(--warning-color,#ef6c00)">unsaved</span>` : ""}</div>
      <div class="list" id="pl_steps">${
        pl.steps.length
          ? pl.steps
              .map((s, i) => {
                const it = items.find((x) => x.id === s.item);
                const where = placeText(s.place);
                return `<div class="li" data-i="${i}"><canvas></canvas><div class="grow"><div class="t">${esc(it?.name || "Missing item")}</div>
              <div class="d">${it ? TYPE_LABELS[it.action.type] : ""}${where ? ` · ${esc(where)}` : ""}</div></div>
              <button class="iconbtn small ${s.place ? "" : "ghost"}" data-place="${i}" title="Size, position and mirror on the curtain"><ha-icon icon="mdi:crop"></ha-icon></button>
              <input type="number" data-sec="${i}" value="${s.seconds}" min="3" max="86400" title="seconds" style="width:80px"><span class="lbl">s</span>
              <button class="iconbtn small ghost" data-up="${i}" title="Earlier"><ha-icon icon="mdi:chevron-up"></ha-icon></button>
              <button class="iconbtn small ghost" data-dn="${i}" title="Later"><ha-icon icon="mdi:chevron-down"></ha-icon></button>
              <button class="iconbtn small ghost" data-rm="${i}" title="Remove"><ha-icon icon="mdi:close"></ha-icon></button></div>`;
              })
              .join("")
          : `<div class="hint">Add saved designs below.</div>`
      }</div>
      ${
        items.length
          ? `<div class="row"><select id="pl_add" style="flex:1;max-width:320px">${items.map((i) => `<option value="${i.id}">${esc(i.name)}</option>`).join("")}</select>
             <input type="number" id="pl_addsec" value="60" min="3" max="86400"><span class="lbl">s</span>
             <button class="sec" id="pl_addbtn"><ha-icon icon="mdi:plus"></ha-icon>Add</button></div>`
          : `<div class="hint">Save some designs first – any tab's Save button.</div>`
      }
      <div class="row"><label><input type="checkbox" id="pl_loop" ${pl.loop ? "checked" : ""}> Loop</label>
        <label><input type="checkbox" id="pl_shuffle" ${pl.shuffle ? "checked" : ""}> Shuffle</label>
        <span class="hint">One round: ${fmtSeconds(total)}</span></div>
      ${
        admin
          ? `<div class="row"><button class="act" id="pl_save" ${pl.steps.length ? "" : "disabled"}><ha-icon icon="mdi:content-save-outline"></ha-icon>Save</button>
        ${pl.id ? `<button class="sec" id="pl_del" style="color:var(--error-color,#c62828)"><ha-icon icon="mdi:delete-outline"></ha-icon>Delete</button>` : ""}</div>`
          : ""
      }`;
    box.querySelectorAll("#pl_steps .li").forEach((li) => {
      const s = pl.steps[Number(li.dataset.i)];
      const it = items.find((x) => x.id === s.item);
      thumb(li.querySelector("canvas"), it?.thumb);
    });
    const dirty = () => {
      this.plDirty = true;
      this._plEditor();
      this.changed();
    };
    box.querySelector("#pl_name").addEventListener("change", (ev) => {
      pl.name = ev.target.value;
      dirty();
    });
    box.querySelectorAll("[data-sec]").forEach((inp) =>
      inp.addEventListener("change", () => {
        pl.steps[Number(inp.dataset.sec)].seconds = Math.max(3, Number(inp.value) || 60);
        dirty();
      }),
    );
    box.querySelectorAll("[data-place]").forEach((b) =>
      b.addEventListener("click", async () => {
        const step = pl.steps[Number(b.dataset.place)];
        const place = await editPlace(this.app, { item: items.find((x) => x.id === step.item), place: step.place });
        if (place === undefined) return;
        if (place) step.place = place;
        else delete step.place;
        dirty();
      }),
    );
    const move = (i, d) => {
      const j = i + d;
      if (j < 0 || j >= pl.steps.length) return;
      [pl.steps[i], pl.steps[j]] = [pl.steps[j], pl.steps[i]];
      dirty();
    };
    box.querySelectorAll("[data-up]").forEach((b) => b.addEventListener("click", () => move(Number(b.dataset.up), -1)));
    box.querySelectorAll("[data-dn]").forEach((b) => b.addEventListener("click", () => move(Number(b.dataset.dn), 1)));
    box.querySelectorAll("[data-rm]").forEach((b) =>
      b.addEventListener("click", () => {
        pl.steps.splice(Number(b.dataset.rm), 1);
        dirty();
      }),
    );
    box.querySelector("#pl_addbtn")?.addEventListener("click", () => {
      pl.steps.push({ item: box.querySelector("#pl_add").value, seconds: Math.max(3, Number(box.querySelector("#pl_addsec").value) || 60) });
      dirty();
    });
    box.querySelector("#pl_loop").addEventListener("change", (ev) => {
      pl.loop = ev.target.checked;
      dirty();
    });
    box.querySelector("#pl_shuffle").addEventListener("change", (ev) => {
      pl.shuffle = ev.target.checked;
      dirty();
    });
    box.querySelector("#pl_save")?.addEventListener("click", async () => {
      try {
        const r = await this.app.ws({ type: "curtain_studio/playlist/save", name: pl.name, steps: pl.steps, loop: pl.loop, shuffle: pl.shuffle, ...(pl.id ? { playlist_id: pl.id } : {}) });
        pl.id = r.playlist_id;
        this.plDirty = false;
        this.app.toast(`Playlist “${pl.name}” saved`);
        this.changed();
      } catch {}
    });
    box.querySelector("#pl_del")?.addEventListener("click", async () => {
      const r = await dialog(this.app.shadowRoot, { heading: `Delete playlist “${pl.name}”?`, body: "The designs in it are kept.", ok: "Delete", danger: true });
      if (!r) return;
      await this.app.ws({ type: "curtain_studio/playlist/delete", playlist_id: pl.id });
      this.pl = null;
      this.app.toast("Playlist deleted");
    });
  }
  action() {
    if (this.sub === "playlists") return this.pl?.id ? { type: "playlist", id: this.pl.id } : null;
    return this.sel ? { type: "item", id: this.sel } : null;
  }
  describe() {
    if (this.sub === "playlists") return this.pl ? `Playlist · ${this.pl.name}${this.plDirty ? " (saved version)" : ""}` : "";
    return this._item(this.sel)?.name || "";
  }
  get emptyText() {
    return this.sub === "playlists" ? "Save the playlist to play it" : "Pick a saved design";
  }
}

// ==================================================================== Schedule
function parseWhen(v) {
  const m = /^\s*(sunrise|sunset)\s*(?:([+-])\s*(\d+))?\s*$/i.exec(v || "");
  if (m) return { kind: m[1].toLowerCase(), offset: (m[2] === "-" ? -1 : 1) * Number(m[3] || 0), time: "" };
  return { kind: "time", offset: 0, time: v || "18:00" };
}
function fmtWhen(w) {
  if (w.kind === "time") return w.time;
  return w.offset ? `${w.kind}${w.offset > 0 ? "+" : "-"}${Math.abs(w.offset)}` : w.kind;
}
function whenLabel(v) {
  const w = parseWhen(v);
  if (w.kind === "time") return w.time;
  return `${title(w.kind)}${w.offset ? ` ${w.offset > 0 ? "+" : "−"}${Math.abs(w.offset)} min` : ""}`;
}
function daysLabel(days) {
  const d = [...days].sort();
  if (d.length === 7) return "Every day";
  if (d.join() === "0,1,2,3,4") return "Weekdays";
  if (d.join() === "5,6") return "Weekends";
  return d.map((x) => DAYS[x]).join(", ");
}

class ScheduleTab extends Tab {
  static id = "schedule";
  static label = "Schedule";
  static icon = "mdi:calendar-clock";
  static dock = false;
  constructor(app) {
    super(app);
    this.draft = null;
    this.dirty = false;
    this.editing = null; // index or "new"
    this.timeline = debounce(() => this._timeline(), 250);
    app.on((what) => {
      if (!this._mounted) return;
      if (what === "schedule" && !this.dirty) this._load();
      else if (what === "schedule") this._status();
      if (what === "library") this._rules();
    });
  }
  /** Rule curtains for display: "" when the rule is for every curtain. */
  _curtainsLabel(rule) {
    if (!this.app.multi || !rule.curtain?.length) return "";
    return rule.curtain.map((a) => this.app.curtainName(a)).join(", ");
  }
  html() {
    return `<div class="schedbox" id="sc_head" style="margin-bottom:14px"></div>
      <div id="sc_tl"></div>
      <div class="row" style="justify-content:space-between;margin-top:16px"><h3 style="margin:0">Rules <span class="hint" style="font-weight:400">– the first matching rule wins</span></h3>
        ${this.app.isAdmin ? `<button class="sec" id="sc_add"><ha-icon icon="mdi:plus"></ha-icon>Add rule</button>` : ""}</div>
      <div class="list" id="sc_rules"></div>
      <div id="sc_editor"></div>
      <h3>Outside the rules</h3>
      <div class="field"><label>${this.app.multi ? "Every curtain" : "Show"}</label><div id="sc_fb"></div></div>
      <div id="sc_fbc"></div>
      <div class="dock hide" id="sc_savebar" style="margin:16px -16px -16px;position:sticky;bottom:0">
        <div class="grow"><ha-icon icon="mdi:content-save-alert-outline"></ha-icon> Unsaved changes</div>
        <button class="sec" id="sc_discard">Discard</button><button class="act" id="sc_save"><ha-icon icon="mdi:content-save-outline"></ha-icon>Save schedule</button>
      </div>`;
  }
  mount() {
    this.$("#sc_add")?.addEventListener("click", () => this._edit("new"));
    this.$("#sc_discard").addEventListener("click", () => {
      this.dirty = false;
      this.editing = null;
      this._load();
    });
    this.$("#sc_save").addEventListener("click", () => this._save());
    this._load();
  }
  show() {
    this.app.stopPreview();
    this._timeline();
  }
  _load() {
    const sc = this.app.schedule;
    if (!sc) {
      this.$("#sc_head").innerHTML = "Loading…";
      return;
    }
    this.draft = clone(sc.config);
    this.dirty = false;
    this._status();
    this._rules();
    this._fallback();
    this._timeline();
    this._savebar();
  }
  _setDirty() {
    this.dirty = true;
    this._savebar();
    this._rules();
    this.timeline();
  }
  _savebar() {
    this.$("#sc_savebar").classList.toggle("hide", !this.dirty);
  }
  _status() {
    const sc = this.app.schedule;
    const fmt = (iso) => (iso ? new Date(iso).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "");
    const line = (st) =>
      `${st.active ? `Now: ${esc(st.active)} until ${fmt(st.until)}` : "No rule right now"}${st.next ? ` · next: ${esc(st.next)} ${fmt(st.next_at)}` : ""}`;
    const dis = this.app.isAdmin ? "" : "disabled";
    const curtains = this.app.info.curtains;
    const anyOn = curtains.some((c) => scheduleEnabledFor(sc, c.address));
    const resume = anyOn
      ? `<button class="sec" id="sc_resume" title="Apply the current rule again (after a manual show)"><ha-icon icon="mdi:play-pause"></ha-icon>Resume</button>`
      : "";
    if (!this.app.multi) {
      const address = curtains[0].address;
      const on = scheduleEnabledFor(sc, address);
      const st = sc.status?.curtains?.[address] || sc.status || {};
      this.$("#sc_head").innerHTML = `<label class="switch"><input type="checkbox" data-on="all" ${on ? "checked" : ""} ${dis}><span></span></label>
        <div class="grow"><b>${on ? "Schedule is on" : "Schedule is off"}</b><br><span class="muted">${line(st)}</span></div>${resume}`;
    } else {
      // One switch per curtain: the garage can stay dark while the house follows the schedule.
      this.$("#sc_head").innerHTML = `<div class="grow">${curtains
        .map((c) => {
          const on = scheduleEnabledFor(sc, c.address);
          const st = sc.status?.curtains?.[c.address] || {};
          return `<div class="row" style="margin:2px 0;flex-wrap:nowrap"><label class="switch" title="Schedule on/off for ${esc(c.name)}"><input type="checkbox" data-on="${esc(c.address)}" ${on ? "checked" : ""} ${dis}><span></span></label>
            <div class="grow"><b>${esc(c.name)}</b> · ${on ? "on" : "off"}<br><span class="muted">${on ? line(st) : "Not following the schedule"}</span></div></div>`;
        })
        .join("")}</div>${resume}`;
    }
    this.$$("[data-on]").forEach((c) =>
      c.addEventListener("change", (ev) => this.app.setScheduleEnabled(ev.target.checked, ev.target.dataset.on)),
    );
    this.$("#sc_resume")?.addEventListener("click", () => this.app.ws({ type: "curtain_studio/schedule/resume" }).then(() => this.app.toast("Schedule resumed")));
  }
  async _rules() {
    if (!this.draft) return;
    const box = this.$("#sc_rules");
    const rules = this.draft.rules;
    const admin = this.app.isAdmin;
    if (!rules.length) {
      box.innerHTML = `<div class="empty"><ha-icon icon="mdi:calendar-plus"></ha-icon>No rules yet. A rule says <i>what</i> to show and <i>when</i> –
        e.g. “Christmas tree, every day from sunset to 23:00”.</div>`;
      return;
    }
    const labels = await Promise.all(rules.map((r) => actionLabel(this.app, r.action)));
    box.innerHTML = rules
      .map(
        (r, i) => `<div class="li ${r.enabled ? "" : "off"} ${this.editing === i ? "on" : ""}" data-i="${i}">
        <span class="swatch" style="background:${RULE_COLORS[i % RULE_COLORS.length]}"></span>
        ${admin ? `<label class="switch" title="Rule on/off"><input type="checkbox" data-en="${i}" ${r.enabled ? "checked" : ""}><span></span></label>` : ""}
        <div class="grow"><div class="t">${esc(r.name)}</div><div class="d">${this._curtainsLabel(r) ? `${esc(this._curtainsLabel(r))} · ` : ""}${esc(daysLabel(r.days))} · ${esc(whenLabel(r.start))} → ${esc(whenLabel(r.end))} · ${esc(labels[i])}${r.brightness ? ` · ${r.brightness}%` : ""}</div></div>
        ${
          admin
            ? `<button class="iconbtn small ghost" data-up="${i}" title="Higher priority"><ha-icon icon="mdi:chevron-up"></ha-icon></button>
        <button class="iconbtn small ghost" data-dn="${i}" title="Lower priority"><ha-icon icon="mdi:chevron-down"></ha-icon></button>
        <button class="iconbtn small ghost" data-ed="${i}" title="Edit"><ha-icon icon="mdi:pencil-outline"></ha-icon></button>
        <button class="iconbtn small ghost" data-rm="${i}" title="Delete"><ha-icon icon="mdi:delete-outline"></ha-icon></button>`
            : ""
        }</div>`,
      )
      .join("");
    const move = (i, d) => {
      const j = i + d;
      if (j < 0 || j >= rules.length) return;
      [rules[i], rules[j]] = [rules[j], rules[i]];
      this.editing = null;
      this.$("#sc_editor").innerHTML = "";
      this._setDirty();
    };
    box.querySelectorAll("[data-en]").forEach((c) =>
      c.addEventListener("change", () => {
        rules[Number(c.dataset.en)].enabled = c.checked;
        this._setDirty();
      }),
    );
    box.querySelectorAll("[data-up]").forEach((b) => b.addEventListener("click", () => move(Number(b.dataset.up), -1)));
    box.querySelectorAll("[data-dn]").forEach((b) => b.addEventListener("click", () => move(Number(b.dataset.dn), 1)));
    box.querySelectorAll("[data-ed]").forEach((b) => b.addEventListener("click", () => this._edit(Number(b.dataset.ed))));
    box.querySelectorAll("[data-rm]").forEach((b) =>
      b.addEventListener("click", async () => {
        const i = Number(b.dataset.rm);
        const r = await dialog(this.app.shadowRoot, { heading: `Delete rule “${rules[i].name}”?`, ok: "Delete", danger: true });
        if (!r) return;
        rules.splice(i, 1);
        this.editing = null;
        this.$("#sc_editor").innerHTML = "";
        this._setDirty();
      }),
    );
  }
  async _fallback() {
    const box = this.$("#sc_fb");
    box.innerHTML = (await pickerHtml(this.app, "sc_fbsel", this.draft.fallback, { allowNone: true })) +
      `<div class="hint" style="margin-top:4px">When no rule applies. “Keep whatever is showing” leaves the curtain alone.</div>`;
    const sel = box.querySelector("select");
    sel.disabled = !this.app.isAdmin;
    sel.addEventListener("change", () => {
      this.draft.fallback = actionFromKey(sel.value, this.draft.fallback);
      this._setDirty();
    });
    const per = this.$("#sc_fbc");
    if (!this.app.multi) {
      per.innerHTML = "";
      return;
    }
    // Each curtain can override the shared fallback (e.g. the garage switches off).
    this.draft.curtains = this.draft.curtains || {};
    const rows = await Promise.all(
      this.app.info.curtains.map(async (c, i) => {
        const own = this.draft.curtains[c.address] || {};
        const picker = await pickerHtml(this.app, `sc_fbc${i}`, own.fallback ?? null, {
          allowNone: true,
          inherit: { label: "Same as every curtain", on: !("fallback" in own) },
        });
        return `<div class="field"><label>${esc(c.name)}</label><div data-fbc="${esc(c.address)}">${picker}</div></div>`;
      }),
    );
    per.innerHTML = rows.join("");
    per.querySelectorAll("[data-fbc]").forEach((cell) => {
      const select = cell.querySelector("select");
      select.disabled = !this.app.isAdmin;
      select.addEventListener("change", () => {
        const address = cell.dataset.fbc;
        const own = (this.draft.curtains[address] = this.draft.curtains[address] || {});
        if (select.value === "inherit") delete own.fallback;
        else own.fallback = actionFromKey(select.value, own.fallback ?? null);
        this._setDirty();
      });
    });
  }
  async _edit(index) {
    const isNew = index === "new";
    const rule = isNew
      ? { id: null, name: "", enabled: true, days: [0, 1, 2, 3, 4, 5, 6], start: "sunset", end: "23:00", action: { type: "clock", style: "big", hours_color: "white", minutes_color: "yellow" }, brightness: null, curtain: null }
      : clone(this.draft.rules[index]);
    this.editing = index;
    this._rules();
    const box = this.$("#sc_editor");
    const timeEditor = (key) => {
      const w = parseWhen(rule[key]);
      return `<div class="row" style="margin:0" data-when="${key}">${segHtml(`sc_${key}k`, [["time", "Time"], ["sunrise", "Sunrise"], ["sunset", "Sunset"]], w.kind)}
        <input type="time" data-t value="${esc(w.kind === "time" ? w.time : "18:00")}" class="${w.kind === "time" ? "" : "hide"}">
        <span class="${w.kind === "time" ? "hide" : ""}" data-o><input type="number" value="${w.offset}" step="5" min="-720" max="720" style="width:80px"> <span class="lbl">min (− before, + after)</span></span></div>`;
    };
    box.innerHTML = `<div class="paramsbox"><h3>${isNew ? "New rule" : "Edit rule"}</h3>
      <div class="field"><label>Name</label><input type="text" id="se_name" value="${esc(rule.name)}" placeholder="e.g. Evening tree" maxlength="80"></div>
      ${
        this.app.multi
          ? `<div class="field"><label>Curtains</label><div><div class="chips" id="se_curtains">${this.app.info.curtains
              .map((c) => `<button class="fchip ${rule.curtain?.includes(c.address) ? "on" : ""}" data-c="${esc(c.address)}">${esc(c.name)}</button>`)
              .join("")}</div><div class="hint" style="margin-top:4px">None picked = every curtain.</div></div></div>`
          : ""
      }
      <div class="field"><label>Days</label><div><div class="chips" id="se_days">${DAYS.map((d, i) => `<button class="fchip ${rule.days.includes(i) ? "on" : ""}" data-d="${i}">${d}</button>`).join("")}</div>
        <div class="row" style="margin:6px 0 0"><button class="link" data-p="all">Every day</button>·<button class="link" data-p="wd">Weekdays</button>·<button class="link" data-p="we">Weekends</button></div></div></div>
      <div class="field"><label>From</label>${timeEditor("start")}</div>
      <div class="field"><label>Until</label>${timeEditor("end")}</div>
      <div class="field"><label>Show</label><div>${await pickerHtml(this.app, "se_action", rule.action)}
        <div class="hint" style="margin-top:4px">Your own designs appear here once saved to the library.</div></div></div>
      <div class="field"><label>Brightness</label><div class="row" style="margin:0"><label><input type="checkbox" id="se_bon" ${rule.brightness ? "checked" : ""}> Set to</label>
        ${rangeHtml("se_br", { min: 1, max: 100, value: rule.brightness || 60, unit: "%" })}</div></div>
      <div class="hint" id="se_err" style="color:var(--error-color,#c62828)"></div>
      <div class="row"><button class="act" id="se_ok">${isNew ? "Add rule" : "Apply"}</button><button class="sec" id="se_cancel">Cancel</button>
        <span class="hint">Then press <b>Save schedule</b>.</span></div></div>`;
    box.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const picked = new Set(rule.curtain || []);
    box.querySelectorAll("[data-c]").forEach((b) =>
      b.addEventListener("click", () => {
        picked.has(b.dataset.c) ? picked.delete(b.dataset.c) : picked.add(b.dataset.c);
        b.classList.toggle("on", picked.has(b.dataset.c));
      }),
    );
    const days = new Set(rule.days);
    const paintDays = () => box.querySelectorAll("[data-d]").forEach((b) => b.classList.toggle("on", days.has(Number(b.dataset.d))));
    box.querySelectorAll("[data-d]").forEach((b) =>
      b.addEventListener("click", () => {
        const d = Number(b.dataset.d);
        days.has(d) ? days.delete(d) : days.add(d);
        paintDays();
      }),
    );
    box.querySelectorAll("[data-p]").forEach((b) =>
      b.addEventListener("click", () => {
        days.clear();
        ({ all: [0, 1, 2, 3, 4, 5, 6], wd: [0, 1, 2, 3, 4], we: [5, 6] })[b.dataset.p].forEach((d) => days.add(d));
        paintDays();
      }),
    );
    const kinds = { start: parseWhen(rule.start).kind, end: parseWhen(rule.end).kind };
    wireControls(box, (name, v) => {
      const key = name === "sc_startk" ? "start" : name === "sc_endk" ? "end" : null;
      if (!key) return;
      kinds[key] = v;
      const row = box.querySelector(`[data-when="${key}"]`);
      row.querySelector("[data-t]").classList.toggle("hide", v !== "time");
      row.querySelector("[data-o]").classList.toggle("hide", v === "time");
    });
    wireRange(box, "se_br", () => (box.querySelector("#se_bon").checked = true), "%");
    const read = (key) => {
      const row = box.querySelector(`[data-when="${key}"]`);
      return fmtWhen({ kind: kinds[key], time: row.querySelector("[data-t]").value, offset: Number(row.querySelector("[data-o] input").value) || 0 });
    };
    box.querySelector("#se_cancel").addEventListener("click", () => {
      this.editing = null;
      box.innerHTML = "";
      this._rules();
    });
    box.querySelector("#se_ok").addEventListener("click", async () => {
      const out = {
        ...rule,
        name: box.querySelector("#se_name").value.trim(),
        days: [...days].sort(),
        start: read("start"),
        end: read("end"),
        action: actionFromKey(box.querySelector("#se_action").value, rule.action),
        brightness: box.querySelector("#se_bon").checked ? Number(box.querySelector("#se_br").value) : null,
        curtain: this.app.multi && picked.size ? [...picked].sort() : rule.curtain && !this.app.multi ? rule.curtain : null,
      };
      const err = !out.days.length ? "Pick at least one day." : !out.start || !out.end ? "Set both times." : out.start === out.end ? "Start and end are the same." : "";
      if (err) {
        box.querySelector("#se_err").textContent = err;
        return;
      }
      if (!out.name) out.name = await actionLabel(this.app, out.action);
      if (isNew) this.draft.rules.push(out);
      else this.draft.rules[index] = out;
      this.editing = null;
      box.innerHTML = "";
      this._setDirty();
    });
  }
  async _timeline() {
    const el = this.$("#sc_tl");
    if (!this.draft || !el) return;
    let res;
    try {
      res = await this.app.ws({ type: "curtain_studio/schedule/preview", rules: this.draft.rules.map((r) => ({ days: r.days, start: r.start, end: r.end })) }, { quiet: true });
    } catch {
      return;
    }
    const rows = DAYS.map(() => []);
    // Later rules first, so earlier (stronger) rules paint over them.
    for (let i = res.rules.length - 1; i >= 0; i--) {
      const rule = this.draft.rules[i];
      for (const [s, e] of res.rules[i].windows || []) {
        for (let d = 0; d < 7; d++) {
          const a = Math.max(s, d * 24);
          const b = Math.min(e, (d + 1) * 24);
          if (b > a) rows[d].push({ i, a: a - d * 24, b: b - d * 24, off: !rule.enabled });
        }
      }
    }
    const today = Math.floor(res.now_hours / 24);
    const nowH = res.now_hours - today * 24;
    const hhmm = (h) => `${String(Math.floor(h)).padStart(2, "0")}:${String(Math.round((h % 1) * 60)).padStart(2, "0")}`;
    el.innerHTML = `<div style="display:grid;grid-template-columns:38px 1fr;gap:3px 8px;font-size:11px;align-items:center">
      <span></span><div style="position:relative;height:14px;color:var(--secondary-text-color)">${[0, 6, 12, 18, 24]
        .map((h) => `<span style="position:absolute;left:${(h / 24) * 100}%;transform:translateX(${h === 24 ? "-100%" : h ? "-50%" : "0"})">${String(h).padStart(2, "0")}</span>`)
        .join("")}</div>
      ${rows
        .map(
          (bars, d) => `<span style="${d === today ? "font-weight:600;color:var(--primary-color)" : "color:var(--secondary-text-color)"}">${DAYS[d]}</span>
        <div style="position:relative;height:22px;border-radius:5px;background:var(--secondary-background-color);overflow:hidden">
          ${[6, 12, 18].map((h) => `<span style="position:absolute;left:${(h / 24) * 100}%;top:0;bottom:0;width:1px;background:var(--divider-color)"></span>`).join("")}
          ${bars
            .map(
              (b) => `<span data-rule="${b.i}" title="${esc(this.draft.rules[b.i].name)}${this._curtainsLabel(this.draft.rules[b.i]) ? ` (${esc(this._curtainsLabel(this.draft.rules[b.i]))})` : ""}: ${hhmm(b.a)}–${hhmm(b.b)}" style="position:absolute;top:2px;bottom:2px;left:${(b.a / 24) * 100}%;width:${((b.b - b.a) / 24) * 100}%;
              background:${RULE_COLORS[b.i % RULE_COLORS.length]};opacity:${b.off ? 0.25 : 0.9};border-radius:4px;cursor:pointer"></span>`,
            )
            .join("")}
          ${d === today ? `<span style="position:absolute;left:${(nowH / 24) * 100}%;top:0;bottom:0;width:2px;background:var(--primary-text-color)" title="now"></span>` : ""}
        </div>`,
        )
        .join("")}</div>`;
    if (this.app.isAdmin) el.querySelectorAll("[data-rule]").forEach((b) => b.addEventListener("click", () => this._edit(Number(b.dataset.rule))));
  }
  /** The draft to save. On/off is never taken from it: the switches save at once and the draft may be older. */
  _payload() {
    const live = this.app.schedule.config;
    const curtains = {};
    for (const [address, own] of Object.entries(live.curtains || {})) if ("enabled" in own) curtains[address] = { enabled: own.enabled };
    for (const [address, own] of Object.entries(this.draft.curtains || {})) {
      if ("fallback" in own) curtains[address] = { ...(curtains[address] || {}), fallback: own.fallback };
    }
    return { ...this.draft, enabled: live.enabled, curtains };
  }
  async _save() {
    try {
      await this.app.ws({ type: "curtain_studio/schedule/save", config: this._payload() });
      this.dirty = false;
      this._savebar();
      this.app.toast("Schedule saved");
    } catch {}
  }
}

// ==================================================================== Settings
const TAPS = 6;  // calibrate.MIN_TAPS

class SettingsTab extends Tab {
  static id = "settings";
  static label = "Settings";
  static icon = "mdi:cog-outline";
  static dock = false;
  constructor(app) {
    super(app);
    this.results = [];
    app.on((what) => {
      if (!this._mounted) return;
      if (what === "snapshot") {
        ui.setSeg(this.pane, "st_prof", app.snapshot.profile);
        if (Number(this.$("#st_rest").value) !== app.snapshot.rest_after) this._syncRest();
        this._syncBoard();
      }
      if (what === "curtain") {
        for (const el of this.pane.querySelectorAll(".st_who")) el.textContent = app.curtainName(app.viewCurtain);
        this._btReset();
        this._btStatus();
        this._showWhatItCan();
      }
    });
  }
  /** The time after which the curtain that the preview follows switches itself off. */
  _syncRest() {
    const now = this.app.snapshot?.rest_after ?? 5;
    const times = [...new Set([2, 5, 10, 15, 30, 60, ...(now ? [now] : [])])].sort((a, b) => a - b);
    this.$("#st_rest").innerHTML = [...times.map((m) => [m, `after ${m} minutes`]), [0, "never"]].map(([v, l]) => `<option value="${v}">${l}</option>`).join("");
    this.$("#st_rest").value = now;
  }
  /** Whether the board of the curtain that the preview follows may show choreographies by itself, and whether it can. */
  _syncBoard() {
    const board = this.app.snapshot?.board_plays;
    if (!board) return;
    this.$("#st_board").checked = board.on;
    const now = !board.on ? "" : board.now ? "The board is now showing a choreography by itself."
      : board.can === false ? "The board's firmware can't do this yet. Update it in ESPHome Device Builder." : "";
    if (this.$("#st_board_now").textContent !== now) this.$("#st_board_now").textContent = now;
  }
  /** Sections about Bluetooth are left out for a curtain by wire. The tests look at the curtain the preview follows. */
  _showWhatItCan() {
    for (const el of this.pane.querySelectorAll("[data-needs]")) {
      const what = el.dataset.needs;
      el.classList.toggle("hide", !this.app.can(what, what === "profiles" ? this.app.targetCurtains : this.app.viewCurtain));
    }
  }
  html() {
    const profiles = this.app.info.profiles;
    return `<h3>Switch off when nothing changes</h3>
      <div class="row"><label for="st_rest">${this.app.multi ? `<span class="st_who">${esc(this.app.curtainName(this.app.viewCurtain))}</span> switches` : "The curtain switches"} itself off</label>
        <select id="st_rest"></select></div>
      <p class="hint">This saves power when the music has stopped but the last picture is still showing. The time counts from the last change. The curtain comes back by itself when the song goes on or something else plays. Pictures from the schedule or a playlist stay on for their whole time.</p>
      <div data-needs="rgb"><h3>Choreographies from the board</h3>
        <div class="field"><label><input type="checkbox" id="st_board"> Send pictures to the curtain's board in advance and let it show them by its own clock</label></div>
        <p class="hint">This way, a busy network or Home Assistant can't hold up the pictures. During a song's choreography, the board has about the next 20 seconds ready. If the lights behave strangely in a choreography, switch this off. Each picture is then sent when it's due.</p>
        <p class="hint" id="st_board_now"></p></div>
      <h3>Speed</h3>
      <div data-needs="profiles"><div class="field"><label>Speed profile</label>${segHtml("st_prof", profiles.map((p) => [p, title(p)]), this.app.snapshot?.profile)}</div>
      <p class="hint">How long the engine waits between Bluetooth packets. <b>Safe</b> uses the official app's timing (~3 s per picture); faster profiles are tested with the speed test below.</p></div>
      <div class="field"><label>Preview pace</label><label><input type="checkbox" id="st_real" ${this.app.prefs.realSpeed ? "checked" : ""}> Play previews at the curtain's real speed</label></div>
      <div data-needs="speed_test"><h3>Speed test</h3>
      <p class="hint">Sends numbered pictures 1…N${this.app.multi ? ` to the curtain the preview follows (<span class="st_who">${esc(this.app.curtainName(this.app.viewCurtain))}</span>)` : ""}. Watch the curtain: every number must appear cleanly. Skipped or garbled numbers mean the profile is too fast.</p>
      <div class="row">${segHtml("st_tprof", profiles.map((p) => [p, title(p)]), "fast")}
        <span class="lbl">Pictures</span><input type="number" id="st_frames" min="2" max="30" value="8">
        <label><input type="checkbox" id="st_delta"> only changed pixels</label>
        <button class="act" id="st_run"><ha-icon icon="mdi:speedometer"></ha-icon>Run test</button></div>
      <table id="st_res" style="width:100%;border-collapse:collapse;font-size:13px"></table></div>
      <div data-needs="brightness_test"><h3>Brightness test</h3>
      <p class="hint">This test checks whether one short brightness packet can change a picture that is already on the curtain. If it passes, music shows can dim a picture without sending it again. Until then, a show changes the curtain's brightness only when it sends a new picture.</p>
      <p class="hint">Show a picture on the curtain${this.app.multi ? ` the preview follows (<span class="st_who">${esc(this.app.curtainName(this.app.viewCurtain))}</span>)` : ""}, and stop everything else playing on it. Then press <b>Send brightness packet</b> and watch the curtain.</p>
      <div class="row"><button class="act" id="st_bt"><ha-icon icon="mdi:brightness-6"></ha-icon>Send brightness packet</button></div>
      <p class="hint" id="st_bt_state"></p>
      <div id="st_bt_ask" class="hide">
        <p>Did the curtain's brightness change <b id="st_bt_level"></b>?</p>
        <div class="row"><label><input type="checkbox" id="st_bt_flicker"> It flickered, or a moving picture started over</label></div>
        <div class="row"><button class="act" id="st_bt_yes">Yes, it changed</button><button class="act" id="st_bt_no">No, it stayed the same</button></div>
      </div></div>
      <h3>Wokal</h3>
      <div class="row"><label for="bd_scene">Curtain look</label>
        <select id="bd_scene"><option value="ground">Projector colours</option><optgroup label="Scenes">${OPENINGS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</optgroup></select>
        <button class="act" id="bd_save">Save</button></div>
      <p class="hint">If a song has a choreography, curtains connected by wire play it. Otherwise, they show the look you choose here. Auto picks an abstract pattern based on the artist and title. Beats or loud moments from Wokal add accents to it. Changes apply from the next song.</p>
      <p class="hint">While you sing with Wokal, your curtains can show the same colours as the background on the projector. The colours flow slowly across the curtains.<span data-needs="profiles"> The faster the <b>Speed profile</b> above, the smoother they look.</span> To connect, enter this address and key in Wokal's settings. The key only lets an app show colours on the curtains.</p>
      <div class="row"><span class="lbl">Address</span><code id="bd_url" style="word-break:break-all;user-select:all"></code></div>
      <div class="row"><span class="lbl">Key</span><code id="bd_token" style="word-break:break-all;user-select:all">••••••••</code>
        <button class="act" id="bd_show"><ha-icon icon="mdi:eye"></ha-icon>Show</button>
        <button class="act" id="bd_renew"><ha-icon icon="mdi:refresh"></ha-icon>Renew</button></div>
      <p class="hint" id="bd_state"></p>
      <h3>Auto shows</h3>
      <div class="row"><select id="au_player"><option value="">Media player…</option></select>
        <label><input type="checkbox" id="au_on"> Auto shows</label></div>
      <p id="au_status" style="margin:6px 0"></p>
      <p class="hint" id="au_action" style="color:var(--primary-color)"></p>
      <details id="au_det" class="hide"><summary class="hint">Details</summary><ul class="hint" id="au_details"></ul></details>
      <p class="hint">When a song starts on the player, its saved show plays. If it has none, a rule-based draft plays, based on Music Assistant's analysis. Pick the speaker's entity from the Music Assistant integration.</p>
      <div class="field"><label>Curtains and lights</label><div id="au_fx" class="row" style="flex-wrap:wrap"></div></div>
      <div class="field"><label>Song without a show</label><div id="au_fb"></div></div>
      <p class="hint">A <b>scene</b> plays when no choreography can. With drafts on, the scene follows the beat once it is known. If a song has a saved show or a choreography, that plays instead.</p>
      <p class="hint">With <b>Album colours</b>, the curtains show the album cover's colours from the start of the song until its show is ready. Without a show, the colours stay until the song ends.</p>
      <div class="row"><button class="act" id="au_save"><ha-icon icon="mdi:content-save"></ha-icon>Save</button></div>
      <div class="row"><label for="au_colours">Colours</label>
        <select id="au_colours"><option value="own">Colourful</option><option value="cover_light">Cover, light</option><option value="cover_medium">Cover, medium</option><option value="cover_strong">Cover, strong</option></select></div>
      <p class="hint">For scenes and the choreographies under <i>Music → Default</i>, with Music Assistant or Wokal. <b>Colourful</b> keeps their own colours. <b>Cover, light</b> and <b>Cover, medium</b> mix in more and more of the album cover, and <b>Cover, strong</b> takes all colours from it. If there is no cover or it has no colours, they keep their own. Changes apply from the next song.</p>
      <details id="au_adv"><summary><b>Advanced</b></summary>
        <p class="hint">A song without a saved show gets a <b>rule-based draft</b>: calm looks for quiet parts, livelier looks for loud parts, and pulses on the beat. Music Assistant analyses a streamed song during its first play. On that first play, if the MilkDrop Visualizer plugin is on, the show follows the live beats from a few seconds in. If the plugin is off, the curtains show the look under <b>Song without a show</b>. Changes apply from the next song.</p>
        <p class="hint">For exact beats, turn on the <b>MilkDrop Visualizer</b> plugin in Music Assistant (Settings → Plugins; it is experimental). Without it, Curtain Studio estimates the beats from the song's tempo and energy.</p>
        <div class="row"><label><input type="checkbox" id="au_draft" checked> Draft from Music Assistant</label></div>
        <div class="row"><button class="act" id="au_try"><ha-icon icon="mdi:auto-fix"></ha-icon>Draft for the playing song</button>
          <button class="act" id="au_cap"><ha-icon icon="mdi:download"></ha-icon>Capture Music Assistant data</button></div>
        <p class="hint">The capture downloads Music Assistant's data about the playing song, keeping the timing of the lyrics but not their words, and records the player's position for 15 seconds. Attach the file to a bug report, so Curtain Studio can be tested against your Music Assistant version.</p>
        <div id="au_res"></div>
      </details>
      <h3 id="li_top">Follow songs you play for the first time</h3>
      <p class="hint">Scenes and the beat light can follow any song a few seconds after it starts, even from the Spotify app. The listener is a small program on another computer. It hears the same music as your speaker and finds the beats. It also records songs from the Spotify app for the worker, so those songs can get their own choreographies. To switch this off, leave the address empty.</p>
      <div class="field"><label for="li_addr">Listener address</label>
        <input type="text" id="li_addr" inputmode="url" autocapitalize="off" autocomplete="off" spellcheck="false" placeholder="http://192.0.2.10:8791" maxlength="200" style="font-size:16px"></div>
      <div class="field"><label for="li_spk">Its silent speaker</label>
        <select id="li_spk"></select></div>
      <p class="hint">Curtain Studio adds this speaker to the group when the music starts. It makes no sound.</p>
      <div class="row"><button class="act" id="li_save"><ha-icon icon="mdi:content-save"></ha-icon>Save</button></div>
      <p id="li_state" role="status" style="margin:6px 0"></p>
      <h3 id="sy_top">Sync with the music</h3>
      <p class="hint">Tap the button on every strong beat, about once every 2 seconds. After 6 taps, the lights follow the music.</p>
      <p id="sy_song" role="status" style="margin:6px 0"></p>
      <div id="ca_panel" class="hide">
        <div class="clickbox" id="ca_box"><span id="ca_count">–</span></div>
        <div class="slider"><span>Volume</span><input type="range" id="ca_vol" aria-label="Volume" min="0" max="100" step="1" value="0"><span id="ca_volv">–</span></div>
      </div>
      <button class="act tapbtn" id="sy_tap" disabled>Tap on the strong beat</button>
      <p class="hint" id="sy_res" role="status"></p>
      <p style="margin:12px 0 4px">The lights wait <b id="sy_val">0.00 s</b> for the sound.</p>
      <div class="slider"><span>Earlier</span><input type="range" id="sy_delay" aria-label="How long the lights wait for the sound" min="0" max="5000" step="10" value="0" disabled><span>Later</span></div>
      <div class="row"><button class="sec" id="sy_minus" disabled>One beat earlier</button><button class="sec" id="sy_plus" disabled>One beat later</button></div>
      <div class="row"><label><input type="checkbox" id="au_beat"> Beat light</label></div>
      <p class="hint">Turn this on to check the sync. One white LED in the top left corner of the curtain lights up on every strong beat. On Bluetooth, it only works while the picture is still.</p>
      <p class="hint" id="au_beat_note" role="status"></p>
      <details id="ca_det"><summary><b>Use a click track instead</b></summary>
        <p class="hint">Use this if you have no song with known beats. The music stops, and after 3 seconds of silence, clicks play for 3 minutes. Tap the button above on the first click, then on every high click.</p>
        <div class="row"><button class="sec" id="ca_start"><ha-icon icon="mdi:metronome"></ha-icon>Play click track</button>
          <button class="sec" id="ca_stop"><ha-icon icon="mdi:stop"></ha-icon>Stop</button></div>
        <p class="hint" id="ca_state"></p>
        <p class="hint" id="ca_sound" style="color:var(--error-color)"></p>
      </details>
      <details id="sy_adv"><summary><b>One curtain or light is out of time</b></summary>
      <p class="hint">Pick a device and press Flash with the box. This also starts the click track if it is not playing. Hold the laptop next to the device and watch both flash every 2 seconds. Then press Device first, Box first or Together, depending on what you see. Each answer fine-tunes the device's timing, in smaller steps each time, until both flash together. It usually takes a few answers, rarely more than 10.</p>
      <div class="row"><select id="ca_dev"><option value="">Device…</option></select>
        <button class="act" id="ca_dstart"><ha-icon icon="mdi:flash"></ha-icon>Flash with the box</button>
        <button class="act" id="ca_dnext">Next device</button></div>
      <div class="row" id="ca_ask">
        <button class="act" id="ca_adev" disabled style="flex:1;justify-content:center;padding:16px">Device first</button>
        <button class="act" id="ca_atog" disabled style="flex:1;justify-content:center;padding:16px">Together</button>
        <button class="act" id="ca_abox" disabled style="flex:1;justify-content:center;padding:16px">Box first</button></div>
      <p class="hint" id="ca_dstate"></p>
      <div class="slider"><span>Reacts after</span><input type="range" id="ca_dset" aria-label="How long the device needs to react" min="0" max="1500" step="10" value="0" disabled><span id="ca_doff">0 ms</span></div>
        <p><b>Light limits</b></p>
        <p class="hint">A light can handle only so many commands per second. Pick a light, set <b>Commands/s</b> and press <b>Flash test</b>. The light flashes as fast as show accents would make it, then returns to its previous state. If it misses flashes or lags, lower the number and test again.</p>
        <p class="hint"><b>Reacts after</b> is the time the light needs to change after a command. Shows send its commands that much earlier. Adjust it until the light changes on the beat.</p>
        <div class="row"><select id="sh_light"><option value="">Light…</option></select>
          <span class="lbl">Commands/s</span><input type="number" id="sh_budget" min="0.5" max="50" step="0.5" value="4">
          <span class="lbl">Reacts after (ms)</span><input type="number" id="sh_loff" min="-5000" max="5000" step="10" value="0">
          <label><input type="checkbox" id="sh_relay"> Switched by a relay (on and off only)</label></div>
        <div class="row"><button class="act" id="sh_lsave"><ha-icon icon="mdi:content-save"></ha-icon>Save</button><button class="act" id="sh_ltest"><ha-icon icon="mdi:flash"></ha-icon>Flash test</button></div>
        <p class="hint" id="sh_lres"></p>
      </details>
      <h3>Worker</h3>
      <p class="hint">The first time a song plays, Curtain Studio records it from the MilkDrop Visualizer relay. The analysis worker, a separate program on your network, signs in with this token, fetches the recording and sends back what it learned about the song. Curtain Studio deletes the recording when the worker is done, or after 7 days.</p>
      <div class="row"><span class="lbl">Token</span><code id="wk_token" style="word-break:break-all">••••••••</code>
        <button class="act" id="wk_show"><ha-icon icon="mdi:eye"></ha-icon>Show</button>
        <button class="act" id="wk_renew"><ha-icon icon="mdi:refresh"></ha-icon>Renew</button></div>
      <p class="hint" id="wk_seen"></p>
      <ul class="hint" id="wk_queue"></ul>
      <p class="hint" id="wk_error" style="color:var(--error-color)"></p>
      <h3>Automations</h3>
      <p class="hint">Everything here is also available as actions for automations and scripts, for example:</p>
      <pre style="background:var(--secondary-background-color);padding:12px;border-radius:var(--fe-ctl-r);font-size:12px;overflow:auto">action: curtain_studio.play
data:
  item: "Evening tree"      # or playlist: "Christmas loop"
  duration: 3600            # seconds, optional

action: curtain_studio.show_effect
data:
  effect: fire
  params: { height: 2 }

action: curtain_studio.scene
data: { scene: 18, speed: 60 }</pre>
      <p class="hint">Also: <code>show_text</code>, <code>show_clock</code>, <code>show_live</code>, <code>show_picture</code>, <code>music</code>, <code>stop</code>, <code>resume_schedule</code>, <code>play_show</code>, <code>stop_show</code> and each curtain's <i>Schedule</i> switch.</p>
      <p class="hint">Every action takes <code>curtain</code>: a curtain device, its address, any of its entities, a list of those, or <code>all</code>. Without it, the action goes to every curtain.</p>
      <h3>About</h3>
      <p class="hint">Curtain Studio ${esc(this.app.info.version)} · ${this.app.info.curtains.length} curtain${this.app.info.curtains.length > 1 ? "s" : ""}</p>`;
  }
  mount() {
    this._tprof = "fast";
    wireControls(this.pane, (name, v) => {
      if (name === "st_prof") this.app.call("settings", { profile: v }).then(() => this.app.toast(`Speed profile: ${v}`));
      if (name === "st_tprof") this._tprof = v;
    });
    this._syncRest();
    this.$("#st_rest").addEventListener("change", async (ev) => {
      try {
        const res = await this.app.ws({ type: "curtain_studio/curtain_rest/save", curtain: this.app.viewCurtain, minutes: Number(ev.target.value) });
        this.app.toast(res.rest_after ? `Saved: switches off after ${res.rest_after} min without a change` : "Saved: stays on");
      } catch {
        this._syncRest(); // app.ws showed the reason
      }
    });
    this._syncBoard();
    this.$("#st_board").addEventListener("change", async (ev) => {
      try {
        const res = await this.app.ws({ type: "curtain_studio/curtain_board/save", curtain: this.app.viewCurtain, plays: ev.target.checked });
        this.app.toast(res.plays ? "Saved: the board shows choreographies by itself" : "Saved: each picture is sent when it's due");
      } catch {
        this._syncBoard(); // app.ws showed the reason
      }
    });
    this.$("#st_real").addEventListener("change", (ev) => this.app.savePrefs({ realSpeed: ev.target.checked }));
    this.$("#st_run").addEventListener("click", () => this._test());
    this.$("#st_bt").addEventListener("click", () => this._btSend());
    this.$("#st_bt_yes").addEventListener("click", () => this._btAnswer(true));
    this.$("#st_bt_no").addEventListener("click", () => this._btAnswer(false));
    this._table();
    this._btStatus();
    this._showWhatItCan();
    this.$("#sh_light").addEventListener("change", () => this._showLight());
    this.$("#sh_lsave").addEventListener("click", () => this._saveLight());
    this.$("#sh_ltest").addEventListener("click", () => this._flashTest());
    this.$("#au_player").addEventListener("change", () => this._showAuto());
    this.$("#au_save").addEventListener("click", () => this._saveAuto());
    this.$("#au_try").addEventListener("click", () => this._tryDraft());
    this.$("#au_cap").addEventListener("click", () => this._capture());
    this.$("#bd_url").textContent = this.app._hass?.config?.internal_url || location.origin;
    this.$("#bd_save").addEventListener("click", async () => {
      try {
        const saved = await this.app.ws({ type: "curtain_studio/shows/settings/save", wokal_scene: this.$("#bd_scene").value });
        this._show = { ...this._show, ...saved };
        this.app.toast("Wokal scene saved");
      } catch {}
    });
    this.$("#au_colours").addEventListener("change", (ev) => this._saveForAll({ scene_colours: ev.target.value }, "Scene colours saved"));
    this.app.on((event) => {
      if (event === "shows" && this.app.current === this) this._beatNotes();
    });
    this.$("#au_beat").addEventListener("change", (ev) =>
      this._saveForAll({ beat_light: ev.target.checked }, ev.target.checked ? "Beat light on" : "Beat light off"),
    );
    this.$("#bd_show").addEventListener("click", () => this._backdropKey(false));
    this.$("#bd_renew").addEventListener("click", () => this._backdropKey(true));
    this.$("#wk_show").addEventListener("click", () => this._workerToken(false));
    this.$("#wk_renew").addEventListener("click", () => this._workerToken(true));
    this.$("#ca_start").addEventListener("click", () => this._calStart());
    this.$("#ca_stop").addEventListener("click", () => this._calStop());
    this.$("#ca_vol").addEventListener("input", (ev) => {
      this._volSetAt = performance.now();
      this.$("#ca_volv").textContent = `${ev.target.value} %`;
    });
    this.$("#ca_vol").addEventListener("change", (ev) => this._setVolume(Number(ev.target.value)));
    const tap = this.$("#sy_tap");
    // On touching the button: a click comes only when the finger leaves it, about a tenth of a second later.
    tap.addEventListener("pointerdown", (ev) => ev.button === 0 && this._tap());
    tap.addEventListener("click", (ev) => ev.detail === 0 && this._tap());  // Enter, or a screen reader
    this.$("#sy_delay").addEventListener("input", (ev) => this._dragDelay(Number(ev.target.value)));
    this.$("#sy_delay").addEventListener("change", (ev) => this._setDelay(Number(ev.target.value)));
    this.$("#li_save").addEventListener("click", () => this._saveListener());
    for (const id of ["#li_addr", "#li_spk"]) this.$(id).addEventListener("input", () => { this._liTouched = true; });
    this.$("#sy_minus").addEventListener("click", () => this._setDelay(this._delay - this._sync.beat_ms));
    this.$("#sy_plus").addEventListener("click", () => this._setDelay(this._delay + this._sync.beat_ms));
    this.$("#ca_dev").addEventListener("change", () => this._showDevOffset());
    this.$("#ca_adev").addEventListener("click", () => this._calAnswer("device_first"));
    this.$("#ca_atog").addEventListener("click", () => this._calAnswer("together"));
    this.$("#ca_abox").addEventListener("click", () => this._calAnswer("screen_first"));
    this.$("#ca_dstart").addEventListener("click", () => this._calDevice());
    this.$("#ca_dnext").addEventListener("click", () => this._calNextDevice());
    this.$("#ca_dset").addEventListener("input", (ev) => (this.$("#ca_doff").textContent = `${ev.target.value} ms`));
    this.$("#ca_dset").addEventListener("change", (ev) => this._calDevSet(Number(ev.target.value)));
    // Space taps while the owner is tapping, or right after the button was used (not while typing in a field).
    this._spaceTap = (ev) => {
      const target = ev.composedPath()[0];
      if (ev.code !== "Space" || !(this._tapArmed || this._taps?.length || target?.id === "sy_tap")) return;
      if (target && ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName)) return;
      ev.preventDefault();
      if (!ev.repeat) this._tap();
    };
    this._loadShowSettings();
  }
  // ------------------------------------------------------------ auto shows and calibration
  _autoPlayer() {
    return this.$("#au_player").value;
  }
  async _showAuto() {
    const player = this._autoPlayer();
    this._showVolume();
    const cfg = this._show?.auto?.[player] || { enabled: false, draft: true, fixtures: [], fallback: null };
    this.$("#au_on").checked = !!cfg.enabled;
    this.$("#au_draft").checked = cfg.draft !== false;
    const fixtures = cfg.fixtures || [];
    const curtains = this.app.info.curtains.map((c) => [c.address, this.app.curtainName(c.address)]);
    const lights = (this._show?.available?.lights || []).map((l) => [l.entity_id, l.name]);
    // No fixtures saved means every curtain.
    const on = (id, isCurtain) => (fixtures.length ? fixtures.includes(id) : isCurtain);
    this.$("#au_fx").innerHTML =
      curtains.map(([id, name]) => `<label><input type="checkbox" data-fx="${esc(id)}" ${on(id, true) ? "checked" : ""}> ${esc(name)}</label>`).join("") +
      lights.map(([id, name]) => `<label><input type="checkbox" data-fx="${esc(id)}" ${on(id, false) ? "checked" : ""}> ${esc(name)}</label>`).join("");
    this.$("#au_fb").innerHTML = await pickerHtml(this.app, "au_fbsel", cfg.fallback ?? null, {
      allowNone: true,
      openings: true,
      inherit: { label: "Album colours", on: !cfg.fallback && cfg.cover !== false },
    });
    this._autoFallback = cfg.fallback ?? null;
    this._autoCover = cfg.cover !== false;
    this.$("#au_fbsel").addEventListener("change", (ev) => {
      this._autoCover = ev.target.value === "inherit";
      this._autoFallback = this._autoCover ? null : actionFromKey(ev.target.value, this._autoFallback);
    });
    this._pollSync();
    this._renderStatus();
  }
  /** Once the players are known, which on the first visit is after the page has opened. */
  async _goToSync() {
    const sel = this.$("#au_player");
    if (!this._syncFor || !this._show) return;
    if ([...sel.options].some((o) => o.value === this._syncFor)) sel.value = this._syncFor;
    this._syncFor = null;
    await this._showAuto();  // what it fills in above moves the section down
    this.$("#sy_top").scrollIntoView({ block: "start" });
  }
  _autoFixtures() {
    return this.$$("#au_fx [data-fx]").filter((el) => el.checked).map((el) => el.dataset.fx);
  }
  async _saveAuto() {
    const player = this._autoPlayer();
    if (!player) return this.app.toast("Pick a media player first.", true);
    const fixtures = this._autoFixtures();
    if (!fixtures.length) return this.app.toast("Pick at least one curtain or light.", true);
    try {
      const saved = await this.app.ws({
        type: "curtain_studio/shows/settings/save",
        auto: { [player]: { enabled: this.$("#au_on").checked, draft: this.$("#au_draft").checked, fixtures, fallback: this._autoFallback, cover: this._autoCover } },
      });
      this._show = { ...this._show, ...saved };
      this.app.toast(this.$("#au_on").checked ? "Auto shows on" : "Auto shows off");
      this._pollStatus();
    } catch {}
  }
  _renderStatus() {
    const box = this.$("#au_status");
    if (!box) return;
    const player = this._autoPlayer();
    const st = this._status?.auto?.[player];
    const run = (this._status?.running || []).find((r) => r.media_player === player);
    let line = "";
    if (st) line = st.line || st.state;
    else if (player && this._show?.auto?.[player]?.enabled) line = "Auto shows are on. Waiting for a song.";
    else if (player) line = "Auto shows are off.";
    box.innerHTML = line ? `<b>${esc(line)}</b>${st?.song ? ` <span class="hint">${esc(st.song)}</span>` : ""}` : "";
    this.$("#au_action").textContent = st?.action || "";
    const details = [...(st?.details || [])];
    if (st?.bpm) details.push(`${st.bpm} BPM${st.confidence != null && st.beats !== "milkdrop" ? `, grid confidence ${st.confidence}` : ""}.`);
    if (run) details.push(`Running: ${run.label ? run.label + " · " : ""}${run.name} (${run.state}${run.late_count ? `, ${run.late_count} late cues` : ""}).`);
    this.$("#au_details").innerHTML = details.map((d) => `<li>${esc(d)}</li>`).join("");
    this.$("#au_det").classList.toggle("hide", !details.length);
  }
  async _pollStatus() {
    this._pollWorker();
    this._pollBackdrop();
    try {
      this._status = await this.app.ws({ type: "curtain_studio/shows/status" }, { quiet: true });
    } catch {
      return;
    }
    this._renderStatus();
  }
  // ------------------------------------------------------------ colours from the singing app
  async _pollBackdrop() {
    let st;
    try {
      st = await this.app.ws({ type: "curtain_studio/backdrop/status" }, { quiet: true });
    } catch {
      return;
    }
    const s = st.session;
    const song = s ? [s.artist, s.title].filter(Boolean).join(" – ") : "";
    const lines = {
      showing: () => `${song}: ${s.plays ? `its ${s.plays === "own" ? "own" : "universal"} choreography is ` : ""}on the curtain${s.playing ? "" : ", waiting for the song to play"}.`,
      taken: () => `${song}: the show was stopped, or something else was started on the curtain. Wokal's colours return with the next song.`,
      failed: () => `${song}: the curtain is not responding over Bluetooth. Curtain Studio keeps trying while the song is open.`,
      no_curtain: () => `${song}: the curtain chosen in Wokal is not set up here. Choose another in Wokal's settings.`,
    };
    const seen = st.app ? `${st.app.name || "The app"} last opened a song on ${new Date(st.app.seen).toLocaleString()}.` : "No app has connected since Home Assistant started.";
    this.$("#bd_state").textContent = (s ? lines[s.state]() + (s.detail && s.state !== "taken" ? ` (${s.detail})` : "") : seen);
  }
  async _backdropKey(renew) {
    if (renew && !confirm("Renew the key? Wokal loses access to the curtains until you enter the new key on each device.")) return;
    try {
      let command = "curtain_studio/backdrop/token";
      if (renew) command = "curtain_studio/backdrop/renew_token";
      const r = await this.app.ws({ type: command });
      this.$("#bd_token").textContent = r.token;
      if (renew) this.app.toast("Key renewed. Enter it in Wokal.");
    } catch {}
  }
  // ------------------------------------------------------------ analysis worker
  async _pollWorker() {
    let st;
    try {
      st = await this.app.ws({ type: "curtain_studio/worker/status" }, { quiet: true });
    } catch {
      return;
    }
    const when = (iso) => (iso ? new Date(iso).toLocaleString() : "");
    const who = [st.worker ? `Last worker: ${st.worker.name}, seen ${when(st.worker.seen)}.` : "No worker has connected yet."];
    if (st.stand_in) {
      const turn = st.stand_in_working ? "The worker is away, so the stand-in works now." : "It works when the worker has not called for an hour.";
      who.push(`Stand-in: ${st.stand_in.name}, seen ${when(st.stand_in.seen)}. ${turn}`);
    }
    if (st.analyst) {
      const turn = st.analyst_working ? "It analyses all songs." : "It has not called for a day, so the other workers analyse songs again.";
      who.push(`Analyst: ${st.analyst.name}, seen ${when(st.analyst.seen)}. ${turn}`);
    }
    this.$("#wk_seen").textContent = `${who.join(" ")} Songs analysed: ${st.dossiers}.`;
    const lines = (st.jobs || []).map((j) =>
      j.state === "leased" ? `${j.song}: being analysed by ${j.worker} (its turn ends at ${when(j.lease_until)}).` : `${j.song}: waiting for the worker since ${when(j.created)}.`,
    );
    for (const c of Object.values(st.captures || {})) {
      if (c.song && c.line !== st.recording_note && ["recording", "dropped", "skipped"].includes(c.state)) lines.push(`${c.song}: ${c.line}${c.details?.length ? " " + c.details[0] : ""}`);
    }
    if (st.recording_note) lines.unshift(st.recording_note);
    if (!lines.length) lines.push("Nothing is waiting for the worker.");
    this.$("#wk_queue").innerHTML = lines.map((l) => `<li>${esc(l)}</li>`).join("");
    const err = st.last_error;
    this.$("#wk_error").textContent = err ? `Last problem (${when(err.at)}) with ${err.song}: ${err.message}` : "";
  }
  async _workerToken(renew) {
    if (renew && !confirm("Renew the worker token? The worker stops until you give it the new token.")) return;
    try {
      let command = "curtain_studio/worker/token";
      if (renew) command = "curtain_studio/worker/renew_token";
      const r = await this.app.ws({ type: command });
      this.$("#wk_token").textContent = r.token;
      if (renew) this.app.toast("Worker token renewed. Give the new token to the worker.");
    } catch {}
  }
  async _tryDraft() {
    const player = this._autoPlayer();
    if (!player) return this.app.toast("Pick a media player first.", true);
    const fixtures = this._autoFixtures();
    const box = this.$("#au_res");
    const b = this.$("#au_try");
    b.disabled = true;
    box.innerHTML = `<p class="hint">Asking Music Assistant…</p>`;
    try {
      const r = await this.app.ws({ type: "curtain_studio/shows/draft", media_player: player, ...(fixtures.length ? { fixtures } : {}) }, { quiet: true });
      this._draft = r.show;
      const a = r.show.analysis;
      const sections = a.sections.map((s) => `${fmtTime(s.start)} ${s.level || "?"}`).join(" · ");
      const lanes = r.show.lanes.map((l) => `${esc(l.name)}: ${l.cues.length} looks, ${l.accents.length} accent ranges`).join("<br>");
      box.innerHTML = `<p><b>${esc(r.show.origin.label)}</b> · ${esc(r.show.name)}</p>
        <p class="hint">${a.bpm} BPM (Music Assistant: ${a.bpm_reported}), grid confidence ${a.confidence}${a.duration !== a.duration_reported ? `, ${a.duration} s long (Music Assistant: ${a.duration_reported} s)` : ""}. ${a.lyrics.length ? `${a.lyrics.length} lyric lines.` : esc(r.track.lyrics_note || "")}</p>
        <p class="hint">${esc(r.beats?.message || "")}</p>
        <p class="hint">Sections: ${esc(sections)}</p><p class="hint">${lanes}</p>
        ${r.notes.length ? `<ul class="hint">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
        <div class="row"><button class="act" id="au_keep"><ha-icon icon="mdi:content-save"></ha-icon>Save and play</button></div>`;
      this.$("#au_keep").addEventListener("click", () => this._keepDraft(player));
    } catch (e) {
      box.innerHTML = `<p class="hint">${esc(e.message || String(e))}</p>`;
    } finally {
      b.disabled = false;
    }
  }
  async _keepDraft(player) {
    if (!this._draft) return;
    try {
      const saved = await this.app.ws({ type: "curtain_studio/shows/save", show: this._draft });
      await this.app.ws({ type: "curtain_studio/shows/play", show_id: saved.show.id, media_player: player, start: "follow" });
      this.app.toast(`Saved and playing “${saved.show.name}”`);
      this._pollStatus();
    } catch {}
  }
  async _capture() {
    const player = this._autoPlayer();
    if (!player) return this.app.toast("Pick a media player first.", true);
    const b = this.$("#au_cap");
    b.disabled = true;
    b.lastChild.textContent = "Capturing for 15 s…";
    try {
      const data = await this.app.ws({ type: "curtain_studio/music/capture", media_player: player, sample_s: 15 });
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `music-assistant-capture-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      this.app.toast(data.error ? `Captured, with an error: ${data.error.message}` : "Capture downloaded");
    } catch {
    } finally {
      b.disabled = false;
      b.lastChild.textContent = "Capture Music Assistant data";
    }
  }
  /** Play the click track; the box flashes on each click at the moment it should be audible. */
  async _calStart() {
    const player = this._autoPlayer();
    if (!player) {
      this.app.toast("Pick a media player first.", true);
      return false;
    }
    try {
      const r = await this.app.ws({ type: "curtain_studio/calibration/click/start", media_player: player });
      this._clkPlayer = player;
      this._clkUnmuted = r.unmuted;
      this._unmuteError = r.unmute_error;
      this._clkOffset = await this._clockOffset();
      this._tapArmed = true;
      this._taps = [];
      this._clkStarted = performance.now() / 1000;
      this._askReady(false);  // a new click track stops the device's flashes
      this._dropTaps("");
      this._pollSync();
      this.$("#ca_state").textContent = `Playing the click track (about ${Math.round(r.seconds / 60)} minutes).`;
      this._showSound(r);
      this._startClickLoop();
      return true;
    } catch {
      return false;
    }
  }
  _startClickLoop() {
    clearInterval(this._clkPoll);
    this._clkPoll = setInterval(() => this._pollClick(), 1000);
    this._pollClick();
    if (!this._clkFrame) this._clkFrame = requestAnimationFrame(() => this._clickFrame());
  }
  _stopClickLoop() {
    clearInterval(this._clkPoll);
    this._clkPoll = null;
    if (this._clkFrame) cancelAnimationFrame(this._clkFrame);
    this._clkFrame = null;
    this._clk = null;
    const box = this.$("#ca_box");
    if (box) {
      box.className = "clickbox";
      this.$("#ca_count").textContent = "–";
    }
  }
  async _pollClick() {
    if (!this._clkPlayer) return;
    try {
      const r = await this.app.ws({ type: "curtain_studio/calibration/click/state", media_player: this._clkPlayer }, { quiet: true });
      this._clk = { ...r, at: performance.now() / 1000 };
      this._showSound(r);
      if (!r.active) this.$("#ca_state").textContent = "The click track has stopped. Press Play click track to restart it.";
    } catch {
      this._clk = null;
    }
  }
  /** Why nothing may be heard: the player's volume at 0, muted, or not playing a few seconds after Play. The click
   * track unmutes the player itself (owner, 2026-12-13); a player still muted means that failed, or someone muted it. */
  _showSound(r) {
    const box = this.$("#ca_sound");
    const name = this.$("#au_player").selectedOptions[0]?.textContent || this._clkPlayer;
    const waited = performance.now() / 1000 - (this._clkStarted || 0) > 6;
    this._showVolume(r.volume);
    let text = "";
    const reason = this._unmuteError && (/[.!?]$/.test(this._unmuteError) ? this._unmuteError : `${this._unmuteError}.`);
    if (r.muted && reason) text = `${name} is muted. Curtain Studio could not unmute it: ${reason} Unmute it on the speaker.`;
    else if (r.muted) text = `${name} is muted. Move the Volume slider to unmute it.`;
    else if (r.volume === 0) text = `${name} is at volume 0 %. Turn up the Volume slider to hear the clicks.`;
    else if (waited && r.player_state !== "playing") text = `${name} is not playing (it reports “${r.player_state}”). Make sure it is on, or pick another player.`;
    box.textContent = text;
    if (!text && r.volume != null && r.player_state === "playing") {
      const who = this._clkUnmuted ? `Curtain Studio unmuted ${name}. It is` : `${name} is`;
      this.$("#ca_state").textContent = `${who} playing the click track at volume ${r.volume} %.`;
    }
  }
  /** The Volume slider shows the player's volume: from the click track's state, or from Home Assistant's state when
   * nothing plays. It stays where the owner put it for 3 seconds, until the player reports the new volume. */
  _showVolume(volume) {
    const input = this.$("#ca_vol");
    if (!input) return;
    const player = this._clkPlayer || this._autoPlayer();
    if (volume === undefined) {
      const level = this.app.hass?.states?.[player]?.attributes?.volume_level;
      volume = typeof level === "number" ? Math.round(level * 100) : null;
    }
    input.disabled = !player;
    if (this._volSetAt && performance.now() - this._volSetAt < 3000) return;
    if (volume != null) input.value = volume;
    this.$("#ca_volv").textContent = volume == null ? "–" : `${volume} %`;
  }
  async _setVolume(volume) {
    const player = this._clkPlayer || this._autoPlayer();
    if (!player) return this.app.toast("Pick a media player first.", true);
    this._volSetAt = performance.now();
    try {
      const r = await this.app.ws({ type: "curtain_studio/calibration/click/volume", media_player: player, volume });
      this._volSetAt = performance.now();
      this.$("#ca_volv").textContent = `${r.volume} %`;
      if (r.unmuted) this._clkUnmuted = true;
    } catch {
      this._volSetAt = 0;
      this._showVolume();
    }
  }
  /** The box: lit for 150 ms when the high click of a bar becomes audible (show clock + speaker delay). */
  _clickFrame() {
    this._clkFrame = requestAnimationFrame(() => this._clickFrame());
    const st = this._clk;
    const box = this.$("#ca_box");
    if (!box || !st || !st.playing) {
      if (box) box.className = "clickbox";
      return;
    }
    const serverNow = performance.now() / 1000 + (this._clkOffset || 0);
    const heard = st.position + (serverNow - st.now) - st.offset_ms / 1000;
    const period = 60 / st.bpm;
    if (heard < st.first_beat - 0.05 || heard > st.last_beat + period) {
      box.className = "clickbox";
      this.$("#ca_count").textContent = "–";
      return;
    }
    const k = Math.floor((heard - st.first_beat) / period + 1e-6);
    const since = heard - (st.first_beat + k * period);
    const count = (((k % st.beats_per_bar) + st.beats_per_bar) % st.beats_per_bar) + 1;
    // Only the high click flashes: one flash every 2 seconds is slow enough to tell what came first.
    box.className = count === 1 && since >= 0 && since < 0.15 ? "clickbox beat1" : "clickbox";
    this.$("#ca_count").textContent = String(count);
  }
  // ------------------------------------------------------------ tapping along
  /** What plays on the speaker, whether its strong beats are known, and the delay in use for it. */
  async _pollSync() {
    const player = this._autoPlayer();
    let st = null;
    if (player) {
      try {
        st = await this.app.ws({ type: "curtain_studio/sync/state", media_player: player }, { quiet: true });
      } catch {
        return;
      }
      if (player !== this._autoPlayer()) return;
    }
    if (["media_player", "song", "clicks", "live"].some((k) => st?.[k] !== this._sync?.[k])) {
      this._dropTaps("");
      this._movedAt = 0;  // the slider showed another delay
    }
    this._sync = st;
    this._renderSync();
    this._renderListener();
  }
  // ---------------------------------------------- beats found while a song plays
  _renderListener() {
    const st = this._sync;
    const player = this._autoPlayer();
    if (this._liPlayer !== player) {
      this._liPlayer = player;
      this._liTouched = false;
    }
    const sel = this.$("#li_spk");
    const speakers = (this._show?.available?.players || []).filter((p) => p.entity_id !== player);
    const options = `<option value="">I'll group it myself</option>` + speakers.map((p) => `<option value="${esc(p.entity_id)}">${esc(p.name)}</option>`).join("");
    if (this._liOptions !== options) {
      const keep = sel.value;
      sel.innerHTML = this._liOptions = options;
      sel.value = keep;
    }
    if (!this._liTouched) {
      this.$("#li_addr").value = st?.listener?.address || "";
      const speaker = st?.listener?.speaker || "";
      if (speaker && ![...sel.options].some((o) => o.value === speaker)) sel.add(new Option(speaker, speaker));
      sel.value = speaker;
    }
    this.$("#li_save").disabled = !st;
    const now = st?.listening;
    const line = !st ? "First, pick the speaker under Auto shows." : now ? (st.playing || now.join_error ? now.line : "Waiting for music.") : "Off.";
    this.$("#li_state").textContent = [line, now?.join_error].filter(Boolean).join(" ");
  }
  async _saveListener() {
    const player = this._autoPlayer();
    const address = this.$("#li_addr").value.trim();
    this.$("#li_save").disabled = true;
    try {
      await this.app.ws({ type: "curtain_studio/sync/listener", media_player: player, address, speaker: this.$("#li_spk").value || null });
      this._liTouched = false;
      this.app.toast(address ? "Saved. The listener answers." : "Switched off.");
    } catch {
      // The toast says why; what was typed stays.
    }
    this.$("#li_save").disabled = false;
    await this._pollSync();
  }
  _renderSync() {
    const st = this._sync;
    const name = this.$("#au_player").selectedOptions[0]?.textContent || "";
    let line = "First, pick the speaker under Auto shows.";
    if (st?.clicks) line = "The click track is playing. Tap on every high click.";
    else if (st?.song) {
      line = `<b>${esc(st.song)}</b> on ${esc(name)}${st.live ? ", from the Spotify app" : ""}`;
      if (st.looking) line += "<br>Finding the beats…";
      else if (!st.beats && st.listening?.in_time) line += "<br>The listener finds the beats while the song plays. The lights follow by themselves, so you don't have to tap.";
      else if (st.measured) line += "<br>Curtain Studio measured the delay from the sound, so you don't have to tap.";
      else if (!st.beats) line += `<br>This song's beats aren't known, so you can't tap along. Play a song that has its own choreography or that you have played to the end from Music Assistant. Or move the slider by ear.${st.why ? ` <span class="hint">${esc(st.why)}</span>` : ""}`;
    } else if (st) line = `Nothing is playing on ${esc(name)}. Start a song.`;
    if (this.$("#sy_song").innerHTML !== line) this.$("#sy_song").innerHTML = line;
    this.$("#ca_panel").classList.toggle("hide", !st?.clicks);
    this.$("#sy_tap").disabled = !(st?.clicks || (st?.song && st.beats));
    this.$("#sy_tap").textContent = st?.clicks ? "Tap on the high click" : "Tap on the strong beat";
    for (const id of ["#sy_minus", "#sy_plus"]) this.$(id).disabled = !st?.beat_ms;
    this.$("#sy_delay").disabled = !st;
    if (st && !(performance.now() - this._movedAt < 3000)) this._showDelay(st.delay_ms);
  }
  _showDelay(ms) {
    this._delay = ms;
    const input = this.$("#sy_delay");
    input.min = Math.min(0, ms);
    input.value = ms;
    this.$("#sy_val").textContent = `${(ms / 1000).toFixed(2)} s`;
    if (this._clk) this._clk.offset_ms = ms;
  }
  /** While the slider moves, the running show follows, and nothing is saved yet. */
  _dragDelay(ms) {
    this._movedAt = performance.now();
    this._showDelay(ms);
    clearTimeout(this._dragTimer);
    this._dragTimer = setTimeout(() => this._sendDelay(ms, false), 120);
  }
  _setDelay(ms) {
    clearTimeout(this._dragTimer);
    ms = Math.max(-5000, Math.min(5000, Math.round(ms)));
    this._movedAt = performance.now();
    this._showDelay(ms);
    this.$("#sy_res").textContent = "";
    this._sendDelay(ms, true);
  }
  async _sendDelay(ms, save) {
    const player = this._autoPlayer();
    if (!player || !this._sync) return;
    try {
      await this.app.ws({ type: "curtain_studio/sync/delay", media_player: player, live: this._sync.live, delay_ms: ms, save });
    } catch {
      this._movedAt = 0;  // the next look shows what is in use
    }
  }
  _dropTaps(text) {
    clearTimeout(this._tapTimer);
    this._taps = [];
    if (text !== null && this.$("#sy_res")) this.$("#sy_res").textContent = text;
  }
  _tap() {
    const now = performance.now() / 1000;
    const st = this._sync;
    if (this.$("#sy_tap").disabled || !st) return;
    // Whoever is set and goes on tapping does not start a new round.
    if (now < this._tapRest) {
      this._tapRest = now + 3;
      return;
    }
    if (st.clicks && !this._tapArmed) return this.app.toast("Press Play click track again. Your taps must start on the first click.", true);
    if (!this._taps?.length) {
      this._taps = [];
      this._tapClock = this._clockOffset().catch(() => null);
    }
    this._taps.push(now);
    clearTimeout(this._tapTimer);
    this._tapTimer = setTimeout(() => {
      const count = this._taps.length;
      this._tapArmed = false;
      const why = count < TAPS ? `You stopped after ${count} ${count === 1 ? "tap" : "taps"}.` : "Your taps were too uneven.";
      this._dropTaps(`${why} ${st.clicks ? "Press Play click track again. " : ""}Tap ${TAPS} times in a row.`);
    }, 5000);
    const count = this._taps.length;
    this.$("#sy_tap").animate?.([{ filter: "brightness(1.5)" }, { filter: "none" }], 180);
    if (count < TAPS) this.$("#sy_res").textContent = `${count} of ${TAPS}`;
    else if (!this._tapBusy) this._submitTaps();
  }
  /** The page's clock against the show clock: the ping with the shortest round trip wins. */
  async _clockOffset() {
    let best = null;
    for (let i = 0; i < 5; i++) {
      const sent = performance.now() / 1000;
      const r = await this.app.ws({ type: "curtain_studio/calibration/clock" }, { quiet: true });
      const back = performance.now() / 1000;
      if (!best || back - sent < best.rtt) best = { rtt: back - sent, offset: r.now - (sent + back) / 2 };
    }
    return best.offset;
  }
  async _submitTaps() {
    const { clicks, live } = this._sync;
    const player = clicks ? this._clkPlayer || this._autoPlayer() : this._autoPlayer();
    const round = this._taps;
    this._tapBusy = true;
    try {
      const offset = await this._tapClock;
      if (offset == null) throw new Error("Home Assistant did not answer. Tap again.");
      // The click track needs its first tap, on the first click. In a song, the latest taps are the best.
      const taps = (clicks ? round : round.slice(-16)).map((t) => t + offset);
      const r = await this.app.ws(clicks ? { type: "curtain_studio/calibration/taps", media_player: player, taps }
        : { type: "curtain_studio/sync/taps", media_player: player, live, taps }, { quiet: true });
      if (round !== this._taps) return;  // another song, or the owner stopped
      if (r.ok) {
        const ms = clicks ? r.offset_ms : r.delay_ms;
        this._movedAt = performance.now();
        this._tapRest = performance.now() / 1000 + 3;
        this._tapArmed = false;
        this._showDelay(ms);
        this._dropTaps(`Done. The lights now wait ${(ms / 1000).toFixed(2)} s for the sound.${r.per_bar > 1 ? " If they are still whole beats off, use the two buttons below." : ""}`);
      } else if (r.more && round.length < 24) {
        this.$("#sy_res").textContent = r.message;
      } else {
        this._tapArmed = false;
        this._dropTaps(r.more ? "Your taps don't match this song's beats. Try another song, or move the slider by ear." : r.message);
      }
    } catch (e) {
      if (round === this._taps) this._dropTaps(e.message || String(e));
    } finally {
      this._tapBusy = false;
    }
  }
  /** Every curtain and light, one at a time, flashes with the box; its own reaction time moves. */
  _fillCalDevices() {
    const sel = this.$("#ca_dev");
    const keep = sel.value;
    const curtains = this.app.info.curtains.map((c) => [c.address, this.app.curtainName(c.address)]);
    const lights = this._show?.available?.lights || [];
    const auto = new Set(this._autoFixtures());
    const ordered = [...lights.filter((l) => auto.has(l.entity_id)), ...lights.filter((l) => !auto.has(l.entity_id))].map((l) => [l.entity_id, l.name]);
    sel.innerHTML = `<option value="">Device…</option>` + [...curtains, ...ordered].map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("");
    sel.value = keep;
    this._showDevOffset();
  }
  /** The answer buttons work while the picked device flashes with the box. */
  _askReady(on) {
    for (const id of ["#ca_adev", "#ca_atog", "#ca_abox"]) this.$(id).disabled = !on;
  }
  _showDevOffset() {
    this._askReady(false);  // the questions start again with Flash with the box
    const id = this.$("#ca_dev").value;
    this.$("#ca_dset").disabled = !id;
    this._showReaction(this._show?.fixtures?.[id]?.offset_ms ?? 0);
  }
  _showReaction(ms) {
    const input = this.$("#ca_dset");
    input.min = Math.min(0, ms);
    input.max = Math.max(1500, ms);
    input.value = ms;
    this.$("#ca_doff").textContent = `${ms} ms`;
  }
  async _calDevice() {
    const id = this.$("#ca_dev").value;
    if (!id) return this.app.toast("Pick a device first.", true);
    // The device flashes on the click track's high clicks: start the track when it is not playing.
    if ((!this._clkPlayer || this._clk?.active === false) && !(await this._calStart())) return;
    const player = this._clkPlayer;
    try {
      const r = await this.app.ws({ type: "curtain_studio/calibration/click/fixture", media_player: player, fixture: id });
      const name = this._devName();
      this.$("#ca_adev").textContent = `${name} first`;
      this._askReady(true);
      this.$("#ca_dstate").textContent = `${name} and the box flash once every 2 seconds. Watch two flashes, then answer: which lit up first?${r.notes.length ? " " + r.notes.join(" ") : ""}`;
      const own = Object.values(r.offsets || {})[0];
      if (own != null) this._setDevOffset(Object.keys(r.offsets)[0], own);
    } catch {}
  }
  _devName() {
    return this.$("#ca_dev").selectedOptions[0]?.textContent || "The device";
  }
  /** One answer to "which lit up first?": the server moves the device's timing and says when it is set. */
  async _calAnswer(answer) {
    const player = this._clkPlayer;
    const id = this.$("#ca_dev").value;
    if (!player || !id) return this.app.toast("Press Flash with the box first.", true);
    try {
      const r = await this.app.ws({ type: "curtain_studio/calibration/click/answer", media_player: player, fixture: id, answer });
      this._setDevOffset(r.fixture, r.offset_ms);
      const name = this._devName();
      if (r.done) {
        this._askReady(false);
        this.$("#ca_dstate").textContent = `${name} is set and saved: it reacts ${r.offset_ms} ms after a command. Press Next device, or Flash with the box to check it again.`;
      } else {
        this.$("#ca_dstate").textContent = `Timing moved by ${r.step_ms} ms (${r.answers} ${r.answers === 1 ? "answer" : "answers"} so far). Watch two more flashes, then answer again.`;
      }
    } catch {}
  }
  _setDevOffset(fixture, ms) {
    this._showReaction(ms);
    if (this._show) this._show.fixtures = { ...(this._show.fixtures || {}), [fixture]: { ...(this._show.fixtures?.[fixture] || {}), offset_ms: ms } };
    if (this.$("#sh_light").value === fixture) this.$("#sh_loff").value = ms;
  }
  _calNextDevice() {
    const sel = this.$("#ca_dev");
    if (sel.options.length < 2) return this.app.toast("No curtain or light to set.", true);
    sel.selectedIndex = sel.selectedIndex + 1 < sel.options.length ? sel.selectedIndex + 1 : 1;
    this._showDevOffset();
    this._calDevice();
  }
  async _calDevSet(ms) {
    const id = this.$("#ca_dev").value;
    if (!id) return this.app.toast("Pick a device first.", true);
    try {
      const r = await this.app.ws({ type: "curtain_studio/calibration/fixture_offset", fixture: id, offset_ms: ms });
      this._setDevOffset(r.fixture, r.offset_ms);
    } catch {}
  }
  async _calStop() {
    const player = this._clkPlayer || this._autoPlayer();
    this._tapArmed = false;
    this._stopClickLoop();
    this._askReady(false);
    this.$("#ca_sound").textContent = "";
    if (!player) return;
    try {
      await this.app.ws({ type: "curtain_studio/calibration/click/stop", media_player: player });
    } catch {}
    this._clkPlayer = null;
    this._dropTaps("");
    this._pollSync();
  }
  /** Settings that are the same for every player. They are saved as soon as they change. */
  async _saveForAll(change, done) {
    try {
      this._show = { ...this._show, ...(await this.app.ws({ type: "curtain_studio/shows/settings/save", ...change })) };
      this.app.toast(done);
    } catch {}
    this._showForAll();
  }
  _showForAll() {
    this.$("#au_colours").value = this._show?.scene_colours || "own";
    this.$("#au_beat").checked = this._show?.beat_light === true;
    this._beatNotes();
  }
  /** Why the beat light stays dark in the shows that run now. */
  _beatNotes() {
    const notes = (this.app._shows?.running || []).filter((r) => r.beat_note).map((r) => `${r.song || r.name}: ${r.beat_note}`);
    this.$("#au_beat_note").textContent = [...new Set(notes)].join(" ");
  }
  // ------------------------------------------------- lights and speakers in shows
  async _loadShowSettings() {
    try {
      this._show = await this.app.ws({ type: "curtain_studio/shows/settings" }, { quiet: true });
    } catch {
      this.$("#sh_lres").textContent = "Could not read the show settings.";
      return;
    }
    const fill = (id, items, label) => {
      const sel = this.$(id);
      const keep = sel.value;
      sel.innerHTML = `<option value="">${label}</option>` + items.map((e) => `<option value="${esc(e.entity_id)}">${esc(e.name)}</option>`).join("");
      sel.value = keep;
    };
    this.$("#bd_scene").value = this._show.wokal_scene || "ground";
    this._showForAll();
    fill("#sh_light", this._show.available?.lights || [], "Light…");
    fill("#au_player", this._show.available?.players || [], "Media player…");
    if (!this.$("#au_player").value) {
      // Start on a player whose auto shows are on.
      const on = Object.entries(this._show.auto || {}).find(([, cfg]) => cfg.enabled);
      if (on) this.$("#au_player").value = on[0];
    }
    this._showLight();
    await (this._syncFor ? this._goToSync() : this._showAuto());
    this._fillCalDevices();
    this._pollStatus();
  }
  _showLight() {
    const f = this._show?.fixtures?.[this.$("#sh_light").value] || {};
    this.$("#sh_budget").value = f.budget ?? 4;
    this.$("#sh_loff").value = f.offset_ms ?? 0;
    this.$("#sh_relay").checked = !!f.relay;
    this.$("#sh_lres").textContent = "";
  }
  async _saveLight() {
    const light = this.$("#sh_light").value;
    if (!light) return this.app.toast("Pick a light first.", true);
    try {
      this._show = {
        ...(await this.app.ws({
          type: "curtain_studio/shows/settings/save",
          fixtures: { [light]: { budget: Number(this.$("#sh_budget").value) || 4, offset_ms: Number(this.$("#sh_loff").value) || 0, relay: this.$("#sh_relay").checked } },
        })),
        available: this._show?.available,
      };
      this.app.toast("Light settings saved");
      return true;
    } catch {
      return false;
    }
  }
  async _flashTest() {
    const light = this.$("#sh_light").value;
    if (!light) return this.app.toast("Pick a light first.", true);
    if (!(await this._saveLight())) return;
    const b = this.$("#sh_ltest");
    b.disabled = true;
    this.$("#sh_lres").textContent = "Flashing – watch the light…";
    try {
      const r = await this.app.ws({ type: "curtain_studio/shows/light_test", entity_id: light });
      const slow = r.slowest_answer_s != null ? ` Home Assistant took up to ${r.slowest_answer_s} s to accept a command.` : "";
      const behind = r.took_s > r.planned_s + 0.2 ? ` The test ran ${(r.took_s - r.planned_s).toFixed(1)} s behind. Lower the number.` : "";
      const errs = r.errors.length ? ` Refused: ${r.errors[0]}` : "";
      this.$("#sh_lres").textContent = `${r.flashes} flashes at ${r.flashes_per_s} a second.${slow}${behind}${errs} Did you see every flash?`;
    } catch {
      this.$("#sh_lres").textContent = "";
    } finally {
      b.disabled = false;
    }
  }
  // Hardware check 3 of the music-shows plan: does one D0 packet dim a picture that is on show?
  async _btStatus() {
    const box = this.$("#st_bt_state");
    if (!box) return;
    let fixture = {};
    try {
      const settings = await this.app.ws({ type: "curtain_studio/shows/settings" }, { quiet: true });
      fixture = settings.fixtures?.[this.app.viewCurtain] || {};
    } catch {
      box.textContent = "Could not read the last result.";
      return;
    }
    const day = fixture.brightness_tested ? new Date(fixture.brightness_tested).toLocaleDateString() : "";
    if (fixture.brightness_packet === true) {
      box.textContent = `Passed on ${day}${fixture.brightness_flicker ? " (with a flicker)" : ""}. Shows dim pictures with single packets.`;
    } else if (fixture.brightness_packet === false) {
      box.textContent = `Failed on ${day}. Shows change brightness only with a new picture.`;
    } else {
      box.textContent = "Not tested yet.";
    }
  }
  _btReset() {
    this._btCurtain = null;
    this.$("#st_bt_ask")?.classList.add("hide");
  }
  async _btSend() {
    const b = this.$("#st_bt");
    b.disabled = true;
    try {
      const res = await this.app.ws({ type: "curtain_studio/brightness_test", curtain: this.app.viewCurtain });
      this._btCurtain = res.curtain;
      this.$("#st_bt_level").textContent = `from ${res.previous} % to ${res.level} %`;
      this.$("#st_bt_flicker").checked = false;
      this.$("#st_bt_ask").classList.remove("hide");
    } catch {
    } finally {
      b.disabled = false;
    }
  }
  async _btAnswer(works) {
    if (!this._btCurtain) return;
    try {
      await this.app.ws({
        type: "curtain_studio/brightness_test/answer",
        curtain: this._btCurtain,
        works,
        flicker: this.$("#st_bt_flicker").checked,
      });
      this.app.toast(works ? "Saved: shows will dim pictures with single packets" : "Saved: shows will change brightness only with new pictures");
    } catch {
    } finally {
      this._btReset();
      this._btStatus();
    }
  }
  /** `sync`: a player. The page opens at Sync with the music, for that player. */
  show({ sync } = {}) {
    this.app.stopPreview();
    this._syncFor = sync;
    this._goToSync();
    window.addEventListener("keydown", this._spaceTap);
    if (this._clkPlayer) this._startClickLoop();
    // What the auto shows are doing, while this tab is open.
    clearInterval(this._poll);
    this._poll = setInterval(() => (this.pane.isConnected ? this._pollStatus() : clearInterval(this._poll)), 5000);
    clearInterval(this._syncPoll);
    this._syncPoll = setInterval(() => (this.pane.isConnected ? this._pollSync() : clearInterval(this._syncPoll)), 2000);
    this._pollStatus();
    this._pollSync();
  }
  hide() {
    clearInterval(this._poll);
    this._poll = null;
    clearInterval(this._syncPoll);
    this._syncPoll = null;
    this._dropTaps("");
    window.removeEventListener("keydown", this._spaceTap);
    clearInterval(this._clkPoll);
    this._clkPoll = null;
    if (this._clkFrame) cancelAnimationFrame(this._clkFrame);
    this._clkFrame = null;
  }
  _table() {
    this.$("#st_res").innerHTML = this.results.length
      ? `<tr><th align=left>Profile</th><th align=left>Delta</th><th align=left>Avg s</th><th align=left>Min–max</th><th align=left>fps</th></tr>` +
        this.results.map((x) => `<tr><td>${esc(x.profile)}</td><td>${x.delta ? "yes" : "no"}</td><td>${x.avg_s}</td><td>${x.min_s}–${x.max_s}</td><td>${x.fps}</td></tr>`).join("")
      : "";
  }
  async _test() {
    const b = this.$("#st_run");
    b.disabled = true;
    b.lastChild.textContent = "Testing – watch the curtain…";
    try {
      // One link at a time: the curtain the preview follows, even when "All curtains" is picked.
      const res = await this.app.call(
        "speed_test",
        { curtain: this.app.viewCurtain, profile: this._tprof, frames: Number(this.$("#st_frames").value) || 8, delta: this.$("#st_delta").checked },
        true,
      );
      this.results.unshift(res.response);
      this._table();
    } catch {
    } finally {
      b.disabled = false;
      b.lastChild.textContent = "Run test";
    }
  }
}

// Music · what plays now and why, the default choreographies, and those made for single songs.
class MusicTab extends Tab {
  static id = "music";
  static label = "Music";
  static icon = "mdi:music-note-eighth";
  static dock = false;
  html() {
    return `<div class="filters">
        <button class="fchip on" data-page="playing">Playing</button>
        <button class="fchip" data-page="default">Default</button>
        <button class="fchip" data-page="custom">Custom</button>
        <button class="fchip" data-page="sync">Sync</button>
      </div>
      <div class="row hide" id="mu_on_row"><select id="mu_on" aria-label="Player of the song that plays now"></select></div>
      <section id="mu_playing">
        <div id="mu_now"></div>
        <div id="mu_heard"></div>
      </section>
      <section id="mu_sync" class="hide">
        <div class="row"><button class="act" id="mu_mark"><ha-icon icon="mdi:flag"></ha-icon>Something is off now</button>
          <span class="hint grow">Saves the current details under <i>What happened</i>, so you can look at them later.</span></div>
        <div id="mu_step"><p class="hint">Measuring…</p></div>
      </section>
      <section id="mu_default" class="hide">
        <p class="hint">These choreographies work with any song and don't use your AI plan's limit. On <b>Automatic</b>, each song always gets the same one, but the details change with every new play. The colours come from the album cover. Set how strong they are in <i>Settings → Auto shows → Colours</i>. Choreographies you switch off won't play.</p>
        <div id="mu_universal" class="pieces"></div>
        <div id="mu_jobs"></div>
        <details id="mu_others" style="margin:18px 0"><summary><b>Songs without their own choreography</b> <span id="mu_others_n"></span></summary>
          <p class="hint">Analysed songs play one of the choreographies above. Choose which one, or ask for one made only for that song. Once you ask, the song moves to <i>Custom</i>.</p>
          <div id="mu_other_songs"></div>
        </details>
        <details id="mu_scenes"><summary><b>Scenes</b></summary>
          <p class="hint">Scenes are a backup. They play on curtains connected by Bluetooth, and with new songs when no listener can draw one of the choreographies above. Pick a scene to preview it on the stage.</p>
          <div class="row"><label for="mu_bpm">Preview tempo</label><select id="mu_bpm">
            <option value="0">Free motion</option><option value="80">80 BPM</option>
            <option value="120" selected>120 BPM</option><option value="160">160 BPM</option>
          </select><button class="act" id="mu_live">Back to live</button></div>
          <div class="grid-cards">${OPENINGS.slice(1).map(([id, name]) =>
            `<button class="tile" data-style="${id}" aria-pressed="false"><canvas></canvas><div class="t">${name}</div></button>`).join("")}</div>
        </details>
      </section>
      <section id="mu_custom" class="hide">
        <div class="row"><button id="mu_refresh" class="act">Refresh</button><span class="hint" id="mu_state" role="status"></span></div>
        <div class="filters" id="mu_parts" role="group" aria-label="Songs">${PARTS.map(([id, name]) =>
          `<button class="fchip" data-part="${id}">${name}<span class="n"></span></button>`).join("")}</div>
        <div id="mu_ask">
          <details class="hint"><summary>How a song gets its choreography</summary>Ask for a choreography, then play the whole song. If you have set up a listener in <i>Settings</i>, songs from the Spotify app work too. If a song is already analysed, you don't need to play it: ask under <i>Default → Songs without their own choreography</i>. The worker on your computer designs the choreography in about 10 minutes. Each design uses part of your AI plan's limit. The worker designs only what you ask for, plus songs on your playlist if you turned that on under <i>Playlist → Playlist settings</i>. Choreographies play on curtains connected by wire. Other curtains show the song's scene.</details>
          <div class="row"><button class="act" id="mu_make"><ha-icon icon="mdi:creation"></ha-icon>Ask for the playing song</button></div>
          <p class="hint" id="mu_rec" role="status"></p>
        </div>
        <details id="mu_often" style="margin-bottom:14px"><summary><b>Playlist settings</b></summary>
        <p class="hint">This playlist collects songs you play often. Music Assistant adds them, so they also appear on it in your music service.</p>
        <div class="row"><select id="mu_player" aria-label="Music Assistant player"></select>
          <select id="mu_playlist" aria-label="Playlist"></select>
          <button class="act" id="mu_use">Use this playlist</button></div>
        <p id="mu_note" class="hint" role="status"></p>
        <div class="row"><label style="display:flex;gap:8px"><input type="checkbox" id="pl_add">Add songs that are played often</label></div>
        <div class="row"><span class="lbl">After</span><input type="number" id="pl_plays" min="2" max="20" aria-label="Number of plays">
          <span class="lbl">plays in the last</span><select id="pl_days" aria-label="Period"><option value="7">7 days</option><option value="30">30 days</option></select></div>
        <p class="hint">A play counts after half of the song or 4 minutes, whichever comes first, on speakers with auto shows. If you remove a song from the playlist, it won't be added again.</p>
        <div class="row"><label style="display:flex;gap:8px"><input type="checkbox" id="pl_choreo">Create choreographies for songs on this playlist</label></div>
        <div class="row"><span class="lbl">At most</span><input type="number" id="pl_perday" min="1" max="100" aria-label="Choreographies a day"><span class="lbl">a day</span></div>
        <p class="hint">The worker designs up to this many choreographies a day for songs on this playlist. The rest wait for another day. Each one uses part of your AI plan's limit. Choreographies you ask for yourself don't count towards this number. Curtain Studio requests a choreography only once for each song. To request it again, use the list above.</p>
        <div class="row"><label style="display:flex;gap:8px"><input type="checkbox" id="pl_skip">Skip songs that are ready</label></div>
        <p class="hint">A new song has to play once from start to end. While this is on, Curtain Studio skips every song that it has heard already, also when you play it from the Spotify app. It switches itself off when nothing new is left.</p>
        <p class="hint" id="pl_skipped" role="status"></p>
        <div class="row"><button class="act" id="pl_now"><ha-icon icon="mdi:playlist-plus"></ha-icon>Add the playing song</button></div>
        <div id="pl_state"></div>
        <details class="hint" id="pl_songs" style="margin-top:14px"><summary>Songs on this playlist</summary><div id="mu_tracks"></div>
          <button id="mu_more" class="act hide">More songs</button></details>
        </details>
        <div class="row hide" id="mu_by"><label class="lbl" for="mu_model">Designed by</label><select id="mu_model"></select></div>
        <div id="mu_own"></div>
        <details id="mu_saved" style="margin-top:18px"><summary><b>Saved shows and recent songs from Wokal</b></summary><div id="mu_rows"></div><div id="mu_cues"></div></details>
      </section>`;
  }
  mount() {
    this.page = "playing";
    this.$$("[data-style]").forEach((tile) => (tile.onclick = () => this.preview(tile.dataset.style)));
    this.$("#mu_scenes").ontoggle = () => this.sceneThumbs();
    this.$$("[data-page]").forEach((b) => {
      b.onclick = () => {
        this.page = b.dataset.page;
        this.$$("[data-page]").forEach((other) => other.classList.toggle("on", other === b));
        for (const id of ["playing", "default", "custom", "sync"]) this.$("#mu_" + id).classList.toggle("hide", id !== this.page);
        this.pickPlayer();
        this.hide();
        this.show();
      };
    });
    this.$("#mu_bpm").onchange = () => this.preview(this.style || "prism");
    this.$("#mu_live").onclick = () => this.hide();
    this.$("#mu_refresh").onclick = () => this.refresh().then(() => this.newSongs(true)).then(() => this.readList());
    this.$$("[data-part]").forEach((chip) => (chip.onclick = () => { this.part = chip.dataset.part; this.parts(); }));
    this.$("#mu_model").onchange = (ev) => { this.model = ev.target.value; this.parts(); };
    this.$("#mu_player").onchange = () => { this.playlists(); this.recording(); };
    this.$("#mu_playlist").onchange = () => this.tracks();
    this.$("#mu_use").onclick = () => this.tracks(0, true);
    this.$("#mu_more").onclick = () => this.tracks(this.nextPage);
    this.$("#mu_use").hidden = this.$("#mu_make").hidden = this.$("#pl_now").hidden = !this.app.isAdmin;
    const set = (id, key, value) => (this.$(id).onchange = (ev) => this.often({ [key]: value(ev.target) }));
    set("#pl_add", "add", (box) => box.checked);
    const within = (box) => Math.min(Number(box.max), Math.max(Number(box.min), Math.round(Number(box.value))));
    set("#pl_plays", "plays", within);
    set("#pl_days", "days", (box) => Number(box.value));
    set("#pl_choreo", "choreographies", (box) => box.checked);
    set("#pl_perday", "per_day", within);
    set("#pl_skip", "skip", (box) => box.checked);
    this.$("#pl_now").onclick = () => this.addPlaying();
    this.$("#mu_player").addEventListener("change", () => this.playing());
    this.$("#mu_on").onchange = (ev) => {
      this.$("#mu_player").value = ev.target.value;
      this.$("#mu_player").dispatchEvent(new Event("change"));
    };
    this.$("#mu_mark").onclick = async () => {
      const player = this.$("#mu_player").value;
      if (!player) return;
      await this.app.ws({ type: "curtain_studio/sync/mark", media_player: player });
      this.app.toast("Saved under What happened.");
      this.inStep();
    };
    this.$("#mu_make").onclick = () => this.ask({ media_player: this.$("#mu_player").value }, "Choreography for the playing song");
    this.app.on((event) => {
      if (event === "curtain" && this.app.current === this && this.style) this.preview(this.style);
    });
  }
  show() {
    this.shown = true;
    const loaded = this.refresh();
    if (this.page === "custom") loaded.then(() => this.newSongs()).then(() => this.readList());
    if (this.page === "playing" || this.page === "sync") this.follow();
  }
  /** The menu of players, on the pages that are about one of them. */
  pickPlayer() {
    this.$("#mu_on_row").classList.toggle("hide", this.$("#mu_on").options.length < 2 || !["playing", "sync"].includes(this.page));
  }
  hide() {
    this.shown = false;
    clearTimeout(this.timer);
    this.stopThumbs?.();
    this.listRequest = (this.listRequest || 0) + 1;
    this.serial = (this.serial || 0) + 1;
    this.style = null;
    this.highlight();
    this.app.stopPreview();
  }
  /** The pictures of the scenes, once somebody opens their list. */
  sceneThumbs() {
    if (this.thumbsAsked) return;
    this.thumbsAsked = true;
    this.$$("[data-style]").forEach((tile) => {
      this.app.ws({ type: "curtain_studio/preview_action", action: { type: "prelude", style: tile.dataset.style }, frames: 6 }, { quiet: true })
        .then((r) => { if (r?.frames?.length) thumb(tile.querySelector("canvas"), r.frames.at(-1)); })
        .catch(() => { tile.title = "Thumbnail unavailable"; });
    });
  }
  highlight() {
    this.$$("[data-style]").forEach((tile) => {
      const active = this.style === tile.dataset.style;
      tile.classList.toggle("on", active);
      tile.setAttribute("aria-pressed", String(active));
    });
  }
  preview(style) {
    this.style = style;
    this.highlight();
    const bpm = Number(this.$("#mu_bpm").value);
    const times = bpm ? Array.from({length: 64}, (_, i) => 60 * i / bpm) : [];
    const label = OPENINGS.find(([id]) => id === style)[1];
    this.app.previewAction({type:"prelude", style, times, strong: times.filter((_, i) => i % 4 === 0)}, {count: 96, label});
  }
  async playlists(selected = "") {
    const player = this.$("#mu_player").value;
    const select = this.$("#mu_playlist");
    const note = this.$("#mu_note");
    const request = ++this.listRequest;
    this.$("#mu_tracks").replaceChildren();
    this.$("#mu_more").classList.add("hide");
    this.$("#mu_use").disabled = true;
    select.replaceChildren(new Option("No playlist", ""));
    note.textContent = player ? "Reading playlists…" : "No Music Assistant player available.";
    if (!player) return;
    try {
      let offset = 0, fixed = "";
      do {
        const res = await this.app.ws({type:"curtain_studio/music/list", media_player:player, offset}, {quiet:true});
        if (request !== this.listRequest) return;
        for (const p of res.items) {
          if (p.editable) select.add(new Option(p.title, p.uri));
          else if (p.uri === selected) fixed = p.title;
        }
        offset = res.next;
      } while (offset != null);
      this.$("#mu_use").disabled = false;
      select.value = selected;
      if (selected && !select.value) {
        select.value = "";
        this.useButton();
        note.textContent = fixed
          ? `Music Assistant can't change the playlist “${fixed}”. Choose another one.`
          : "Your playlist is no longer in Music Assistant. Choose another one.";
        return;
      }
      this.tracks();
    } catch (e) {
      if (request === this.listRequest) note.textContent = e.message || "Could not read the Music Assistant library.";
    }
  }
  async tracks(offset = 0, remember = false) {
    const player = this.$("#mu_player").value, playlist = this.$("#mu_playlist").value;
    const note = this.$("#mu_note"), rows = this.$("#mu_tracks");
    const request = ++this.listRequest;
    if (!offset) rows.replaceChildren();
    this.useButton();
    this.$("#mu_more").classList.add("hide");
    note.textContent = "Choose a playlist. The list shows those Music Assistant can change.";
    if (!player || (!playlist && !remember)) return;
    note.textContent = "Loading…";
    try {
      const res = await this.app.ws({type:"curtain_studio/music/list", media_player:player, playlist, offset, remember}, {quiet:true});
      if (request !== this.listRequest) return;
      if (remember) {
        this.selected = {player, uri:playlist};
        this.useButton();
        this.often();
        this.listed = null;
        this.readList();
      }
      if (!playlist) { note.textContent = "No playlist in use, so no songs are added."; return; }
      const saved = this.selected?.player === player && this.selected?.uri === playlist;
      note.textContent = saved ? "In use." : "Not in use yet. Press “Use this playlist”.";
      for (const song of res.items) {
        const line = document.createElement("p");
        const match = this.shows.find(s => s.song?.uris?.some(u => song.uris.includes(u)));
        const status = match ? "Show · " + match.name : song.analysed ? "Analysis ready" : "Awaiting analysis";
        line.textContent = [song.artist, song.title].filter(Boolean).join(" – ") + " · " + status;
        rows.append(line);
      }
      this.nextPage = res.next;
      this.$("#mu_more").classList.toggle("hide", res.next == null);
      if (!rows.children.length && res.next == null) rows.textContent = "No songs yet.";
    } catch (e) {
      if (request === this.listRequest) note.textContent = e.message || "Could not read this playlist.";
    }
  }
  /** The button next to the playlists: it does something only when another one, or none, is chosen. */
  useButton() {
    const player = this.$("#mu_player").value, playlist = this.$("#mu_playlist").value, saved = this.selected?.uri || "";
    this.$("#mu_use").textContent = playlist ? "Use this playlist" : "Stop using a playlist";
    this.$("#mu_use").disabled = playlist === saved && (!playlist || player === this.selected.player);
  }
  /** Save what changed about songs that are played often, if anything, and show how it stands. */
  async often(changes = null) {
    let status = null;
    try {
      status = await this.app.ws({ type: "curtain_studio/plays" + (changes ? "/settings" : ""), ...changes }, { quiet: !changes });
    } catch {
      if (changes) return this.often();  // the page has shown why; put the controls back
    }
    if (changes) this.reload();  // whether the requests in the list wait depends on these settings
    const { settings, playlist } = status || {};
    const set = (id, value, on = true) => {
      const box = this.$(id);
      box[box.type === "checkbox" ? "checked" : "value"] = value ?? "";
      box.disabled = !this.app.isAdmin || !status || !on;
    };
    set("#pl_add", settings?.add, !!playlist);
    set("#pl_plays", settings?.plays);
    set("#pl_days", settings?.days);
    set("#pl_choreo", settings?.choreographies, !!playlist);
    set("#pl_perday", settings?.per_day);
    set("#pl_skip", settings?.skip);
    this.$("#pl_skipped").textContent = status?.skip_note || "";
    this.$("#pl_now").disabled = !playlist;
    const box = this.$("#pl_state");
    if (!status) {
      box.innerHTML = `<p class="hint">Could not read the counted plays. Try refreshing.</p>`;
      return;
    }
    const name = (s) => esc([s.artist, s.title].filter(Boolean).join(" – "));
    const row = (s, what) => `<div class="row" style="border-bottom:1px solid var(--divider-color);padding:8px 0;margin:0">
      <span style="flex:1;min-width:120px;overflow-wrap:anywhere">${name(s)}</span><span class="hint">${what}</span></div>`;
    const plays = (s) => (s.plays >= settings.plays ? "Will be added on the next play" : `${s.plays} of ${settings.plays} plays`);
    const { error, close, added } = status;
    const more = status.added_count - added.length;
    box.innerHTML = (error ? `<div class="errbar"><span style="overflow-wrap:anywhere">${error.song ? `<b>${esc(error.song)}</b><br>` : ""}${esc(error.message)} ${esc(error.action)}</span></div>` : "")
      + (settings.choreographies && playlist ? `<p class="hint">Playlist designs started today: ${status.started_today} of ${settings.per_day}</p>` : "")
      + (close.length ? `<h4 style="margin:14px 0 4px">Played often lately</h4>${close.map((s) => row(s, plays(s))).join("")}` : "")
      + (added.length ? `<h4 style="margin:14px 0 4px">Added</h4>${added.map((s) => row(s, new Date(s.at).toLocaleDateString())).join("")}${more ? `<p class="hint">and ${more} more</p>` : ""}` : "")
      + (settings.add && playlist && !close.length && !added.length ? `<p class="hint">No songs added yet.</p>` : "");
  }
  /** Songs that the owner has just put on the playlist. The button looks for them at once, opening the page at most once a minute. */
  async newSongs(now = false) {
    if (!this.app.isAdmin) return;
    const state = this.$("#mu_state"), serial = this.serial, updated = state.textContent;
    if (now) state.textContent = "Reading the playlist…";
    let found;
    try {
      found = await this.app.ws({ type: "curtain_studio/plays/check", now }, { quiet: true });
    } catch (e) {
      found = { error: e.message || "Unknown error." };
    }
    if (serial !== this.serial) return;
    const { asked, left, error } = found;
    if (asked) await this.reload();
    if (asked || error) this.often();
    const added = asked ? ` Added ${asked} new ${asked === 1 ? "song" : "songs"} from the playlist.` : "";
    const later = left ? ` Because of your daily limit, ${left} ${asked ? "more" : `new ${left === 1 ? "song" : "songs"}`} will follow on another day.` : "";
    state.textContent = error ? `Couldn't read the playlist: ${error}` : added || later ? `${updated}.${added}${later}` : updated;
  }
  async addPlaying() {
    const btn = this.$("#pl_now"), player = this.$("#mu_player").value;
    if (!player) return this.app.toast("Pick a media player first.", true);
    btn.disabled = true;  // Music Assistant may take a while
    try {
      this.app.toast((await this.app.ws({ type: "curtain_studio/plays/add", media_player: player })).line);
      if (this.selected?.uri === this.$("#mu_playlist").value) this.tracks();
    } catch { /* the page has shown why */ }
    this.often();
  }
  async refresh() {
    this.often();
    this.listRequest = (this.listRequest || 0) + 1;
    const serial = this.serial = (this.serial || 0) + 1;
    const state = this.$("#mu_state");
    state.textContent = "Loading songs…";
    this.$("#mu_cues").replaceChildren();
    const results = await Promise.allSettled(["shows", "worker/status", "backdrop/status", "shows/settings", "choreographies"].map((path) =>
      this.app.ws({type:"curtain_studio/" + path}, {quiet:true})));
    if (serial !== this.serial) return;
    const [library, worker, wokal, settings, own] = results.map((r) => r.value);
    const failed = results.filter((r) => r.status === "rejected").length;
    state.textContent = failed ? "Some sources are unavailable. Try refreshing." : "Updated " + new Date().toLocaleTimeString();
    const text = (s) => [s?.artist, s?.title].filter(Boolean).join(" – ");
    const row = (name, status, i) => `<div class="row" style="border-bottom:1px solid var(--divider-color);padding:10px 0">
      <span style="flex:1;min-width:120px;overflow-wrap:anywhere">${esc(name)}</span><span class="hint">${esc(status)}</span>
      ${i == null ? "" : `<button class="act" data-show="${i}">Scenes</button>${delShow(i)}`}</div>`;
    const empty = (obj) => `<p class="hint">${obj ? "No songs yet." : "Unavailable"}</p>`;
    const shows = this.shows = library?.shows || [];
    const player = this.$("#mu_player");
    const players = settings?.available?.players || [];
    const chosen = player.value;
    player.replaceChildren(...players.map(p => new Option(p.name, p.entity_id)));
    this.selected = settings?.music_list;
    if (players.some(p => p.entity_id === chosen)) player.value = chosen;
    else if (this.selected?.player) player.value = this.selected.player;
    else player.value = (players.find(p => this.app.hass.states[p.entity_id]?.state === "playing") || players[0])?.entity_id || "";
    this.$("#mu_on").replaceChildren(...players.map(p => new Option(p.name, p.entity_id)));
    this.pickPlayer();
    this.listed = true;
    this.playlists(this.selected?.uri || "");
    const recent = wokal?.recent || (wokal?.session ? [wokal.session] : []);
    const jobs = (worker?.jobs || []).map((j) => row(j.song, j.state === "leased" ? "Analysing" : "Queued"));
    const delShow = (i) => (this.app.isAdmin ? `<button class="sec" data-del="${i}">Delete</button>` : "");
    this.$("#mu_rows").innerHTML =
      `<h3>Saved shows</h3>${shows.map((s, i) => row(text(s.song) || s.name, s.name, i)).join("") || empty(library)}
      <h3>Wokal · recent songs</h3>${recent.map((s) => row(text(s), s.duration ? fmtTime(s.duration) : "")).join("") || empty(wokal)}`;
    this.$("#mu_jobs").innerHTML = jobs.length ? `<h3>Recorded, waiting for the analysis</h3>${jobs.join("")}` : "";
    this.choreographies(own);
    this.worker = worker;
    this.recording();
    this.$$("[data-show]").forEach((btn) => {
      btn.onclick = () => this.scenes(shows[Number(btn.dataset.show)]);
    });
    this.$$("[data-del]").forEach((btn) => {
      btn.onclick = () => this.deleteShow(shows[Number(btn.dataset.del)]);
    });
  }
  /** The choreographies again, after a change of one: the rest of the page stays as it is. */
  async reload() {
    const serial = this.serial;
    try {
      const own = await this.app.ws({ type: "curtain_studio/choreographies" }, { quiet: true });
      if (serial === this.serial) this.choreographies(own);
    } catch (e) {
      this.$("#mu_state").textContent = e.message || "The choreographies are unavailable. Try refreshing.";
    }
  }
  choreographies(own) {
    this.universal = own?.universal || [];
    if (own) this.showUniversal();
    else this.$("#mu_universal").innerHTML = `<p class="hint">Unavailable</p>`;
    this.playing();
    this.own(own);
  }
  /** The page Playing asks every second while it is open. */
  async follow() {
    clearTimeout(this.timer);
    await (this.page === "sync" ? this.inStep() : this.playing());
    if (this.shown && ["playing", "sync"].includes(this.page)) this.timer = setTimeout(() => this.follow(), 1000);
  }
  /** Whether the lights are in step with the sound, and everything that can put them out of it (sync.js). */
  async inStep() {
    const player = this.$("#mu_player").value, box = this.$("#mu_step");
    if (!player) {
      if (this.listed) box.innerHTML = `<p class="hint">No Music Assistant player available.</p>`;
      return;
    }
    this.$("#mu_on").value = player;
    let report;
    try {
      report = await this.app.ws({ type: "curtain_studio/sync/report", media_player: player }, { quiet: true });
    } catch (err) {
      this.lost = (this.lost || 0) + 1;
      if (this.lost === 3) this.app.toast(`The page Sync gets no answer: ${err.message || err}`);
      return;
    }
    this.lost = 0;
    if (!this.shown || this.page !== "sync" || player !== this.$("#mu_player").value) return;
    const settings = () => this.app.openTab("settings", { sync: this.$("#mu_player").value });
    syncPage(box, report, { tap: settings, listener: settings });
  }
  /** The song that plays on the chosen player: the card with the choices, what is heard, and the diary. */
  async playing() {
    if (!this.listed) return; // the players are not read yet
    const player = this.$("#mu_player").value, box = this.$("#mu_now"), facts = this.$("#mu_heard");
    this.$("#mu_on").value = player;
    const request = this.cardRequest = (this.cardRequest || 0) + 1;
    let told = { playing: null };
    if (player) {
      try {
        told = await this.app.ws({ type: "curtain_studio/playing", media_player: player, ...(this.analysis ? { known: this.analysis.key } : {}) }, { quiet: true });
      } catch (e) {
        if (request !== this.cardRequest) return;
        this.seen = null;
        box.innerHTML = `<p class="hint">${esc(e.message || "Unavailable")}</p>`;
        return facts.replaceChildren();
      }
    }
    if (request !== this.cardRequest) return;
    const now = this.now = told.playing;
    if (told.analysis) this.analysis = { key: now.key, ...told.analysis };
    else if (now?.key !== this.analysis?.key) this.analysis = null;
    const seen = JSON.stringify([player, now, this.universal]);
    if (seen !== this.seen) {
      this.seen = seen;
      const focus = box.contains(this.app.shadowRoot.activeElement) && this.app.shadowRoot.activeElement.dataset.pick;
      playingCard(box, now, this.universal || [], {
        sync: () => this.app.openTab("settings", { sync: player }),
        player: this.$("#mu_player").selectedOptions[0]?.textContent,
        choose: this.app.isAdmin ? (pick) => this.pick({ media_player: player }, pick) : null,
        preview: (song) => this.previewSong(song),
      });
      if (typeof focus === "string") box.querySelector(`[data-pick="${focus}"]`)?.focus();
    }
    heardFacts(facts, told, this.analysis);
  }
  async pick(which, pick) {
    try {
      const res = await this.app.ws({ type: "curtain_studio/choreographies/pick", ...which, pick });
      this.app.toast(`${choiceName(pick, this.universal)}${res.why ? " · can't play now" : ""}`);
    } catch {
      // The page has shown why. Below, the menus go back to what still holds.
    }
    this.reload();
  }
  showUniversal() {
    if (this.page !== "default") return; // their pictures move, so they are drawn only where they are seen
    this.stopThumbs?.();
    this.stopThumbs = defaultCards(this.app, this.$("#mu_universal"), this.universal, {
      flip: this.app.isAdmin ? (one, on) => this.change("universal/switch", { universal_id: one.id, on }) : null,
      preview: (one) => previewSong(this.app, {
        song_key: one.preview.song_key, name: songName(one.preview), versions: [{ id: one.id, name: one.name }], position: this.positionOf(one.preview.song_key),
      }),
    });
  }
  /** Where a song is on the chosen player, if it plays there now, else its start. */
  positionOf(key) {
    return (this.now?.key === key && playerPosition(this.app.hass.states[this.$("#mu_player").value])) || 0;
  }
  previewSong(song) {
    previewSong(this.app, { song_key: song.key, name: songName(song), versions: previews(song, this.universal), position: this.positionOf(song.key) });
  }
  async deleteSong(song, name) {
    const yes = await dialog(this.app.shadowRoot, {
      heading: `Delete the choreography of ${name}?`,
      body: `You can't undo this. ${song.versions?.length > 1 ? "The song will play with the latest of its other choreographies." : "The song will play as if you had never asked for a choreography."} Making a new one uses part of your AI plan's limit.`,
      ok: "Delete", danger: true,
    });
    if (yes && (await this.change("delete", { song_key: song.key }))) this.app.toast("Choreography deleted");
  }
  async deleteShow(show) {
    const yes = await dialog(this.app.shadowRoot, { heading: `Delete the show “${show.name}”?`, body: "You can't undo this.", ok: "Delete", danger: true });
    if (!yes) return;
    try {
      await this.app.ws({ type: "curtain_studio/shows/delete", show_id: show.id });
    } catch {
      return;  // the page has shown why
    }
    this.app.toast("Show deleted");
    this.refresh();
  }
  /** What the recording of the chosen player's songs does: a requested song needs one. */
  recording() {
    const player = this.$("#mu_player").value, st = this.worker;
    const now = st?.captures?.[player];
    this.$("#mu_rec").textContent = !st || !player ? "" : st.recording_note
      || (now ? (now.song ? now.song + ": " : "") + now.line + (now.details?.length ? " " + now.details[0] : "")
        : "Songs on this player are not recorded, because auto shows are off for it. Turn them on in Settings.");
  }
  /** Custom has the songs with their own choreography or a request for one. All the others are listed under Default. */
  own(list) {
    this.songs = list;
    const rest = (list?.songs || []).filter((song) => !song.made && !song.request), others = this.$("#mu_other_songs");
    if (rest.length) others.replaceChildren(...rest.map((song) => this.songRow(song, list.universal, false)));
    else others.innerHTML = `<p class="hint">${list ? "No songs yet." : "Unavailable"}</p>`;
    this.$("#mu_others_n").textContent = rest.length ? `(${rest.length})` : "";
    this.parts();
  }
  /** The page Custom shows one part of its songs at a time: what is being made, what is ready, what failed, or the playlist. */
  parts() {
    const list = this.songs, parts = customParts(list?.songs || [], this.listed), box = this.$("#mu_own");
    const count = { doing: parts.doing.reduce((n, [, songs]) => n + songs.length, 0), done: parts.done.length, failed: parts.failed.length, list: parts.list?.length };
    this.part ||= list ? (count.doing ? "doing" : "done") : undefined;
    this.$$("[data-part]").forEach((chip) => {
      chip.classList.toggle("on", chip.dataset.part === this.part);
      chip.setAttribute("aria-pressed", String(chip.dataset.part === this.part));
      chip.querySelector(".n").textContent = list && count[chip.dataset.part] != null ? count[chip.dataset.part] : "";
    });
    this.$("#mu_ask").classList.toggle("hide", this.part !== "doing");
    this.$("#mu_often").classList.toggle("hide", this.part !== "list");
    this.$("#mu_saved").classList.toggle("hide", this.part !== "done");
    const by = this.$("#mu_by"), names = list && ["done", "list"].includes(this.part) ? models(parts[this.part] || []) : [];
    if (!names.some(([name]) => name === this.model)) this.model = "";
    by.classList.toggle("hide", names.length < 2);
    this.$("#mu_model").replaceChildren(new Option("Any model", ""), ...names.map(([name, n]) => new Option(`${name} (${n})`, name)));
    this.$("#mu_model").value = this.model;
    const hint = (words) => Object.assign(document.createElement("p"), { className: "hint", textContent: words });
    const rows = (songs) => songs.filter((song) => !this.model || modelsOf(song).includes(this.model)).map((song) => this.songRow(song, list.universal, true));
    if (!list) return box.replaceChildren(hint("Unavailable"));
    if (this.part === "doing" && count.doing) {
      return box.replaceChildren(...parts.doing.flatMap(([name, songs]) => [Object.assign(document.createElement("h3"), { textContent: `${name} (${songs.length})` }), ...rows(songs)]));
    }
    const none = {
      doing: "Nothing is being made right now.", done: "No choreographies yet.", failed: "Every request is done or in progress.",
      list: this.listed?.error ? `Couldn't read the playlist: ${this.listed.error}` : this.listed ? (parts.list ? "This playlist has no songs yet." : "No playlist selected. Choose one in Playlist settings.") : "Reading the playlist…",
    };
    const songs = this.part === "doing" ? [] : parts[this.part] || [];
    box.replaceChildren(...(songs.length ? rows(songs) : [hint(none[this.part])]));
  }
  /** The songs on the playlist, for the part of the same name. */
  async readList() {
    const request = this.listAsked = (this.listAsked || 0) + 1;
    let listed;
    try {
      listed = await this.app.ws({ type: "curtain_studio/plays/songs" }, { quiet: true });
    } catch (e) {
      listed = { songs: null, error: e.message || "Unknown error." };
    }
    if (request !== this.listAsked) return;
    this.listed = listed;
    if (this.songs) this.parts();
  }
  /** One song with what the owner can do with it. `custom`: it is on the list of songs with their own choreography. */
  songRow(song, universal, custom) {
    const name = songName(song);
    const busy = ["waiting", "working"].includes(song.request?.state);
    const line = document.createElement("div");
    line.className = "row songrow";
    if (song.key === null) { // on the playlist, and nobody has asked for it yet
      line.innerHTML = `<div class="songname">${esc(name)}<div class="hint">Not requested yet.</div></div>`;
      return line;
    }
    const other = song.plays === "scene" ? "the scene" : `the default choreography “${choiceName(song.plays, universal)}”`;
    const plays = song.plays === "own" ? "" : `${busy ? "Until then, it" : "It"} plays with ${other}.`;
    // Under Default, "Analysed, without a choreography of its own" is what the whole list is about.
    const status = [custom || !song.analysed ? song.line : "", plays].filter(Boolean).join(" ");
    const more = (song.versions?.length || 1) - 1;
    const by = (song.made?.designer ? ` · ${modelName(song.made.designer)}` : "") + (more ? ` · ${more} more to choose from` : "");
    line.innerHTML = `<div class="songname">${esc(name)}<div class="hint">${esc(status + by)}</div>${
      song.made?.idea || song.made?.designer ? `<details class="hint"><summary>The designer's idea</summary><div style="white-space:pre-wrap">${esc(song.made.idea || "")}</div>${designedBy(song.made)}</details>` : ""}</div>`;
    const buttons = document.createElement("div");
    buttons.className = "songacts";
    const button = (label, act, cls = "sec") => {
      const btn = document.createElement("button");
      btn.className = cls;
      btn.textContent = label;
      btn.onclick = act;
      buttons.append(btn);
    };
    if (previews(song, universal).length) button("Preview", () => this.previewSong(song), "act");
    if (this.app.isAdmin) {
      buttons.append(choiceMenu(song, universal, name, (pick) => this.pick({ song_key: song.key }, pick)));
      if (song.made) button(song.on ? "Switch off" : "Switch on", () => this.change("switch", { song_key: song.key, on: !song.on }));
      if (song.request?.state === "waiting") button("Cancel request", () => this.change("cancel", { song_key: song.key }));
      if (song.request?.state === "waiting" && song.request.by === "playlist") button("Ask for it yourself", () => this.ask({ song_key: song.key }, name));
      if (!busy) button(song.made ? "Make again" : song.request ? "Try again" : "Ask for choreography", () => this.ask({ song_key: song.key }, name));
      if (song.made) button("Delete", () => this.deleteSong(song, name));
    }
    line.append(buttons);
    return line;
  }
  /** Ask for a choreography. It costs part of the owner's AI limit, so a dialog comes first. */
  async ask(which, name) {
    if (which.media_player === "") return this.app.toast("Pick a media player first.", true);
    const wish = await dialog(this.app.shadowRoot, {
      heading: name,
      body: "The worker designs one version, using part of your AI plan's limit. If the song already has a choreography, it stays too: once the new one arrives, that one plays, and you can switch between them.",
      fields: [{ key: "note", label: "Your wish (optional), for example: calmer, more blue", value: "", maxlength: 300 }],
      ok: "Ask for choreography",
    });
    if (wish) await this.change("request", { ...which, note: wish.note });
  }
  async change(what, fields) {
    try {
      const res = await this.app.ws({ type: "curtain_studio/choreographies/" + what, ...fields });
      if (res.line) this.app.toast(res.line);
    } catch {
      this.reload();  // the page has shown why; a switch goes back
      return false;
    }
    this.reload();
    return true;
  }
  async scenes(info) {
    const serial = ++this.serial;
    const box = this.$("#mu_cues");
    box.textContent = "Loading scenes…";
    this.app.stopPreview();
    try {
      const show = await this.app.ws({type:"curtain_studio/shows/get", show_id:info.id}, {quiet:true});
      if (serial !== this.serial) return;
      box.innerHTML = `<h3>${esc(info.name)} · scene previews</h3><p class="hint">Select a cue to preview its look on the stage. Brightness and other lights are omitted.</p>`;
      const lanes = show.lanes.filter((lane) => lane.kind === "curtain");
      if (!lanes.length) box.textContent = "This show has no curtain cues.";
      for (const lane of lanes) {
        const heading = document.createElement("h4");
        heading.textContent = lane.name;
        const buttons = document.createElement("div");
        buttons.className = "filters";
        for (const {t, look} of lane.cues) {
          const btn = document.createElement("button");
          btn.className = "fchip";
          btn.textContent = fmtTime(t) + " · " + (look.style || look.effect || look.type);
          btn.onclick = () => {
            const action = look.type === "color" ? {type:"text", text:".", color:look.color, background:look.color} : look;
            this.app.previewAction(action, {label: btn.textContent});
          };
          buttons.append(btn);
        }
        box.append(heading, buttons);
      }
      box.scrollIntoView({block:"nearest"});
    } catch {
      if (serial === this.serial) box.textContent = "Could not load this show. Refresh the list and try again.";
    }
  }
}

export const MANAGE_TABS = [MusicTab, RoomTab, LibraryTab, ScheduleTab, SettingsTab];
