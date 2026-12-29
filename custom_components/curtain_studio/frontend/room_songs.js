// Curtain Studio – the songs of the room preview (docs/adr/029): finding one among many, and how its recording runs against its choreography.

const ALONE = { ł: "l", ø: "o", đ: "d", ß: "ss", æ: "ae", œ: "oe" }; // letters that have no accent to take away
/** A text as somebody types it in a hurry: without capitals and accents. */
const plain = (text) => String(text ?? "").toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/[łøđßæœ]/g, (c) => ALONE[c]);

/** The songs whose artist and title have every word of a text, in their order. */
export function findSongs(songs, text) {
  const words = plain(text).split(/\s+/).filter(Boolean);
  return songs.filter((s) => words.every((w) => plain(`${s.artist || ""} ${s.title || ""}`).includes(w)));
}

/**
 * How a recording runs against its choreography: choreography time = recording time × `rate` + `offset`. `at` gives the second of the choreography
 * for one of the recording, and `long` how many seconds of the recording a choreography lasts.
 */
export function timingOf({ rate = 1, offset = 0 } = {}) {
  if (!(typeof rate === "number" && Number.isFinite(rate) && rate > 0)) throw new Error("The song's “rate” must be a number above 0.");
  if (!(typeof offset === "number" && Number.isFinite(offset))) throw new Error("The song's “offset” must be a number of seconds.");
  return { at: (t) => t * rate + offset, long: (seconds) => Math.max(0, (seconds - offset) / rate) };
}

/** The choreographies of a song in the list: its own and universal ones, or the only one that it has. */
export const choreographiesOf = (song) => song.choreographies || [{ name: "", lights: song.lights || [], load: song.load }];
