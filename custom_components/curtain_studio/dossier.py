"""Song dossiers: what the analysis worker learns about one song (docs/plans/custom-shows-2026-12-13.md).

The contract is `docs/dossier.schema.json` (JSON Schema 2020-12). Home Assistant ships no jsonschema, so
DOSSIER_SCHEMA mirrors it in voluptuous; keep the two in step. validate_dossier() adds the rules the schema
cannot state (the plan's *Song dossier* section):

- `stems.beat_db` has one entry per beat in every list, `notes.bars` one entry per bar;
- each line's `first_word` is the number of words in the lines before it;
- times run in order (beats strictly), and every span ends at or after its start;
- indexes into the dossier (`bars[].first_beat`, `sections[].lines`, `stems.unreliable_beats`) exist.

Storage: one store per song, `curtain_studio.dossier.<key>`, and the index `curtain_studio.dossiers` with each
key's song, creation time, worker and `missing`. The key is dossier_key() of the song's URIs.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORE_VERSION = 1
INDEX_KEY = f"{DOMAIN}.dossiers"
MAX_T = 10800
_COLOUR = re.compile(r"^#[0-9a-f]{6}$")


# ------------------------------------------------------------------ primitives
def _number(value: Any) -> float:
    """A JSON number: int or float, not a bool, finite."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise vol.Invalid("expected a number")
    return value


def _integer(value: Any) -> int:
    """A JSON Schema integer: any number without a fraction (4.0 counts, as in JSON Schema)."""
    _number(value)
    if isinstance(value, float) and not value.is_integer():
        raise vol.Invalid("expected an integer")
    return value


def _boolean(value: Any) -> bool:
    if not isinstance(value, bool):
        raise vol.Invalid("expected true or false")
    return value


def _string(max_length: int | None = None):
    def check(value: Any) -> str:
        if not isinstance(value, str):
            raise vol.Invalid("expected a string")
        if max_length is not None and len(value) > max_length:
            raise vol.Invalid(f"longer than {max_length} characters")
        return value
    return check


def _range(check, low: float | None = None, high: float | None = None):
    def ranged(value: Any) -> Any:
        check(value)
        if low is not None and value < low:
            raise vol.Invalid(f"below {low:g}")
        if high is not None and value > high:
            raise vol.Invalid(f"above {high:g}")
        return value
    return ranged


def _enum(*options: str):
    def check(value: Any) -> str:
        if not isinstance(value, str) or value not in options:
            raise vol.Invalid(f"expected one of {', '.join(options)}")
        return value
    return check


def _const(expected: int):
    def check(value: Any) -> int:
        if isinstance(value, bool) or value != expected:
            raise vol.Invalid(f"expected {expected}")
        return value
    return check


def _colour(value: Any) -> str:
    if not isinstance(value, str) or not _COLOUR.match(value):
        raise vol.Invalid("expected a colour like #1d3557 (lower case)")
    return value


def _list(item: Any, max_items: int | None = None):
    def check(value: Any) -> list:
        if not isinstance(value, list):
            raise vol.Invalid("expected a list")
        if max_items is not None and len(value) > max_items:
            raise vol.Invalid(f"more than {max_items} items")
        errors: list[vol.Invalid] = []
        for index, entry in enumerate(value):
            try:
                item(entry)
            except vol.MultipleInvalid as err:
                errors.extend(vol.Invalid(e.msg, [index, *e.path]) for e in err.errors)
            except vol.Invalid as err:
                errors.append(vol.Invalid(err.msg, [index, *err.path]))
        if errors:
            raise vol.MultipleInvalid(errors)
        return value
    return check


def _map(value_check):
    """An object whose keys are free and whose values all pass `value_check` (additionalProperties)."""
    def check(value: Any) -> dict:
        if not isinstance(value, dict):
            raise vol.Invalid("expected an object")
        errors: list[vol.Invalid] = []
        for key, entry in value.items():
            try:
                value_check(entry)
            except vol.MultipleInvalid as err:
                errors.extend(vol.Invalid(e.msg, [key, *e.path]) for e in err.errors)
            except vol.Invalid as err:
                errors.append(vol.Invalid(err.msg, [key, *err.path]))
        if errors:
            raise vol.MultipleInvalid(errors)
        return value
    return check


def _nullable(check):
    def nullable(value: Any) -> Any:
        return None if value is None else check(value)
    return nullable


def _object(fields: dict, *, extra: bool = False) -> vol.Schema:
    return vol.Schema(fields, extra=vol.ALLOW_EXTRA if extra else vol.PREVENT_EXTRA)


