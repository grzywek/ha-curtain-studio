// Curtain Studio – the page Sync (docs/adr/030): whether the lights are in step with the sound, what to look at first, what each part of the show
// follows, how well its devices are reached, and what has happened. sync_watch.py measures all of it; tabs_manage.js puts it on the page Music.
const V = new URL(import.meta.url).search;
const { esc } = await import(new URL(`./ui.js${V}`, import.meta.url).href);

const LEVELS = {
  ok: ["mdi:check-circle", "Fine"], warn: ["mdi:alert", "Take a look"], bad: ["mdi:alert-circle", "Problem"], none: ["mdi:help-circle-outline", "Not known"],
};
const HAPPENED = {
  show: "mdi:play-circle-outline", delay: "mdi:tune-variant", found: "mdi:ear-hearing", pause: "mdi:pause", resume: "mdi:play", jump: "mdi:debug-step-over",
  late: "mdi:timer-sand", error: "mdi:alert-circle-outline", left: "mdi:exit-run", listener: "mdi:ear-hearing", step: "mdi:metronome", marked: "mdi:flag",
};
const DOES = { tap: "Set the delay", listener: "Open its settings" };
const RANGE_MS = 200;  // the chart shows this much early and late; more is drawn at its edge

const mark = (level) => {
  const [icon, name] = LEVELS[level || "none"];
  return `<span class="lamp ${level || "none"}" role="img" aria-label="${name}" title="${name}"><ha-icon icon="${icon}"></ha-icon></span>`;
};
const ms = (value) => (value == null ? "–" : value < 10 && value % 1 ? `${value.toFixed(1)} ms` : `${Math.round(value)} ms`);
const ago = (steps, seconds) => {
  const s = steps * seconds;
  return s < 60 ? "now" : `${Math.round(s / 60)} min ago`;
};

/** How late the lights were over the last half hour: a dot for every 30 s, above the middle line when they were late. */
function stepChart(chart) {
  if (!chart.some((v) => v != null)) return "";
  const w = 600, h = 96, x = (i) => ((i + 0.5) * w) / chart.length, y = (v) => h / 2 - (Math.max(-RANGE_MS, Math.min(RANGE_MS, v)) / RANGE_MS) * (h / 2 - 6);
  const lines = [];
  let line = [];
  chart.forEach((v, i) => {
    if (v == null) {
      if (line.length > 1) lines.push(line);
      line = [];
    } else line.push(`${x(i).toFixed(1)},${y(v).toFixed(1)}`);
  });
  if (line.length > 1) lines.push(line);
  const said = (v, i) => `${ago(chart.length - 1 - i, 30)}: ${Math.abs(v) < 1 ? "exactly in step" : `${Math.abs(v)} ms ${v > 0 ? "late" : "early"}`}`;
  return `<div class="stepchart"><div class="axis"><span>${RANGE_MS} ms late</span><span>in step</span><span>${RANGE_MS} ms early</span></div>
    <svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="How late the lights were in the last 30 minutes">
      <rect class="band" x="0" width="${w}" y="${y(50)}" height="${y(-50) - y(50)}"></rect><line class="zero" x1="0" x2="${w}" y1="${h / 2}" y2="${h / 2}"></line>
      ${lines.map((l) => `<polyline points="${l.join(" ")}"></polyline>`).join("")}
      ${chart.map((v, i) => (v == null ? "" : `<g><line class="dot" x1="${x(i)}" x2="${x(i)}" y1="${y(v)}" y2="${y(v)}"></line><rect class="hit" x="${x(i) - 5}" width="10" y="0" height="${h}"><title>${said(v, i)}</title></rect></g>`)).join("")}
    </svg><div class="when"><span>30 min ago</span><span>now</span></div></div>`;
}

/** Ten minutes of answers, the slowest in every 10 s. A lost one is a full bar in the colour of a problem. */
function pingChart(chart, unit, full) {
  const w = 180, h = 26, step = w / chart.length;
  const bars = chart.map((v, i) => {
    if (v == null) return "";
    const height = v === false ? h : Math.max(2, Math.min(1, v / full) * h);
    return `<rect class="${v === false ? "lost" : ""}" x="${(i * step + 0.5).toFixed(2)}" width="${(step - 1).toFixed(2)}" y="${(h - height).toFixed(1)}" height="${height.toFixed(1)}"><title>${ago(chart.length - 1 - i, 10)}: ${v === false ? "no answer" : `${unit} ${ms(v)}`}</title></rect>`;
  });
  return `<svg class="pings" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="The last 10 minutes">${bars.join("")}</svg>`;
}

