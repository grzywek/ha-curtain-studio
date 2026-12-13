// Curtain Studio – a curtain's visible area and mirror, and one playlist step's size, position and mirror (docs/adr/009).
// The placing rule lives on the server (view.py): previews here come from curtain_studio/preview_action.
const V = new URL(import.meta.url).search;
const ui = await import(new URL(`./ui.js${V}`, import.meta.url).href);
const { LedGrid, W, H, esc, segHtml, wireControls, gridView, audienceFrame, animate, debounce } = ui;

export const WHOLE = { x: 0, y: 0, width: W, height: H, mirror: false, flip_vertical: false, size: "fit" };
const MIN_SIDE = 3;

function modal(root, html) {
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal wide" role="dialog">${html}</div>`;
  root.appendChild(bg);
  return bg;
}

const clampInt = (v, lo, hi, dflt) => {
  const n = Math.round(Number(v));
  return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : dflt;
};

/** The area kept on the curtain and at least MIN_SIDE on each side. */
function fitArea(v) {
  const width = clampInt(v.width, MIN_SIDE, W, W);
  const height = clampInt(v.height, MIN_SIDE, H, H);
  return { ...v, width, height, x: clampInt(v.x, 0, W - width, 0), y: clampInt(v.y, 0, H - height, 0) };
}

export function areaText(v) {
  if (!v || (v.width === W && v.height === H)) return "the whole curtain";
  return `${v.width}×${v.height} from column ${v.x + 1}, row ${v.y + 1}`;
}

/** Settings → the curtain's visible area, mirror and how pictures fit. Saves through curtain_studio/curtain_view/save. */
export async function editView(app) {
  const address = app.viewCurtain;
  const saved = { ...WHOLE, ...(app.snapshot?.view || {}) };
  let v = { ...saved };
  const bg = modal(
    app.shadowRoot,
    `<h2>Visible area · ${esc(app.curtainName(address))}</h2>
    <div class="hint" style="font-size:14px">Drag across the grid to mark the part of the curtain people can see, as they see it.
      Pictures are placed in this part, and the rest of the curtain stays dark.</div>
    <div class="vedit">
      <canvas class="grid" id="ve_grid"></canvas>
      <div>
        <div class="row"><span class="lbl">Left</span><input type="number" id="ve_x" min="1" max="${W}">
          <span class="lbl">Top</span><input type="number" id="ve_y" min="1" max="${H}"></div>
        <div class="row"><span class="lbl">Width</span><input type="number" id="ve_w" min="${MIN_SIDE}" max="${W}">
          <span class="lbl">Height</span><input type="number" id="ve_h" min="${MIN_SIDE}" max="${H}"></div>
        <div class="row"><button class="sec" id="ve_whole"><ha-icon icon="mdi:fullscreen"></ha-icon>Whole curtain</button></div>
        <div class="row"><label><input type="checkbox" id="ve_mirror"> Mirror left and right</label></div>
        <div class="hint">Use this when people see the curtain from behind, for example through a window. Pictures and text then read correctly from outside.</div>
        <div class="row"><label><input type="checkbox" id="ve_flip"> Upside down</label></div>
        <div style="margin-top:12px"><div class="lbl" style="margin-bottom:4px">Pictures in the area</div>
          <select id="ve_size" style="width:100%"><option value="fit">Shrink to fit the area</option><option value="original">Keep one LED per pixel, cut off the edges</option></select></div>
      </div>
    </div>
    <div class="hint" style="margin-top:10px">Text is sized to fit the area. You can set the size, position and mirroring of each playlist step.
      The curtain's own movements (Loop left, Slide down…) move the whole 20×20 picture, so a moving picture also passes through the hidden part.</div>
    <div class="btns"><button class="sec" data-r="0">Cancel</button><button class="act" data-r="1">Save</button></div>`,
  );
  const $ = (id) => bg.querySelector(`#${id}`);
  // The picture on the curtain now, as the audience sees it with the saved view.
  const picture = app.snapshot?.frame ? audienceFrame(app.snapshot.frame, saved) : null;
  let anchor = null;
  const grid = new LedGrid($("ve_grid"), {
    editable: true,
    onPaint: (x, y, start) => {
      if (start || !anchor) anchor = [x, y];
      v = { ...v, x: Math.min(anchor[0], x), y: Math.min(anchor[1], y), width: Math.abs(x - anchor[0]) + 1, height: Math.abs(y - anchor[1]) + 1 };
      show(false);
    },
    onStrokeEnd: () => {
      anchor = null;
      v = fitArea(v);
      show();
    },
  });
  const show = (fit = true) => {
    if (fit) v = fitArea(v);
    $("ve_x").value = v.x + 1;
    $("ve_y").value = v.y + 1;
    $("ve_w").value = v.width;
    $("ve_h").value = v.height;
    $("ve_mirror").checked = v.mirror;
    $("ve_flip").checked = v.flip_vertical;
    $("ve_size").value = v.size;
    grid.view = gridView({ ...v, width: Math.max(1, v.width), height: Math.max(1, v.height) }, { area: true });
    grid.set(picture);
  };
  // The field typed last wins: a new left or top edge shrinks the area to fit, a new size moves the area. Before this,
  // typing Left 4 while the width was still 20 snapped Left back to 1.
  const fromInputs = (ev) => {
    const x = Number($("ve_x").value) - 1;
    const y = Number($("ve_y").value) - 1;
    let width = Number($("ve_w").value);
    let height = Number($("ve_h").value);
    if (ev?.target?.id === "ve_x") width = Math.min(width, W - clampInt(x, 0, W - MIN_SIDE, 0));
    if (ev?.target?.id === "ve_y") height = Math.min(height, H - clampInt(y, 0, H - MIN_SIDE, 0));
    v = { ...v, x, y, width, height };
    show();
  };
  for (const id of ["ve_x", "ve_y", "ve_w", "ve_h"]) $(id).addEventListener("change", fromInputs);
  $("ve_whole").addEventListener("click", () => {
    v = { ...v, x: 0, y: 0, width: W, height: H };
    show();
  });
  $("ve_mirror").addEventListener("change", (ev) => (v.mirror = ev.target.checked));
  $("ve_flip").addEventListener("change", (ev) => (v.flip_vertical = ev.target.checked));
  $("ve_size").addEventListener("change", (ev) => (v.size = ev.target.value));
  show();
  return new Promise((resolve) => {
    const close = (result) => {
      bg.remove();
      resolve(result);
    };
    bg.addEventListener("keydown", (ev) => ev.key === "Escape" && close(null));
    bg.addEventListener("click", async (ev) => {
      if (ev.target === bg) return close(null);
      const r = ev.target.closest("[data-r]");
      if (!r) return;
      if (r.dataset.r === "0") return close(null);
      try {
        const res = await app.ws({ type: "curtain_studio/curtain_view/save", curtain: address, view: fitArea(v) });
        app.toast(`${app.curtainName(address)}: visible area saved`);
        close(res.view);
      } catch {
        // app.ws showed the reason; the dialog stays open to fix it.
      }
    });
    bg.querySelector("[data-r='1']").focus();
  });
}

