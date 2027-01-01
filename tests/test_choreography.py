"""Songs' own choreographies (docs/adr/016): the file, the requests, the worker's API and the panel's commands.

`fixtures/choreography/example.csch` was written by the worker itself. It is the contract between the two programs. Songs are invented."""

from __future__ import annotations

import json
import random
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.choreography import (
    FPS,
    LEASE_S,
    MAX_FILE_BYTES,
    NEW,
    PICKED,
    PICTURE_BYTES,
    PLAYLIST,
    SIGNAL_CHOREOGRAPHY,
    STORE_KEY,
    Choreographies,
    ChoreographyError,
    bar_times,
    picture_at,
    read_file,
    song_key,
)
from custom_components.curtain_studio.clock import Track
from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.dossier import DossierStore, dossier_key
from custom_components.curtain_studio.worker_api import API, WORKER_VIEWS, WorkerQueue
from custom_components.curtain_studio.ws_choreography import CHOREOGRAPHY_WS

from .fakes import FakeTime
from .test_worker_api import KEY, SONG, WORKER, add_job, example

EXAMPLE = Path(__file__).parent / "fixtures" / "choreography" / "example.csch"
OTHER = {"title": "Other Song", "artist": "Test Artist", "duration": 20.0, "uris": ["spotify://track/other"]}


def picture_of(n: int) -> bytes:
    """A picture that says its own number."""
    return bytes((n // 256, n % 256, 7)) * 400


def file(song: dict[str, Any] = SONG, *, body: bytes | None = None, version: int = 1, **header: Any) -> bytes:
    count = round(song["duration"] * FPS)
    head = {
        "song": {k: song[k] for k in ("title", "artist", "duration", "uris")}, "pictures": count, "strongest": 4.0, "made": "2026-12-26T12:00:00+01:00",
        "by": "curtain-studio-worker 0.1.0", "designer": "a model", "idea": "A line walks down.", **header,
    }
    text = json.dumps({k: v for k, v in head.items() if v is not None}).encode()
    packed = zlib.compress(b"".join(map(picture_of, range(count))) if body is None else body)
    return b"CSCH" + bytes((version,)) + len(text).to_bytes(4, "big") + text + packed


def track(song: dict[str, Any] = SONG, **changes: Any) -> Track:
    return Track(**{"content_id": song["uris"][0] if song["uris"] else "", "title": song["title"], "artist": song["artist"], "album": "",
                    "duration": song["duration"], **changes})


@pytest.fixture
async def desk(hass: HomeAssistant, hass_storage, hass_client_no_auth, tmp_path):
    """The store with the worker's HTTP API in front of it. Time is virtual."""
    time = FakeTime()
    dossiers = DossierStore(hass)
    await dossiers.async_load()
    store = Choreographies(hass, dossiers, time, directory=str(tmp_path / "choreographies"))
    await store.async_load()
    queue = WorkerQueue(hass, dossiers, time, directory=str(tmp_path / "capture"), choreographies=store)
    await queue.async_load()
    hass.data.setdefault(DOMAIN, {}).update(worker=queue, choreographies=store, dossiers=dossiers)
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    for view in WORKER_VIEWS:
        hass.http.register_view(view())
    for command in CHOREOGRAPHY_WS:
        websocket_api.async_register_command(hass, command)
    client = await hass_client_no_auth()
    return SimpleNamespace(
        time=time, dossiers=dossiers, store=store, queue=queue, client=client, dir=tmp_path / "choreographies",
        headers={"Authorization": f"Bearer {queue.token}", "X-Worker": WORKER},
    )


async def analysed(desk, song: dict[str, Any] = SONG) -> None:
    dossier = example()
    dossier["song"] = {**dossier["song"], **song}
    await desk.dossiers.async_save(dossier_key(song["uris"]), dossier)


# ------------------------------------------------------------------ the file
def test_the_workers_own_file_can_be_read() -> None:
    header, pictures = read_file(EXAMPLE.read_bytes())
    assert header["song"] == {"title": "Example Song", "artist": "Example Artist", "duration": 4.5, "uris": ["example://track/1"]}
    assert header["pictures"] == 68 == len(pictures) / PICTURE_BYTES
    assert header["strongest"] == 2.0 and "zasłonie" in header["idea"]
    assert header["beats"]["times"] == [0.25 + 0.5 * n for n in range(9)] and bar_times(header) == [0.25, 2.25, 4.25]


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"", "not a choreography file"),
        (b"RIFF" + bytes(40), "not a choreography file"),
        (file(version=2), "version 2"),
        (file()[:30], "cut off"),
        (file(strongest=None), "strongest"),
        (file(made="yesterday"), "made is not a time"),
        (file(body=b"".join(map(picture_of, range(269)))), "holds another number"),
        (file(body=b"".join(map(picture_of, range(271)))), "holds another number"),
        (file(body=bytes(50_000_000)), "holds another number"),
        (file()[:-20], "holds another number"),
        (file({**SONG, "duration": 1000.0}, body=b""), "duration"),
        (file({**SONG, "title": ""}), "title"),
    ],
)
def test_a_wrong_file_is_refused_with_the_reason(data: bytes, why: str) -> None:
    with pytest.raises(ChoreographyError, match=why):
        read_file(data)


