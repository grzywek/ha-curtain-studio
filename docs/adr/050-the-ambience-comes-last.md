# 050: The ambience is pre-rendered and has the lowest priority

Date: 2027-01-02. Status: accepted.

## Context

The owner asked for mood lighting that works without music and offers several moods. In Curtain Studio, this is called the *ambience*, and a *mood* is one of its scenes. He saw eight in the room preview, chose them all and added a rainbow. From WLED's list of effects, he then chose three ideas for the whole room: candles, shooting stars and a sunrise.

Until now, the whole room lit up only with a song or the television. A curtain could show an effect or a picture by itself, but the strips and lamps could not join in.

## Decision

**A mood lights the whole room.** The curtain, strips and lamps show it together until somebody switches it off. There are twelve moods: Embers, Candles, Golden hour, Velvet, Lagoon, Meadow, City after rain, Northern lights, Shooting stars, Rainbow, Dusk and Dawn.

- **The ambience has the lowest priority.** Music and the television take over the lights at once, and the mood returns when they finish. Meanwhile, the page says what it is waiting for. The logic shared by the television and the ambience is in `background.py`, above all the rule that music comes first.
- **The moods are pre-rendered** with `tools/ambience/make.py` and stored as files in the integration, 5 MB in total. Home Assistant has no numpy, and calculating the pictures in plain Python would keep a small computer busy all evening. Files only need to be read and mixed.
- **A mood does not depend on the room layout.** Its light for the strips is one long band, and each strip shows a section of it. The strip's distance from the curtain sets where that section starts, so colours pass from one strip to the next in any room.
- **Lamps on the curtain's left side, as people in the room see it, are always warm.** People sit in their light, and nobody looks good in green or blue light from above. In the owner's room, the sofa is on the left. Lamps on the right show the colours of the mood. A lamp with no position in the settings is warm.
- **Most moods loop after two minutes without a visible cut.** Two of them take half an hour instead:
  - Dusk is for falling asleep and ends in the dark. Lamps that were on before it stay off when it ends.
  - Dawn is for waking up. It begins in the dark and stays a bright morning, whose last two minutes loop.
- **Lamps that are already on join in.** The television leaves such lamps as they are, but whoever chooses a mood wants the whole room in it. When somebody switches the mood off, the lamps get their previous light back. If somebody switches on a lamp during a mood, that person keeps control of it (docs/adr/045).
- **The lighting mode does not affect a mood.** Calm, normal and party apply to music. The ambience has its own brightness setting, and 50 % is the designed level.
- **The ambience survives a restart** of Home Assistant. Dusk and Dawn resume at the point they would have reached by then.

## Consequences

- Without a wired curtain, only the strips and lamps show a mood. Bluetooth is too slow for pictures that change all the time.
- People who sit on the curtain's right side get the coloured light.
- Only the owner has judged the brightness, and only in the preview. It may need adjusting once he has seen the moods in his room.

## Rejected

- **WLED's own effects.** Each runs on one strip, without the curtain or the lamps. Most of them blink or run.
- **A choreography without a song.** Choreographies follow a player, last 15 minutes at most and restart with a visible cut.
- **A new lighting mode.** Modes define how music looks. If the ambience were a fourth mode, the owner could not have calm music followed by a mood.
