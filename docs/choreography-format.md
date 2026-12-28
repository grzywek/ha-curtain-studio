# The choreography file, version 1

A choreography file holds the pictures of one song for a curtain of 20 × 20 LEDs. The worker (`curtain-studio-worker`) writes it, and Curtain Studio plays it. docs/adr/016 explains the design.

| Bytes | Content |
|---|---|
| 0–3 | `CSCH` |
| 4 | the version, 1 |
| 5–8 | the header length in bytes, big-endian |
| next | the header: a JSON object in UTF-8 |
| the rest | the pictures, compressed with zlib |

**The pictures** follow one another without gaps:

- **Size:** 1200 bytes each, with red, green and blue for every LED.
- **Order:** row by row from the top left, as the audience sees the curtain.
- **Values:** linear light from 0 to 255, already corrected for the curtain.
- **Time:** picture *n*, counted from 0, belongs to second *n* / 15 of the song.

**The header:**

| Field | Meaning |
|---|---|
| `song` | `title`, `artist`, `duration` in seconds and `uris` (may be empty) |
| `pictures` | the number of pictures: `duration` × 15, rounded up; one more or less is accepted |
| `strongest` | the second at which the preview starts |
| `made` | when the file was made, ISO 8601 with a time zone |
| `by` | the program that wrote the file, with its version |
| `designer` | who designed it, or an empty text. The worker writes the model, its effort and the version of its brief, such as `a-model, medium, brief 8`. Older files have only the model. |
| `idea` | the designer's description, at most 4000 characters |

The header may also have `beats`: `{"times", "bars"}`. The beat light follows these beats while the choreography plays.

- `times`: the song's beats in seconds, in strictly ascending order, at most 10,000.
- `bars`: the indexes in `times` of the beats that start a bar. Whole numbers from 0, in strictly ascending order.

Without `beats`, Curtain Studio uses the beats from the song's analysis, or else from Music Assistant.

A universal choreography (docs/adr/017) has one more field, `universal`: `{"id", "name", "version"}`.

- `id`: matches `[a-z0-9-]{1,20}`. `own` and `scene` are reserved for the other choices in Curtain Studio.
- `name`: at most 60 characters.
- `version`: at most 40 characters.

Two more fields can follow (docs/adr/026):

- `cover`: the share of the colours that comes from the album cover, from 0 to 1. The worker writes the number that Curtain Studio asked for. If it leaves the number out, Curtain Studio refuses the file.
- `diary`: what the choreography heard in this song and how it responded, shown on the page *Playing*. Its form is `{"variant", "palette", "from_cover", "events"}`. Curtain Studio leaves out only the parts that have another form.
  - `variant`: this play's variant in words.
  - `palette`: the colours in use, as `#rrggbb`.
  - `from_cover`: true if they come from the album cover, false if the choreography uses its own.
  - `events`: pairs of a time in the song, in seconds, and a sentence, such as `[8.7, "Found the beat: 109 BPM."]`.

Curtain Studio does not check these two things, so they are up to the program that writes the file:

- **Load:** it must stay below 68,000 for every picture (`docs/curtain-by-wire-pictures.md`).
- **Flashes:** more than 3 flashes of a large area a second can trigger seizures in people with photosensitive epilepsy ([WCAG 2.3.1](https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html)). The program should limit such flashes, or let its user make an informed choice.

Curtain Studio refuses a file if its header is wrong, its pictures do not match the header or the song is longer than 15 minutes. All fields in the table are required; numbers may have decimals, except `pictures`. It ignores unknown fields.

Further limits:

- The whole file has at most 12 MB.
- Title and artist have at most 300 characters each, `by` 200 and `designer` 100. The title cannot be empty.
- `uris` has at most 20 entries of 500 characters each.

Curtain Studio keeps a file under the song's key, the one that the song's analysis has too: the first 16 hexadecimal digits of the SHA-1 of its first URI that does not begin with `library://` (or simply the first, if all do). A song without URIs gets a key made from its title, artist and length.

## The worker's requests

These requests are part of the worker API, version 1 (`/api/curtain_studio/worker/v1`), and need its token. `worker_api.py` describes the older ones.

| Request | Meaning |
|---|---|
| `GET jobs/next` | also returns `key`, which identifies the song in the requests about choreographies, and `cover`: `{"url"}` or null |
| `GET jobs/<id>/cover` | returns the album cover as an image file |
| `GET choreographies/next` | returns the oldest request whose song is analysed: `{"key", "song", "note", "lease_s"}`, or 204 if there is none. Once the day's limit is reached, it leaves out requests that Curtain Studio made for a playlist (docs/adr/018). `note` is the owner's wish for this version. The worker has `lease_s` seconds to finish; after that, the request counts as failed. |
| `POST choreographies` | sends a choreography file as the body. Returns 200 with `{"stored": key}`, 400 with `{"errors": [...]}`, or 413 if the file is too large |
| `POST choreographies/<key>/fail` | sends `{"reason", "record_again", "give_back"}`. Both flags are optional, and only one can be true.<br>Set `record_again` to true if the song's measurements are missing. Home Assistant then records the song on its next play.<br>Set `give_back` to true if the worker cannot design now, for example because its credits have run out. The request then waits for a worker again and does not count towards the day's limit.<br>Returns 404 if nobody waits for this choreography, if the worker gives back a request that is not being designed, or if the other worker is designing it now. |
| `POST universal/next` | sends `{"pieces": [{"id", "name", "version", "designer", "idea"}]}`, all universal choreographies that the worker has, at most 20. `"covers": true` says that the worker can use `cover`. Returns the next one to draw, `{"key", "song", "id", "version", "cover"}`, or 204 if none is missing. Home Assistant forgets choreographies that are no longer named, and their files. |
| `POST universal` | sends a file with `universal` in its header. Returns 200 with `{"stored": key, "id"}`, 400 with `{"errors": [...]}`, or 413 if the file is too large. The song's key is made from the header as above. |
| `POST universal/<key>/fail` | sends `{"id", "version", "reason"}`. Home Assistant does not ask for this drawing again until the song is analysed again or the choreography has a new version. Returns 404 if it does not know the song or the choreography. |

If the main worker has called in the last hour, a stand-in (a second worker, docs/adr/020) gets 204 from `jobs/next`, `choreographies/next` and `universal/next`. The list it sends in `universal/next` changes nothing in Home Assistant. It is asked for a drawing only if the main worker's list has the same version of that choreography.

An analyst (a worker that only analyses songs, docs/adr/027) always gets 204 from `choreographies/next` and `universal/next`.

An older Curtain Studio answers 404 to all three `universal` requests. The worker then leaves them out.

A choreography is also accepted without a request, for example one made by hand.
