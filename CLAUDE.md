# Curtain Studio for Hello Fairy

Home Assistant custom integration (HACS) that drives Hello Fairy 20×20 LED curtains over Bluetooth: effects,
gallery, text, drawing, GIFs, a library with playlists, a weekly schedule, and a sidebar panel.
Upstream: `lucco669/ha-curtain-studio` (MIT). This checkout extends it with several curtains and music
shows; the binding plan is `docs/plans/music-shows-2026-12-11.md`, decisions are in `docs/adr/`.

## Stack

- Python integration in `custom_components/curtain_studio/`, no runtime requirements beyond Home Assistant
  (2025.1+). Bluetooth through Home Assistant's `bluetooth` (local adapter or ESPHome proxy).
- Panel: plain ES modules in `frontend/` (no build step). `panel.js` loads `ui.js`, `tabs_create.js` (which
  loads `tabs_home.js`) and `tabs_manage.js`; the module URL carries a hash of the files, so browsers load
  the new copy after an update.
- Storage: Home Assistant `.storage` (`curtain_studio.library`, `curtain_studio.schedule`).

## Commands

```bash
uv venv --python 3.14 .venv && VIRTUAL_ENV=.venv uv pip install -r requirements_test.txt
.venv/bin/python -m pytest -q        # tests with Home Assistant's test harness
node --check custom_components/curtain_studio/frontend/*.js
```

CI (`.github/workflows/validate.yml`) runs HACS validation and hassfest. There is no deploy: owners install
through HACS.

## Layout

- `__init__.py` setup, services, `resolve_engines`/`on_each` (which curtains a call reaches), websocket
  commands for frames; `ws.py` the rest of the panel's websocket API.
- `player.py` `CurtainEngine`: one job at a time per curtain, delta uploads, native modes.
- `ble.py` `CurtainLink` (one Bluetooth connection), `protocol.py` wire format, `transport.py` upload pacing.
- `sources.py` action types and their frame sources; `effects.py`, `gallery.py`, `render.py`, `home.py`.
- `scheduler.py` weekly rules, per-curtain on/off and fallback; `library.py` items and playlists.
- `analysis.py` beat grid and sections from Music Assistant's BPM and 1800-bin energy curve (pure Python;
  Home Assistant ships no numpy). Run it in an executor.

## Invariants

- One Bluetooth connection per curtain: Curtain Studio refuses to start while the same curtain is set up in
  Hello Fairy Bluetooth Lights.
- A call without `curtain` reaches every curtain; `speed_test` needs exactly one (docs/adr/004).
- Schedule on/off is saved by the switches at once; the panel's schedule draft never overwrites it.
- Device lookups go through `player.curtain_device` (the identifier-only lookup breaks in HA 2027.8).
- Shows are planned timelines that follow the media player's position (docs/adr/001); real-time audio
  reaction was rejected there. AI drafts go through `ai_task` and a deterministic compiler (docs/adr/003).
