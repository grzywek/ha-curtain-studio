// The page for friends (tools/room-preview/publish.mjs): what is in the folder, and who can open it. JSON for tests/test_room_publish.py.
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { WrongPassword, unlock } from "../../tools/room-preview/guest/locked.js";
import { CODE, collect, makePassword, renew, write } from "../../tools/room-preview/publish.mjs";

const FEW = 1000; // turns, so that the test is quick
const work = mkdtempSync(join(tmpdir(), "room-test-")), local = join(work, "local"), to = join(work, "publish");
const out = {}, tried = async (what) => {
  try {
    return (await what(), null);
  } catch (e) {
    return `${e.constructor.name}: ${e.message}`;
  }
};
try {
  mkdirSync(join(local, "songs"), { recursive: true });
  const head = Buffer.from(JSON.stringify({ song: { title: "Secret song", artist: "Nobody", duration: 60 } })), start = Buffer.alloc(9);
  start.write("CSCH", "latin1");
  start[4] = 1;
  start.writeUInt32BE(head.length, 5);
  writeFileSync(join(local, "songs/a.csch"), Buffer.concat([start, head, Buffer.from("pictures")]));
  writeFileSync(join(local, "songs/a.flac"), "sound");
  const light = (designer) => {
    const about = Buffer.from(JSON.stringify({ designer })), begin = Buffer.alloc(9);
    begin.write("CSLT", "latin1");
    begin[4] = 1;
    begin.writeUInt32BE(about.length, 5);
    return Buffer.concat([begin, about, Buffer.from("light")]);
  };
  writeFileSync(join(local, "songs/a.cslt"), light("a-model, medium, brief 1"));
  writeFileSync(join(local, "songs/b.cslt"), light("automatic"));
  writeFileSync(join(local, "my-room.json"), JSON.stringify({ version: 1, name: "Secret room" }));
  writeFileSync(join(local, "songs.json"), JSON.stringify([{ id: "secret-id", pictures: "songs/a.csch", audio: null }, { id: "b", audio: "songs/a.flac", rate: 1.01, offset: -2, choreographies: [
    { name: "Secret own", pictures: "songs/a.csch", lights: [{ name: "Designed", file: "songs/a.cslt" }, { name: "Automatic", file: "songs/b.cslt" }] }, { name: "Tide", pictures: "songs/a.csch" }] }]));
  const { files, songs } = await collect(local, async (path) => readFileSync(path));
  out.songs = songs;

  const lost = join(work, "lost");
  mkdirSync(lost);
  writeFileSync(join(lost, "songs.json"), JSON.stringify([{ id: "a", pictures: "songs/gone.csch", audio: null }]));
  out.lost = await tried(() => collect(lost));
  writeFileSync(join(lost, "a.csch"), "CSLT");
  writeFileSync(join(lost, "songs.json"), JSON.stringify([{ id: "a", pictures: "a.csch" }]));
  out.mistaken = await tried(() => collect(lost));

  const password = randomBytes(12).toString("hex"); // it lives only in this process
  out.short = await tried(() => write(files, "four", to, FEW));
  out.nothing = !existsSync(to);
  await write(files, password, to, FEW);
  const listed = () => readdirSync(to, { recursive: true }).filter((f) => f.includes(".")).sort();
  out.files = listed();
  const all = listed().map((f) => readFileSync(join(to, f)).toString("latin1")).join("\n");
  out.leaks = ["Secret", "secret-id", "Nobody", password, "my-room"].filter((word) => all.includes(word));
  out.titleLeaks = listed().filter((f) => f.startsWith("data") && readFileSync(join(to, f)).toString("latin1").match(/CSCH|CSLT/));

  const { lock } = JSON.parse(readFileSync(join(to, "data/lock.json"), "utf8")), data = (name) => readFileSync(join(to, "data", name));
  const open = await unlock(password, lock);
  out.room = JSON.parse(new TextDecoder().decode(await open("room.bin", data("room.bin")))).room.name;
  out.sound = new TextDecoder().decode(await open(songs[1].audio, data(songs[1].audio)));
  const [designed] = songs[1].choreographies[0].lights;
  out.light = new TextDecoder().decode(await open(designed.file, data(designed.file))).slice(0, 4);
  out.wrong = await unlock(`${password}x`, lock).then(() => "opened", (e) => (e instanceof WrongPassword ? "refused" : e.message));
  out.swapped = await tried(() => open("1.bin", data("2.bin")));
  const broken = data("room.bin");
  broken[40] ^= 1;
  out.changed = await tried(() => open("room.bin", broken));

  // Only the code again: the files that friends already have stay as they are, and the password still opens them.
  writeFileSync(join(to, "js/visit.js"), "old");
  const number = JSON.parse(readFileSync(join(to, "data/lock.json"), "utf8")).files, room = data("room.bin");
  await new Promise((done) => setTimeout(done, 5));
  renew(to);
  const after = JSON.parse(readFileSync(join(to, "data/lock.json"), "utf8"));
  out.renewed = {
    code: readFileSync(join(to, "js/visit.js"), "utf8") !== "old", number: after.files !== number, same: data("room.bin").equals(room), files: listed().length === out.files.length,
    opens: await unlock(password, after.lock).then((again) => again("room.bin", data("room.bin"))).then(() => true, () => false), empty: await tried(() => renew(join(work, "nowhere"))),
  };

  // Once more with another password: the old files go, and the old password opens nothing.
  await write({ "room.bin": files["room.bin"] }, `${password}y`, to, FEW);
  out.again = listed().filter((f) => f.startsWith("data"));
  out.old = await unlock(password, JSON.parse(readFileSync(join(to, "data/lock.json"), "utf8")).lock).then(() => "opened", () => "refused");
  const other = join(work, "photos");
  mkdirSync(other);
  writeFileSync(join(other, "index.html"), "mine");
  out.foreign = await tried(() => write(files, password, other, FEW));
  out.kept = readFileSync(join(other, "index.html"), "utf8");
  out.made = [makePassword(), makePassword()].map((p) => /^([a-z2-9]{4}-){3}[a-z2-9]{4}$/.test(p));

  // Whatever the page's code loads has to be in the folder.
  const used = CODE.flatMap((f) => [...readFileSync(new URL(`../../custom_components/curtain_studio/frontend/${f}`, import.meta.url), "utf8").matchAll(/(?:load\("|\.\/)([\w-]+\.js)/g)].map((m) => m[1]));
  out.missing = [...new Set(used)].filter((f) => !CODE.includes(f));
  out.used = new Set(used).size;
} finally {
  rmSync(work, { recursive: true, force: true });
}
console.log(JSON.stringify(out));