def test_the_number_of_pictures_has_to_fit_the_song() -> None:
    song = {**SONG, "duration": 18.04}  # 270.6 pictures
    for count, fits in ((269, False), (270, True), (271, True), (272, True), (273, False)):
        data = file(song, body=bytes(count * PICTURE_BYTES), pictures=count)
        if fits:
            assert read_file(data)[0]["pictures"] == count
        else:
            with pytest.raises(ChoreographyError, match="does not fit"):
                read_file(data)


def test_unknown_fields_are_ignored() -> None:
    assert "future" not in read_file(file(future=1))[0]


def test_the_nearest_picture_belongs_to_a_moment() -> None:
    pictures = b"".join(map(picture_of, range(300)))
    for position, n in ((0, 0), (0.03, 0), (0.04, 1), (10, 150), (10.03, 150), (10.04, 151), (-3, 0), (99, 299)):
        assert bytes(picture_at(pictures, position)) == picture_of(n), position


# ------------------------------------------------------------------ which song
@pytest.mark.parametrize(
    ("playing", "found"),
    [
        ({}, True),
        ({"title": "Something else"}, True),  # the URI says it
        ({"content_id": "tidal://track/9"}, True),
        ({"content_id": "tidal://track/9", "duration": 19.9}, True),
        ({"content_id": "tidal://track/9", "duration": 20.1}, False),  # another recording
        ({"content_id": "tidal://track/9", "duration": None}, False),
        ({"content_id": "tidal://track/9", "title": "test  SONG!"}, True),
        ({"content_id": "tidal://track/9", "title": "Test Song (Live)"}, False),
        ({"content_id": "tidal://track/9", "artist": "Test Artist, Someone"}, True),
        ({"content_id": "tidal://track/9", "artist": "Someone"}, False),
        ({"content_id": "", "title": "", "artist": "", "duration": 18.0}, False),
    ],
)
async def test_a_choreography_belongs_to_one_recording(desk, playing: dict[str, Any], found: bool) -> None:
    key = await desk.store.store(file())
    assert desk.store.find(track(**playing)).id == (key if found else None)


async def test_a_choreography_without_a_uri_plays_for_the_same_recording(desk) -> None:
    """The four songs the owner approved were made from files, before Music Assistant knew them."""
    song = {**SONG, "uris": []}
    key = await desk.store.store(file(song))
    assert key == song_key(song) and desk.store.find(track()).id == key
    await desk.time.advance(1)
    own = await desk.store.store(file())  # made for this very track: it comes first, and stays so
    await desk.time.advance(1)
    await desk.store.store(file(song))
    assert own == KEY and desk.store.find(track()).id == own


