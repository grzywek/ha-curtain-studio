"""Copies of the songs' measurements, which both workers can fetch (docs/adr/020, measurements.py). Songs are invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from yarl import URL

from custom_components.curtain_studio.dossier import dossier_key
from custom_components.curtain_studio.measurements import KEPT_MEASUREMENTS, MAX_MEASUREMENTS_BYTES, Measurements
from custom_components.curtain_studio.worker_api import API, WorkerQueue

from .test_choreography import OTHER, analysed, desk, track  # noqa: F401 - desk is a fixture
from .test_stand_in import call
from .test_worker_api import KEY, SONG, WORKER

OTHER_KEY = dossier_key(OTHER["uris"])
ZIP = b"PK\x03\x04" + bytes(range(200))


def index(desk, count: int) -> list[dict[str, Any]]:  # noqa: F811
    """`count` analysed songs, the first one analysed first."""
    songs = [{**SONG, "title": f"Song {n}", "uris": [f"spotify://track/n{n}"]} for n in range(count)]
    for n, song in enumerate(songs):
        desk.dossiers.index[dossier_key(song["uris"])] = {"song": song, "created": f"2026-11-{n // 24 + 1:02}T{n % 24:02}:00:00+00:00"}
    return songs


def copies(desk) -> set[str]:  # noqa: F811
    return {p.name.removesuffix(".zip") for p in desk.queue.measurements.dir.iterdir()}


async def test_a_songs_measurements_are_kept_and_given_out(desk) -> None:  # noqa: F811
    await analysed(desk)
    assert (await call(desk, "get", f"songs/{KEY}")).status == 404
    stored = await call(desk, "put", f"songs/{KEY}", data=ZIP)
    assert stored.status == 200 and await stored.json() == {"stored": KEY}
    got = await call(desk, "get", f"songs/{KEY}", stand_in=True)
    assert got.status == 200 and await got.read() == ZIP
    assert got.headers["Content-Type"] == "application/zip" and got.headers["Cache-Control"] == "no-store"
    assert (await call(desk, "put", f"songs/{KEY}", data=ZIP + b"new")).status == 200
    assert await (await call(desk, "get", f"songs/{KEY}")).read() == ZIP + b"new"
    assert [p.name for p in desk.queue.measurements.dir.iterdir()] == [f"{KEY}.zip"]  # nothing half-written stays


async def test_a_song_whose_measurements_arrive_late_does_not_have_to_play_again(desk) -> None:  # noqa: F811
    """2026-12-30: the worker asked for the design a second after the analysis was stored, and the measurements came four seconds later."""
    await analysed(desk)
    await desk.store.request(SONG)
    assert await desk.store.next("w") and await desk.store.fail(KEY, "no measurements", record_again=True)
    desk.store.failed[f"{KEY}:sea"] = {"version": "1", "reason": "no measurements"}
    assert desk.store.needs_recording(KEY) and await desk.store.next("w") is None
    assert (await call(desk, "put", f"songs/{KEY}", data=ZIP)).status == 200
    assert not desk.store.needs_recording(KEY) and f"{KEY}:sea" not in desk.store.failed
    assert (await desk.store.next("w"))["key"] == KEY


async def test_a_stand_in_that_gets_no_work_can_still_send_and_fetch_them(desk) -> None:  # noqa: F811
    await analysed(desk)
    await call(desk, "get", "jobs/next")  # the main worker is there
    assert (await call(desk, "put", f"songs/{KEY}", stand_in=True, data=ZIP)).status == 200
    assert (await call(desk, "get", f"songs/{KEY}", stand_in=True)).status == 200


def test_they_are_in_the_cache_folder(hass: HomeAssistant) -> None:
    assert Measurements(hass, None, None).dir == Path(hass.config.path(".cache", "curtain_studio", "measurements"))
    assert WorkerQueue(hass, None).measurements is None


@pytest.mark.parametrize("method", ["get", "put"])
async def test_measurements_need_the_token(desk, method: str) -> None:  # noqa: F811
    response = await getattr(desk.client, method)(f"{API}/songs/{KEY}", headers={"Authorization": "Bearer wrong", "X-Worker": WORKER})
    assert response.status == 401


async def test_measurements_that_are_wrong_are_refused(desk) -> None:  # noqa: F811
    await analysed(desk)
    for body in (b"", b"PK", b"RIFF" + bytes(100), b"PK\x05\x06" + bytes(18)):
        assert (await call(desk, "put", f"songs/{KEY}", data=body)).status == 400, body
    assert (await call(desk, "put", f"songs/{OTHER_KEY}", data=ZIP)).status == 404  # no dossier
    assert not desk.queue.measurements.dir.exists()


async def test_measurements_have_at_most_3_mb(desk) -> None:  # noqa: F811
    await analysed(desk)
    assert MAX_MEASUREMENTS_BYTES == 3_000_000
    most = b"PK\x03\x04" + bytes(MAX_MEASUREMENTS_BYTES - 4)

    async def without_a_length(data: bytes):
        for start in range(0, len(data), 500_000):
            yield data[start : start + 500_000]

    assert (await call(desk, "put", f"songs/{KEY}", data=most + b"x")).status == 413
    assert (await call(desk, "put", f"songs/{KEY}", data=without_a_length(most + b"x"))).status == 413
    assert not desk.queue.measurements.dir.exists()
    assert (await call(desk, "put", f"songs/{KEY}", data=without_a_length(most))).status == 200


@pytest.mark.parametrize("wrong", ["..%2Fsecrets", "..%2F..%2Fsecrets", "%2Fetc%2Fpasswd", "..", ".hidden", "-x", "a.b", "a%00b", "a%0A", "a" * 65, "%C4%85"])
async def test_a_key_never_leads_out_of_the_folder(desk, wrong: str) -> None:  # noqa: F811
    """Home Assistant refuses some of these addresses before Curtain Studio sees them. So the store is asked as well."""
    outside = desk.queue.measurements.dir.parent / "secrets.zip"
    outside.write_bytes(ZIP)
    key = URL("/" + wrong, encoded=True).path[1:]
    desk.dossiers.index[key] = {"song": SONG, "created": "2026-12-01"}  # not even if a dossier had such a key
    address = URL(str(desk.client.make_url("/"))[:-1] + f"{API}/songs/" + wrong, encoded=True)
    for method, refused in (("put", (400,)), ("get", (400, 404))):
        response = await desk.client.session.request(method, address, headers=desk.headers, data=ZIP if method == "put" else None)
        assert response.status in refused, method
    assert await desk.queue.measurements.get(key) is None
    with pytest.raises(ValueError, match="key"):
        await desk.queue.measurements.put(key, b"other")
    assert not desk.queue.measurements.dir.exists() and outside.read_bytes() == ZIP


@pytest.mark.parametrize("key", ["0", "a" * 64, "aB_-9"])
async def test_every_key_that_the_two_programs_agreed_on_works(desk, key: str) -> None:  # noqa: F811
    desk.dossiers.index[key] = {"song": SONG, "created": "2026-12-01"}
    assert (await call(desk, "put", f"songs/{key}", data=ZIP)).status == 200


async def test_the_songs_that_played_last_and_those_with_an_open_request_keep_their_copies(desk) -> None:  # noqa: F811
    assert KEPT_MEASUREMENTS == 150
    songs = index(desk, KEPT_MEASUREMENTS + 6)
    keys = [dossier_key(s["uris"]) for s in songs]
    folder = desk.queue.measurements.dir
    folder.mkdir()
    for key in keys:
        (folder / f"{key}.zip").write_bytes(ZIP)
    await desk.store.has_played(track(songs[0]))  # analysed first, and played last
    for n, state in ((1, "waiting"), (2, "working"), (3, "failed")):
        await desk.store.request(songs[n])
        desk.store.songs[keys[n]]["request"]["state"] = state
    assert (await call(desk, "put", f"songs/{keys[-1]}", data=ZIP)).status == 200
    assert set(keys) - copies(desk) == {keys[3], keys[4], keys[5], keys[6]}


async def test_a_copy_without_a_dossier_stays(desk) -> None:  # noqa: F811
    """No dossier is ever deleted, so one that is missing means that the list of them was lost. That is no reason to delete more."""
    await analysed(desk)
    folder = desk.queue.measurements.dir
    folder.mkdir()
    (folder / "0123456789abcdef.zip").write_bytes(ZIP)
    await call(desk, "put", f"songs/{KEY}", data=ZIP)
    assert copies(desk) == {KEY, "0123456789abcdef"}


async def test_a_folder_that_cannot_be_read_loses_nothing(desk, monkeypatch, caplog) -> None:  # noqa: F811
    keys = [dossier_key(s["uris"]) for s in index(desk, KEPT_MEASUREMENTS + 2)]
    folder = desk.queue.measurements.dir
    folder.mkdir()
    for key in keys[:3]:
        (folder / f"{key}.zip").write_bytes(ZIP)
    listing = Path.iterdir

    def breaks(path: Path):
        found = listing(path)
        yield next(found)
        yield next(found)
        raise OSError("the disk is gone")

    monkeypatch.setattr(Path, "iterdir", breaks)
    assert (await call(desk, "put", f"songs/{keys[-1]}", data=ZIP)).status == 200  # it is stored; only the clean-up failed
    monkeypatch.undo()
    assert copies(desk) == {*keys[:3], keys[-1]} and "the disk is gone" in caplog.text
