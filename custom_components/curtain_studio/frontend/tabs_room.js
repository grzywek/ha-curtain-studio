// Curtain Studio – the tab Room (docs/adr/029): the room in 3D. Preview plays songs with the light that was made for them, or ideas for the lights. Live
// shows what the curtain and the lamps do now.
const V = new URL(import.meta.url).search;
const load = (f) => import(new URL(`./${f}${V}`, import.meta.url).href);
const { Tab, audienceFrame, byteToRgb, debounce, esc, isRgb } = await load("ui.js");
const { Pictures, previews } = await load("songs.js");

const HEAVY_BYTES = 3 * 2 ** 20; // the same as in room.py: Home Assistant closes the connection at a message above 4 MB
const toLight = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const FROM_SCREEN = Uint8Array.from({ length: 256 }, (_, i) => Math.round(255 * toLight(i / 255)));

/** The images and models of a room file, the rest of it, and the text by which a change of the heavy part shows. */
function heavyOf({ images = {}, models = {}, ...rest }) {
  const heavy = { images, models };
  return { heavy, rest, now: JSON.stringify(heavy) };
}

/**
 * What a curtain gives off now, from its snapshot: linear light of its LEDs as somebody in the room sees them, 0 to 1.
 * `note` says what the picture leaves out. What nobody knows is dark and named, not made up.
 */
export function curtainLight(snap) {
  const dark = new Float32Array(1200), native = snap.native;
  if (snap.link && !snap.link.available) return { picture: dark, note: "The curtain cannot be reached, so it is dark here." };
  if (native && native.type !== "color") return { picture: dark, note: native.type === "off" ? `${native.label}.` : `${native.label}. Its picture is not known here, so the curtain is dark.` };
  // A mirrored curtain is turned for people outside. In the room, its LEDs keep their own left and right.
  const frame = audienceFrame(native ? new Array(400).fill(native.fill) : snap.frame, { ...snap.view, mirror: false });
  const level = (typeof snap.level === "number" ? snap.level : 100) / 100, picture = new Float32Array(1200);
  if (isRgb(frame)) frame.forEach((v, i) => (picture[i] = (v / 255) * level));
  else
    frame.forEach((b, i) => {
      const light = byteToRgb(b).map((v) => toLight(v / 255)), sum = light[0] + light[1] + light[2]; // every colour gives the same light (color.py)
      if (sum) light.forEach((v, c) => (picture[i * 3 + c] = (v / sum) * level));
    });
  return { picture, note: snap.motion && !native ? "The curtain moves this picture by itself. Here it stays still." : "" };
}

/** The file with a choreography's light for the room (docs/lights-format.md), fetched in pieces. */
async function lightFile(app, which) {
  const piece = (start) => app.ws({ type: "curtain_studio/choreographies/lights", ...which, start }, { quiet: true });
  const first = await piece(0), pieces = [first, ...(await Promise.all(Array.from({ length: Math.ceil(first.total / first.piece) - 1 }, (_, n) => piece((n + 1) * first.piece))))];
  const file = new Uint8Array(first.total);
  for (const { start, data } of pieces) file.set(Uint8Array.from(atob(data), (c) => c.charCodeAt(0)), start);
  return file.buffer;
}

/** The songs with a choreography, as the room's preview wants them: each with all of its choreographies, the one that plays first. `makeSong` and
 * `readLights`: from room_light.js. */
export function songsOf(app, status, { makeSong, readLights }) {
  return status.songs.flatMap((s) => {
    const choreographies = previews(s, status.universal).map(({ id, name }) => {
      const which = { song_key: s.key, ...(id === "own" ? {} : { universal_id: id }) }, designed = id.startsWith("own-") || (id === "own" && s.made?.lights?.designer !== "automatic");
      return {
        id, name,
        lights: s.lit?.includes(id) ? [{ name: designed ? "Designed for this song" : "Made for this choreography", designed, load: async () => readLights(await lightFile(app, which)) }] : [],
        load: async () => {
          const pictures = new Pictures(app, s.key, id);
          await pictures.load(0);
          const beats = app.ws({ type: "curtain_studio/choreographies/beats", ...which }, { quiet: true });
          const count = Math.ceil(pictures.total / Pictures.PIECE);
          await Promise.all(Array.from({ length: count }, (_, n) => pictures.load(n)));
          const all = new Uint8Array(pictures.total * 1200);
          for (let n = 0; n < count; n++) all.set(pictures.pieces.get(n), n * Pictures.PIECE * 1200);
          for (let i = 0; i < all.length; i++) all[i] = FROM_SCREEN[all[i]];
          const { times, bars } = await beats;
          return { song: makeSong({ title: s.title, artist: s.artist, duration: pictures.seconds, pictures: all, beats: times, bars }), audio: null };
        },
      };
    });
    return choreographies.length ? [{ id: s.key, title: s.title, artist: s.artist, choreographies }] : [];
  });
}