function deviceRow(d, pingError) {
  const p = d.ping, facts = [];
  if (p) {
    facts.push(p.now_ms == null ? "no answer" : `<b>${ms(p.now_ms)}</b>`);
    if (p.typical_ms != null) facts.push(`usually ${ms(p.typical_ms)}, at worst ${ms(p.worst_ms)}`);
    facts.push(p.lost_count ? `${p.lost_count} of ${p.count} lost` : p.count ? "none lost" : "");
  } else if (d.host) facts.push(pingError ? "" : "Not reached yet");
  if (d.dbm != null) facts.push(`signal ${Math.round(d.dbm)} dBm`);
  if (d.note) facts.push(esc(d.note));
  return `<div class="dev">${mark(d.level)}<div class="who"><b>${esc(d.name)}</b><span class="hint">${esc(d.role)}${d.host ? ` · ${esc(d.host)}` : ""}</span></div>
    <div class="num">${facts.filter(Boolean).join(" · ")}</div>${p ? pingChart(p.chart, "", 100) : "<span></span>"}</div>`;
}

function html(r) {
  const s = r.step, lag = r.lag;
  const big = s.ms == null ? "" : `<span class="big">${s.ms > 0 ? "+" : s.ms < 0 ? "−" : ""}${Math.abs(s.ms)} ms</span>`;
  return {
    top: `<div class="verdict ${s.level || "none"}">${mark(s.level)}<div class="grow"><div class="say">${esc(s.line)}</div>
        ${s.ms != null ? `<div class="hint">Compared over ${s.bars} bars with the beats the listener hears${r.delay_s != null ? `. Delay in use: ${r.delay_s.toFixed(2)} s` : ""}.</div>` : ""}
        ${s.note ? `<div class="hint">${esc(s.note)}</div>` : ""}</div>${big}</div>${stepChart(s.chart)}`,
    advice: r.advice.length
      ? `<h3>Check this first</h3><ol class="advice">${r.advice.map((a) => `<li>${mark(a.level)}<span class="grow">${esc(a.text)}</span>${a.do ? `<button class="act" data-do="${a.do}">${DOES[a.do]}</button>` : ""}</li>`).join("")}</ol>`
      : r.playing ? `<p class="hint">Nothing to check: no problem was found.</p>` : "",
    parts: r.parts.length
      ? `<h3>What each part follows</h3><div class="syncparts">${r.parts.map((p) => `<div class="part">${mark(p.level)}<div class="who"><b>${esc(p.name)}</b></div>
          <div class="what"><div>${esc(p.follows)}</div>${p.facts.map((f) => `<div class="hint">${esc(f)}</div>`).join("")}</div></div>`).join("")}</div>` : "",
    devices: `<h3>Devices and network</h3>${r.ping_error ? `<p class="hint">${esc(r.ping_error)}</p>` : `<p class="hint">Every device is pinged every 2 seconds. The numbers cover the last 5 minutes, the columns the last 10. A red column is a ping without an answer.</p>`}
      <div class="devs">${r.devices.map((d) => deviceRow(d, r.ping_error)).join("")}
      <div class="dev">${mark(lag.level)}<div class="who"><b>Home Assistant</b><span class="hint">Sends the pictures on time</span></div>
        <div class="num">${lag.worst_ms == null ? "Not measured yet" : `<b>${ms(lag.slow_ms)}</b> behind · at worst ${ms(lag.worst_ms)}`}</div>${pingChart(lag.chart, "", 300)}</div></div>`,
    events: `<h3>What happened</h3>${r.events.length
      ? `<ol class="diary happened">${r.events.map((e) => `<li class="${e.level || ""}"><time>${new Date(e.at).toLocaleTimeString()}</time><ha-icon icon="${HAPPENED[e.kind] || "mdi:circle-small"}"></ha-icon><span>${esc(e.text)}${e.count > 1 ? ` <span class="hint">(${e.count} times)</span>` : ""}</span></li>`).join("")}</ol>`
      : `<p class="hint">Nothing yet. Jumps, pauses, late pictures and lost devices are listed here until Home Assistant restarts.</p>`}`,
  };
}

/** Draw a report. Only what has changed is drawn again, so that a tooltip or a text that is being selected stays. `does`: {tap, listener}. */
export function syncPage(box, report, does) {
  if (!box._parts || !box.contains(box._parts.top)) {
    box._parts = {};
    box.replaceChildren(...["top", "advice", "parts", "devices", "events"].map((id) => (box._parts[id] = document.createElement("div"))));
    box.onclick = (ev) => does[ev.target.closest("[data-do]")?.dataset.do]?.();
  }
  for (const [id, words] of Object.entries(html(report))) {
    const part = box._parts[id];
    if (part._html !== words) part.innerHTML = part._html = words;
  }
}
