"""Write example.json: a small, invented song dossier that follows docs/dossier.schema.json.

The shared contract of the custom-shows plan (docs/plans/custom-shows-2026-12-13.md): Home Assistant
validates and stores it, the worker produces it, and show-plan anchors point into it. Every name and every
lyric word is invented. Run: python3 tests/fixtures/dossier/make_example.py
"""

from __future__ import annotations

import json
from pathlib import Path

BPM = 120.0
FIRST = 1.0  # the first beat, after one second of silence
BARS = 8
PER_BAR = 4


def main() -> None:
    period = 60.0 / BPM
    beats = [{"t": round(FIRST + i * period, 3), "downbeat": i % PER_BAR == 0} for i in range(BARS * PER_BAR)]
    bars = [{"start": beats[b * PER_BAR]["t"], "first_beat": b * PER_BAR, "beats": PER_BAR} for b in range(BARS)]
    duration = round(beats[-1]["t"] + period + 1.0, 3)
    # Two invented lines, three words each, sung in bars 2-3 and 4-5.
    words_a = [("alfa", 5.0, 5.4, 0.91), ("beta", 5.5, 5.9, 0.88), ("gamma", 6.0, 6.8, 0.83)]
    words_b = [("delta", 9.0, 9.4, 0.9), ("epsilon", 9.5, 10.1, 0.86), ("zeta", 10.2, 10.9, 0.04)]

    def line(words: list[tuple[str, float, float, float]], first_word: int) -> dict:
        return {
            "start": words[0][1],
            "end": words[-1][2],
            "text": " ".join(w[0] for w in words),
            "confidence": round(sum(w[3] for w in words) / len(words), 3),
            "first_word_confidence": words[0][3],
            "first_word": first_word,
            "words": [{"start": s, "end": e, "text": t, "confidence": c} for t, s, e, c in words],
        }

    loud = {"vocals": -60.0, "drums": -18.0, "bass": -20.0, "other": -16.0}
    beat_db: dict[str, list[float]] = {k: [] for k in loud}
    for i, b in enumerate(beats):
        singing = 5.0 <= b["t"] < 11.0
        for k, base in loud.items():
            level = -14.0 if (k == "vocals" and singing) else base
            beat_db[k].append(round(level - (2.0 if i % PER_BAR else 0.0), 1))
    dossier = {
        "version": 1,
        "song": {"title": "Test Song", "artist": "Test Artist", "album": "Test Album", "duration": duration,
                 "uris": ["spotify://track/0000000000000000000000", "library://track/1"]},
        "source": {"audio": "relay", "sample_rate": 44100, "start_s": 0.0, "duration_s": duration,
                   "worker": "curtain-studio-worker 0.1.0+0000000", "created": "2026-12-13T20:00:00+01:00",
                   "tools": {"htdemucs": "4.0.1", "beat_this": "1.1.0", "mms_fa": "torchaudio 2.11.1",
                             "madmom": "0.17.dev0", "basic_pitch": "0.4.0"}},
        "tempo": {"beats": beats, "bars": bars,
                  "bpm": [{"t": bar["start"], "bpm": BPM} for bar in bars],
                  "source": "beat_this", "relay_agreement": 0.99},
        "sections": [
            {"start": 0.0, "end": bars[2]["start"], "label": "intro", "source": "voice", "confidence": 0.8, "lines": []},
            {"start": bars[2]["start"], "end": bars[4]["start"], "label": "verse", "source": "lyrics", "confidence": 0.7, "lines": [0]},
            {"start": bars[4]["start"], "end": bars[6]["start"], "label": "chorus", "source": "lyrics", "confidence": 0.6, "lines": [1]},
            {"start": bars[6]["start"], "end": duration, "label": "outro", "source": "voice", "confidence": 0.8, "lines": []},
        ],
        "stems": {"names": list(loud), "beat_db": beat_db, "unreliable_beats": [], "source": "htdemucs"},
        "hits": [{"t": bars[4]["start"], "strength": 1.0, "stem": "drums"}, {"t": bars[6]["start"], "strength": 0.7, "stem": "other"}],
        "voice": [{"start": 5.0, "end": 6.8}, {"start": 9.0, "end": 10.9}],
        "lyrics": {"text_source": "music_assistant_lrc", "language": "pl",
                   "lines": [line(words_a, 0), line(words_b, 3)],
                   "lrc_check": {"lines": 2, "off_over_1s": []}},
        "harmony": {"key": "A minor", "key_confidence": 0.7, "source": "madmom",
                    "chords": [{"start": bars[i]["start"], "end": bars[i + 1]["start"] if i + 1 < BARS else duration,
                                "chord": ["A:min", "F:maj", "C:maj", "G:maj"][i % 4]} for i in range(BARS)]},
        "notes": {"source": "basic-pitch",
                  "bars": [{"vocals": ({"notes": 3, "median_pitch": 64.0, "low": 62, "high": 67, "direction": "up"} if i in (2, 4) else None),
                            "bass": {"notes": 4, "median_pitch": 45.0, "low": 41, "high": 48, "direction": "flat"},
                            "other": {"notes": 9, "median_pitch": 69.0, "low": 57, "high": 76, "direction": "mixed"}} for i in range(BARS)]},
        "palette": {"colours": ["#1d3557", "#e63946", "#f1faee"], "source": "relay"},
        "missing": [],
    }
    out = Path(__file__).with_name("example.json")
    out.write_text(json.dumps(dossier, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
