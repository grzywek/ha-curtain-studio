"""Universal choreographies and what the owner can do with a song's own one (docs/adr/017): the store and the worker's API.

What they do on the curtain is in test_choreography_plays.py, the panel's commands in test_ws_choreographies.py. Songs are invented."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.choreography import (
    KEPT_SONGS,
    MAX_FILE_BYTES,
    OWN,
    PLAYLIST,
    PICTURE_BYTES,
    SCENE,
    Choreographies,
    ChoreographyError,
)
from custom_components.curtain_studio.dossier import dossier_key
from custom_components.curtain_studio.worker_api import API

from .test_choreography import OTHER, analysed, desk, file, picture_of, track  # noqa: F401 - desk is a fixture
from .test_worker_api import KEY, SONG, WORKER

OTHER_KEY = dossier_key(OTHER["uris"])


def piece(uid: str, version: str = "1", **changes: Any) -> dict[str, Any]:
    return {"id": uid, "name": uid.title(), "version": version, "designer": "a model", "idea": f"The idea of {uid}.", **changes}


TIDE, EMBER, LOOM = piece("tide"), piece("ember"), piece("loom")


def drawing(uid: str, song: dict[str, Any] = SONG, version: str = "1", **header: Any) -> bytes:
    return file(song, universal={"id": uid, "name": uid.title(), "version": version}, **header)


def song(n: int) -> dict[str, Any]:
    return {**SONG, "title": f"Song {n}", "uris": [f"spotify://track/n{n}"], "duration": 2.0}


async def drawn(desk, *uids: str, of: dict[str, Any] = SONG) -> None:  # noqa: F811
    """The worker has these, and drew them for a song."""
    await desk.store.universal_next([piece(u) for u in uids])
    for uid in uids:
        await desk.store.universal_store(drawing(uid, of))


# ------------------------------------------------------------ what the worker draws
async def test_the_worker_draws_what_is_missing_until_nothing_is(desk) -> None:  # noqa: F811
    assert await desk.store.universal_next([TIDE, EMBER]) is None  # no song is analysed yet
    await analysed(desk)
    got = await desk.store.universal_next([TIDE, EMBER])
    assert got == {"key": KEY, "song": {k: SONG[k] for k in ("title", "artist", "duration", "uris")}, "id": "tide", "version": "1"}
    assert await desk.store.universal_store(drawing("tide")) == (KEY, "tide")
    assert (await desk.store.universal_next([TIDE, EMBER]))["id"] == "ember"
    await desk.store.universal_store(drawing("ember"))
    assert await desk.store.universal_next([TIDE, EMBER]) is None
    assert sorted(p.name for p in desk.dir.iterdir()) == [f"{KEY}.ember.csch", f"{KEY}.tide.csch"]


async def test_the_song_that_played_last_is_drawn_first(desk) -> None:  # noqa: F811
    await analysed(desk)
    await analysed(desk, OTHER)
    for entry in desk.dossiers.index.values():
        entry["created"] = "2026-12-10T20:00:00+01:00"  # the day before
    await desk.store.has_played(track(OTHER))
    assert (await desk.store.universal_next([TIDE]))["key"] == OTHER_KEY
    await desk.time.advance(5)
    await desk.store.has_played(track(SONG))
    assert (await desk.store.universal_next([TIDE]))["key"] == KEY


async def test_one_that_is_switched_off_is_not_drawn_and_keeps_its_drawings(desk) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide")
    await desk.store.universal_switch("tide", False)
    await analysed(desk, OTHER)
    assert await desk.store.universal_next([TIDE]) is None
    assert (desk.dir / f"{KEY}.tide.csch").is_file()
    await desk.store.universal_switch("tide", True)
    assert (await desk.store.universal_next([TIDE]))["key"] == OTHER_KEY


async def test_a_changed_program_is_drawn_again_and_its_old_drawing_plays_until_then(desk) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide")
    await desk.store.universal_switch("tide", False)
    assert await desk.store.universal_next([piece("tide", "2")]) is None  # the owner's switch survives the new version
    await desk.store.universal_switch("tide", True)
    got = await desk.store.universal_next([piece("tide", "2")])
    assert (got["id"], got["version"]) == ("tide", "2")
    assert desk.store.find(track()).id == f"{KEY}:tide"
    await desk.store.universal_store(drawing("tide", version="2", body=bytes(270 * PICTURE_BYTES)))
    assert await desk.store.universal_next([piece("tide", "2")]) is None
    assert set(await desk.store.pictures(f"{KEY}:tide")) == {0}  # the new drawing, not the old one from memory


async def test_the_covers_colours_are_drawn_as_strong_as_the_owner_wants(desk) -> None:  # noqa: F811
    """His setting changed: the drawings with the old share are missing. A worker that knows nothing of it gets no endless work."""
    share = [1.0]
    desk.store.cover_share = lambda: share[0]
    await analysed(desk)
    assert "cover" not in await desk.store.universal_next([TIDE])
    await desk.store.universal_store(drawing("tide"))
    assert await desk.store.universal_next([TIDE]) is None
    response = await desk.client.post(f"{API}/universal/next", headers=desk.headers, json={"pieces": [TIDE], "covers": True})
    assert (await response.json())["cover"] == 1.0
    coloured = {"id": "tide", "name": "Tide", "version": "1", "cover": 1.0, "diary": {"variant": "wide", "events": [[0, "Started."], ["x", 1]], "palette": ["#aabbcc", "no"]}}
    await desk.store.universal_store(file(SONG, universal=coloured))
    assert await desk.store.universal_next([TIDE], covers=True) is None
    assert await desk.store.diary(f"{KEY}:tide") == {"variant": "wide", "from_cover": False, "palette": ["#aabbcc"], "events": [[0.0, "Started."]]}
    share[0] = 0.33
    assert (await desk.store.universal_next([TIDE], covers=True))["cover"] == 0.33


async def test_a_drawing_that_does_not_say_its_share_of_the_cover_is_refused(desk) -> None:  # noqa: F811
    """Incident 2026-12-28, the first evening of 2.25.0: the worker left `cover` out of the file. Curtain Studio kept the drawing, took it for an
    old one and asked for it again, once a minute, and no other song got its drawings. A refusal ends that: the worker says that it failed."""
    desk.store.cover_share = lambda: 0.67
    await analysed(desk)
    assert (await desk.store.universal_next([TIDE], covers=True))["cover"] == 0.67
    response = await desk.client.post(f"{API}/universal", headers=desk.headers, data=drawing("tide"))
    assert response.status == 400 and "universal.cover is missing" in (await response.json())["errors"][0]
    assert await desk.store.universal_fail(KEY, "tide", "1", "Home Assistant refused the drawing")
    assert await desk.store.universal_next([TIDE], covers=True) is None


async def test_choreographies_that_the_worker_does_not_name_any_more_are_forgotten(desk) -> None:  # noqa: F811
    await analysed(desk)
    await desk.store.store(file())
    await drawn(desk, "tide", "ember")
    await desk.store.universal_next([EMBER])
    assert list(desk.store.universal) == ["ember"]
    assert sorted(p.name for p in desk.dir.iterdir()) == [f"{KEY}.csch", f"{KEY}.ember.csch"]


async def test_only_the_songs_that_played_last_keep_their_drawings(desk) -> None:  # noqa: F811
    """The one that has gone unplayed the longest loses them. Its own choreography was paid for and stays."""
    assert KEPT_SONGS == 40  # four drawings of a 4-minute song take 4.3 MB, and Home Assistant's backups contain them
    await desk.store.universal_next([TIDE])
    for n in range(KEPT_SONGS):
        await analysed(desk, song(n))
        await desk.store.universal_store(drawing("tide", song(n)))
        await desk.time.advance(1)
        await desk.store.has_played(track(song(n)))
    await desk.store.store(file(song(0)))
    await desk.store.store(file(song(1)))
    assert len(list(desk.dir.glob("*.tide.csch"))) == KEPT_SONGS
    await desk.time.advance(1)
    await desk.store.has_played(track(song(0)))  # now song 1 is the oldest
    await analysed(desk, song(KEPT_SONGS))
    await desk.time.advance(1)
    await desk.store.has_played(track(song(KEPT_SONGS)))
    gone, kept = dossier_key(song(1)["uris"]), dossier_key(song(0)["uris"])
    assert not (desk.dir / f"{gone}.tide.csch").exists() and (desk.dir / f"{gone}.csch").is_file()
    assert desk.store.find(track(song(1))).id == gone
    assert (desk.dir / f"{kept}.tide.csch").is_file() and len(list(desk.dir.glob("*.tide.csch"))) == KEPT_SONGS - 1
    assert (await desk.store.universal_next([TIDE]))["key"] == dossier_key(song(KEPT_SONGS)["uris"])
    await desk.store.universal_store(drawing("tide", song(KEPT_SONGS)))
    assert await desk.store.universal_next([TIDE]) is None  # the song that is one too many is not drawn again and again


async def test_a_song_that_no_file_can_be_made_for_does_not_hold_up_the_others(desk) -> None:  # noqa: F811
    await analysed(desk)
    long = {**OTHER, "duration": 1000.0}
    await analysed(desk, long)
    await desk.store.has_played(track(long))
    assert (await desk.store.universal_next([TIDE]))["key"] == KEY


async def test_a_drawing_that_failed_waits_for_a_new_analysis_or_a_new_version(desk) -> None:  # noqa: F811
    await analysed(desk)
    await desk.store.universal_next([TIDE])
    assert await desk.store.universal_fail(KEY, "tide", "1", "It fell over.")
    assert await desk.store.universal_next([TIDE]) is None
    assert desk.store.choice(KEY).plays == SCENE
    assert "couldn't draw it: It fell over." in desk.store.status()[0]["unavailable"]["tide"]
    assert (await desk.store.universal_next([piece("tide", "2")]))["version"] == "2"
    assert await desk.store.universal_next([TIDE]) is None
    await desk.store.recorded(KEY)
    assert (await desk.store.universal_next([TIDE]))["id"] == "tide"


# ------------------------------------------------------------ which one plays
async def test_automatic_takes_the_own_one_then_a_universal_one_then_the_scene(desk) -> None:  # noqa: F811
    await analysed(desk)
    assert desk.store.find(track()) == (None, None, "")
    await drawn(desk, "tide")
    assert desk.store.find(track()).id == f"{KEY}:tide"
    await desk.store.store(file())
    assert desk.store.find(track()).id == KEY
    await desk.store.switch(KEY, False)
    assert desk.store.find(track()).id == f"{KEY}:tide"
    await desk.store.universal_switch("tide", False)
    assert desk.store.find(track()).plays == SCENE


async def test_automatic_gives_a_song_the_same_one_each_time_and_other_songs_others(hass: HomeAssistant, desk) -> None:  # noqa: F811
    uids = ("tide", "ember", "loom", "reef")
    await desk.store.universal_next([piece(u) for u in uids])
    for n in range(12):
        for uid in uids:
            await desk.store.universal_store(drawing(uid, song(n)))
    first = [desk.store.find(track(song(n))).plays for n in range(12)]
    assert len(set(first)) >= 3
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    assert [again.find(track(song(n))).plays for n in range(12)] == first
    out = first[0]
    await desk.store.universal_switch(out, False)
    now = [desk.store.find(track(song(n))).plays for n in range(12)]
    assert all(b == a or a == out for a, b in zip(first, now, strict=True)) and out not in now  # the others keep theirs


async def test_the_owners_choice_plays(desk) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide", "ember")
    await desk.store.store(file())
    for pick, plays in (("ember", "ember"), ("tide", "tide"), (SCENE, SCENE), (OWN, OWN), (None, OWN)):
        await desk.store.pick(KEY, pick)
        assert desk.store.find(track()).plays == plays and desk.store.find(track()).why == ""
    with pytest.raises(ValueError, match="does not know this choreography"):
        await desk.store.pick(KEY, "nothing")
    with pytest.raises(ValueError, match="does not know this song"):
        await desk.store.pick("nothing", SCENE)


async def test_a_choice_that_cannot_play_falls_back_to_automatic_and_says_why(desk) -> None:  # noqa: F811
    await analysed(desk)
    await desk.store.universal_next([TIDE, EMBER])
    await desk.store.universal_store(drawing("tide"))
    await desk.store.pick(KEY, "ember")
    assert desk.store.find(track()) == (f"{KEY}:tide", "ember", "The worker hasn't drawn it for this song yet. It does so when your computer is on.")
    await desk.store.universal_store(drawing("ember"))
    assert desk.store.find(track()) == (f"{KEY}:ember", "ember", "")
    await desk.store.universal_switch("ember", False)
    assert desk.store.find(track()) == (f"{KEY}:tide", "ember", "It is switched off.")
    await desk.store.universal_next([TIDE])
    assert desk.store.find(track()) == (f"{KEY}:tide", "ember", "The worker no longer has it.")
    await desk.store.pick(KEY, OWN)
    assert desk.store.find(track()) == (f"{KEY}:tide", OWN, "This song has no choreography of its own.")


async def test_a_lost_drawing_is_made_again_and_automatic_goes_on(hass: HomeAssistant, desk) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide")
    await desk.store.store(file())
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    for name in (f"{KEY}.csch", f"{KEY}.tide.csch"):
        (desk.dir / name).write_bytes(b"broken")
    with pytest.raises(ChoreographyError, match="cannot be read"):
        await again.pictures(KEY)
    assert again.find(track()).id == f"{KEY}:tide" and again.has(KEY)  # his own one is reported and stays in the list
    with pytest.raises(ChoreographyError, match="cannot be read"):
        await again.pictures(f"{KEY}:tide")
    assert again.find(track()).id is None
    assert (await again.universal_next([TIDE]))["id"] == "tide"
    again.try_again(track())
    assert again.find(track()).id == KEY


async def test_a_uri_belongs_to_one_song_only(desk) -> None:  # noqa: F811
    """`library://track/4` is the beginning of `library://track/42`, which is another song."""
    await desk.store.store(file({**SONG, "uris": ["library://track/4"]}))
    assert desk.store.find(track(content_id="library://track/42", title="Another")).id is None
    assert desk.store.find(track(content_id="library://track/4", title="Another")).id is not None


async def test_everything_about_universal_ones_is_there_after_a_restart(hass: HomeAssistant, desk) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide")
    await desk.store.pick(KEY, SCENE)
    await desk.store.has_played(track())
    await desk.store.universal_fail(KEY, "tide", "9", "No.")
    await desk.store.universal_switch("tide", False)
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    for field in ("songs", "universal", "played", "failed", "moved"):
        assert getattr(again, field) == getattr(desk.store, field), field


async def test_a_store_from_before_universal_ones_still_loads(hass: HomeAssistant, desk, hass_storage) -> None:  # noqa: F811
    await desk.store.store(file())
    stored = hass_storage["curtain_studio.choreographies"]
    entry = stored["data"]["songs"][KEY]
    stored["data"] = {"songs": {KEY: {k: entry[k] for k in ("song", "on", "made", "request")}}}
    again = Choreographies(hass, desk.dossiers, desk.time, directory=str(desk.dir))
    await again.async_load()
    assert again.find(track()).id == KEY and again.songs[KEY]["universal"] == {} and again.universal == {}


# ------------------------------------------------------------ a song's own one
async def test_a_deleted_choreography_is_gone_and_the_song_plays_as_automatic(desk) -> None:  # noqa: F811
    await analysed(desk)
    await drawn(desk, "tide")
    await desk.store.store(file())
    await desk.store.pick(KEY, OWN)
    await desk.store.request_again(KEY, "calmer")
    await desk.store.delete(KEY)
    assert desk.store.find(track()) == (f"{KEY}:tide", None, "")
    assert [p.name for p in desk.dir.iterdir()] == [f"{KEY}.tide.csch"]
    assert desk.store.songs[KEY]["request"]["note"] == "calmer"  # what he asked for still comes
    with pytest.raises(ValueError, match="has no choreography"):
        await desk.store.delete(KEY)
    await desk.store.store(file(OTHER))
    await desk.store.delete(OTHER_KEY)
    assert OTHER_KEY not in desk.store.songs


HAND = {**SONG, "uris": []}


async def test_one_sent_by_hand_takes_on_its_songs_uris(desk) -> None:  # noqa: F811
    old = await desk.store.store(file(HAND))
    await desk.store.request_again(old, "calmer")
    await desk.store.pick(old, OWN)
    assert desk.store.without_uris(track()) == [old] and desk.store.without_uris(track(title="Another")) == []
    assert desk.store.without_uris(track(duration=30.0)) == []  # another recording
    await desk.store.adopt(track(), SONG["uris"])
    assert list(desk.store.songs) == [KEY] and desk.store.find(track()) == (KEY, OWN, "")
    assert desk.store.songs[KEY]["song"]["uris"] == SONG["uris"] and desk.store.songs[KEY]["request"]["note"] == "calmer"
    assert [p.name for p in desk.dir.iterdir()] == [f"{KEY}.csch"]
    assert await desk.store.pictures(KEY) == await desk.store.pictures(old)  # a show that has the old id goes on
    await analysed(desk)
    assert (await desk.store.next(WORKER))["key"] == KEY  # the request does not wait for ever
    # A better version sent by hand has no URI either. It is for the same song.
    assert await desk.store.store(file(HAND, idea="Better.")) == KEY
    assert list(desk.store.songs) == [KEY] and desk.store.songs[KEY]["made"]["idea"] == "Better."


async def test_a_request_for_the_same_song_is_kept_when_one_sent_by_hand_moves_there(desk) -> None:  # noqa: F811
    old = await desk.store.store(file(HAND))
    await desk.store.request_again(old, "from the list")
    await desk.store.request(SONG, "while it played")
    await desk.store.adopt(track(), SONG["uris"])
    assert list(desk.store.songs) == [KEY] and desk.store.has(KEY)
    assert desk.store.songs[KEY]["request"]["note"] == "while it played"


async def test_his_own_request_comes_before_one_for_the_playlist_when_they_meet(desk) -> None:  # noqa: F811
    """One design for the song, with his wish, and no daily limit."""
    old = await desk.store.store(file(HAND))
    await desk.store.request_again(old, "calmer")
    await desk.store.request(SONG, by=PLAYLIST)
    await desk.store.adopt(track(), SONG["uris"])
    request = desk.store.songs[KEY]["request"]
    assert list(desk.store.songs) == [KEY] and request["note"] == "calmer" and not request.get("by")
    await analysed(desk)
    assert (await desk.store.next(WORKER))["note"] == "calmer" and desk.store.handed_today() == 0


async def test_two_choreographies_of_a_song_do_not_replace_each_other(desk) -> None:  # noqa: F811
    """The song has one of its own already. The one sent by hand stays in the list; only its request moves."""
    await desk.store.store(file(idea="Its own."))
    old = await desk.store.store(file(HAND, idea="By hand."))
    assert desk.store.without_uris(track()) == []
    await desk.store.request_again(old, "calmer")
    assert desk.store.without_uris(track()) == [old]
    await desk.store.adopt(track(), SONG["uris"])
    assert {k: e["made"]["idea"] for k, e in desk.store.songs.items()} == {KEY: "Its own.", old: "By hand."}
    assert desk.store.songs[KEY]["request"]["note"] == "calmer" and desk.store.songs[old]["request"] is None
    assert len(list(desk.dir.iterdir())) == 2 and desk.store.without_uris(track()) == []


async def test_one_whose_file_cannot_be_moved_stays_as_it_is(desk) -> None:  # noqa: F811
    old = await desk.store.store(file(HAND))
    (desk.dir / f"{old}.csch").unlink()
    await desk.store.adopt(track(), SONG["uris"])
    assert list(desk.store.songs) == [old]


# ------------------------------------------------------------------ the worker's API
async def test_the_worker_and_home_assistant_agree_on_universal_ones(desk) -> None:  # noqa: F811
    await analysed(desk)
    url = f"{API}/universal"

    async def post(path: str = "", **body: Any) -> Any:
        response = await desk.client.post(url + path, headers=desk.headers, **body)
        return response.status, (await response.json() if response.status != 204 else None)

    status, got = await post("/next", json={"pieces": [TIDE]})
    assert status == 200 and set(got) == {"key", "song", "id", "version"} and got["key"] == KEY
    assert await post(data=drawing("tide")) == (200, {"stored": KEY, "id": "tide"})
    assert await post("/next", json={"pieces": [TIDE]}) == (204, None)
    assert (await post("/next", json={"pieces": [piece("tide", "2")]}))[1]["version"] == "2"
    assert (await post(f"/{KEY}/fail", json={"id": "tide", "version": "2", "reason": "No."}))[0] == 200
    assert (await post("/next", json={"pieces": [piece("tide", "2")]}))[0] == 204
    for path in ("/0000000000000000/fail", f"/{KEY}/fail"):
        body = {"id": "tide" if path.startswith("/0") else "none", "version": "2", "reason": "No."}
        assert (await post(path, json=body))[0] == 404
    assert (await post(f"/{KEY}/fail", json={"id": "tide"}))[0] == 400


async def test_wrong_lists_of_universal_ones_are_refused(desk) -> None:  # noqa: F811
    for body in (
        [], {}, {"pieces": "tide"}, {"pieces": [{"id": "tide"}]}, {"pieces": [TIDE, TIDE]}, {"pieces": [piece(f"p{k}") for k in range(21)]},
        *({"pieces": [piece(uid)]} for uid in ("", "../x", "Tide", "a" * 21, "tide\n", "own", "scene")),
        {"pieces": [piece("tide", name="n" * 61)]}, {"pieces": [piece("tide", version="v" * 41)]},
    ):
        response = await desk.client.post(f"{API}/universal/next", headers=desk.headers, json=body)
        assert response.status == 400 and (await response.json())["errors"], body
    assert desk.store.universal == {}
    response = await desk.client.post(f"{API}/universal/next", headers=desk.headers, json={"pieces": [{**TIDE, "future": 1}] + [piece(f"p{k}") for k in range(19)]})
    assert response.status == 204 and len(desk.store.universal) == 20


async def test_a_file_at_the_wrong_address_is_refused(desk) -> None:  # noqa: F811
    """A drawing that was taken for the song's own choreography would replace one the owner paid for."""
    await desk.store.universal_next([TIDE])
    for path, data, why in (
        ("choreographies", drawing("tide"), "its own address"), ("universal", file(), "universal is missing"),
        ("universal", drawing("ember"), "does not know"), ("universal", drawing("../tide"), "header is wrong"), ("universal", b"RIFF", "not a choreography"),
        ("universal", drawing("tide")[:-20], "another number"),
    ):
        response = await desk.client.post(f"{API}/{path}", headers=desk.headers, data=data)
        assert response.status == 400 and why in (await response.json())["errors"][0], path
    assert (await desk.client.post(f"{API}/universal", headers=desk.headers, data=bytes(MAX_FILE_BYTES + 1))).status == 413
    assert desk.store.songs == {} and not desk.dir.exists()


@pytest.mark.parametrize("path", ["universal/next", "universal", f"universal/{KEY}/fail"])
async def test_requests_about_universal_ones_need_the_token(desk, path: str) -> None:  # noqa: F811
    response = await desk.client.post(f"{API}/{path}", headers={"Authorization": "Bearer wrong", "X-Worker": WORKER}, json={"pieces": []})
    assert response.status == 401


@pytest.mark.parametrize("wrong", ["../../secrets", f"{KEY}:../x", f"{KEY}:", f"{KEY}/x", f"{KEY}:a:b", ""])
def test_an_id_never_leads_out_of_the_folder(hass: HomeAssistant, wrong: str) -> None:
    with pytest.raises(ChoreographyError):
        Choreographies(hass, None)._path(wrong)