# ------------------------------------------------------------------ requests
async def test_a_request_waits_for_the_analysis(desk) -> None:
    key = await desk.store.request(SONG, "  calmer  ")
    assert key == KEY and desk.store.line(key) == "Waiting for you to play the song from start to end in Music Assistant, not in the Spotify app."
    desk.store.records_live = lambda: True  # a listener records songs from the Spotify app
    assert desk.store.line(key) == "Waiting for you to play the song from start to end."
    desk.store.records_live = lambda: False
    assert await desk.store.next(WORKER) is None
    await analysed(desk)
    assert desk.store.line(key) == "Waiting for the worker."
    got = await desk.store.next(WORKER)
    assert got == {"key": KEY, "song": {k: SONG[k] for k in ("title", "artist", "duration", "uris")}, "note": "calmer", "lease_s": LEASE_S}
    assert desk.store.line(key).startswith("Being designed")
    assert await desk.store.next(WORKER) is None


async def test_a_request_for_the_playlist_finds_the_analysis_of_another_release(desk) -> None:
    """2026-12-30: his playlist had the album's version of songs that were analysed as singles. They waited for one more play, and each would
    then have cost a second design."""
    await analysed(desk)
    desk.store.playlist_limit = lambda: 10
    album = {**SONG, "uris": ["tidal://track/album"], "duration": SONG["duration"] + 0.5}
    waiting = await desk.store.request(album, by=PLAYLIST)
    assert waiting != KEY
    assert (await desk.store.next(WORKER))["key"] == KEY
    assert waiting not in desk.store.songs and desk.store.songs[KEY]["request"]["by"] == PLAYLIST
    await desk.store.store(file())
    again = await desk.store.request(album, by=PLAYLIST)  # it has one already
    assert await desk.store.next(WORKER) is None and again not in desk.store.songs


@pytest.mark.parametrize("artist", ["Guest / {}", "{} / Another Guest", "{}, Another Guest", "Another Guest & {}"])
async def test_the_analysis_is_found_when_another_release_lists_other_artists(desk, artist: str) -> None:
    """2026-12-30: the playlist named the guests of two songs in another order, or other guests. The songs were recorded and analysed, and still waited
    for a play."""
    await analysed(desk, {**SONG, "artist": f"{SONG['artist']} / Guest"})
    desk.store.playlist_limit = lambda: 10
    waiting = await desk.store.request({**SONG, "artist": artist.format(SONG["artist"]), "uris": ["tidal://track/album"]}, by=PLAYLIST)
    assert (await desk.store.next(WORKER))["key"] == KEY and waiting not in desk.store.songs


async def test_the_place_comes_from_the_analysis_that_the_choreography_was_made_from(desk) -> None:
    """2026-12-30: a song had two analyses, of a single and of an album. The one from the album began 1.5 s earlier and fitted the reported length better.
    So the place in the song came from it, and the lights were a whole bar off."""
    await analysed(desk)
    album = {**SONG, "uris": ["tidal://track/album"], "duration": SONG["duration"] - 0.4}
    earlier = example()
    earlier["song"] = {**earlier["song"], **album}
    for bar in earlier["tempo"]["bars"]:
        bar["start"] = round(bar["start"] + 0.1, 3)
    await desk.dossiers.async_save(dossier_key(album["uris"]), earlier)
    await desk.store.request(SONG)
    await desk.store.next(WORKER)
    await desk.store.store(file())
    track = Track("", SONG["title"], SONG["artist"], "", album["duration"], "spotify_connect://audio_source/x")

    async def bands(key: str) -> bytes:
        return key.encode()

    found, bars = await desk.store.measured(track, bands), await desk.store.analysed_bars(track)
    assert found.bands == KEY.encode() and found.bars == bars
    await desk.store.switch(KEY, False)  # without its choreography, the length decides
    assert (await desk.store.measured(track, bands)).bands == dossier_key(album["uris"]).encode()
    assert await desk.store.analysed_bars(track) != bars


async def test_a_request_does_not_take_the_analysis_of_another_song(desk) -> None:
    await analysed(desk)
    desk.store.playlist_limit = lambda: 10
    longer = await desk.store.request({**SONG, "uris": ["tidal://track/long"], "duration": SONG["duration"] + 9}, by=PLAYLIST)
    his = await desk.store.request({**SONG, "uris": ["tidal://track/his"]})  # he asked for exactly this release
    assert await desk.store.next(WORKER) is None and {longer, his} <= set(desk.store.songs)


