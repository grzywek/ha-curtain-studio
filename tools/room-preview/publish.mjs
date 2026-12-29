// Creates a folder with the room preview for friends: a password-protected page that runs on any web server with HTTPS (docs/adr/029).
//
//     node tools/room-preview/publish.mjs            asks for the password in the terminal and writes tools/room-preview/local/publish/
//     node tools/room-preview/publish.mjs --to DIR   writes to an empty folder of your choice
//     node tools/room-preview/publish.mjs --code     renews only the page's code in the folder, without a password
//
// The room, the choreographies with their light and the recordings come from local/ (see serve.py). They are encrypted, because anyone who knows the
// address can download the files. Only the page's code stays readable; it is public anyway. Needs ffmpeg to make the recordings smaller.
import { execFile } from "node:child_process";
import { randomInt } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { lockAll } from "./guest/locked.js";

const HERE = fileURLToPath(new URL(".", import.meta.url)), LOCAL = join(HERE, "local"), FRONTEND = join(HERE, "../../custom_components/curtain_studio/frontend");
export const CODE = ["room_dark.js", "room_gl.js", "room_light.js", "room_scene.js", "room_songs.js", "room_view.js", "room_walk.js"];
const GUEST = ["locked.js", "visit.js"];
export const SHORTEST = 5; // the owner's choice (2026-12-28)
const LETTERS = "abcdefghijkmnpqrstuvwxyz23456789"; // without letters that look like digits

/** Makes a password that is hard to guess: four groups of four, 80 bits. */
export const makePassword = () => Array.from({ length: 4 }, () => Array.from({ length: 4 }, () => LETTERS[randomInt(LETTERS.length)]).join("")).join("-");

/** Reads a choreography file (CSCH) or a lights file (CSLT) and its header. */
function reads(from, path, magic) {
  const bytes = readFileSync(resolve(from, path));
  if (bytes.subarray(0, 4).toString("latin1") !== magic) throw new Error(`${path} is not a ${magic === "CSCH" ? "choreography" : "lights"} file.`);
  return { bytes, head: JSON.parse(bytes.subarray(9, 9 + bytes.readUInt32BE(5)).toString("utf8")) };
}

/** Finds the room file the way serve.py does: room.json, or the only other room file. */
function roomFile(from) {
  const own = readdirSync(from).filter((f) => f.endsWith(".json") && f !== "songs.json");
  if (own.includes("room.json")) return join(from, "room.json");
  if (own.length !== 1) throw new Error(own.length ? `Several room files in ${from}. Rename the one you want to room.json.` : `No room file in ${from}.`);
  return join(from, own[0]);
}

