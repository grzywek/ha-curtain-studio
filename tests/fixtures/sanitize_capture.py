"""Turn a capture from Settings → Auto shows → Advanced → Capture Music Assistant data into a test fixture.

    python tests/fixtures/sanitize_capture.py <capture.json> <fixture.json>

Replaces everything that identifies the owner or their listening with fixed fake values, keeping the
structure Music Assistant sent:
- names (songs, artists, albums, playlists, the queue) and their sort names, also inside free text;
- provider instance suffixes, Spotify and other provider ids, ISRCs, MusicBrainz ids and UUIDs (player
  and queue ids such as ``wiim_uuid:…``), hex ids (server id, queue item ids, image proxy ids);
- URLs (artwork, previews, provider links) and private IP addresses, and the add-on slug.

Holds no original value itself, so it can live in the repo. Prints what it replaced, and fails if an
original name is still in the output.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from typing import Any

NAME_KEYS = {"name", "sort_name", "media_title", "media_artist", "media_album_name", "title", "artist", "display_name"}
KEEP_NAMES = {"", "?", "Spotify", "Spotify Connect", "Smart Fades", "Music Assistant", "Tidal"}
FAKE_BY_TYPE = {"track": "Fake Song", "album": "Fake Album", "artist": "Fake Artist", "playlist": "Fake Playlist 🦋"}


def _fake_hex(original: str, counter: dict[str, str]) -> str:
    if original not in counter:
        digest = hashlib.sha256(f"fake-{len(counter)}".encode()).hexdigest()
        counter[original] = digest[: len(original)]
    return counter[original]


def _fake_id(original: str, counter: dict[str, str], prefix: str) -> str:
    """The same fake for the same original: prefix + a counter, as long as the original where it fits."""
    if original not in counter:
        n = str(len(counter) + 1)
        counter[original] = prefix + n.zfill(max(len(n), len(original) - len(prefix)))
    return counter[original]


def collect_names(obj: Any, names: dict[str, str], media_type: str | None = None) -> None:
    """Map every original name to a fake one, by the media type of the object it belongs to."""
    if isinstance(obj, dict):
        kind = obj.get("media_type") or media_type
        for key, value in obj.items():
            if key == "genres" and isinstance(value, list):
                for genre in value:
                    if isinstance(genre, str) and genre not in names:
                        names[genre] = f"fake genre {sum(1 for v in names.values() if v.startswith('fake genre')) + 1}"
            elif key in NAME_KEYS and isinstance(value, str) and value.strip() not in KEEP_NAMES:
                for part in re.split(r"\s*(?:/| - | – )\s*", value):
                    part = part.strip()
                    if part and part not in KEEP_NAMES and part.casefold() not in {n.casefold() for n in names}:
                        base = FAKE_BY_TYPE.get(kind or "", "Fake Name")
                        same = sum(1 for v in names.values() if v.startswith(base))
                        names[part] = f"{base} {same + 1}"
            else:
                collect_names(value, names, kind if key not in ("album", "artists") else key.rstrip("s"))
    elif isinstance(obj, list):
        for value in obj:
            collect_names(value, names, media_type)


def sanitize(capture: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    names: dict[str, str] = {}
    collect_names(capture, names)
    text = json.dumps(capture, ensure_ascii=False)
    counts: dict[str, int] = {}

    def sub(label: str, pattern: str, repl: Any, flags: int = 0) -> None:
        nonlocal text
        text, n = re.subn(pattern, repl, text, flags=flags)
        counts[label] = counts.get(label, 0) + n

    for original in sorted(names, key=len, reverse=True):
        fake = names[original]
        for variant, replacement in ((original, fake), (original.casefold(), fake.casefold())):
            # Whole words only: "A26" as a queue name, not the "a26" inside media_player.a26_2.
            pattern = r"(?<!\w)" + re.escape(json.dumps(variant, ensure_ascii=False)[1:-1]) + r"(?!\w)"
            sub("names", pattern, replacement.replace("\\", "\\\\"))
    hexes: dict[str, str] = {}
    instances: dict[str, str] = {}
    items: dict[str, str] = {}
    isrcs: dict[str, str] = {}
    numbers: dict[str, str] = {}
    sub("private ips", r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b", "192.0.2.10")
    sub("urls", r"https?://(?!192\.0\.2\.)[^\s\"\\]+", lambda m: f"https://example.invalid/{_fake_hex(m.group(0), hexes)[:12]}")
    sub("add-on slug", r"\b[0-9a-f]{8}-music-assistant\b", "00000000-music-assistant")
    sub("uuids", r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b",
        lambda m: "00000000-0000-4000-8000-" + _fake_hex(m.group(0), hexes)[:12])
    sub("provider instances", r"\b([a-z_]+)--([A-Za-z0-9]{8})\b", lambda m: f"{m.group(1)}--{_fake_id(m.group(2), instances, 'FAKE')}")
    sub("provider ids", r"(?<![A-Za-z0-9])[A-Za-z0-9]{22}(?![A-Za-z0-9])", lambda m: _fake_id(m.group(0), items, "FakeProviderItem"))
    sub("isrcs", r"\b[A-Z]{2}[A-Z0-9]{3}\d{7}\b", lambda m: _fake_id(m.group(0), isrcs, "QZFAK"))
    sub("hex ids", r"\b[0-9a-f]{32,64}\b", lambda m: _fake_hex(m.group(0), hexes))
    sub("numeric provider ids", r'("item_id": ")(\d{6,})(")', lambda m: m.group(1) + _fake_id(m.group(2), numbers, "9") + m.group(3))
    out = json.loads(text)
    for original in names:
        if re.search(r"(?<!\w)" + re.escape(original) + r"(?!\w)", json.dumps(out, ensure_ascii=False), re.IGNORECASE):
            raise SystemExit(f"an original name is still in the output ({len(original)} characters)")
    return out, counts


def main() -> None:
    source, target = sys.argv[1], sys.argv[2]
    with open(source, encoding="utf-8") as f:
        capture = json.load(f)
    out, counts = sanitize(capture)
    with open(target, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("replaced:", ", ".join(f"{k} {v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
