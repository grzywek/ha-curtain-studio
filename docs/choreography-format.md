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
| `designer` | the model that designed it, or an empty text |
| `idea` | the designer's description, at most 4000 characters |

The writer checks two rules, and Curtain Studio does not check them again:

- The load of every picture stays below 68,000 (`docs/curtain-by-wire-pictures.md`).
- Large areas flash at most 3 times a second.

Curtain Studio refuses a file if its header is wrong, its pictures do not match the header or the song is longer than 15 minutes. All fields above are required; numbers may have decimals, except `pictures`. It ignores unknown fields.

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
| `GET choreographies/next` | returns the oldest request whose song is analysed: `{"key", "song", "note", "lease_s"}`, or 204 if there is none. `note` is the owner's wish for this version. The worker has `lease_s` seconds; after that the request counts as failed. |
| `POST choreographies` | sends a choreography file as the body. Returns 200 with `{"stored": key}`, 400 with `{"errors": [...]}`, or 413 if the file is too large |
| `POST choreographies/<key>/fail` | sends `{"reason", "record_again"}`. `record_again` is true if the song's measurements are missing; Home Assistant then records the song on its next play. Returns 404 if nobody waits for this choreography. |

A choreography is also accepted without a request, for example one made by hand.
