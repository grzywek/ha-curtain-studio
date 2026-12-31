# 020: A stand-in works while the worker is away

Date: 2026-12-27. Status: accepted. Built and tested with the worker in both roles, once on the real server through a tunnel; not used at the owner's home yet.

## Context

The worker runs on the owner's Mac. It analyses songs, designs choreographies and draws the universal ones (docs/adr/008, 016, 017). When the Mac is off, a new song gets only its scene. The owner wants his home server, which is always on, to do this work in the meantime.

The server has no graphics card. It took 67 minutes to analyse a 4.5-minute song; the Mac took about 5. The beats, words and parts were the same.

A song's measurements stay on the computer that analysed it (docs/adr/016). With two computers, a design or drawing job could go to the one without the measurements. The song would then need a new recording, or the drawing would count as failed.

## Decisions

### Who works

- **A stand-in is a second worker that sends the header `X-Worker-Role: stand-in`.** It uses the same token and API. A worker without the header is the main one.
- **The stand-in gets work only after an hour without a call from the main worker.** Until then, `jobs/next`, `choreographies/next` and `universal/next` answer it with 204. Curtain Studio decides this, because only it hears from both workers. The main worker does not call while it works on a task, but that rarely takes more than 20 minutes.
- **The stand-in finishes what it has started**, even if the main worker comes back.
- **The stand-in gets more time for an analysis.** A design takes equally long on both computers, so its limit is the same.

  | Task | Main worker | Stand-in |
  |---|---|---|
  | Analysis | 30 minutes | 4 hours |
  | Design | 3 hours | 3 hours |

- **Calls from either worker keep song recording on.** Songs are recorded if at least one worker called in the last 7 days.

### What the stand-in may not change

- **The stand-in cannot change which universal choreographies exist.** Only the main worker's list decides that, because Curtain Studio deletes the drawings of any choreography missing from it. The stand-in is asked only for choreographies that it has in the version on the main worker's list.
- **It can give a choreography request back**, for example when the prepaid credits run out. The request then waits for the main worker as if nobody had taken it, and does not count towards the playlist's daily limit (docs/adr/018).

### The measurements

- **Curtain Studio keeps a copy of each song's measurements.** After an analysis, the worker sends them with `PUT songs/<key>`. A worker that lacks them fetches them with `GET songs/<key>`.
- **Curtain Studio does not look inside the copy.** It is a ZIP file of 0.25 to 0.65 MB, mostly the cover, and 3 MB at most. The worker that fetches it checks the contents.
- **The copies are in `.cache/curtain_studio/measurements/`, and none is ever deleted.** Curtain Studio also needs them to find the place in a song by its sound ([ADR 031](031-the-place-in-a-song-from-its-sound.md)). Until 2026-12-31, only the 150 most recently played songs kept theirs, and a song that had lost its copy did not get it back when it was played again. After a night with 100 new songs, 124 of 212 songs had none, and their lights were half a beat off. The owner then decided to keep them all. 1,000 songs need about 0.5 GB.
- **The copies contain the lyrics and the cover, but no sound**, like the dossiers that Curtain Studio already has.

## Rejected

- **The two computers exchange the files themselves:** they would need access to each other, and both would have to be on at the same time.
- **The stand-in decides when the main worker is away:** it cannot see that.
- **A separate token for the stand-in:** the panel would need a second set of controls, and the token would give the same access.
- **The faster analysis on the server (7 minutes):** it separates the voice less well. Half of the lines were more than 12 seconds off, and choreographies follow the words.
