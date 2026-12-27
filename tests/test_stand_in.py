"""A second worker that works while the main one is away (docs/adr/020). Songs are invented."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from custom_components.curtain_studio.choreography import LEASE_S as DESIGN_LEASE_S
from custom_components.curtain_studio.choreography import PLAYLIST
from custom_components.curtain_studio.dossier import dossier_key
from custom_components.curtain_studio.worker_api import (
    API,
    LEASE_S,
    STAND_IN_AFTER_S,
    STAND_IN_LEASE_S,
    WORKER_SEEN_S,
    WORKER_WS,
    WorkerQueue,
)

from .test_choreography import OTHER, analysed, desk, file  # noqa: F401 - desk is a fixture
from .test_universal import EMBER, TIDE, drawing, piece
from .test_worker_api import KEY, SONG, WORKER, add_job, example

STAND_IN = "curtain-studio-worker 0.1.0+1111111"
OTHER_KEY = dossier_key(OTHER["uris"])
ASKS = [("get", "jobs/next", None), ("get", "choreographies/next", None), ("post", "universal/next", {"pieces": [TIDE]})]


async def call(desk, method: str, path: str, *, stand_in: bool = False, **body: Any) -> Any:  # noqa: F811
    headers = {**desk.headers, "X-Worker": STAND_IN, "X-Worker-Role": "stand-in"} if stand_in else desk.headers
    return await getattr(desk.client, method)(f"{API}/{path}", headers=headers, **body)


async def work_waits(desk) -> dict[str, Any]:  # noqa: F811
    """Something to do at each of the three addresses: a recording, a request for a playlist's song and a drawing."""
    await analysed(desk)
    await desk.store.universal_next([TIDE])
    desk.store.playlist_limit = lambda: 5
    await desk.store.request(SONG, by=PLAYLIST)
    return await add_job(desk.queue, song=OTHER)


# ---------------------------------------------------------------- the header
async def test_the_role_is_stand_in_or_nothing(desk) -> None:  # noqa: F811
    for role in ("main", "Stand-In", "stand-in, stand-in", ""):
        response = await desk.client.get(f"{API}/jobs/next", headers={**desk.headers, "X-Worker-Role": role})
        assert response.status == 400 and "X-Worker-Role" in (await response.json())["message"], role
    assert desk.queue.status()["worker"] is None and desk.queue.status()["stand_in"] is None  # a refused request is not a worker
    refused = await desk.client.get(f"{API}/jobs/next", headers={"Authorization": "Bearer wrong", "X-Worker": WORKER, "X-Worker-Role": "main"})
    assert refused.status == 401  # the token comes first


async def test_each_worker_has_its_own_last_call(desk) -> None:  # noqa: F811
    await call(desk, "get", "jobs/next")
    await desk.time.advance(60)
    await call(desk, "get", "jobs/next", stand_in=True)
    status = desk.queue.status()
    assert status["worker"]["name"] == WORKER and status["worker"]["seen"].startswith("2026-12-11T20:00")
    assert status["stand_in"]["name"] == STAND_IN and status["stand_in"]["seen"].startswith("2026-12-11T20:01")


async def test_either_worker_keeps_the_recording_on(desk) -> None:  # noqa: F811
    assert not desk.queue.recording()
    await call(desk, "get", "jobs/next", stand_in=True)
    assert desk.queue.recording()
    await desk.time.advance(WORKER_SEEN_S - 1)
    assert desk.queue.recording()
    await call(desk, "get", "jobs/next")
    await desk.time.advance(2)  # now the stand-in's call is too old, and the main worker's is not
    assert desk.queue.recording()
    await desk.time.advance(WORKER_SEEN_S)
    assert not desk.queue.recording()


async def test_a_store_without_a_stand_in_still_loads(hass: HomeAssistant, desk, hass_storage) -> None:  # noqa: F811
    """As 2.18.0 wrote it: no stand-in, and no time limit in a job that is leased."""
    await add_job(desk.queue)
    await call(desk, "get", "jobs/next")
    stored = hass_storage["curtain_studio.worker_jobs"]["data"]
    stored = hass_storage["curtain_studio.worker_jobs"]["data"] = {**stored, "jobs": [{k: v for k, v in stored["jobs"][0].items() if k != "lease_s"}]}
    del stored["stand_in"]
    again = WorkerQueue(hass, desk.dossiers, desk.time, directory=str(desk.queue.dir), choreographies=desk.store)
    await again.async_load()
    status = again.status()
    assert status["stand_in"] is None and status["stand_in_working"] is False and status["worker"]["name"] == WORKER and status["leased"] == 1
    await desk.time.advance(LEASE_S + 1)
    await again.prune()
    assert "sent no result within 30 minutes" in again.status()["last_error"]["message"]