T = _range(_number, 0, MAX_T)
CONFIDENCE = _range(_number, 0, 1)
SPAN = _object({vol.Required("start"): T, vol.Required("end"): T}, extra=True)
BAR_PART = _nullable(_object({
    vol.Required("notes"): _range(_integer, 0),
    vol.Required("median_pitch"): _number,
    vol.Required("low"): _integer,
    vol.Required("high"): _integer,
    vol.Required("direction"): _enum("up", "down", "flat", "mixed"),
}))
STEM_NAMES = ("vocals", "drums", "bass", "other")
TEXT_SOURCES = ("music_assistant_lrc", "music_assistant_plain", "lrclib_lrc", "lrclib_plain", "lyrics_ovh_plain", "none")  # where the lyrics are from
ITEMS = ("tempo", "sections", "stems", "hits", "voice", "lyrics", "harmony", "notes", "palette")

DOSSIER_SCHEMA = _object({
    vol.Required("version"): _const(1),
    vol.Required("song"): _object({
        vol.Required("title"): _string(200),
        vol.Required("artist"): _string(200),
        vol.Optional("album"): _string(200),
        vol.Required("duration"): T,
        vol.Required("uris"): _list(_string(), 10),
    }),
    vol.Required("source"): _object({
        vol.Required("audio"): _enum("relay", "file"),
        vol.Required("sample_rate"): _range(_integer, 8000, 192000),
        vol.Required("start_s"): T,
        vol.Required("duration_s"): T,
        vol.Required("worker"): _string(),
        vol.Required("created"): _string(),
        vol.Optional("tools"): _map(_string()),
    }),
    vol.Required("tempo"): _object({
        vol.Required("beats"): _list(_object({vol.Required("t"): T, vol.Required("downbeat"): _boolean}), 10000),
        vol.Required("bars"): _list(_object({
            vol.Required("start"): T,
            vol.Required("first_beat"): _range(_integer, 0),
            vol.Required("beats"): _range(_integer, 1, 16),
        })),
        vol.Required("bpm"): _list(_object({vol.Required("t"): T, vol.Required("bpm"): _range(_number, 20, 400)})),
        vol.Required("source"): _string(),
        vol.Optional("relay_agreement"): _nullable(CONFIDENCE),
    }),
    vol.Required("sections"): _list(_object({
        vol.Required("start"): T,
        vol.Required("end"): T,
        vol.Required("label"): _enum("intro", "verse", "chorus", "bridge", "instrumental", "outro", "other"),
        vol.Required("source"): _enum("lyrics", "voice", "audio"),
        vol.Required("confidence"): CONFIDENCE,
        vol.Optional("lines"): _list(_range(_integer, 0)),
    })),
    vol.Required("stems"): _object({
        vol.Required("names"): _list(_enum(*STEM_NAMES)),
        vol.Required("beat_db"): _map(_list(_range(_number, -120, 6))),
        vol.Required("unreliable_beats"): _list(_range(_integer, 0)),
        vol.Required("source"): _string(),
    }),
    vol.Required("hits"): _list(_object({
        vol.Required("t"): T,
        vol.Required("strength"): CONFIDENCE,
        vol.Required("stem"): _enum("mix", *STEM_NAMES),
    })),
    vol.Required("voice"): _list(SPAN),
    vol.Required("lyrics"): _object({
        vol.Required("text_source"): _enum(*TEXT_SOURCES),
        vol.Required("language"): _nullable(_string()),
        vol.Required("lines"): _list(_object({
            vol.Required("start"): T,
            vol.Required("end"): T,
            vol.Required("text"): _string(500),
            vol.Required("confidence"): CONFIDENCE,
            vol.Required("first_word_confidence"): CONFIDENCE,
            vol.Required("first_word"): _range(_integer, 0),
            vol.Required("words"): _list(_object({
                vol.Required("start"): T,
                vol.Required("end"): T,
                vol.Required("text"): _string(100),
                vol.Required("confidence"): CONFIDENCE,
            })),
        }), 2000),
        vol.Optional("lrc_check"): _nullable(_object({
            vol.Required("lines"): _integer,
            vol.Required("off_over_1s"): _list(_integer),
        }, extra=True)),
    }),
    vol.Required("harmony"): _object({
        vol.Required("key"): _nullable(_string()),
        vol.Required("key_confidence"): CONFIDENCE,
        vol.Required("chords"): _list(_object({vol.Required("start"): T, vol.Required("end"): T, vol.Required("chord"): _string()})),
        vol.Required("source"): _string(),
    }),
    vol.Required("notes"): _object({
        vol.Required("bars"): _list(_object({
            vol.Required("vocals"): BAR_PART,
            vol.Required("bass"): BAR_PART,
            vol.Required("other"): BAR_PART,
        })),
        vol.Required("source"): _string(),
    }),
    vol.Required("palette"): _object({
        vol.Required("colours"): _list(_colour, 12),
        vol.Required("source"): _enum("relay", "cover", "none"),
    }),
    vol.Required("missing"): _list(_object({vol.Required("item"): _enum(*ITEMS), vol.Required("reason"): _string(300)})),
})


# ------------------------------------------------------------------ validation
def _path(path: list[Any]) -> str:
    return ".".join(str(p) for p in path) or "dossier"


