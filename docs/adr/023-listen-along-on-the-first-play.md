# 023: Lights in time on a song's first play, by listening along

Date: 2026-12-27. Status: proposed. A trial runs since the same day; Curtain Studio does not use it yet.

The owner approved the trial, and has to approve the rest because it adds a program to the home server and a second speaker to the group in Music Assistant.

## Context

Curtain Studio knows a song's beats only after analysing it, and it analyses a song only after it has played to the end from Music Assistant. The owner plays from the Spotify app, where songs are never analysed (docs/adr/021). Even from Music Assistant, a playlist played once would never get a universal choreography. On 2026-12-27, the owner said that this makes the feature useless, and that is right.

## Proposal

**A silent AirPlay receiver plays along with the speaker.** Music Assistant sends the same sound to every member of an AirPlay group, both for songs from its queue and from the Spotify app. The receiver runs on the home server, makes no sound and passes what it receives to the worker.

1. The receiver joins the speaker's group when the music starts.
2. Every 2 seconds, the worker finds the beats in the last 24 seconds and predicts the next ones.
3. Curtain Studio moves the picture to these beats. Once a song is analysed, its own beats take over.
4. When a song has played to the end, the worker has a recording to analyse. A second play from Music Assistant is no longer needed.

AirPlay sends the sound about 2 seconds before it is heard, so there is time to find the beats before they sound.

## What was measured

`trials/live_beats.py` in the worker's repository gives the beat model only what has already played. It then compares the predicted next 2 seconds with the beats the same model finds in the whole song. The test ran on the owner's Mac, on the first 100 to 150 seconds of 12 songs.

| | 10 songs | 2 ballads with a free tempo |
|---|---|---|
| Beats right within 60 ms | 85 to 100 % | 72 and 73 % |
| Bar starts right | 81 to 100 % | 27 and 49 % |

- **Start:** in 9 of the 12 songs, the first beats were right after 4 to 8 seconds. The others took 10 to 20 seconds.
- **Time:** one round takes 0.2 to 0.6 seconds.

These results only compare the model with itself. Nobody has checked them by ear.

## The trial

`trials/listen` in the worker's repository contains the silent speaker, the program that finds the beats and a page that flashes on them. It runs from an unpacked folder on the home server. Music Assistant found the speaker by itself.

**Test 1: a song sent from the same computer**

- **Speed:** one round takes 0.3 to 0.6 seconds, at worst 1 second.
- **Beats:** 94 to 98 % of the predicted beats were right.

**Test 2: music from the Spotify app**, on the same day, after the owner added the silent speaker to the group

- **Timing:** the sound arrives 1.7 seconds before it is heard.
- **Fixed error:** the page flashed on the beat, but on the wrong beat of the bar. It ignored that the silent speaker hands the sound over 1.5 seconds early.
- **Tempo:** in one song, the tempo was first read twice as fast as later on. Curtain Studio will have to keep one tempo within a song.

**Test 3: bar starts in the 12 recorded songs**, on the Mac. The page now applies the bar rules of the full analysis to the last 24 seconds. In 11 songs, 86 to 100 % of the bar starts were right. A ballad that changes its metre reached 75 %.

## Open questions

- Does the A26 (the owner's living-room speaker) play as cleanly with a second member in its group?
- How do the universal choreographies look with beats alone? The scenes need only the beats, but the choreographies also use the song's parts, chords and voice, which only the full analysis provides.

## Rejected

- **Playing the songs again silently, at night or in the background, to record them.** This was offered to the owner on the same day and withdrawn. Music Assistant's usage policy rules out fetching songs from a streaming service when nobody is listening to them.
- **Waiting for Music Assistant to give other programs the sound of the Spotify app.** Speakers get it, but the relay that Curtain Studio reads does not, not even in the development version of 2026-12-27.
- **Looking up the beats in a database.** Spotify closed its analysis to new programs, and open databases lack new songs.
- **A microphone on the curtain's board.** It would hear every player and need no delay setting. But it also hears the room, and the mounted board would have to be taken down. It is the second choice if the receiver disturbs the speaker.

**What changed since the first decision:** docs/adr/001 rejected reacting to the sound because the curtain was too slow and the sound was not available. By wire, the curtain now shows 15 pictures a second, and the receiver gets the sound.
