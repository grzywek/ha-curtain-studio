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


def main() -> None:
    data = {
        "choreography": choreography(),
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
