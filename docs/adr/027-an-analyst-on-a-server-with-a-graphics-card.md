# 027: An analyst on a server with a graphics card

Date: 2026-12-28. Status: accepted. The owner's server has run an analyst since 2026-12-28. Later that day, he decided that the server should also make the choreographies, in a second worker beside the analyst. For Curtain Studio, that one is the main worker, so nothing changes here.

## Context

The worker runs on the owner's Mac. Since songs from the Spotify app are recorded (docs/adr/024), every album he plays adds ten or more songs to analyse. Each one keeps the Mac under full load for 4.5 to 6.5 minutes. On 2026-12-28 he asked to move everything possible off the Mac, to a server that has an NVIDIA graphics card with 6 GB.

That server also runs his photos, cameras and other services, some of them on the same card. The analysis may therefore use only 1.8 GB of the card and has a low priority on the processor. Within these limits:

- **Speed:** a song of 4.5 minutes took 3 min 50 s, and one of 5.4 minutes took 3 min 14 s.
- **Beats, chords and key:** the same as on the Mac. In one song, 144 of its 145 bars were the same too. For the other song, the Mac's result was made with older rules for bars, so its bars cannot be compared.
- **Lyrics:** in both songs, every line started within 0.04 s of the Mac's times.

The stand-in (docs/adr/020) does not fit. It works only when the Mac is off. It also designs choreographies, which requires a login or an API key.

## Decision

- **An analyst is a worker that sends the header `X-Worker-Role: analyst`.** It uses the same token and API as other workers. It gets only recordings to analyse: no requests for choreographies, and no universal choreographies to draw.
- **While the analyst calls, no other worker gets a recording.** The Mac still makes choreographies, using the song's measurements from Home Assistant (docs/adr/020).
- **After a day without a call from the analyst, the other workers analyse again**, until it calls the next time. Recordings are kept for 7 days, so they can wait. With a shorter limit, a server restart or an hour without a free card would send the work back to the Mac.
- **The analyst has 30 minutes for a song**, like the main worker.

## Rejected

- **Both computers take recordings, whoever asks first:** the Mac would still do about half of the work.
- **A setting in the panel that says who analyses:** the owner would have to change it whenever the server is away.
- **More plays before a song is analysed (3 for the analysis, 6 for a choreography):** the owner suggested this in case the server could not cope. It can, and this option would delay choreographies.
