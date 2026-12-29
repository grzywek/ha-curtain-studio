"""The worker API v1 and its job queue (worker_api.py, plan *Worker API (version 1)*).

The views run in Home Assistant's own HTTP server through the aiohttp test client. Time is virtual
(FakeTime), so leases and the 7-day limit are tested without waiting. Lyrics are invented."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.curtain_studio.const import DOMAIN
from custom_components.curtain_studio.dossier import DossierStore, dossier_key
from custom_components.curtain_studio.worker_api import (
    API,
    LEASE_S,
    WORKER_VIEWS,
    WORKER_WS,
    WorkerQueue,
)

from .fakes import FakeTime

EXAMPLE = Path(__file__).parent / "fixtures" / "dossier" / "example.json"
WORKER = "curtain-studio-worker 0.1.0+0000000"
SONG = {
    "title": "Test Song",
    "artist": "Test Artist",
    "album": "Test Album",
    "duration": 18.0,
    "uris": ["spotify://track/0000000000000000000000", "library://track/1"],
}
KEY = dossier_key(SONG["uris"])
LYRICS = {"lrc": "[00:05.00]alfa beta gamma\n[00:09.00]delta epsilon zeta", "plain": "alfa beta gamma\ndelta epsilon zeta", "language": None}


def example() -> dict[str, Any]:
    return json.loads(EXAMPLE.read_text())


async def add_job(queue: WorkerQueue, *, song: dict[str, Any] = SONG, seconds: float = 18.0, rate: int = 44100) -> dict[str, Any]:
    samples = bytes((128 + (k % 50)) % 256 for k in range(int(seconds * rate)))
    return await queue.add_job(
        song=dict(song), lyrics=dict(LYRICS), samples=samples, sample_rate=rate, start_s=0.4,
        relay_beats=[{"t": 1.0, "downbeat": True}, {"t": 1.5, "downbeat": False}],
        palette={"colours": ["#1d3557"], "source": "relay"},
    )


@pytest.fixture
async def worker(hass: HomeAssistant, hass_storage, hass_client_no_auth, tmp_path):
    """Home Assistant's HTTP server with the worker views, a queue on virtual time, and a client."""
    from types import SimpleNamespace

    time = FakeTime()
    dossiers = DossierStore(hass)
    await dossiers.async_load()
    queue = WorkerQueue(hass, dossiers, time, directory=str(tmp_path / "capture"))
    await queue.async_load()
    hass.data.setdefault(DOMAIN, {})["worker"] = queue
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})  # before the client freezes the router
    for view in WORKER_VIEWS:
        hass.http.register_view(view())
    client = await hass_client_no_auth()

    def headers(token: str | None = None, name: str | None = WORKER) -> dict[str, str]:
        out = {"Authorization": f"Bearer {token or queue.token}"}
        if name:
            out["X-Worker"] = name
        return out

    return SimpleNamespace(time=time, queue=queue, dossiers=dossiers, client=client, headers=headers, dir=tmp_path / "capture")


async def test_the_token_is_32_random_bytes_kept_in_the_store(hass: HomeAssistant, worker, hass_storage) -> None:
    token = worker.queue.token
    assert len(token) >= 43  # 32 bytes, URL-safe base64
    assert hass_storage["curtain_studio.worker_jobs"]["data"]["token"] == token
    again = WorkerQueue(hass, worker.dossiers, worker.time, directory=str(worker.dir))
    await again.async_load()
    assert again.token == token


async def test_requests_without_the_token_are_refused(worker) -> None:
    url = f"{API}/jobs/next"
    assert (await worker.client.get(url)).status == 401
    assert (await worker.client.get(url, headers=worker.headers(token="wrong"))).status == 401
    assert (await worker.client.get(url, headers={"Authorization": worker.queue.token, "X-Worker": WORKER})).status == 401
    assert worker.queue.status()["worker"] is None  # a refused request is not a worker


async def test_the_worker_names_itself(worker) -> None:
    response = await worker.client.get(f"{API}/jobs/next", headers=worker.headers(name=None))
    assert response.status == 400
    response = await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    assert response.status == 204
    seen = worker.queue.status()["worker"]
    assert seen["name"] == WORKER and seen["seen"].startswith("2026-12-11T20:00")


async def test_a_renewed_token_replaces_the_old_one(worker) -> None:
    old = worker.queue.token
    await worker.queue.renew_token()
    assert worker.queue.token != old
    assert (await worker.client.get(f"{API}/jobs/next", headers=worker.headers(token=old))).status == 401
    assert (await worker.client.get(f"{API}/jobs/next", headers=worker.headers())).status == 204