export class RoomTab extends Tab {
  static id = "room";
  static label = "Room";
  static icon = "mdi:cube-scan";
  static dock = false;

  html() {
    return `<div id="roomambience" style="margin-bottom:20px"></div><div id="roomtv" style="margin-bottom:20px"></div><div id="roomtest"></div><div class="hint" id="roomnote">Loading the room…</div><div id="roomwhich"></div><div id="roombox"></div><div id="roomlamps"></div>`;
  }
  async mount() {
    this.save = debounce((room) => this._save(room), 800);
    try {
      const [{ TelevisionCard }, { AmbienceCard }] = await Promise.all([load("room_tv.js"), load("room_ambience.js")]);
      this.television = new TelevisionCard(this.$("#roomtv"), this.app);
      this.ambience = new AmbienceCard(this.$("#roomambience"), this.app);
      const [{ room }, light, { EXAMPLE_ROOM }, { RoomLamps }] = await Promise.all([this.app.ws({ type: "curtain_studio/room" }, { quiet: true }), load("room_light.js"), load("room_example.js"), load("room_lamps.js"), load("room_view.js")]);
      this.example = !room;
      this.heavy = heavyOf(room || {}).now;
      const view = document.createElement("curtain-room");
      view.addEventListener("room-changed", (ev) => this._changed(ev.detail));
      view.live = { curtain: (fn) => this._follow(fn), states: () => this.app._hass.states };
      view.room = room || EXAMPLE_ROOM;
      this.view = view;
      this.light = light;
      // The preview follows the mode of the home. A click in the preview tries another one here only.
      this.lamps = new RoomLamps(this.$("#roomlamps"), this.app, { room: () => (this.example ? null : view.room), curtain: () => this.curtain, change: (id, changes) => view.changeLight(id, changes) });
      const follow = () => {
        if (!this.app.lighting) return;
        view.lighting = this.app.lighting.mode;
        view.levels = this.app.lighting.levels;
        this.lamps.update(this.app.lighting);
        this.television.update(this.app.lighting);
        this.ambience.update(this.app.lighting);
      };
      this.app.on((what) => what === "lighting" && follow());
      follow();
      this._note();
      this._which();
      this.$("#roombox").append(view);
      if (this.app.current !== this) view.pause();
      this.lamps.refresh();
      this._test();
      await this._songs();
    } catch (e) {
      console.error(e);
      this.$("#roomnote").textContent = `Could not load the room: ${e.message || e}`;
    }
  }
  /** `wanted`: the song that somebody looks at under Music, to be seen here: {song_key, id, at, play}. */
  show(wanted) {
    if (wanted?.song_key) this.wanted = wanted;
    this.lamps?.refresh();
    if (this.light) this._test();
    if (this.light) this._songs().catch((e) => console.error(e)); // the list stays as it was
  }
  /** The songs as they are now: new ones arrive while the page is open. */
  async _songs() {
    const status = await this.app.ws({ type: "curtain_studio/choreographies" }, { quiet: true });
    const { wanted } = this;
    this.wanted = null;
    this.view.setSongs(songsOf(this.app, status, this.light), wanted && { id: wanted.song_key, choreography: wanted.id, at: wanted.at, play: wanted.play });
  }
  hide() {
    this.view?.pause();
    clearTimeout(this.testTimer);
  }
  // ------------------------------------------------------------ the light test (light_test.py)
  /** Ask how the test goes, once a second while it is on and somebody looks. `does`: "start" or "stop". */
  async _test(does) {
    clearTimeout(this.testTimer);
    const box = this.$("#roomtest"), before = this.test, go = box.querySelector("#rt_go");
    if (does && go) go.disabled = true;
    try {
      this.test = await this.app.ws({ type: `curtain_studio/light_test${does ? `/${does}` : ""}`, ...(does === "start" && this.player ? { media_player: this.player } : {}) }, { quiet: true });
    } catch (e) {
      this.test = { state: "off", players: [], ready: true, now: "", timing: "", why: "", ...before, problem: e.message || String(e) };
    }
    const { state, player, players, problem, why, ready, now, timing } = this.test, on = state !== "off";
    this.player ||= players[0]?.id;
    const speaker = players.find((p) => p.id === player)?.name || player;
    const says = { starting: `Starting the music on ${speaker}…`, paused: "Paused.", playing: now && `Now: ${now}` }[state] || "";
    const shape = JSON.stringify([on, ready, why, problem, timing, players]);
    if (does || shape !== this.testShape) {
      this.testShape = shape;
      box.innerHTML = `<h3>Light test</h3>
        <p class="hint">First, all lights go off. Then, one at a time, each light shows red, green, blue, white, a slow wave and fast flashes. Next, all lights play in time with a piano piece. The test repeats until you stop it. It looks the same in every mode.</p>
        ${players.length > 1 && !on ? `<label class="field">Play the music on <select id="rt_player" style="font-size:16px">${players.map((p) => `<option value="${esc(p.id)}" ${p.id === this.player ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>` : ""}
        <div class="row"><button class="act" id="rt_go" ${ready || on ? "" : "disabled"}>${on ? "Stop the test" : "Start the test"}</button><span class="hint" id="rt_now" role="status"></span></div>
        ${on && timing ? `<p class="hint">${esc(timing)}</p>` : ""}${!ready && !on && why ? `<p class="hint">${esc(why)}</p>` : ""}${problem ? `<p class="hint bad" role="alert">${esc(problem)}</p>` : ""}`;
      const button = box.querySelector("#rt_go"), pick = box.querySelector("#rt_player");
      button.onclick = () => this._test(on ? "stop" : "start");
      if (pick) pick.onchange = () => (this.player = pick.value);
      if (does) button.focus();
    }
    const line = box.querySelector("#rt_now");
    if (line.textContent !== says) line.textContent = says;
    if (on && this.app.current === this) this.testTimer = setTimeout(() => this._test(), 1000);
  }
  _note() {
    this.$("#roomnote").innerHTML = this.example
      ? `This is an example room. To see your own, open its room file under <b>Files</b>.${this.app.isAdmin ? "" : " Only an administrator can save it."}`
      : `See how the room looks with these lights.${this.app.isAdmin ? "" : " Your changes are not saved, because only an administrator can change the room."}`;
  }
  // ------------------------------------------------------------ which curtain hangs in the room
  get curtain() {
    const chosen = this.view.room.lights?.find((l) => l.kind === "curtain")?.curtain, all = this.app.info.curtains;
    return all.find((c) => c.address === chosen)?.address || (all.length === 1 ? all[0].address : null);
  }
  _which() {
    const box = this.$("#roomwhich"), all = this.app.info.curtains;
    box.innerHTML = "";
    if (all.length < 2 || !this.view.room.lights?.some((l) => l.kind === "curtain")) return;
    box.innerHTML = `<label class="field">Curtain in this room <select style="font-size:16px">${this.curtain ? "" : '<option value="">Choose…</option>'}${all.map((c) => `<option value="${esc(c.address)}" ${c.address === this.curtain ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>`;
    box.querySelector("select").onchange = (ev) => this.view.changeLight(this.view.room.lights.find((l) => l.kind === "curtain").id, { curtain: ev.target.value });
  }
  /** Tell `fn` what the room's curtain shows, now and after every change. Returns how to stop. */
  _follow(fn) {
    const address = this.curtain;
    if (!address) {
      fn({ picture: new Float32Array(1200), note: this.app.info.curtains.length ? "Above, choose the curtain that hangs in this room." : "No curtain is set up yet." });
      return () => {};
    }
    const stop = this.app._hass.connection.subscribeMessage((snap) => fn(curtainLight(snap)), { type: "curtain_studio/subscribe", curtain: address });
    return () => stop.then((u) => u()).catch(() => {});
  }
  // ------------------------------------------------------------ saving
  _changed(room) {
    this._which();
    this.lamps.changed();
    if (this.app.isAdmin) this.save(room);
  }
  async _save(room) {
    // Images and models are most of the file, so they go only when they are new. Without them in the message, the stored ones stay.
    const { heavy, rest, now } = heavyOf(room), fresh = now !== this.heavy;
    if (fresh && now.length > HEAVY_BYTES) {
      this.$("#roomnote").textContent = `This room was not saved: its images and models are larger than ${HEAVY_BYTES / 2 ** 20} MB in total. Make them smaller and open the file again.`;
      return;
    }
    try {
      await this.app.ws({ type: "curtain_studio/room/save", room: fresh ? { ...rest, ...heavy } : rest });
      this.heavy = now;
      if (this.example) {
        this.example = false;
        this.lamps.changed();
      }
      this._note();
    } catch {} // the page has said why (panel.js, ws)
  }
}
