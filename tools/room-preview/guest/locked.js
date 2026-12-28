// Files that open with a password: publish.mjs locks them, and the page for friends opens them in the browser (docs/adr/029).
// PBKDF2 turns the password into a key, slowly, so that guessing costs time. AES-GCM encrypts each file under its own name:
// a changed file, or one in another's place, does not open.
const TURNS = 600000; // PBKDF2 with SHA-256, as OWASP advises
const IV = 12;
const text = new TextEncoder();
const base64 = (bytes) => btoa(String.fromCharCode(...bytes));
const bytesOf = (coded) => Uint8Array.from(atob(coded), (c) => c.charCodeAt(0));

export class WrongPassword extends Error {}

async function keyOf(password, { salt, turns }) {
  // The same letters can be written as different characters, by the keyboard of a phone and of a computer.
  const given = await crypto.subtle.importKey("raw", text.encode(password.normalize("NFC")), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt: bytesOf(salt), iterations: turns }, given, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
}
async function close(key, name, bytes) {
  const iv = crypto.getRandomValues(new Uint8Array(IV)), closed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: text.encode(name) }, key, bytes));
  const file = new Uint8Array(IV + closed.length);
  file.set(iv);
  file.set(closed, IV);
  return file;
}
const open = (key, name, file) => crypto.subtle.decrypt({ name: "AES-GCM", iv: file.subarray(0, IV), additionalData: text.encode(name) }, key, file.subarray(IV));

/** Lock files, {name: bytes}. Gives the locked ones and `lock`, which the page needs to open them and which may be public. */
export async function lockAll(files, password, turns = TURNS) {
  const lock = { version: 1, salt: base64(crypto.getRandomValues(new Uint8Array(16))), turns }, key = await keyOf(password, lock), locked = {};
  for (const [name, bytes] of Object.entries(files)) locked[name] = await close(key, name, bytes);
  lock.check = base64(await close(key, "lock", text.encode("open")));
  return { lock, locked };
}

/** What opens files that were locked with this password: a function of a file's name and its bytes. Throws WrongPassword. */
export async function unlock(password, lock) {
  if (lock.version !== 1) throw new Error(`The lock has version ${lock.version}; this page opens version 1.`);
  const key = await keyOf(password, lock);
  try {
    await open(key, "lock", bytesOf(lock.check));
  } catch (e) {
    throw new WrongPassword("This password does not open the room.", { cause: e });
  }
  return async (name, bytes) => {
    try {
      return await open(key, name, new Uint8Array(bytes));
    } catch (e) {
      throw new Error(`The file ${name} is damaged or belongs to another upload.`, { cause: e });
    }
  };
}