/** Converts the recording to AAC and removes its tags, which can say who bought it. */
async function smaller(audio) {
  const work = mkdtempSync(join(tmpdir(), "room-")), out = join(work, "a.m4a");
  try {
    await promisify(execFile)("ffmpeg", ["-v", "error", "-i", audio, "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out]);
    return readFileSync(out);
  } catch (e) {
    throw new Error(e.code === "ENOENT" ? "ffmpeg is not installed. Run: brew install ffmpeg" : `ffmpeg could not read ${audio}: ${e.stderr || e.message}`);
  } finally {
    rmSync(work, { recursive: true, force: true });
  }
}

/** Collects every file the page reads, by the name it has there. The names reveal nothing about the songs. */
export async function collect(from = LOCAL, sound = smaller) {
  const listed = join(from, "songs.json"), wanted = existsSync(listed) ? JSON.parse(readFileSync(listed, "utf8")) : [], files = {}, songs = [];
  const versionsOf = (s) => s.choreographies || [{ name: "", pictures: s.pictures, lights: s.lights }];
  const lost = wanted.flatMap((s) => [...versionsOf(s).flatMap((v) => [v.pictures, ...(v.lights || []).map((l) => l.file)]), s.audio]).filter((path) => path && !existsSync(resolve(from, path)));
  if (lost.length) throw new Error(`songs.json names files that are not there:\n  ${lost.join("\n  ")}`);
  let count = 0;
  const keep = (bytes) => {
    const name = `${++count}.bin`;
    files[name] = bytes;
    return name;
  };
  for (const [i, s] of wanted.entries()) {
    const choreographies = versionsOf(s).map(({ name, pictures, lights }) => {
      const { bytes, head } = reads(from, pictures, "CSCH");
      return { name, pictures: keep(bytes), song: head.song, lights: (lights || []).map((l) => {
        const light = reads(from, l.file, "CSLT");
        return { name: l.name, designed: light.head.designer !== "automatic", file: keep(light.bytes) };
      }) };
    });
    const { title, artist, duration } = choreographies[0].song;
    for (const c of choreographies) delete c.song;
    songs.push({ id: `song${i + 1}`, title, artist, duration, rate: s.rate, offset: s.offset, choreographies });
  }
  const left = [...wanted.entries()].filter(([, s]) => s.audio);
  await Promise.all(Array.from({ length: 4 }, async () => { // so many recordings at a time
    for (let next; (next = left.shift()); ) Object.assign(songs[next[0]], { audio: keep(await sound(resolve(from, next[1].audio))), kind: "audio/mp4" });
  }));
  files["room.bin"] = Buffer.from(JSON.stringify({ room: JSON.parse(readFileSync(roomFile(from), "utf8")), songs }));
  return { files, songs };
}

/** Writes the page and its code, and a new number for the files, so that no browser mixes old ones with new ones. */
function writeCode(to, lock) {
  mkdirSync(join(to, "js"), { recursive: true });
  for (const name of CODE) writeFileSync(join(to, "js", name), readFileSync(join(FRONTEND, name)));
  for (const name of GUEST) writeFileSync(join(to, "js", name), readFileSync(join(HERE, "guest", name)));
  writeFileSync(join(to, "index.html"), readFileSync(join(HERE, "guest", "index.html")));
  writeFileSync(join(to, "data", "lock.json"), JSON.stringify({ files: Date.now().toString(36), lock }));
}

/** Renews the code of a page that is already there. Its locked files and its password stay. */
export function renew(to) {
  const at = join(to, "data", "lock.json");
  if (!existsSync(at)) throw new Error(`There is no page in ${to} yet. Run the script without --code first.`);
  writeCode(to, JSON.parse(readFileSync(at, "utf8")).lock);
}

/** Writes the page and its locked files. Does not touch a folder made by something else. */
export async function write(files, password, to, turns) {
  if (password.length < SHORTEST) throw new Error(`The password needs at least ${SHORTEST} characters, because anyone can download the locked files and try to guess it.`);
  if (existsSync(to) && readdirSync(to).some((f) => f !== ".DS_Store")) {
    if (!existsSync(join(to, "data", "lock.json"))) throw new Error(`${to} contains other files. Choose an empty folder with --to.`);
    for (const made of ["index.html", "js", "data"]) rmSync(join(to, made), { recursive: true, force: true });
  }
  const { lock, locked } = await lockAll(files, password, turns);
  mkdirSync(join(to, "data"), { recursive: true });
  for (const [name, bytes] of Object.entries(locked)) writeFileSync(join(to, "data", name), bytes);
  writeCode(to, lock);
}

/** Asks a question in the terminal and hides what is typed. */
function ask(question) {
  const { stdin, stdout } = process;
  stdout.write(question);
  stdin.setRawMode(true);
  stdin.resume();
  stdin.setEncoding("utf8");
  return new Promise((done) => {
    let typed = "";
    const hear = (keys) => {
      for (const key of keys) {
        if (key === "\u0003") {
          stdout.write("\n");
          process.exit(130);
        }
        if (key === "\r" || key === "\n") {
          stdin.setRawMode(false);
          stdin.pause();
          stdin.off("data", hear);
          stdout.write("\n");
          return done(typed);
        }
        if (key === "\u007f" || key === "\b") typed = [...typed].slice(0, -1).join("");
        else if (key >= " ") typed += key;
      }
    };
    stdin.on("data", hear);
  });
}

async function main() {
  const at = process.argv.indexOf("--to"), to = resolve(at > 0 ? process.argv[at + 1] : join(LOCAL, "publish"));
  if (process.argv.includes("--code")) {
    renew(to);
    console.log(`Page code updated in ${to}\nUpload index.html, the js folder and data/lock.json to your web server again. The password and the other files in data stay the same.`);
    return;
  }
  if (!process.stdin.isTTY) throw new Error("Run this in a terminal, so it can ask for the password.");
  console.log("Preparing the songs…");
  const { files, songs } = await collect();
  let password = await ask(`Page password, at least ${SHORTEST} characters, longer is safer (or press Enter to generate one): `);
  if (!password) console.log(`Your password: ${(password = makePassword())}\nWrite it down. It is not saved anywhere.`);
  else if (password.length < SHORTEST) throw new Error(`The password needs at least ${SHORTEST} characters, because anyone can download the locked files and try to guess it.`);
  else if (password !== await ask("Repeat the password: ")) throw new Error("The passwords do not match. Nothing was written.");
  await write(files, password, to);
  for (const s of songs) console.log(`  ${s.artist} – ${s.title}${s.audio ? "" : " (no sound: recording missing)"}${s.choreographies.some((c) => c.lights.length) ? "" : " (no light of its own)"}`);
  console.log(`\nDone: ${to}\n\nTo publish, upload everything in this folder: index.html, js and data. The page address must start with https://.\n\nTo try it here first, run:\n  python3 -m http.server 8783 --bind 127.0.0.1 --directory "${to}"\nand open http://127.0.0.1:8783/`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main().catch((e) => {
  console.error(e.message);
  process.exit(1);
});