async def test_a_failed_design_is_not_tried_again_for_another_release(desk) -> None:
    await analysed(desk)
    desk.store.playlist_limit = lambda: 10
    await desk.store.request(SONG, by=PLAYLIST)
    await desk.store.next(WORKER)
    await desk.store.fail(KEY, "No.")
    await desk.store.request({**SONG, "uris": ["tidal://track/album"]}, by=PLAYLIST)
    assert await desk.store.next(WORKER) is None and desk.store.line(KEY) == "Not made: No."


async def test_the_oldest_request_comes_first(desk) -> None:
    await analysed(desk)
    await analysed(desk, OTHER)
    await desk.store.request(OTHER)
    await desk.time.advance(5)
    await desk.store.request(SONG)
    assert [(await desk.store.next(WORKER))["key"] for _ in range(2)] == [dossier_key(OTHER["uris"]), KEY]


async def test_a_design_is_tried_once(desk) -> None:
    """Every design uses up the owner's paid limit, so a lost one is not started again by itself."""
    await analysed(desk)
    await desk.store.request(SONG)
    await desk.store.next(WORKER)
    await desk.time.advance(LEASE_S - 1)
    assert await desk.store.next(WORKER) is None and desk.store.line(KEY).startswith("Being designed")
    await desk.time.advance(2)
    assert await desk.store.next(WORKER) is None
    assert desk.store.line(KEY) == "Not made: The worker sent no choreography within 3 hours. Check that it runs, then try again."
    await desk.store.request_again(KEY)  # only he can
    assert (await desk.store.next(WORKER))["key"] == KEY
    await desk.store.fail(KEY, "The lines were blurred.")
    assert await desk.store.next(WORKER) is None and desk.store.line(KEY) == "Not made: The lines were blurred."


async def test_a_second_request_for_the_same_song_is_refused(desk) -> None:
    await desk.store.request(SONG)
    with pytest.raises(ValueError, match="already asked for"):
        await desk.store.request(SONG)


@pytest.mark.parametrize(("change", "why"), [({"title": ""}, "title or length"), ({"duration": None}, "title or length"), ({"duration": 901.0}, "15 minutes")])
async def test_a_song_that_cannot_get_one_is_refused_at_once(desk, change: dict[str, Any], why: str) -> None:
    with pytest.raises(ValueError, match=why):
        await desk.store.request({**SONG, **change})
    assert desk.store.songs == {}


async def test_the_old_choreography_stays_until_the_new_one_arrives(desk) -> None:
    await desk.store.store(file(idea="The first."))
    await analysed(desk)
    await desk.store.request_again(KEY, "More red.")
    assert desk.store.find(track()).id == KEY
    await desk.store.next(WORKER)
    await desk.store.fail(KEY, "No.")
    assert desk.store.find(track()).id == KEY and desk.store.songs[KEY]["made"]["idea"] == "The first."
    await desk.store.switch(KEY, False)
    assert desk.store.find(track()).id is None and desk.store.line(KEY) == "Not made: No."
    await desk.store.store(file(idea="The second."))
    assert desk.store.find(track()).id == KEY and desk.store.songs[KEY]["made"]["idea"] == "The second."
    assert desk.store.line(KEY) == "Plays with the song."


async def test_a_request_can_be_taken_back(desk) -> None:
    await analysed(desk)
    await desk.store.request(SONG)
    await desk.store.cancel(KEY)
    assert await desk.store.next(WORKER) is None and desk.store.songs == {}
    await desk.store.request(SONG)
    await desk.store.next(WORKER)
    await desk.store.cancel(KEY)
    assert await desk.store.store(file()) == KEY  # it was under way and is paid for
    assert desk.store.find(track()).id == KEY


def design(designer: str, made: str, n: int) -> bytes:
    """One of several choreographies for SONG. Its first picture says which."""
    return file(made=made, designer=designer, body=picture_of(n) + file_pictures()[1200:])


def file_pictures() -> bytes:
    return read_file(file())[1]


