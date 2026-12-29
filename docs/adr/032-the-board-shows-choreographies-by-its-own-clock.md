# 032: The board shows choreographies by its own clock

Date: 2026-12-28. Status: accepted, and not tried on a real curtain yet. Adds to docs/adr/014 and 016.

## Context

Home Assistant sends the pictures of a choreography to the curtain's board one by one, 15 a second, each at the moment it is due. When Home Assistant or the Wi-Fi is busy, pictures arrive late or in bunches.

On 2026-12-28, the owner saw the rate drop now and then from 14 to 7 pictures a second. That was fixed, but the Sync page still showed that Home Assistant sometimes stops for about a second. The cause is not known.

The owner asked whether the board could play by itself. It cannot run the designers' programs, but it can show finished pictures. A choreography is a file of finished pictures (docs/adr/016), so its next seconds are always known.

## Decision

**Curtain Studio sends the pictures of a choreography about 20 seconds ahead, and the board shows each one by its own clock.**

- **Connection:** the board opens TCP port 21325. `playback.h` describes the messages. A lost packet is sent again long before its picture is due.
- **What the board gets:** the same pictures it would have received one by one, with the curtain's view, brightness and beat light. Each message holds one second, packed with zlib. A second of a song takes 2 to 5 kB. The board has 64 kB for them by default (`curtain_buffer`). When a song needs more, fewer seconds fit, and Curtain Studio sends the rest as room becomes free.
- **Time:** the board does not follow the beats. Curtain Studio tells it when the song's first picture is due by the board's clock. To know that clock, Curtain Studio asks the board for the time once a second and uses the quickest answer. If the song turns out to be a little early or late, the pictures shift by at most 15 ms every half second.
- **Who shows the pictures:** a song starts with pictures sent one by one, as before. The board takes over when it has the next second and nothing is fading. After a jump, a pause or any other change to what comes next, Curtain Studio at once goes back to sending one by one, until the board has the new pictures.
- **When the connection breaks**, the board keeps playing the pictures it has. Curtain Studio reconnects and continues where it stopped. It sends pictures one by one only if the board runs out.
- **Everything else stays as it is:** scenes that Home Assistant draws while the song plays, drawings from the listener, effects and texts. An older board refuses the connection and works as before.
- **A switch** in *Settings* turns this off for a curtain.

## Consequences

- In a test with the board's own code on a computer and a real connection, pictures came 1 to 2 ms after their time, even while Curtain Studio's program stood still for 1.5 seconds.
- Home Assistant wakes up twice a second for a choreography instead of 15 times.
- The picture rate no longer depends on the network. Going above 15 a second would need new files from the program that makes choreographies (the worker). The curtain itself manages 16 to 24, depending on how bright the picture is.
- The port has no password, like the one for single pictures. Anyone in the home network can show pictures on the curtain. The board checks every length and closes a connection that sends anything it does not know.
- The board uses about 95 kB more memory: the 64 kB, and 30 kB to unpack the pictures. If it has too little, it says so in its log and takes pictures one by one.

## Rejected

- **Sending single pictures early over UDP, each with its time.** Curtain Studio would have to notice and repeat lost packets, which TCP already does.
- **Sending the whole song at once.** A song takes up to 1.5 MB, which only fits with extra memory (PSRAM). Changing the brightness, or where the picture is on the curtain, would mean sending the whole song again.
- **Sending beats and letting the board draw.** The board would need every designer's program.