async def test_the_stand_in_is_known_after_a_restart(hass: HomeAssistant, desk) -> None:  # noqa: F811
    await call(desk, "get", "jobs/next", stand_in=True)
    await desk.queue.renew_token()  # saves at once
    again = WorkerQueue(hass, desk.dossiers, desk.time, directory=str(desk.queue.dir), choreographies=desk.store)
    await again.async_load()
    assert again.status()["stand_in"] == desk.queue.status()["stand_in"] and again.recording()


# ------------------------------------------------------------------ who works
@pytest.mark.parametrize(("method", "path", "body"), ASKS)
async def test_the_stand_in_gets_work_after_an_hour_without_the_main_worker(desk, method: str, path: str, body: Any) -> None:  # noqa: F811
    await work_waits(desk)
    await call(desk, "get", "jobs/none/audio")  # any call of the main worker counts
    assert STAND_IN_AFTER_S == 3600
    await desk.time.advance(STAND_IN_AFTER_S - 1)
    assert (await call(desk, method, path, stand_in=True, json=body)).status == 204
    await desk.time.advance(1)
    assert (await call(desk, method, path, stand_in=True, json=body)).status == 200


@pytest.mark.parametrize(("method", "path", "body"), ASKS)
async def test_a_main_worker_that_never_called_is_away(desk, method: str, path: str, body: Any) -> None:  # noqa: F811
    await work_waits(desk)
    assert (await call(desk, method, path, stand_in=True, json=body)).status == 200


@pytest.mark.parametrize(("method", "path", "body"), ASKS)
async def test_the_main_worker_gets_work_whatever_the_stand_in_does(desk, method: str, path: str, body: Any) -> None:  # noqa: F811
    await work_waits(desk)
    await call(desk, "get", "jobs/none/audio", stand_in=True)
    assert (await call(desk, method, path, json=body)).status == 200


async def test_a_stand_in_that_has_to_wait_changes_nothing(desk) -> None:  # noqa: F811
    await work_waits(desk)
    await desk.store.universal_store(drawing("tide"))
    await call(desk, "get", "jobs/none/audio")
    before = (repr(desk.store.songs), repr(desk.store.universal), desk.store.handed_today(), repr(desk.queue.data["jobs"]), repr(desk.queue.data["songs"]))
    for method, path, _body in ASKS:
        assert (await call(desk, method, path, stand_in=True, json={"pieces": [EMBER]})).status == 204
    assert before == (repr(desk.store.songs), repr(desk.store.universal), desk.store.handed_today(), repr(desk.queue.data["jobs"]), repr(desk.queue.data["songs"]))
    assert (desk.dir / f"{KEY}.tide.csch").is_file()


async def test_the_stand_in_finishes_what_it_began(desk) -> None:  # noqa: F811
    job = await work_waits(desk)
    for method, path, body in ASKS:
        assert (await call(desk, method, path, stand_in=True, json=body)).status == 200
    await call(desk, "get", "jobs/next")  # the main worker is back
    dossier = {**example(), "song": {**example()["song"], **OTHER}}
    assert (await call(desk, "get", f"jobs/{job['job_id']}/audio", stand_in=True)).status == 200
    assert (await call(desk, "post", f"jobs/{job['job_id']}/result", stand_in=True, json=dossier)).status == 200
    assert (await call(desk, "post", "choreographies", stand_in=True, data=file())).status == 200
    assert (await call(desk, "post", "universal", stand_in=True, data=drawing("tide"))).status == 200
    assert (await call(desk, "post", f"universal/{KEY}/fail", stand_in=True, json={"id": "tide", "version": "1", "reason": "No."})).status == 200
    second = await add_job(desk.queue)
    await call(desk, "get", "jobs/next")
    assert (await call(desk, "post", f"jobs/{second['job_id']}/fail", stand_in=True, json={"reason": "No."})).status == 200


async def test_the_stand_in_has_four_hours_for_an_analysis(desk) -> None:  # noqa: F811
    job = await add_job(desk.queue)
    assert (await (await call(desk, "get", "jobs/next", stand_in=True)).json())["lease_s"] == STAND_IN_LEASE_S == 4 * 3600
    await desk.time.advance(STAND_IN_LEASE_S - 1)
    assert (await call(desk, "get", "jobs/next")).status == 204  # still the stand-in's
    await desk.time.advance(2)
    got = await (await call(desk, "get", "jobs/next")).json()
    assert got["job_id"] == job["job_id"] and got["lease_s"] == LEASE_S == 1800  # the main worker's own limit, not the one before
    assert f"{STAND_IN} sent no result within 240 minutes." in desk.queue.status()["last_error"]["message"]
    await desk.time.advance(LEASE_S)
    await desk.queue.prune()
    assert f"{WORKER} sent no result within 30 minutes." in desk.queue.status()["last_error"]["message"]