async def test_a_song_keeps_all_its_choreographies_and_the_owner_switches_between_them(hass: HomeAssistant, desk) -> None:
    """Question of the owner (2027-01-01): "if I generate it once more, will I see two own choreographies and be able to switch?" The new one replaced the
    old one until then, and nobody could make that one again."""
    told = []
    async_dispatcher_connect(hass, SIGNAL_CHOREOGRAPHY, lambda key, change: told.append(change))

    async def plays() -> int:
        pictures = await desk.store.pictures(KEY)
        return pictures[0] * 256 + pictures[1]

    def there() -> list[tuple[str, str]]:
        return [(v["id"][:4], v["designer"]) for v in desk.store.status()[0]["versions"]]

    await desk.store.store(design("maker-a", "2026-12-28T20:00:00+01:00", 1))
    assert there() == [("own", "maker-a")]
    await desk.store.store(design("maker-a", "2026-12-28T20:00:00+01:00", 1))  # the worker sends it once more
    assert there() == [("own", "maker-a")]
    await desk.time.advance(60)
    await desk.store.store(design("maker-b", "2026-12-30T20:00:00+01:00", 2))
    assert await plays() == 2 and there() == [("own", "maker-b"), ("own-", "maker-a")]
    first = desk.store.status()[0]["versions"][1]["id"]
    assert (await desk.store.pictures(f"{KEY}:{first}"))[:2] == bytes((0, 1))  # for its preview
    told.clear()
    await desk.store.pick(KEY, first)
    assert await plays() == 1 and there() == [("own", "maker-a"), ("own-", "maker-b")]
    assert told == [NEW, PICKED] and desk.store.choice(KEY).plays == "own"  # a song that plays changes at once
    assert len(list(desk.dir.glob("*.csch"))) == 2
    with pytest.raises(ValueError, match="no such choreography"):
        await desk.store.pick(KEY, first)  # it is the song's own one now

    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    assert [v["designer"] for v in again.status()[0]["versions"]] == ["maker-a", "maker-b"] and (await again.pictures(KEY))[:2] == bytes((0, 1))

    await desk.store.delete(KEY)  # the other one takes its place
    assert await plays() == 2 and there() == [("own", "maker-b")] and len(list(desk.dir.glob("*.csch"))) == 1
    await desk.store.delete(KEY)
    assert not desk.store.has(KEY) and list(desk.dir.iterdir()) == []


async def test_all_choreographies_of_a_song_move_with_it_when_it_gets_its_uri(desk) -> None:
    by_hand = {**SONG, "uris": []}
    for n, made in enumerate(("2026-12-28T20:00:00+01:00", "2026-12-29T20:00:00+01:00", "2026-12-30T20:00:00+01:00")):
        await desk.store.store(file(by_hand, made=made, designer=f"maker-{n}"))  # in one second, so their ids must not be the same
    await desk.store.adopt(track(), SONG["uris"])
    (song,) = [s for s in desk.store.status() if s["key"] == KEY]
    assert [v["designer"] for v in song["versions"]] == ["maker-2", "maker-1", "maker-0"]
    assert all([await desk.store.pictures(KEY if v["id"] == "own" else f"{KEY}:{v['id']}") for v in song["versions"]])
    assert len(list(desk.dir.iterdir())) == 3


async def test_a_song_whose_measurements_are_lost_is_recorded_again(desk) -> None:
    await analysed(desk)
    assert desk.queue.blocked(KEY) == "This song already has a dossier."
    await desk.store.request(SONG)
    await desk.store.next(WORKER)
    assert await desk.store.fail(KEY, "no measurements", record_again=True)
    assert desk.store.line(KEY) == (
        "This song's measurements are missing. Play it again from start to end in Music Assistant, not in the Spotify app to record it once more.")
    assert await desk.store.next(WORKER) is None
    assert desk.queue.blocked(KEY) is None
    assert desk.store.step(KEY) == "play"
    job = await add_job(desk.queue)
    await desk.queue.next_job(WORKER)
    assert desk.store.step(KEY) == "wait"  # it has played, and its recording is analysed now
    await desk.queue.result(job["job_id"], {**example(), "song": {**example()["song"], "uris": SONG["uris"]}})
    assert desk.queue.blocked(KEY) == "This song already has a dossier."
    assert (await desk.store.next(WORKER))["key"] == KEY
    assert desk.store.step(KEY) == "design"
    await desk.store.fail(KEY, "Too bright.")
    assert desk.store.step(KEY) == "failed" and desk.store.status()[0]["step"] == "failed"
    await desk.store.store(file())
    assert desk.store.step(KEY) is None


