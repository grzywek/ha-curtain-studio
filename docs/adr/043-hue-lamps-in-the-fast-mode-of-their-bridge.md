# 043: Hue lamps play in the fast mode of their bridge

Date: 2026-12-30. Status: accepted. Builds the second step of docs/adr/019.

## Context

The owner's three ceiling lamps are connected to a Hue Bridge Pro. Curtain Studio sent them commands through Home Assistant, up to four a second for each lamp. The owner noticed that a lamp sometimes missed a flash or came late, while the curtain and the strips were always in time.

Each command goes from Home Assistant to the bridge's web server, then to one lamp. The time each step takes varies, so some flashes come late. Curtain Studio leaves out a flash that would come more than 0.08 seconds late, so others are missed.

The bridge also has a fast mode, which Philips calls Hue Entertainment. It takes the light of all lamps in one small packet and passes it on to all of them at the same moment.

## Decision

**Once a Hue bridge is connected to Curtain Studio, its lamps get their light through the fast mode** (`hue.py`). Each lamp keeps its settings and is still a light in Home Assistant.

- **Connecting takes one press of the bridge's button.** If any of the lamps uses a Hue bridge, the page shows that bridge below the lamps. After the press, the bridge gives Curtain Studio its own key. The key of Home Assistant's Hue integration lacks the second part (`clientkey`), which the fast mode needs.
- **Curtain Studio creates its own entertainment area** on the bridge, named "Curtain Studio". It holds the lamps from Curtain Studio's settings, ten at most. Further lamps play through Home Assistant. Other areas stay as they are.
- **During a song, Curtain Studio sends one packet 50 times a second** with the light of all lamps. No flash has to be scheduled ahead or left out, as with commands.
- **If the fast mode fails, even in the middle of a song, the lamps play through Home Assistant as before.** The next song tries the fast mode again.
- **If somebody switches or changes a lamp in Home Assistant, it leaves the stream** until the next song, like every other lamp.
- **After the song, the stream ends before the lamps return to their earlier light.** The bridge ignores other commands while it streams.

**We wrote the code for the encrypted connection ourselves** (`dtls.py`). The bridge accepts only DTLS 1.2 with a shared key and the cipher TLS_PSK_WITH_AES_128_GCM_SHA256. Python cannot do that by itself, and Home Assistant includes no library for it. The part we need is about 200 lines. The cryptography comes from the package `cryptography`, which Home Assistant always includes. A test runs our code against OpenSSL.

## Consequences

- The key is kept in Home Assistant's storage, like the key of its Hue integration. No page or diagnostics file shows it. Disconnecting removes it from that storage, but the bridge keeps its copy until somebody deletes it in the Hue app.
- During a song, Curtain Studio notices only changes made through Home Assistant. It does not notice changes made in the Hue app or with a Hue switch.
- This has been tested against a simulated bridge and OpenSSL. Nobody has seen yet how the real lamps look.

## Rejected

- **More commands a second through Home Assistant.** The bridge would carry them out even later.
- **One command for a group of lamps.** All lamps would then have the same light.
- **A library for the encrypted connection.** The known ones have to be compiled for each computer, and so far Curtain Studio needs nothing but Home Assistant.
