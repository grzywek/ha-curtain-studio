# 023: Lights in time on a song's first play, by listening along

Date: 2026-12-27. Status: accepted for the scenes and the beat light. All four steps are built; step 4 has its own decision, docs/adr/024.

The owner approved a trial first, because the proposal adds a program to the home server and a second speaker to the group in Music Assistant. The same day, he confirmed that the speaker plays cleanly in the group, and Curtain Studio was connected.

## Context

Curtain Studio knows a song's beats only after analysing it. It analyses a song only after it has played to the end from Music Assistant. The owner plays from the Spotify app, where songs are never analysed (docs/adr/021). Even from Music Assistant, a playlist played once would never get a universal choreography. On 2026-12-27, the owner said that this makes the feature useless, and he is right.

## Proposal

**A silent AirPlay receiver plays along with the speaker.** Music Assistant sends the same sound to every member of an AirPlay group, whether the song comes from its queue or from the Spotify app. The receiver runs on the home server and makes no sound. It passes what it receives to a program there, the listener.

1. The receiver joins the speaker's group when the music starts.
2. Every second, the listener finds the beats in the last 24 seconds and predicts the next ones.
3. Curtain Studio moves the picture to these beats. Once a song is analysed, its own beats take over.
4. When a song has played to the end, the worker has a recording to analyse. A second play from Music Assistant is no longer needed.

AirPlay sends the sound before it is heard: about 2 seconds ahead when a group starts together, and about 0.9 seconds ahead for a speaker that joins while music plays. This leaves time to find the beats.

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
- **Tempo:** in one song, the tempo was first read as twice as fast as later on. See *Tempo* below.

**Test 3: bar starts in the 12 recorded songs**, on the Mac

- **Change:** the page now applies the bar rules of the full analysis to the last 24 seconds.
- **Bar starts:** 86 to 100 % were right in 11 songs, and 75 % in a ballad that changes its metre.

**Test 4: the listener and Curtain Studio's own code together**, on the Mac, with three recordings of 34 seconds

- **Beats:** 152 to 154 of 157 were right within 60 ms in repeated runs, on average 1 to 19 ms before the sound.
- **Start:** the first beats came about 2 seconds after the music started.
- **Bar starts:** 32 of 40 were right. All 8 wrong ones were in the first 7 seconds, so the listener now waits that long before it names any.

**Test 5: the owner's curtain with music from the Spotify app**, on the same day

- **Fixed error:** the listener heard nothing when its silent speaker joined the group while music was playing, which is how Curtain Studio adds it. Music Assistant sends such a speaker the sound about 0.9 seconds ahead, but the speaker needed 1.6 seconds, so it dropped all the sound without reporting an error. It now needs 0.6 seconds.
- **Beats with less time:** in two recordings, all beats were still right within 60 ms when the sound came 0.7 seconds ahead instead of 1.7.
- **Result:** Curtain Studio added the speaker by itself, got the beats and reported *In time with the music*.

## How it is built

- **Curtain Studio asks the listener** twice a second while the player plays (`listening.py`). The listener needs no key for this and does not have to know Home Assistant. It shares the song's title, its beats and a few measurements.
- **The speaker's delay does not matter.** Each beat comes with the time at which it is heard. Curtain Studio corrects for the difference between the two computers' clocks and converts this time into the song's time. It does so again whenever the position or the delay is reset. For these songs, the owner does not have to tap along (docs/adr/022).
- **Known beats win.** Beats from a choreography, an analysis or a show replace those of the listener.
- **Tempo.** When the tempo changes during a song, the beats follow at once. A tempo exactly twice or half as fast is the exception. It must last 8 rounds, about as many seconds, because the model often counts the same pulse that way for a moment.
- **Bar starts.** The listener names them after 7 seconds of music. After that, a moved bar start must last 5 rounds.
- **Effect of both rules.** In the five songs with the most jumps, tempo jumps fell from 37 to 15 and moved bar starts from 51 to 34. Most of those left are in one ballad with a free tempo.
- **Quiet music** is raised to the usual level before the model hears it. At a volume of 10 % on Spotify's scale, the model found 1 to 73 % of the beats in four songs. With the music raised, it found 95 to 100 %.
- **Silence is reported.** With *Sync Spotify app volume* on in Music Assistant, a volume of 0 in the Spotify app makes the source send silence. The page then says so.
- **The silent speaker** joins the group when the music starts, if the owner has picked it in the settings. If he removes it during the music, it stays out until the next start.

## Open questions

- Where will the listener run permanently? The trial does not restart by itself when the server restarts.
- How do the universal choreographies look with beats alone? The scenes need only the beats. The choreographies also use the song's parts, chords and voice, which only the full analysis provides.

## Rejected

- **Playing the songs again silently, at night or in the background, to record them.** This was offered to the owner on the same day and withdrawn. Music Assistant's usage policy rules out fetching songs from a streaming service when nobody is listening.
- **Waiting for Music Assistant to give other programs the sound of the Spotify app.** Speakers get it, but the relay that Curtain Studio reads does not, not even in the development version of 2026-12-27.
- **Looking up the beats in a database.** Spotify closed its analysis to new programs, and open databases lack new songs.
- **A microphone on the curtain's board.** It would hear every player and need no delay setting. But it also hears the room, and the mounted board would have to be taken down. It is the second choice if the receiver disturbs the speaker.

**What changed since the first decision:** docs/adr/001 rejected reacting to the sound because the curtain was too slow and the sound was not available. By wire, the curtain now shows 15 pictures a second, and the receiver gets the sound.
