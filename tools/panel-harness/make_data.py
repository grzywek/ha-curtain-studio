"""Write data.json for the panel harness (index.html): the real catalogue and info lists from the integration.

Run from the repository root: PYTHONPATH=. .venv/bin/python tools/panel-harness/make_data.py
The curtains, schedule and show settings in index.html are invented; everything here comes from the code.
"""

from __future__ import annotations

import base64
import json
import math
import zlib
from pathlib import Path

from custom_components.curtain_studio import protocol as proto
from custom_components.curtain_studio.choreography import FPS, PICTURE_BYTES
from custom_components.curtain_studio.color import NAMED, ON_SCREEN, RAINBOW
from custom_components.curtain_studio.const import MOVEMENTS, PROFILES
from custom_components.curtain_studio.effects import PALETTES, effect_list
from custom_components.curtain_studio.font import FONTS
from custom_components.curtain_studio.gallery import CATEGORIES, gallery_list
from custom_components.curtain_studio.transport import NATIVE_SCENES
from custom_components.curtain_studio.ws_choreography import MAX_PICTURES


def choreography(seconds: int = 75) -> dict:
    """Invented pictures in pieces, as the websocket command gives them: a ring that grows once a second over slow colours."""
    pictures = bytearray()
    for n in range(seconds * FPS):
        t = n / FPS
        for y in range(20):
            for x in range(20):
                near = max(0.0, 1 - abs(math.hypot(x - 9.5, y - 9.5) - (t % 1) * 14) / 1.5)
                pictures += bytes(round(110 * near * (0.5 + 0.5 * math.sin(t / 6 + c * 2.1)) + 6 * (1 + math.sin(x / 5 + t / 3 + c))) for c in range(3))
    size = MAX_PICTURES * PICTURE_BYTES
    pieces = [base64.b64encode(zlib.compress(bytes(pictures[k : k + size]).translate(ON_SCREEN))).decode() for k in range(0, len(pictures), size)]
    return {"total": seconds * FPS, "fps": FPS, "piece": MAX_PICTURES, "pieces": pieces}


def lights(seconds: int = 75) -> str:
    """An invented lights file (docs/lights-format.md) for the example room: the shelf is green and the screen pink, so that anybody sees that this light
    plays and not an idea of the page. In calm, both are blue. In party, they swap with every beat."""
    room = [{"id": "shelf", "kind": "strip", "cells": 20}, {"id": "screen", "kind": "strip", "cells": 20}]
    blue, green, pink = bytes((20, 40, 200)), bytes((20, 220, 60)), bytes((230, 20, 140))
    sides = {"calm": lambda n: (blue, blue), "normal": lambda n: (green, pink), "party": lambda n: (green, pink) if n // 5 % 2 else (pink, green)}
    head = {
        "song": {"title": "Test Song", "artist": "Test Artist", "duration": seconds, "uris": []}, "choreography": "", "made": "", "by": "the panel harness",
        "designer": "a model", "idea": "The shelf is green and the screen pink.", "as_designed": True, "lights": room, "modes": [{"id": mode, "fps": 10} for mode in sides],
    }
    text = json.dumps(head).encode()
    body = b"".join(side * 20 for colours in sides.values() for n in range(seconds * 10) for side in colours(n))
    return base64.b64encode(b"CSLT\x01" + len(text).to_bytes(4, "big") + text + zlib.compress(body)).decode()


def main() -> None:
    data = {
        "choreography": choreography(),
        "lights": lights(),
        "catalogue": {"effects": effect_list(), "gallery": gallery_list(), "categories": CATEGORIES, "palettes": PALETTES},
        "info_lists": {
            "fonts": list(FONTS),
            "profiles": list(PROFILES),
            "movements": list(MOVEMENTS),
            "colors": [RAINBOW, *NAMED],
            "scenes": NATIVE_SCENES,
            "scene_names": proto.SCENE_NAMES,
            "categories": CATEGORIES,
        },
    }
    out = Path(__file__).with_name("data.json")
    out.write_text(json.dumps(data, default=list), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