async def test_a_whole_job_from_lease_to_dossier(hass: HomeAssistant, worker, hass_storage) -> None:
    job = await add_job(worker.queue)
    wav_path = worker.dir / f"{job['job_id']}.wav"
    assert wav_path.exists()

    response = await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    assert response.status == 200
    body = await response.json()
    assert set(body) == {"job_id", "key", "cover", "song", "lyrics", "text_sources", "audio", "relay_beats", "palette", "lease_s"}
    assert body["key"] == KEY and body["cover"] is None
    assert body["lease_s"] == LEASE_S == 1800
    assert body["song"] == SONG and body["lyrics"] == LYRICS
    assert body["audio"]["format"] == "wav_u8_mono" and body["audio"]["sample_rate"] == 44100
    assert body["audio"]["start_s"] == 0.4 and body["audio"]["duration_s"] == pytest.approx(18.0)
    assert body["audio"]["url"] == f"{API}/jobs/{job['job_id']}/audio"
    assert body["relay_beats"][0] == {"t": 1.0, "downbeat": True}
    assert {"lrclib_lrc", "lrclib_plain"} <= set(body["text_sources"])  # without them, the worker would not look for lyrics itself
    assert body["palette"] == {"colours": ["#1d3557"], "source": "relay"}
    # Leased: nothing else waits.
    assert (await worker.client.get(f"{API}/jobs/next", headers=worker.headers())).status == 204
    assert worker.queue.status()["leased"] == 1

    audio = await worker.client.get(body["audio"]["url"], headers=worker.headers())
    assert audio.status == 200 and audio.headers["Content-Type"] == "audio/wav"
    with wave.open(io.BytesIO(await audio.read())) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 1, 44100)
        assert wav.readframes(5) == bytes([128, 129, 130, 131, 132])  # the relay's bytes, unconverted

    dossier = example()
    result = await worker.client.post(f"{API}/jobs/{job['job_id']}/result", headers=worker.headers(), json=dossier)
    assert result.status == 200, await result.text()
    assert not wav_path.exists()
    assert worker.dossiers.has(KEY)
    assert hass_storage[f"curtain_studio.dossier.{KEY}"]["data"] == dossier
    status = worker.queue.status()
    assert status["waiting"] == 0 and status["leased"] == 0
    assert status["analysed"] == [{"artist": dossier["song"]["artist"], "title": dossier["song"]["title"]}]
    assert worker.queue.blocked(KEY) == "This song already has a dossier."


async def test_an_invalid_dossier_gets_a_400_with_the_errors(worker) -> None:
    job = await add_job(worker.queue)
    await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    dossier = example()
    dossier["stems"]["beat_db"]["drums"].pop()
    dossier["tempo"]["beats"][0]["t"] = -1
    response = await worker.client.post(f"{API}/jobs/{job['job_id']}/result", headers=worker.headers(), json=dossier)
    assert response.status == 400
    errors = (await response.json())["errors"]
    assert any("tempo.beats.0.t" in e for e in errors), errors
    assert not worker.dossiers.has(KEY)
    assert (worker.dir / f"{job['job_id']}.wav").exists()  # the lease runs on; a corrected dossier may follow
    not_json = await worker.client.post(f"{API}/jobs/{job['job_id']}/result", headers=worker.headers(), data=b"{oops")
    assert not_json.status == 400
    fixed = await worker.client.post(f"{API}/jobs/{job['job_id']}/result", headers=worker.headers(), json=example())
    assert fixed.status == 200


async def test_a_dossier_for_another_song_is_refused(worker) -> None:
    job = await add_job(worker.queue)
    await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    dossier = example()
    dossier["song"]["uris"] = ["spotify://track/1111111111111111111111"]
    response = await worker.client.post(f"{API}/jobs/{job['job_id']}/result", headers=worker.headers(), json=dossier)
    assert response.status == 400
    assert "another song" in " ".join((await response.json())["errors"])


async def test_unknown_jobs_are_404(worker) -> None:
    for method, path in (("get", "audio"), ("post", "result"), ("post", "fail")):
        response = await getattr(worker.client, method)(f"{API}/jobs/0123456789abcdef/{path}", headers=worker.headers(), json={})
        assert response.status == 404, path