async def test_the_list_says_what_the_recorder_does_with_a_song(desk) -> None:
    """On 2026-12-30, songs that played from start to end only waited there "for you to play the song", and one that played said so too."""
    await desk.store.request(SONG)
    now = SimpleNamespace(recording=False, why=None)
    desk.store.captures = SimpleNamespace(is_recording=lambda _song: now.recording, why_not=lambda _song: now.why)
    desk.store.records_live = lambda: True
    assert desk.store.line(KEY) == "Waiting for you to play the song from start to end."
    now.why = "The song ended 90 s early."
    assert desk.store.line(KEY) == "The last recording failed. The song ended 90 s early. Play it again from start to end."
    now.recording = True
    assert desk.store.line(KEY) == "Recording now. Let the song play to the end."
    await add_job(desk.queue)
    assert desk.store.line(KEY) == "Recorded. Waiting for the worker to analyse it."


async def test_the_list_says_how_far_the_recording_is(desk) -> None:
    await desk.store.request(SONG)
    job = await add_job(desk.queue)
    assert desk.store.line(KEY) == "Recorded. Waiting for the worker to analyse it."
    await desk.queue.next_job(WORKER)
    assert desk.store.line(KEY) == "Analysing the song."
    await desk.queue.fail(job["job_id"], "The words did not fit.")
    assert desk.store.line(KEY) == "Waiting for you to play the song from start to end in Music Assistant, not in the Spotify app."
    for _ in range(2):
        job = await add_job(desk.queue)
        await desk.queue.next_job(WORKER)
        await desk.queue.fail(job["job_id"], "The words did not fit.")
    assert "stopped trying after 3 attempts" in desk.store.line(KEY) and desk.queue.blocked(KEY)
    await desk.store.cancel(KEY)
    await desk.store.request(SONG)  # he wants it: the song may be recorded again
    assert desk.queue.blocked(KEY) is None and desk.store.line(KEY) == "Waiting for you to play the song from start to end in Music Assistant, not in the Spotify app."


async def test_everything_is_there_after_a_restart(hass: HomeAssistant, desk) -> None:
    await desk.store.store(file())
    await desk.store.request(OTHER, "blue")
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    assert again.songs == desk.store.songs
    assert bytes(picture_at(await again.pictures(KEY), 2.0)) == picture_of(30)


def stored_by_2_17(song: dict[str, Any] = SONG, **fields: Any) -> dict[str, Any]:
    """An entry as 2.17.0 wrote it: these four fields and no more."""
    made = {
        "stored": "2026-12-26T11:05:00+00:00", "bytes": 9000, "made": "2026-12-26T12:00:00+01:00", "by": "curtain-studio-worker 0.1.0", "designer": "a model",
        "idea": "A line walks down.", "strongest": 4.0, "pictures": round(song["duration"] * FPS),
    }
    return {"song": {k: song[k] for k in ("title", "artist", "duration", "uris")}, "on": True, "made": made, "request": None, **fields}


def request_of_2_17(**fields: Any) -> dict[str, Any]:
    return {"state": "waiting", "asked": "2026-12-26T10:00:00+00:00", "note": "calmer", "worker": None, "lease_until": None, "reason": None,
            "record_again": False, **fields}