async def test_a_design_takes_equally_long_on_both(desk) -> None:  # noqa: F811
    await analysed(desk)
    await desk.store.request(SONG)
    assert (await (await call(desk, "get", "choreographies/next", stand_in=True)).json())["lease_s"] == DESIGN_LEASE_S


async def test_the_status_says_who_works(hass: HomeAssistant, desk, hass_ws_client) -> None:  # noqa: F811
    for handler in WORKER_WS:
        websocket_api.async_register_command(hass, handler)
    client = await hass_ws_client(hass)

    async def status() -> tuple[str | None, bool]:
        await client.send_json_auto_id({"type": "curtain_studio/worker/status"})
        result = (await client.receive_json())["result"]
        return (result["stand_in"] or {}).get("name"), result["stand_in_working"]

    assert await status() == (None, False)
    await call(desk, "get", "jobs/next", stand_in=True)
    assert await status() == (STAND_IN, True)
    await call(desk, "get", "jobs/next")
    assert await status() == (STAND_IN, False)
    await desk.time.advance(STAND_IN_AFTER_S)
    assert await status() == (STAND_IN, False)  # both are away
    await call(desk, "get", "jobs/next", stand_in=True)
    assert await status() == (STAND_IN, True)


# ------------------------------------------------ the universal choreographies
async def test_the_stand_ins_list_changes_nothing_and_deletes_no_drawing(desk) -> None:  # noqa: F811
    """Drawings of a choreography that is missing from the main worker's list are deleted. The stand-in may lack one."""
    await analysed(desk)
    await desk.store.universal_next([TIDE, EMBER])
    await desk.store.universal_store(drawing("tide"))
    await desk.store.universal_store(drawing("ember"))
    before = repr(desk.store.universal)
    for pieces in ([], [EMBER], [piece("loom")], [piece("tide", "2", name="Another")]):
        assert (await call(desk, "post", "universal/next", stand_in=True, json={"pieces": pieces})).status == 204
    assert repr(desk.store.universal) == before
    assert sorted(p.name for p in desk.dir.iterdir()) == [f"{KEY}.ember.csch", f"{KEY}.tide.csch"]


async def test_the_stand_in_draws_only_what_both_have_in_the_same_version(desk) -> None:  # noqa: F811
    await analysed(desk)
    await desk.store.universal_next([piece("tide", "2"), EMBER])

    async def ask(*pieces: dict[str, Any]) -> str | None:
        response = await call(desk, "post", "universal/next", stand_in=True, json={"pieces": list(pieces)})
        return None if response.status == 204 else (await response.json())["id"]

    assert await ask(TIDE) is None and await ask(piece("tide", "3")) is None and await ask(piece("loom")) is None
    assert await ask(TIDE, EMBER) == "ember"  # another version of one does not hold up the others
    assert await ask(piece("tide", "2"), EMBER) == "tide"
    await desk.store.universal_switch("tide", False)
    assert await ask(piece("tide", "2")) is None


async def test_the_stand_in_draws_nothing_before_the_main_worker_named_its_choreographies(desk) -> None:  # noqa: F811
    await analysed(desk)
    assert (await call(desk, "post", "universal/next", stand_in=True, json={"pieces": [TIDE]})).status == 204
    assert desk.store.universal == {}


async def test_asking_as_a_stand_in_does_not_tidy(desk, monkeypatch) -> None:  # noqa: F811
    async def tidy() -> None:
        raise AssertionError("tidy ran")

    await analysed(desk)
    await desk.store.universal_next([TIDE])
    monkeypatch.setattr(desk.store, "tidy", tidy)
    assert (await call(desk, "post", "universal/next", stand_in=True, json={"pieces": [TIDE]})).status == 200


async def test_a_wrong_list_of_the_stand_in_is_refused(desk) -> None:  # noqa: F811
    for body in ({}, {"pieces": "tide"}, {"pieces": [TIDE, TIDE]}, {"pieces": [{"id": "tide"}]}):
        assert (await call(desk, "post", "universal/next", stand_in=True, json=body)).status == 400, body


# ------------------------------------------------------ a request comes back
async def give_back(desk, **body: Any) -> int:  # noqa: F811
    response = await call(desk, "post", f"choreographies/{KEY}/fail", stand_in=True, json={"reason": "The credits ran out.", "give_back": True, **body})
    return response.status


async def test_a_request_that_is_given_back_waits_as_if_nobody_had_taken_it(desk, caplog) -> None:  # noqa: F811
    caplog.set_level(logging.INFO)
    await analysed(desk)
    await desk.store.request(SONG, "calmer")
    before = dict(desk.store.songs[KEY]["request"])
    await desk.time.advance(5)
    await call(desk, "get", "choreographies/next", stand_in=True)
    assert await give_back(desk) == 200
    assert desk.store.songs[KEY]["request"] == before  # the time it was asked too, so it keeps its turn
    assert desk.store.line(KEY) == "Waiting for the worker."
    (record,) = [r for r in caplog.records if "The credits ran out." in r.getMessage()]
    assert record.levelno == logging.INFO
    got = await (await call(desk, "get", "choreographies/next")).json()
    assert got["key"] == KEY and got["note"] == "calmer"


