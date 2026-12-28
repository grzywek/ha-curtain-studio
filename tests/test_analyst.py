"""A worker that only analyses, on a computer with a graphics card (docs/adr/027)."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.curtain_studio.worker_api import ANALYST_AWAY_S, API, KEEP_S, LEASE_S, WORKER_SEEN_S

from .test_choreography import desk  # noqa: F401 - a fixture
from .test_stand_in import ASKS, call, work_waits
from .test_worker_api import WORKER, example

ANALYST = "curtain-studio-worker 0.1.0+2222222"


async def analyst(desk, method: str, path: str, **body: Any) -> Any:  # noqa: F811
    return await getattr(desk.client, method)(f"{API}/{path}", headers={**desk.headers, "X-Worker": ANALYST, "X-Worker-Role": "analyst"}, **body)


async def test_the_analyst_gets_the_analyses_and_nothing_else(desk) -> None:  # noqa: F811
    await work_waits(desk)
    got = {path: (await analyst(desk, method, path, json=body)).status for method, path, body in ASKS}
    assert got == {"jobs/next": 200, "choreographies/next": 204, "universal/next": 204}


async def test_while_it_calls_the_owners_computer_gets_no_analysis_but_everything_else(desk) -> None:  # noqa: F811
    """The owner, 2026-12-28: "we have to move everything we can off my Mac"."""
    await work_waits(desk)
    await analyst(desk, "get", "jobs/none/audio")
    got = {path: (await call(desk, method, path, json=body)).status for method, path, body in ASKS}
    assert got == {"jobs/next": 204, "choreographies/next": 200, "universal/next": 200}
    assert (await call(desk, "get", "jobs/next", stand_in=True)).status == 204


async def test_a_day_without_it_and_the_others_analyse_again(desk) -> None:  # noqa: F811
    await work_waits(desk)
    await analyst(desk, "get", "jobs/none/audio")
    await desk.time.advance(ANALYST_AWAY_S - 1)
    assert (await call(desk, "get", "jobs/next")).status == 204 and desk.queue.status()["analyst_working"]
    await desk.time.advance(1)
    assert (await call(desk, "get", "jobs/next")).status == 200 and not desk.queue.status()["analyst_working"]
    assert ANALYST_AWAY_S < KEEP_S  # the recordings are still there


async def test_a_song_goes_from_the_analyst_to_the_owners_computer(desk) -> None:  # noqa: F811
    await work_waits(desk)
    job = await (await analyst(desk, "get", "jobs/next")).json()
    assert job["lease_s"] == LEASE_S
    dossier = {**example(), "song": {**example()["song"], **job["song"]}}
    assert (await analyst(desk, "post", f"jobs/{job['job_id']}/result", json=dossier)).status == 200
    assert (await analyst(desk, "put", f"songs/{job['key']}", data=b"PK\x03\x04 the measurements")).status == 200
    assert await (await call(desk, "get", f"songs/{job['key']}")).read() == b"PK\x03\x04 the measurements"


async def test_the_page_says_who_analyses_and_songs_are_recorded(desk) -> None:  # noqa: F811
    assert desk.queue.status()["analyst"] is None
    await analyst(desk, "get", "jobs/next")
    status = desk.queue.status()
    assert status["analyst"]["name"] == ANALYST and status["analyst_working"] and status["worker"] is None and desk.queue.recording()
    await desk.time.advance(WORKER_SEEN_S)
    assert not desk.queue.recording()


async def test_the_main_worker_is_not_taken_for_the_analyst(desk) -> None:  # noqa: F811
    await call(desk, "get", "jobs/next")
    assert desk.queue.status()["worker"]["name"] == WORKER and desk.queue.status()["analyst"] is None


@pytest.mark.parametrize("role", ["Analyst", "analyst, stand-in", "analysis"])
async def test_other_roles_are_refused(desk, role: str) -> None:  # noqa: F811
    assert (await desk.client.get(f"{API}/jobs/next", headers={**desk.headers, "X-Worker-Role": role})).status == 400