async def test_what_2_17_stored_is_still_there(hass: HomeAssistant, desk, hass_storage) -> None:
    """Its entries have no universal, pick or picked, its requests do not say who asked, and there is nothing beside the songs."""
    await analysed(desk, OTHER)
    third, fourth = ({**SONG, "title": t, "uris": [f"spotify://track/{t}"]} for t in ("third", "fourth"))
    songs = {
        KEY: stored_by_2_17(on=False),
        dossier_key(OTHER["uris"]): stored_by_2_17(OTHER, made=None, request=request_of_2_17()),
        dossier_key(third["uris"]): stored_by_2_17(third, request=request_of_2_17(state="failed", reason="The lines were blurred.")),
        dossier_key(fourth["uris"]): stored_by_2_17(fourth),
    }
    hass_storage[STORE_KEY] = {"version": 1, "minor_version": 1, "key": STORE_KEY, "data": {"songs": songs}}
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    assert {k: {f: e[f] for f in ("song", "on", "made", "request")} for k, e in again.songs.items()} == songs
    assert [again.find(track(s)).id for s in (SONG, OTHER, third, fourth)] == [None, None, dossier_key(third["uris"]), dossier_key(fourth["uris"])]
    assert again.line(KEY) == "Switched off." and again.line(dossier_key(third["uris"])) == "Not made: The lines were blurred."
    assert len(again.status()) == 4
    assert (await again.next(WORKER))["note"] == "calmer"  # his own request: no limit holds it back


async def test_a_lost_file_is_reported(hass: HomeAssistant, desk) -> None:
    await desk.store.store(file())
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    (desk.dir / f"{KEY}.csch").unlink()
    with pytest.raises(ChoreographyError, match="cannot be read"):
        await again.pictures(KEY)


async def test_only_the_last_two_songs_stay_in_memory(desk) -> None:
    for k in range(4):
        await desk.store.store(file({**SONG, "uris": [f"spotify://track/{k}"]}))
    assert len(desk.store._pictures) == 2


# ------------------------------------------------------------------ the worker's API
@pytest.mark.parametrize(("method", "path"), [
    ("get", "choreographies/next"), ("post", "choreographies"), ("post", f"choreographies/{KEY}/fail"), ("get", "jobs/none/cover"),
])
async def test_every_request_needs_the_token(desk, method: str, path: str) -> None:
    response = await getattr(desk.client, method)(f"{API}/{path}", headers={"Authorization": "Bearer wrong", "X-Worker": WORKER})
    assert response.status == 401


async def test_from_a_request_to_the_choreography(desk) -> None:
    url = f"{API}/choreographies"
    assert (await desk.client.get(f"{url}/next", headers=desk.headers)).status == 204
    await analysed(desk)
    await desk.store.request(SONG)
    response = await desk.client.get(f"{url}/next", headers=desk.headers)
    assert response.status == 200 and (await response.json())["key"] == KEY
    wrong = await desk.client.post(url, headers=desk.headers, data=file()[:-20])
    assert wrong.status == 400 and "another number" in (await wrong.json())["errors"][0]
    assert desk.store.find(track()).id is None and not list(desk.dir.glob("*"))
    right = await desk.client.post(url, headers=desk.headers, data=file())
    assert right.status == 200 and await right.json() == {"stored": KEY}
    assert (desk.dir / f"{KEY}.csch").read_bytes() == file() and [p.name for p in desk.dir.iterdir()] == [f"{KEY}.csch"]


async def test_a_file_of_a_long_song_gets_through(desk) -> None:
    """Home Assistant's own limit for a request is 16 MB; a choreography may have 12."""
    noise = random.Random(1).randbytes(120 * FPS * PICTURE_BYTES)
    song = {**SONG, "duration": 120.0}
    data = file(song, body=noise)
    assert len(data) > 2_000_000
    response = await desk.client.post(f"{API}/choreographies", headers=desk.headers, data=data)
    assert response.status == 200, await response.text()
    big = await desk.client.post(f"{API}/choreographies", headers=desk.headers, data=bytes(MAX_FILE_BYTES + 1))
    assert big.status == 413


async def test_the_worker_says_why_there_is_none(desk) -> None:
    url = f"{API}/choreographies/{KEY}/fail"
    assert (await desk.client.post(url, headers=desk.headers, json={"reason": "x"})).status == 404
    await analysed(desk)
    await desk.store.request(SONG)
    for body in ({}, {"reason": 5}, {"reason": "x", "record_again": "yes"}, []):
        assert (await desk.client.post(url, headers=desk.headers, json=body)).status == 400
    assert (await desk.client.post(url, headers=desk.headers, json={"reason": "Too bright.", "record_again": False})).status == 200
    assert desk.store.line(KEY) == "Not made: Too bright."


