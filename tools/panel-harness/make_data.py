"""Write data.json for the panel harness (index.html): the real catalogue and info lists from the integration.

Run from the repository root: PYTHONPATH=. .venv/bin/python tools/panel-harness/make_data.py
The curtains, schedule and show settings in index.html are invented; everything here comes from the code.
"""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.curtain_studio import protocol as proto
from custom_components.curtain_studio.color import NAMED, RAINBOW
from custom_components.curtain_studio.const import MOVEMENTS, PROFILES
from custom_components.curtain_studio.effects import PALETTES, effect_list
from custom_components.curtain_studio.font import FONTS
from custom_components.curtain_studio.gallery import CATEGORIES, gallery_list
from custom_components.curtain_studio.transport import NATIVE_SCENES


def main() -> None:
    data = {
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