def _in_order(items: list[dict[str, Any]], field: str, where: str, *, strict: bool = False) -> list[str]:
    errors = []
    for k in range(1, len(items)):
        a, b = items[k - 1][field], items[k][field]
        if b < a or (strict and b == a):
            errors.append(f"{where}.{k}.{field}: {b:g} comes before {where}.{k - 1}.{field} ({a:g}); times must run in order")
    return errors


def _spans(items: list[dict[str, Any]], where: str) -> list[str]:
    return [f"{where}.{k}.end: {s['end']:g} is before its start {s['start']:g}" for k, s in enumerate(items) if s["end"] < s["start"]]


def _cross_checks(d: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    beats, bars = d["tempo"]["beats"], d["tempo"]["bars"]
    errors += _in_order(beats, "t", "tempo.beats", strict=True)
    errors += _in_order(bars, "start", "tempo.bars")
    errors += _in_order(d["tempo"]["bpm"], "t", "tempo.bpm")
    errors += [f"tempo.bars.{k}.first_beat: {b['first_beat']} is past the {len(beats)} beats" for k, b in enumerate(bars) if b["first_beat"] >= len(beats)]

    errors += _in_order(d["sections"], "start", "sections") + _spans(d["sections"], "sections")
    lines = d["lyrics"]["lines"]
    for k, section in enumerate(d["sections"]):
        errors += [f"sections.{k}.lines: line {n} is past the {len(lines)} lyric lines" for n in section.get("lines", []) if n >= len(lines)]

    for name, values in d["stems"]["beat_db"].items():
        if len(values) != len(beats):
            errors.append(f"stems.beat_db.{name}: {len(values)} entries for {len(beats)} beats; it needs one per beat")
    errors += [f"stems.unreliable_beats: beat {n} is past the {len(beats)} beats" for n in d["stems"]["unreliable_beats"] if n >= len(beats)]

    errors += _in_order(d["hits"], "t", "hits")
    errors += _in_order(d["voice"], "start", "voice") + _spans(d["voice"], "voice")

    errors += _in_order(lines, "start", "lyrics.lines") + _spans(lines, "lyrics.lines")
    words_before = 0
    for k, line in enumerate(lines):
        if line["first_word"] != words_before:
            errors.append(f"lyrics.lines.{k}.first_word: {line['first_word']}, but the lines before it have {words_before} words")
        where = f"lyrics.lines.{k}.words"
        errors += _in_order(line["words"], "start", where) + _spans(line["words"], where)
        words_before += len(line["words"])

    chords = d["harmony"]["chords"]
    errors += _in_order(chords, "start", "harmony.chords") + _spans(chords, "harmony.chords")

    if len(d["notes"]["bars"]) != len(bars):
        errors.append(f"notes.bars: {len(d['notes']['bars'])} entries for {len(bars)} bars; it needs one per bar")
    return errors


def validate_dossier(data: Any) -> list[str]:
    """Every reason `data` is not a valid dossier of format version 1; an empty list when it is."""
    if not isinstance(data, dict):
        return ["dossier: expected an object"]
    try:
        DOSSIER_SCHEMA(data)
    except vol.MultipleInvalid as err:
        return [f"{_path(e.path)}: {e.msg}" for e in err.errors]
    except vol.Invalid as err:
        return [f"{_path(err.path)}: {err.msg}"]
    return _cross_checks(data)


def dossier_key(uris: list[str]) -> str | None:
    """The first 16 hex digits of the SHA-1 of the first URI outside `library://` (else of the first URI)."""
    uris = [u for u in uris if u]
    if not uris:
        return None
    chosen = next((u for u in uris if not u.startswith("library://")), uris[0])
    return hashlib.sha1(chosen.encode()).hexdigest()[:16]


# --------------------------------------------------------------------- storage
class DossierStore:
    """One store per song and the index of all of them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._index: Store = Store(hass, STORE_VERSION, INDEX_KEY)
        self.index: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        stored = await self._index.async_load()
        if isinstance(stored, dict) and isinstance(stored.get("dossiers"), dict):
            self.index = {k: v for k, v in stored["dossiers"].items() if isinstance(v, dict)}

    def _store(self, key: str) -> Store:
        return Store(self.hass, STORE_VERSION, f"{DOMAIN}.dossier.{key}")

    def has(self, key: str | None) -> bool:
        return key is not None and key in self.index

    async def async_get(self, key: str) -> dict[str, Any] | None:
        return await self._store(key).async_load() if key in self.index else None

    async def async_save(self, key: str, dossier: dict[str, Any]) -> None:
        """Store a dossier that passed validate_dossier(): the song's store first, then the index."""
        await self._store(key).async_save(dossier)
        song = dossier["song"]
        self.index[key] = {
            "song": {"title": song["title"], "artist": song["artist"], "album": song.get("album", ""), "duration": song["duration"],
                     "uris": list(song["uris"])},
            "created": dossier["source"]["created"],
            "worker": dossier["source"]["worker"],
            "missing": list(dossier["missing"]),
        }
        await self._index.async_save({"dossiers": self.index})

    def summary(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self.index.items()}