/** A step's placement in words, for the playlist list; "" when it follows the curtain. */
export function placeText(place) {
  if (!place) return "";
  const parts = [];
  if (place.size === "fit") parts.push("fits the area");
  else if (place.size === "original") parts.push("one LED per pixel");
  else if (place.size) parts.push(`${place.size}×${place.size}`);
  if (place.x != null || place.y != null) parts.push(`at column ${(place.x ?? 0) + 1}, row ${(place.y ?? 0) + 1}`);
  if (place.mirror === true) parts.push("mirrored");
  if (place.mirror === false) parts.push("not mirrored");
  return parts.join(", ");
}

/**
 * One playlist step's size, position and mirror on the curtain the stage follows.
 * Resolves to the new placement (null: all as the curtain), or undefined when cancelled.
 */
export function editPlace(app, { item, place }) {
  const view = { ...WHOLE, ...(app.snapshot?.view || {}) };
  const p = place || {};
  const st = {
    size: p.size == null ? "curtain" : typeof p.size === "number" ? "custom" : p.size,
    side: typeof p.size === "number" ? p.size : Math.min(view.width, view.height),
    pos: p.x == null && p.y == null ? "centre" : "custom",
    x: p.x ?? view.x,
    y: p.y ?? view.y,
    mirror: p.mirror == null ? "curtain" : p.mirror ? "on" : "off",
  };
  const curtainSize = view.size === "original" ? "one LED per pixel" : "shrink to fit";
  const bg = modal(
    app.shadowRoot,
    `<h2>Size and position · ${esc(item?.name || "step")}</h2>
    <div class="hint" style="font-size:14px">On ${esc(app.curtainName(app.viewCurtain))}: visible area ${esc(areaText(view))}${view.mirror ? ", mirrored" : ""}.
      Options set to <i>Curtain</i> use the curtain's settings.</div>
    <div class="vedit">
      <div><canvas class="grid" id="pe_grid"></canvas><div class="hint" id="pe_note"></div></div>
      <div>
        <div class="lbl" style="margin:4px 0">Size</div>
        ${segHtml("pe_size", [["curtain", `Curtain (${curtainSize})`], ["fit", "Fit the area"], ["original", "One LED per pixel"], ["custom", "Custom"]], st.size)}
        <div class="row" id="pe_siderow"><input type="range" id="pe_side" min="${MIN_SIDE}" max="${W}" style="flex:1"><output id="pe_sideval"></output></div>
        <div class="lbl" style="margin:12px 0 4px">Position of the top-left corner</div>
        ${segHtml("pe_pos", [["centre", "Centred in the area"], ["custom", "Custom"]], st.pos)}
        <div class="row" id="pe_posrow"><span class="lbl">Column</span><input type="number" id="pe_x" min="${2 - W}" max="${W}">
          <span class="lbl">Row</span><input type="number" id="pe_y" min="${2 - H}" max="${H}"></div>
        <div class="lbl" style="margin:12px 0 4px">Mirror</div>
        ${segHtml("pe_mirror", [["curtain", `Curtain (${view.mirror ? "mirrored" : "not mirrored"})`], ["on", "Mirrored"], ["off", "Not mirrored"]], st.mirror)}
      </div>
    </div>
    <div class="btns"><button class="sec" data-r="0">Cancel</button><button class="act" data-r="1">Done</button></div>`,
  );
  const $ = (id) => bg.querySelector(`#${id}`);
  const grid = new LedGrid($("pe_grid"));
  grid.view = gridView(view, { room: !!app.prefs.room });
  let stopAnim = null;
  let serial = 0;
  const current = () => {
    const out = {};
    if (st.size === "custom") out.size = st.side;
    else if (st.size !== "curtain") out.size = st.size;
    if (st.pos === "custom") {
      out.x = st.x;
      out.y = st.y;
    }
    if (st.mirror !== "curtain") out.mirror = st.mirror === "on";
    return Object.keys(out).length ? out : null;
  };
  const preview = debounce(async () => {
    const mine = ++serial;
    if (!item) return;
    try {
      const res = await app.ws(
        { type: "curtain_studio/preview_action", action: { type: "item", id: item.id }, curtain: app.viewCurtain, place: current(), frames: 60 },
        { quiet: true },
      );
      if (mine !== serial) return;
      stopAnim?.();
      $("pe_note").textContent = res.native ? "The curtain draws built-in scenes and music modes itself, across the whole curtain." : "";
      stopAnim = res.native ? null : animate(grid, res.frames, res.durations, res.streamed ? 300 : 0);
    } catch (e) {
      if (mine === serial) $("pe_note").textContent = e.message || "Preview failed";
    }
  }, 200);
  const show = () => {
    $("pe_siderow").classList.toggle("hide", st.size !== "custom");
    $("pe_side").value = st.side;
    $("pe_sideval").textContent = `${st.side}×${st.side}`;
    $("pe_posrow").classList.toggle("hide", st.pos !== "custom");
    $("pe_x").value = st.x + 1;
    $("pe_y").value = st.y + 1;
    preview();
  };
  wireControls(bg, (name, value) => {
    if (name === "pe_size") st.size = value;
    if (name === "pe_pos") st.pos = value;
    if (name === "pe_mirror") st.mirror = value;
    show();
  });
  $("pe_side").addEventListener("input", (ev) => {
    st.side = Number(ev.target.value);
    show();
  });
  for (const [id, key, n] of [["pe_x", "x", W], ["pe_y", "y", H]])
    $(id).addEventListener("change", (ev) => {
      st[key] = clampInt(Number(ev.target.value) - 1, 1 - n, n - 1, 0);
      show();
    });
  show();
  return new Promise((resolve) => {
    const close = (result) => {
      stopAnim?.();
      serial++;
      bg.remove();
      resolve(result);
    };
    bg.addEventListener("keydown", (ev) => ev.key === "Escape" && close(undefined));
    bg.addEventListener("click", (ev) => {
      if (ev.target === bg) return close(undefined);
      const r = ev.target.closest("[data-r]");
      if (r) close(r.dataset.r === "1" ? current() : undefined);
    });
    bg.querySelector("[data-r='1']").focus();
  });
}