async def test_a_job_brings_the_cover(desk) -> None:
    job = await desk.queue.add_job(
        song=dict(SONG), lyrics={"lrc": None, "plain": None, "language": None}, samples=bytes(4410), sample_rate=44100, start_s=0.0,
        relay_beats=[], palette={"colours": [], "source": "relay"}, cover=b"a picture",
    )
    body = await (await desk.client.get(f"{API}/jobs/next", headers=desk.headers)).json()
    assert body["key"] == KEY and body["cover"] == {"url": f"{API}/jobs/{job['job_id']}/cover"}
    response = await desk.client.get(body["cover"]["url"], headers=desk.headers)
    assert response.status == 200 and await response.read() == b"a picture"
    kept = Path(desk.queue.dir)
    await desk.queue.prune()
    assert len(list(kept.iterdir())) == 2  # the recording and the cover
    await desk.queue.fail(job["job_id"], "broken")
    while desk.queue.data["jobs"]:
        await desk.queue.next_job(WORKER)
        await desk.queue.fail(job["job_id"], "broken")
    assert not list(kept.iterdir())
    assert (await desk.client.get(body["cover"]["url"], headers=desk.headers)).status == 404


# ------------------------------------------------------------------ the panel's commands
async def test_the_latest_song_is_on_top(desk) -> None:
    """The times come from two programs in different time zones, so they are compared as moments."""
    await analysed(desk)
    desk.dossiers.index[KEY]["created"] = "2026-12-11T20:59:00+01:00"  # a minute before the request, which was at 20:00 UTC
    await desk.store.request(OTHER)
    third = {**SONG, "title": "Third", "uris": ["spotify://track/3"]}
    await desk.time.advance(5)
    await desk.store.store(file(third))
    assert [s["title"] for s in desk.store.status()] == ["Third", "Other Song", "Test Song"]


async def test_the_panels_commands(hass: HomeAssistant, desk, hass_ws_client) -> None:
    client = await hass_ws_client(hass)

    async def ask(command: str, **fields: Any) -> Any:
        await client.send_json_auto_id({"type": f"curtain_studio/choreographies{command}", **fields})
        reply = await client.receive_json()
        return reply["result"] if reply["success"] else reply["error"]["message"]

    assert await ask("") == {"songs": [], "universal": [], "playing": None}
    assert "does not know this song" in await ask("/request", song_key="nothing")
    assert "song_key or media_player" in await ask("/request")
    await analysed(desk)
    (song,) = (await ask(""))["songs"]
    assert (song["key"], song["title"], song["line"], song["analysed"], song["made"], song["request"]) == (KEY, "Test Song", "Analysed. It has no choreography of its own yet.", True, None, None)
    assert await ask("/request", song_key=KEY, note="More red.") == {"key": KEY, "line": "Waiting for the worker."}
    (song,) = (await ask(""))["songs"]
    assert song["request"]["note"] == "More red." and song["request"]["state"] == "waiting"
    assert await ask("/cancel", song_key=KEY) == {}
    assert "does not know" in await ask("/switch", song_key=KEY, on=False)
    await desk.store.store(file())
    assert await ask("/switch", song_key=KEY, on=False) == {}
    (song,) = (await ask(""))["songs"]
    assert song["on"] is False and song["line"] == "Switched off." and song["made"]["designer"] == "a model"
    assert "does not exist" in await ask("/request", media_player="media_player.nobody")


async def test_a_song_that_fades_into_the_next_one_keeps_its_choreography(desk) -> None:
    """The Spotify app's songs are reported up to 12 s shorter then (docs/adr/021). Of two recordings, the nearer one plays."""
    near, far = {**SONG, "duration": SONG["duration"] + 5}, {**SONG, "duration": SONG["duration"] + 11}
    await desk.store.store(file({**far, "uris": ["spotify://track/far"]}))
    key = await desk.store.store(file({**near, "uris": ["spotify://track/near"]}))
    track = Track("", SONG["title"], SONG["artist"], "", SONG["duration"], "spotify_connect://audio_source/x")
    assert desk.store.find(track).id == key
