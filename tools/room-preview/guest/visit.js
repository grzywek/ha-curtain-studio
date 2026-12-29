// The room on the page for friends. `read(name)` gives the bytes of a file that publish.mjs wrote, already opened.
const V = new URL(import.meta.url).search;

export async function show(read) {
  const [{ readChoreography, readLights }] = await Promise.all([import(`./room_light.js${V}`), import(`./room_view.js${V}`)]);
  const { room, songs } = JSON.parse(new TextDecoder().decode(await read("room.bin")));
  const view = document.createElement("curtain-room");
  view.setAttribute("page", "");
  view.setAttribute("guest", "");
  const heard = {}; // the addresses of the recordings that are open
  const sound = async (s) => (heard[s.id] ||= s.audio ? URL.createObjectURL(new Blob([await read(s.audio)], { type: s.kind })) : null);
  view.songs = songs.map((s) => {
    const versions = s.choreographies || [{ name: "", pictures: s.pictures, lights: [] }]; // the second form: a folder from before there were lights files
    return {
      ...s,
      sound: !!s.audio,
      choreographies: versions.map((c) => ({
        name: c.name,
        load: async () => {
          const [drawn, audio] = await Promise.all([read(c.pictures), sound(s)]);
          return { song: await readChoreography(drawn), audio };
        },
        lights: c.lights.map((l) => ({ ...l, load: async () => readLights(await read(l.file)) })),
      })),
    };
  });
  view.room = room;
  document.body.replaceChildren(view);
  return view;
}