async def test_a_lease_that_runs_out_puts_the_job_back(worker) -> None:
    job = await add_job(worker.queue)
    await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    await worker.time.advance(LEASE_S - 1)
    assert (await worker.client.get(f"{API}/jobs/next", headers=worker.headers())).status == 204
    await worker.time.advance(2)
    again = await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    assert again.status == 200 and (await again.json())["job_id"] == job["job_id"]
    assert worker.queue.status()["songs"][KEY]["attempts"] == 1
    # The result of a lease that ran out is refused; the new lease's result is taken.
    await worker.time.advance(LEASE_S + 1)
    late = await worker.client.post(f"{API}/jobs/{job['job_id']}/result", headers=worker.headers(), json=example())
    assert late.status == 409


async def test_a_failure_deletes_the_audio_and_the_song_is_captured_again(worker) -> None:
    job = await add_job(worker.queue)
    await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
    response = await worker.client.post(f"{API}/jobs/{job['job_id']}/fail", headers=worker.headers(), json={"reason": "out of memory"})
    assert response.status == 200
    assert not (worker.dir / f"{job['job_id']}.wav").exists()
    status = worker.queue.status()
    assert "failed: out of memory" in status["last_error"]["message"]
    assert status["songs"][KEY]["attempts"] == 1
    assert worker.queue.blocked(KEY) is None
    bad = await worker.client.post(f"{API}/jobs/{job['job_id']}/fail", headers=worker.headers(), json={"reason": "again"})
    assert bad.status == 404


async def test_a_song_gets_three_attempts(worker) -> None:
    for attempt in range(1, 4):
        assert worker.queue.blocked(KEY) is None
        job = await add_job(worker.queue)
        await worker.client.get(f"{API}/jobs/next", headers=worker.headers())
        if attempt < 3:
            await worker.client.post(f"{API}/jobs/{job['job_id']}/fail", headers=worker.headers(), json={"reason": f"crash {attempt}"})
        else:
            await worker.time.advance(LEASE_S + 1)  # the third ends in a lease that ran out
            await worker.queue.prune()
    reason = worker.queue.blocked(KEY)
    assert reason is not None and "stopped trying" in reason and "3" in reason
    assert worker.queue.status()["songs"][KEY]["stopped"]
    assert list(worker.dir.glob("*.wav")) == []
    assert (await worker.client.get(f"{API}/jobs/next", headers=worker.headers())).status == 204


async def test_a_worker_that_never_comes(worker) -> None:
    job = await add_job(worker.queue)
    await worker.time.advance(7 * 86400 - 60)
    await worker.queue.prune()
    assert (worker.dir / f"{job['job_id']}.wav").exists()
    await worker.time.advance(120)
    await worker.queue.prune()
    assert not (worker.dir / f"{job['job_id']}.wav").exists()
    status = worker.queue.status()
    assert status["waiting"] == 0
    assert "7 days" in status["last_error"]["message"]
    assert status["songs"][KEY]["attempts"] == 0  # no worker is not the song's fault
    assert worker.queue.blocked(KEY) is None


async def test_audio_without_a_job_is_deleted(worker) -> None:
    await add_job(worker.queue)
    stray = worker.dir / "0000aaaa.wav"
    stray.write_bytes(b"RIFF")
    await worker.queue.prune()
    assert not stray.exists()
    assert len(list(worker.dir.glob("*.wav"))) == 1


async def test_jobs_survive_a_restart(hass: HomeAssistant, worker) -> None:
    job = await add_job(worker.queue)
    again = WorkerQueue(hass, worker.dossiers, worker.time, directory=str(worker.dir))
    await again.async_load()
    assert again.status()["waiting"] == 1
    assert again.blocked(KEY) == "This song is already waiting for the worker."
    assert (await again.next_job(WORKER))["job_id"] == job["job_id"]


async def test_the_panel_reads_and_renews_the_token_and_the_status(hass: HomeAssistant, worker, hass_ws_client) -> None:
    for handler in WORKER_WS:
        websocket_api.async_register_command(hass, handler)
    await add_job(worker.queue)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "curtain_studio/worker/token"})
    got = await client.receive_json()
    assert got["success"] and got["result"]["token"] == worker.queue.token
    assert got["result"]["api"] == API

    old = worker.queue.token
    await client.send_json_auto_id({"type": "curtain_studio/worker/renew_token"})
    renewed = await client.receive_json()
    assert renewed["success"] and renewed["result"]["token"] == worker.queue.token != old

    await client.send_json_auto_id({"type": "curtain_studio/worker/status"})
    status = await client.receive_json()
    assert status["success"], status
    result = status["result"]
    assert result["waiting"] == 1 and result["leased"] == 0 and result["worker"] is None
    assert result["jobs"][0]["song"] == "Test Artist – Test Song"
    assert "token" not in json.dumps(result)