async def test_only_a_request_that_is_being_designed_can_be_given_back(desk) -> None:  # noqa: F811
    assert await give_back(desk) == 404
    await analysed(desk)
    await desk.store.request(SONG)
    assert await give_back(desk) == 404 and desk.store.songs[KEY]["request"]["state"] == "waiting"
    await desk.store.next(WORKER)
    await desk.store.fail(KEY, "The lines were blurred.")
    assert await give_back(desk) == 404 and desk.store.line(KEY) == "Not made: The lines were blurred."


async def test_a_design_whose_time_ran_out_cannot_be_given_back(desk) -> None:  # noqa: F811
    """It has failed, and only the owner asks again. That must not depend on whether somebody looked at the list in between."""
    await analysed(desk)
    await desk.store.request(SONG)
    await desk.store.next(STAND_IN, True)
    await desk.time.advance(DESIGN_LEASE_S)
    assert await give_back(desk) == 404 and desk.store.line(KEY).startswith("Not made")


async def test_a_late_word_from_the_stand_in_does_not_touch_the_main_workers_design(desk) -> None:  # noqa: F811
    """The stand-in's time ran out, the owner asked again, and the main worker took it."""
    await analysed(desk)
    await desk.store.request(SONG)
    await desk.store.next(STAND_IN, True)
    await desk.time.advance(DESIGN_LEASE_S)
    await desk.store.prune()
    await desk.store.request(SONG)
    await desk.store.next(WORKER)
    for body in ({}, {"give_back": False}, {"give_back": False, "record_again": True}):
        assert await give_back(desk, **body) == 404 and desk.store.songs[KEY]["request"]["state"] == "working"
    assert await desk.store.fail(KEY, "The lines were blurred.") and desk.store.line(KEY) == "Not made: The lines were blurred."


async def test_give_back_is_true_or_false_and_not_together_with_record_again(desk) -> None:  # noqa: F811
    await analysed(desk)
    await desk.store.request(SONG)
    await desk.store.next(STAND_IN, True)
    for wrong in ({"give_back": "yes"}, {"give_back": 1}, {"give_back": None}, {"record_again": True}):
        assert await give_back(desk, **wrong) == 400, wrong
    assert desk.store.songs[KEY]["request"]["state"] == "working"
    assert await give_back(desk, give_back=False) == 200 and desk.store.line(KEY) == "Not made: The credits ran out."


async def test_what_is_given_back_does_not_count_towards_the_playlists_limit(desk) -> None:  # noqa: F811
    await analysed(desk)
    await analysed(desk, OTHER)
    desk.store.playlist_limit = lambda: 2
    await desk.store.request(OTHER, by=PLAYLIST)
    await desk.time.advance(5)
    await desk.store.request(SONG, by=PLAYLIST)
    assert (await desk.store.next(WORKER))["key"] == OTHER_KEY
    await desk.time.advance(5)
    for _ in range(3):
        assert (await desk.store.next(STAND_IN, True))["key"] == KEY
        assert desk.store.handed_today() == 2
        assert await give_back(desk) == 200 and desk.store.handed_today() == 1
    await desk.store.next(WORKER)
    await desk.store.fail(KEY, "The lines were blurred.")
    assert desk.store.handed_today() == 2  # one that was tried counts


async def test_one_of_yesterday_takes_no_place_of_today_back(hass: HomeAssistant, desk) -> None:  # noqa: F811
    await hass.config.async_set_time_zone("UTC")
    await analysed(desk)
    await analysed(desk, OTHER)
    desk.store.playlist_limit = lambda: 2
    await desk.store.request(SONG, by=PLAYLIST)
    await desk.time.advance(3.5 * 3600)
    await desk.store.next(STAND_IN, True)  # at 23:30
    await desk.time.advance(3600)
    await desk.store.request(OTHER, by=PLAYLIST)
    await desk.store.next(WORKER)
    assert desk.store.handed_today() == 1
    assert await give_back(desk) == 200 and desk.store.handed_today() == 1


async def test_his_own_request_takes_no_place_back(desk) -> None:  # noqa: F811
    await analysed(desk)
    await analysed(desk, OTHER)
    desk.store.playlist_limit = lambda: 2
    await desk.store.request(OTHER, by=PLAYLIST)
    await desk.store.next(WORKER)
    await desk.store.request(SONG)
    await desk.store.next(STAND_IN, True)
    assert await give_back(desk) == 200 and desk.store.handed_today() == 1
