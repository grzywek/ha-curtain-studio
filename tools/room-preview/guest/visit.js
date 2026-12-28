// The room on the page for friends. `read(name)` gives the bytes of a file that publish.mjs wrote, already opened.
const V = new URL(import.meta.url).search;

export async function show(read) {
  const [{ readChoreography }] = await Promise.all([import(`./room_light.js${V}`), import(`./room_view.js${V}`)]);
  const { room, songs } = JSON.parse(new TextDecoder().decode(await read("room.bin"))), loaded = {};
  const view = document.createElement("curtain-room");
  view.setAttribute("page", "");
  view.setAttribute("guest", "");
  const load = async ({ pictures, audio, kind }) => {
    const [drawn, sound] = await Promise.all([read(pictures), audio && read(audio)]);
    return { song: await readChoreography(drawn), audio: sound ? URL.createObjectURL(new Blob([sound], { type: kind })) : null };
  };
  view.songs = songs.map((s) => ({
    ...s,
    load: () => (loaded[s.id] ||= load(s).catch((e) => {
      delete loaded[s.id]; // the next try asks again
      throw e;
    })),
  }));
  view.room = room;
  document.body.replaceChildren(view);
  return view;
}
