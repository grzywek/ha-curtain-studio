# The room preview

This tool shows the 3D room from the panel's **Room** tab (docs/adr/029) on its own page, with your songs. It works without Home Assistant.

## On this computer

```bash
python3 tools/room-preview/serve.py
```

Then open http://127.0.0.1:8782/. Your files are in `tools/room-preview/local/`, which git ignores:

- **`room.json`** describes your room. If the folder has just one room file, it can have another name. Without a room file, the page shows an invented room. How to write one: [docs/room-file.md](../../docs/room-file.md).
- **`songs.json`** lists the songs in the order the page shows them. Without it, the page plays a short test loop.

  ```json
  [{"id": "one", "pictures": "songs/one.csch", "audio": "songs/one.flac"}]
  ```

  `pictures` is a choreography file. With `"audio": null`, the song plays without sound.

  A song can also have several choreographies, lights files and a different timing:

  ```json
  [{
    "id": "two", "audio": "songs/two.flac", "rate": 1.002, "offset": -0.4,
    "choreographies": [
      {"name": "Own", "pictures": "songs/two.csch", "lights": [{"name": "Designed", "file": "songs/two.cslt"}, {"name": "Automatic", "file": "songs/two-auto.cslt"}]},
      {"name": "Tide", "pictures": "songs/two.tide.csch"}
    ]
  }]
  ```

  - `choreographies` replaces `pictures` when a song has several. Switch between them with the picker beside the title.
  - `lights` lists a choreography's lights files ([docs/lights-format.md](../../docs/lights-format.md)). The page starts with the first one, and you choose another under *What the room lights do*. If a song has only one choreography, `lights` can go next to `pictures`.
  - `rate` and `offset` match the choreography to a recording with a different timing: choreography time = recording time × `rate` + `offset`, in seconds. Without them, both run the same.

**Calm**, **Normal** and **Party**, beside the play button, are the lighting modes ([docs/adr/033](../../docs/adr/033-lights-of-the-room-and-three-modes.md)).

**Warning:** Party flashes, which can trigger seizures in people with photosensitive epilepsy.

Each light has two brightness settings: one for Normal and one for Party. Calm uses 70 % of the Normal brightness. The slider in the light's settings changes the Party brightness while Party is on, and otherwise the Normal one.

Changes you make to a light stay in your browser. To keep them, choose *Save the room file* and replace the file in `local/`. Do this before you publish, because friends get the files from `local/`.

## For friends, behind a password

You need `ffmpeg`, which makes the recordings smaller.

1. Run the script:

   ```bash
   node tools/room-preview/publish.mjs
   ```

2. Type a password, or press Enter to have the script make one up. It shows that password only once and saves it nowhere.
3. Upload everything in `tools/room-preview/local/publish/`: `index.html`, `js` and `data`. Any web server works if the address begins with `https://`, because browsers decrypt files only over a secure connection.
4. Your friends open the address and type the password.

Good to know:

- **What the password protects:** the room with its images and models, the titles, the choreographies with their light and the recordings are encrypted. The page's code is not; it is the same as in this repository. Use a long password: anyone who knows the address can download the encrypted files and try passwords for as long as they like.
- **To update only the page's code,** for example after updating this repository, run `node tools/room-preview/publish.mjs --code`. You don't need a password. Then upload `index.html`, `js` and `data/lock.json` to your web server again. `data/lock.json` tells browsers to load the new code.
- **On an iPhone,** Safari allows full screen only for videos, so the button in the picture makes the picture fill the page. To hide the browser's bars too, add the page to the Home Screen and open it from there.
- **To change something,** run the script again and upload the whole folder again. If you set a new password, the old one no longer opens the page. It still opens any old files someone has already downloaded.
- **Recordings and models have their own rights.** The password keeps strangers out, but it does not give you the right to share a song or someone's 3D model. Models under a licence such as CC BY need their author's name: put it in the room file's `credits`, and the page shows it.
