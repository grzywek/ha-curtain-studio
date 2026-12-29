"""The song dossier's validation and store (dossier.py, docs/dossier.schema.json, plan *Song dossier*).

Home Assistant ships no jsonschema, so dossier.py mirrors the schema in voluptuous and adds the rules the
schema cannot state. The example (invented data) passes; every mutation below must fail."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.dossier import TEXT_SOURCES, DossierStore, dossier_key, validate_dossier

EXAMPLE = Path(__file__).parent / "fixtures" / "dossier" / "example.json"
SCHEMA = Path(__file__).parents[1] / "docs" / "dossier.schema.json"


def example() -> dict[str, Any]:
    return json.loads(EXAMPLE.read_text())


def test_the_example_passes() -> None:
    assert validate_dossier(example()) == []


def test_every_top_level_key_of_the_schema_is_required() -> None:
    schema = json.loads(SCHEMA.read_text())
    for key in schema["required"]:
        d = example()
        del d[key]
        assert validate_dossier(d), key


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def mutate(d: dict[str, Any]) -> None:
        *head, last = path.split(".")
        node: Any = d
        for part in head:
            node = node[int(part)] if part.isdigit() else node[part]
        if last.isdigit():
            node[int(last)] = value
        else:
            node[last] = value
    return mutate


def _drop_last(path: str) -> Callable[[dict[str, Any]], None]:
    def mutate(d: dict[str, Any]) -> None:
        node: Any = d
        for part in path.split("."):
            node = node[int(part)] if part.isdigit() else node[part]
        node.pop()
    return mutate


def _swap_first_two(path: str) -> Callable[[dict[str, Any]], None]:
    def mutate(d: dict[str, Any]) -> None:
        node: Any = d
        for part in path.split("."):
            node = node[int(part)] if part.isdigit() else node[part]
        node[0], node[1] = node[1], node[0]
    return mutate


MUTATIONS: dict[str, Callable[[dict[str, Any]], None]] = {
    # what the schema states
    "version 2": _set("version", 2),
    "version true": _set("version", True),
    "unknown top-level key": _set("extra", 1),
    "unknown song key": _set("song.genre", "pop"),
    "title too long": _set("song.title", "x" * 201),
    "time below 0": _set("tempo.beats.0.t", -0.1),
    "time over 3 h": _set("song.duration", 10801),
    "time as text": _set("tempo.beats.0.t", "1.0"),
    "downbeat as number": _set("tempo.beats.0.downbeat", 1),
    "bar with 0 beats": _set("tempo.bars.0.beats", 0),
    "bpm below 20": _set("tempo.bpm.0.bpm", 10),
    "unknown section label": _set("sections.0.label", "drop"),
    "confidence over 1": _set("sections.0.confidence", 1.5),
    "unknown stem name": _set("stems.names.0", "piano"),
    "beat loudness over 6 dB": _set("stems.beat_db.vocals.0", 7.0),
    "unknown hit stem": _set("hits.0.stem", "piano"),
    "unknown lyrics source": _set("lyrics.text_source", "somewhere"),
    "word text too long": _set("lyrics.lines.0.words.0.text", "x" * 101),
    "colour in capitals": _set("palette.colours.0", "#1D3557"),
    "colour without hash": _set("palette.colours.0", "1d3557"),
    "unknown palette source": _set("palette.source", "spotify"),
    "unknown missing item": _set("missing", [{"item": "video", "reason": "none"}]),
    "audio from a stream": _set("source.audio", "stream"),
    "sample rate 4000": _set("source.sample_rate", 4000),
    "bar part with a wrong direction": _set("notes.bars.0.bass.direction", "sideways"),
    # what only the cross-checks catch
    "one beat_db entry short": _drop_last("stems.beat_db.drums"),
    "one notes bar short": _drop_last("notes.bars"),
    "first_word out of step": _set("lyrics.lines.1.first_word", 2),
    "first line not at word 0": _set("lyrics.lines.0.first_word", 1),
    "beats out of order": _swap_first_two("tempo.beats"),
    "bars out of order": _swap_first_two("tempo.bars"),
    "lines out of order": _swap_first_two("lyrics.lines"),
    "words out of order": _swap_first_two("lyrics.lines.0.words"),
    "chords out of order": _swap_first_two("harmony.chords"),
    "hits out of order": _swap_first_two("hits"),
    "section ends before it starts": _set("sections.1.end", 4.0),
    "word ends before it starts": _set("lyrics.lines.0.words.0.end", 4.9),
    "voice ends before it starts": _set("voice.0.end", 4.0),
    "bar's first beat past the beats": _set("tempo.bars.7.first_beat", 40),
    "section line past the lines": _set("sections.1.lines", [5]),
    "unreliable beat past the beats": _set("stems.unreliable_beats", [32]),
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_a_mutated_example_fails(name: str) -> None:
    d = example()
    MUTATIONS[name](d)
    errors = validate_dossier(d)
    assert errors, f"{name} passed validation"
    assert all(isinstance(e, str) and e for e in errors)


def test_every_source_of_lyrics_in_the_schema_is_taken() -> None:
    """The worker looks the lyrics up in LRCLIB when Music Assistant has none (2026-12-29); a dossier with them must not be refused."""
    listed = json.loads(SCHEMA.read_text())["properties"]["lyrics"]["properties"]["text_source"]["enum"]
    assert set(listed) == set(TEXT_SOURCES) and "lrclib_lrc" in listed
    for source in listed:
        d = example()
        d["lyrics"]["text_source"] = source
        assert validate_dossier(d) == []


def test_errors_name_the_path() -> None:
    d = example()
    d["tempo"]["beats"][3]["t"] = -1
    errors = validate_dossier(d)
    assert any("tempo.beats.3.t" in e for e in errors), errors


def test_not_an_object() -> None:
    assert validate_dossier([]) and validate_dossier(None) and validate_dossier("x")


def test_integral_floats_count_as_integers_like_json_schema() -> None:
    d = example()
    d["tempo"]["bars"][0]["beats"] = 4.0
    assert validate_dossier(d) == []
    d["tempo"]["bars"][0]["beats"] = 4.5
    assert validate_dossier(d)


def test_the_key_is_the_sha1_of_the_first_uri_outside_the_library() -> None:
    # sha1("spotify://track/0000000000000000000000")[:16], computed independently with hashlib
    import hashlib

    want = hashlib.sha1(b"spotify://track/0000000000000000000000").hexdigest()[:16]
    assert dossier_key(["library://track/1", "spotify://track/0000000000000000000000"]) == want
    assert dossier_key(["library://track/1"]) == hashlib.sha1(b"library://track/1").hexdigest()[:16]
    assert dossier_key([]) is None


async def test_the_store_keeps_one_dossier_per_song_and_an_index(hass: HomeAssistant, hass_storage) -> None:
    store = DossierStore(hass)
    await store.async_load()
    d = example()
    key = dossier_key(d["song"]["uris"])
    assert not store.has(key)
    await store.async_save(key, d)
    assert store.has(key)
    assert hass_storage[f"curtain_studio.dossier.{key}"]["data"] == d
    index = hass_storage["curtain_studio.dossiers"]["data"]["dossiers"][key]
    assert index["song"]["title"] == "Test Song"
    assert index["worker"] == "curtain-studio-worker 0.1.0+0000000"
    assert index["missing"] == [] and index["created"]

    again = DossierStore(hass)
    await again.async_load()
    assert again.has(key)
    assert await again.async_get(key) == d
    assert copy.deepcopy(again.summary())[key]["song"]["artist"] == "Test Artist"
