"""The analysis worker's API, version 1, and its job queue (docs/plans/custom-shows-2026-12-13.md, *Worker API*).

Home Assistant serves the API and the worker pulls from it; Home Assistant never calls the worker, which may
be asleep or offline.

- Every request carries ``Authorization: Bearer <worker token>`` and ``X-Worker: <name> <version>+<commit>``.
  The views skip Home Assistant's own login (``requires_auth = False``), compare the token in constant time and
  accept nothing else, so the token reaches only these views. The token is 32 random bytes in the store
  ``curtain_studio.worker_jobs``; the panel shows it and can renew it.
- ``GET jobs/next`` leases the oldest waiting job for LEASE_S (204 when nothing waits). ``GET jobs/<id>/audio``
  serves the capture as mono WAV: 8 bits from the relay, 16 bits from the listener. ``POST jobs/<id>/result`` takes the dossier: 200 when it is
  valid and stored, 400 with the validation errors (the worker may post a corrected one while its lease runs),
  409 when the lease ran out. ``POST jobs/<id>/fail`` takes ``{"reason"}``.
- Attempts: a song gets MAX_ATTEMPTS. One is used each time a job of the song ends without a dossier: by a
  failure, or by a lease that ran out. After a failure the audio is deleted and the song is recorded again on
  its next play. After a lease that ran out the job goes back to the queue. When the last attempt is used,
  the audio is deleted and Curtain Studio stops trying, saying why. A job no worker took within KEEP_S is
  deleted with its audio; that uses no attempt, because a missing worker is not the song's fault.
- Songs are recorded only while a worker called within WORKER_SEEN_S, judged by the stored last-seen time, so an
  installation without a worker writes no audio. The first call of a worker turns recording on from the next song.
- ``GET jobs/<id>/cover`` serves the album cover, if the song has one. ``jobs/next`` also gives the song's ``key``.
- Choreographies (docs/adr/016, docs/choreography-format.md): ``GET choreographies/next`` leases the owner's oldest request,
  ``POST choreographies`` takes the finished file, ``POST choreographies/<key>/fail`` says why there is none. choreography.py keeps them.
- Universal choreographies (docs/adr/017): ``POST universal/next`` takes the list of those the worker has and names the next drawing that is
  missing (with ``cover``, how much of its colours comes from the album cover, for a worker that says ``"covers": true``), ``POST universal`` takes the drawing, ``POST universal/<key>/fail`` says why there is none.
- A stand-in (docs/adr/020) is a second worker that sends ``X-Worker-Role: stand-in``. It gets new work (the three ``next`` addresses) only
  after STAND_IN_AFTER_S without a call from the main worker, and STAND_IN_LEASE_S for an analysis. What it began, it can always finish.
- An analyst (docs/adr/027) sends ``X-Worker-Role: analyst`` and only analyses. While it calls, no other worker gets an analysis; after
  ANALYST_AWAY_S without a call, they do again. It gets no requests for choreographies and no drawings.
- ``PUT songs/<key>`` takes a copy of a song's measurements and ``GET songs/<key>`` gives it out, so that both workers can work on a song.
  measurements.py keeps them.
- The audio lives in ``.cache/curtain_studio/capture/`` and is deleted after a result, a failure or KEEP_S.
  Files no job refers to are deleted by prune().

Time is read through the TimeSource (its wall clock, because leases and expiry survive a restart).
"""

from __future__ import annotations

import logging
import os
import uuid
import wave
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

import voluptuous as vol
from aiohttp import web
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api_token import bearer_ok, new_token
from .choreography import MAX_FILE_BYTES, Choreographies, ChoreographyError
from .clock import REAL_TIME, TimeSource
from .const import DOMAIN
from .dossier import TEXT_SOURCES, DossierStore, dossier_key, validate_dossier
from .measurements import MAX_MEASUREMENTS_BYTES, ZIP_MAGIC, Measurements, key_ok
from .ws import _guard

_LOGGER = logging.getLogger(__name__)

API = "/api/curtain_studio/worker/v1"
STORE_KEY = f"{DOMAIN}.worker_jobs"
STORE_VERSION = 1
LEASE_S = 1800
STAND_IN_AFTER_S = 3600  # the stand-in gets work when the main worker has not called for this long
STAND_IN_LEASE_S = 4 * 3600  # without a graphics card, an analysis takes more than an hour
ANALYST_AWAY_S = 86400  # so long without a call, and the other workers analyse again. Recordings can wait: they are kept for KEEP_S
KEEP_S = 7 * 86400
MAX_ATTEMPTS = 3
AUDIO_FORMATS = {1: "wav_u8_mono", 2: "wav_s16_mono"}  # by bytes per sample
MAX_REASON = 300
RECENT = 10
WORKER_SEEN_S = 7 * 86400  # songs are recorded only while a worker called within this long
NO_WORKER = "No analysis worker has called in the last 7 days, so songs are not recorded."
STAND_IN, ANALYST = "stand-in", "analyst"  # the values of the header X-Worker-Role; the main worker leaves it out
ROLES = {None: "worker", STAND_IN: "stand_in", ANALYST: "analyst"}  # under these names, the store keeps who called and when
SIGNAL_WORKER = f"{DOMAIN}_worker"


def describe(song: dict[str, Any]) -> str:
    if song.get("title") and song.get("artist"):
        return f"{song['artist']} – {song['title']}"
    return song.get("title") or (song.get("uris") or ["a song"])[0]


def _write_cover(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _write_wav(path: Path, samples: bytes, rate: int, width: int) -> None:
    """Mono WAV, written to a temporary file and renamed, so a half-written file never shows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(width)  # WAV keeps 8-bit samples unsigned, as the relay sends them, and 16-bit ones signed
        wav.setframerate(rate)
        wav.writeframes(samples)
    os.replace(tmp, path)


def _delete(path: Path) -> None:
    path.unlink(missing_ok=True)


def _sweep(directory: Path, keep: set[str]) -> list[str]:
    """Delete capture files no job refers to; returns their names."""
    if not directory.is_dir():
        return []
    gone = []
    for path in directory.iterdir():
        if path.is_file() and path.name not in keep:
            path.unlink(missing_ok=True)
            gone.append(path.name)
    return gone


class WorkerQueue:
    """Jobs for the worker, the worker token, attempts per song and what the worker last did."""

    def __init__(
        self, hass: HomeAssistant, dossiers: DossierStore, time_source: TimeSource = REAL_TIME, *, directory: str | None = None,
        choreographies: Choreographies | None = None,
    ) -> None:
        self.hass = hass
        self.dossiers = dossiers
        self.choreographies = choreographies
        if choreographies is not None:
            choreographies.recordings = self
        self.time = time_source
        self.dir = Path(directory or hass.config.path(".cache", DOMAIN, "capture"))
        self.measurements = Measurements(hass, dossiers, choreographies, directory=self.dir.parent / "measurements") if choreographies is not None else None
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self.data: dict[str, Any] = {"token": "", "jobs": [], "songs": {}, **dict.fromkeys(ROLES.values()), "last_error": None, "recent": []}

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self.data["token"] = str(stored.get("token") or "")
            self.data["jobs"] = [j for j in stored.get("jobs") or [] if isinstance(j, dict) and j.get("job_id")]
            self.data["songs"] = {k: v for k, v in (stored.get("songs") or {}).items() if isinstance(v, dict)}
            for who in ROLES.values():
                self.data[who] = stored.get(who) if isinstance(stored.get(who), dict) else None
            self.data["last_error"] = stored.get("last_error") if isinstance(stored.get("last_error"), dict) else None
            self.data["recent"] = [r for r in stored.get("recent") or [] if isinstance(r, dict)][-RECENT:]
        if not self.data["token"]:
            self.data["token"] = new_token()
            await self._save()

    async def _save(self) -> None:
        await self._store.async_save(self.data)
        async_dispatcher_send(self.hass, SIGNAL_WORKER)

    # ------------------------------------------------------------------ token
    @property
    def token(self) -> str:
        return self.data["token"]

    async def renew_token(self) -> str:
        self.data["token"] = new_token()
        await self._save()
        return self.token

    async def seen(self, worker: str, who: str = "worker") -> None:
        """Remember the worker and when it called; `who` is a value of ROLES. A worker polls, so this is saved with a delay."""
        self.data[who] = {"name": worker[:200], "seen": self._now().isoformat()}
        self._store.async_delay_save(lambda: self.data, 60)

    def _called(self, who: str, within_s: float) -> bool:
        """Whether the worker with this role (a value of ROLES) called within so many seconds."""
        seen = dt_util.parse_datetime((self.data[who] or {}).get("seen") or "")
        return seen is not None and self._now() - seen < timedelta(seconds=within_s)

    def recording(self) -> bool:
        """Whether songs are recorded: a worker called within WORKER_SEEN_S, whichever."""
        return any(self._called(who, WORKER_SEEN_S) for who in ROLES.values())

    def main_away(self) -> bool:
        """Whether the stand-in gets work. Only Home Assistant hears from both workers, so the stand-in cannot know this itself."""
        return not self._called("worker", STAND_IN_AFTER_S)

    def analyst_works(self) -> bool:
        """Whether an analyst takes all analyses. The owner's own computer is then free of them (docs/adr/027)."""
        return self._called("analyst", ANALYST_AWAY_S)

    # ------------------------------------------------------------------- time
    def _now(self) -> datetime:
        return self.time.utcnow()

    def _note(self, song: dict[str, Any], message: str, *, error: bool = False) -> None:
        entry = {"at": self._now().isoformat(), "song": describe(song), "message": message}
        self.data["recent"] = [*self.data["recent"], entry][-RECENT:]
        if error:
            self.data["last_error"] = entry
            _LOGGER.warning("Curtain Studio worker: %s: %s", entry["song"], message)

    # ------------------------------------------------------------------- jobs
    def _job(self, job_id: str) -> dict[str, Any] | None:
        return next((j for j in self.data["jobs"] if j["job_id"] == job_id), None)

    def _path(self, job: dict[str, Any]) -> Path:
        return self.dir / job["audio"]["file"]

    def _cover(self, job: dict[str, Any]) -> Path | None:
        return self.dir / job["cover"] if job.get("cover") else None

    def _song(self, key: str, song: dict[str, Any]) -> dict[str, Any]:
        return self.data["songs"].setdefault(key, {"song": describe(song), "attempts": 0, "stopped": None})

    def blocked(self, key: str | None) -> str | None:
        """Why the song with this dossier key is not captured, or None when it should be."""
        if key is None:
            return "The song has no URI to store its analysis under."
        if self.dossiers.has(key) and not (self.choreographies and self.choreographies.needs_recording(key)):
            return "This song already has a dossier."
        if any(j["key"] == key for j in self.data["jobs"]):
            return "This song is already waiting for the worker."
        stopped = (self.data["songs"].get(key) or {}).get("stopped")
        return stopped or None

    def step(self, key: str) -> str | None:
        """How far the recording of a song has got that somebody waits for, or None before there is one."""
        job = next((j for j in self.data["jobs"] if j["key"] == key), None)
        if job is not None:
            return "Analysing the song." if job["state"] == "leased" else "Recorded. Waiting for the worker to analyse it."
        return (self.data["songs"].get(key) or {}).get("stopped") or None

    async def try_again(self, key: str) -> None:
        """The owner asked for this song, so it gets its attempts back."""
        if (self.data["songs"].get(key) or {}).get("stopped"):
            del self.data["songs"][key]
            await self._save()

    async def add_job(
        self,
        *,
        song: dict[str, Any],
        lyrics: dict[str, Any],
        samples: bytes,
        sample_rate: int,
        start_s: float,
        relay_beats: list[dict[str, Any]],
        palette: dict[str, Any],
        cover: bytes | None = None,
        width: int = 1,
    ) -> dict[str, Any]:
        """Write the capture's audio, and the album cover if there is one, and queue them for the worker."""
        key = dossier_key(song.get("uris") or [])
        job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "key": key,
            "song": song,
            "lyrics": lyrics,
            "audio": {
                "format": AUDIO_FORMATS[width],
                "sample_rate": sample_rate,
                "start_s": round(start_s, 4),
                "duration_s": round(len(samples) / width / sample_rate, 4),
                "file": f"{job_id}.wav",
            },
            "cover": f"{job_id}.cover" if cover else None,
            "relay_beats": relay_beats,
            "palette": palette,
            "created": self._now().isoformat(),
            "state": "waiting",
            "lease_until": None,
            "lease_s": None,
            "worker": None,
        }
        await self.hass.async_add_executor_job(_write_wav, self._path(job), samples, sample_rate, width)
        if cover:
            await self.hass.async_add_executor_job(_write_cover, self._cover(job), cover)
        self.data["jobs"].append(job)
        self._song(key, song)
        self._note(song, f"Recorded {job['audio']['duration_s']:.0f} s; waiting for the worker.")
        await self._save()
        return job

    async def _remove(self, job: dict[str, Any]) -> None:
        self.data["jobs"] = [j for j in self.data["jobs"] if j["job_id"] != job["job_id"]]
        for path in (self._path(job), self._cover(job)):
            if path is not None:
                await self.hass.async_add_executor_job(_delete, path)

    async def _attempt_used(self, job: dict[str, Any], why: str) -> bool:
        """Count an attempt for the job's song; True when it was the last one (the job and its audio are gone)."""
        entry = self._song(job["key"], job["song"])
        entry["attempts"] += 1
        if entry["attempts"] < MAX_ATTEMPTS:
            return False
        entry["stopped"] = f"Curtain Studio stopped trying after {MAX_ATTEMPTS} attempts. The last one: {why}"
        await self._remove(job)
        self._note(job["song"], entry["stopped"], error=True)
        return True

    async def prune(self) -> None:
        """Return jobs whose lease ran out, delete jobs older than KEEP_S, and delete audio no job refers to."""
        now = self._now()
        changed = False
        for job in list(self.data["jobs"]):
            created = dt_util.parse_datetime(job["created"]) or now
            if now - created >= timedelta(seconds=KEEP_S):
                await self._remove(job)
                self._note(job["song"], "No worker finished the job within 7 days, so its audio was deleted. "
                           "The song is recorded again the next time it plays.", error=True)
                changed = True
                continue
            until = dt_util.parse_datetime(job["lease_until"]) if job["lease_until"] else None
            if job["state"] == "leased" and until is not None and now >= until:
                why = f"{job['worker'] or 'The worker'} sent no result within {(job.get('lease_s') or LEASE_S) // 60} minutes."
                if not await self._attempt_used(job, why):
                    job.update(state="waiting", lease_until=None, lease_s=None, worker=None)
                    self._note(job["song"], f"{why} The job waits again.", error=True)
                changed = True
        keep = {name for j in self.data["jobs"] for name in (j["audio"]["file"], j.get("cover")) if name}
        swept = await self.hass.async_add_executor_job(_sweep, self.dir, keep)
        if swept:
            _LOGGER.info("Curtain Studio worker: deleted %d capture files no job refers to", len(swept))
        if changed:
            await self._save()

    async def next_job(self, worker: str, stand_in: bool = False) -> dict[str, Any] | None:
        """Lease the oldest waiting job to `worker`; its payload for the worker, or None."""
        await self.prune()
        waiting = [j for j in self.data["jobs"] if j["state"] == "waiting"]
        if not waiting:
            return None
        job = min(waiting, key=lambda j: j["created"])
        lease_s = STAND_IN_LEASE_S if stand_in else LEASE_S
        job.update(state="leased", worker=worker[:200], lease_s=lease_s, lease_until=(self._now() + timedelta(seconds=lease_s)).isoformat())
        self._note(job["song"], f"Leased to {worker}.")
        await self._save()
        audio = {k: v for k, v in job["audio"].items() if k != "file"}
        audio["url"] = f"{API}/jobs/{job['job_id']}/audio"
        return {
            "job_id": job["job_id"],
            "key": job["key"],
            "cover": {"url": f"{API}/jobs/{job['job_id']}/cover"} if job.get("cover") else None,
            "song": job["song"],
            "lyrics": job["lyrics"],
            "text_sources": list(TEXT_SOURCES),  # a worker may look for lyrics itself when a job has none
            "audio": audio,
            "relay_beats": job["relay_beats"],
            "palette": job["palette"],
            "lease_s": lease_s,
        }

    def audio_path(self, job_id: str) -> Path | None:
        job = self._job(job_id)
        return self._path(job) if job is not None else None

    def cover_path(self, job_id: str) -> Path | None:
        job = self._job(job_id)
        return self._cover(job) if job is not None else None

    async def result(self, job_id: str, dossier: Any) -> tuple[int, dict[str, Any]]:
        """(HTTP status, body) for a posted dossier."""
        await self.prune()
        job = self._job(job_id)
        if job is None:
            return HTTPStatus.NOT_FOUND, {"errors": ["no such job"]}
        if job["state"] != "leased":
            return HTTPStatus.CONFLICT, {"errors": ["the lease ran out; take the job again with jobs/next"]}
        errors = validate_dossier(dossier)
        if not errors and dossier_key(dossier["song"]["uris"]) != job["key"]:
            errors = ["song.uris: this dossier is for another song than the job's"]
        if errors:
            return HTTPStatus.BAD_REQUEST, {"errors": errors[:200]}
        await self.dossiers.async_save(job["key"], dossier)
        if self.choreographies is not None:
            await self.choreographies.recorded(job["key"])
        await self._remove(job)
        missing = ", ".join(m["item"] for m in dossier["missing"])
        self._note(job["song"], f"Dossier stored from {job['worker']}" + (f" (missing: {missing})." if missing else "."))
        await self._save()
        return HTTPStatus.OK, {"stored": job["key"]}

    async def fail(self, job_id: str, reason: str) -> bool:
        await self.prune()
        job = self._job(job_id)
        if job is None:
            return False
        reason = reason.strip()[:MAX_REASON] or "no reason given"
        why = f"{job['worker'] or 'The worker'} failed: {reason}"
        if not await self._attempt_used(job, why):
            await self._remove(job)
            self._note(job["song"], f"{why}. The song is recorded again the next time it plays.", error=True)
        await self._save()
        return True

    # ----------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        jobs = self.data["jobs"]
        recording = self.recording()
        return {
            "worker": dict(self.data["worker"]) if self.data["worker"] else None,
            "stand_in": dict(self.data["stand_in"]) if self.data["stand_in"] else None,
            "analyst": dict(self.data["analyst"]) if self.data["analyst"] else None,
            "analyst_working": self.analyst_works(),
            "stand_in_working": self.main_away() and self._called("stand_in", STAND_IN_AFTER_S),
            "recording": recording,
            "recording_note": None if recording else NO_WORKER,
            "waiting": sum(1 for j in jobs if j["state"] == "waiting"),
            "leased": sum(1 for j in jobs if j["state"] == "leased"),
            "jobs": [
                {"job_id": j["job_id"], "song": describe(j["song"]), "state": j["state"], "created": j["created"],
                 "lease_until": j["lease_until"], "worker": j["worker"], "duration_s": j["audio"]["duration_s"],
                 "attempts": (self.data["songs"].get(j["key"]) or {}).get("attempts", 0)}
                for j in sorted(jobs, key=lambda j: j["created"])
            ],
            "songs": {k: dict(v) for k, v in self.data["songs"].items()},
            "last_error": dict(self.data["last_error"]) if self.data["last_error"] else None,
            "recent": list(reversed(self.data["recent"])),
            "dossiers": len(self.dossiers.index),
            "analysed": [
                {"title": song.get("title", ""), "artist": song.get("artist", "")}
                for entry in self.dossiers.index.values()
                if isinstance(song := entry.get("song"), dict)
            ],
        }


# ---------------------------------------------------------------------- views
class _WorkerView(HomeAssistantView):
    """Bearer token and X-Worker on every request; Home Assistant's own login is not used.

    ``_queue`` leaves in the request who calls (``worker``, ``stand_in``), and whether it gets no new analysis (``no_jobs``) and nothing else that is
    new (``waits``) now."""

    requires_auth = False

    async def _queue(self, request: web.Request) -> WorkerQueue | web.Response:
        queue: WorkerQueue | None = request.app[KEY_HASS].data.get(DOMAIN, {}).get("worker")
        if queue is None:
            return self.json_message("Curtain Studio is not ready", HTTPStatus.SERVICE_UNAVAILABLE)
        if not bearer_ok(request, queue.token):
            return self.json_message("invalid worker token", HTTPStatus.UNAUTHORIZED)
        role = request.headers.get("X-Worker-Role")
        if role not in ROLES:
            return self.json_message(f"X-Worker-Role is {STAND_IN} or {ANALYST}, or left out by the main worker", HTTPStatus.BAD_REQUEST)
        worker = request.headers.get("X-Worker", "").strip()
        if not worker:
            return self.json_message("X-Worker header missing (name version+commit)", HTTPStatus.BAD_REQUEST)
        stand_in = role == STAND_IN
        await queue.seen(worker, ROLES[role])
        idle = stand_in and not queue.main_away()
        request["worker"], request["stand_in"], request["waits"] = worker, stand_in, idle or role == ANALYST
        request["no_jobs"] = role != ANALYST and (idle or queue.analyst_works())
        return queue


class JobsNextView(_WorkerView):
    url = API + "/jobs/next"
    name = "api:curtain_studio:worker:next"

    async def get(self, request: web.Request) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        job = None if request["no_jobs"] else await queue.next_job(request["worker"], request["stand_in"])
        return web.Response(status=HTTPStatus.NO_CONTENT) if job is None else self.json(job)


class JobAudioView(_WorkerView):
    url = API + "/jobs/{job_id}/audio"
    name = "api:curtain_studio:worker:audio"

    async def get(self, request: web.Request, job_id: str) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        path = queue.audio_path(job_id)
        if path is None or not await request.app[KEY_HASS].async_add_executor_job(path.is_file):
            return self.json_message("no such job", HTTPStatus.NOT_FOUND)
        return web.FileResponse(path, headers={"Content-Type": "audio/wav", "Cache-Control": "no-store"})


class JobResultView(_WorkerView):
    url = API + "/jobs/{job_id}/result"
    name = "api:curtain_studio:worker:result"

    async def post(self, request: web.Request, job_id: str) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        if queue.audio_path(job_id) is None:
            return self.json({"errors": ["no such job"]}, HTTPStatus.NOT_FOUND)
        try:
            dossier = await request.json()
        except ValueError as err:
            return self.json({"errors": [f"the body is not JSON: {err}"]}, HTTPStatus.BAD_REQUEST)
        status, body = await queue.result(job_id, dossier)
        return self.json(body, status)


class JobFailView(_WorkerView):
    url = API + "/jobs/{job_id}/fail"
    name = "api:curtain_studio:worker:fail"

    async def post(self, request: web.Request, job_id: str) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        if queue.audio_path(job_id) is None:
            return self.json_message("no such job", HTTPStatus.NOT_FOUND)
        try:
            body = await request.json()
        except ValueError:
            body = None
        reason = body.get("reason") if isinstance(body, dict) else None
        if not isinstance(reason, str):
            return self.json_message('the body must be {"reason": "..."}', HTTPStatus.BAD_REQUEST)
        await queue.fail(job_id, reason)
        return self.json({"failed": job_id})


class JobCoverView(_WorkerView):
    url = API + "/jobs/{job_id}/cover"
    name = "api:curtain_studio:worker:cover"

    async def get(self, request: web.Request, job_id: str) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        path = queue.cover_path(job_id)
        if path is None or not await request.app[KEY_HASS].async_add_executor_job(path.is_file):
            return self.json_message("no such job, or no cover", HTTPStatus.NOT_FOUND)
        return web.FileResponse(path, headers={"Content-Type": "application/octet-stream", "Cache-Control": "no-store"})


class _ChoreographyView(_WorkerView):
    async def _choreographies(self, request: web.Request) -> Choreographies | web.Response:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        if queue.choreographies is None:
            return self.json_message("Curtain Studio is not ready", HTTPStatus.SERVICE_UNAVAILABLE)
        return queue.choreographies


class ChoreographyNextView(_ChoreographyView):
    url = API + "/choreographies/next"
    name = "api:curtain_studio:worker:choreography_next"

    async def get(self, request: web.Request) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        wanted = None if request["waits"] else await store.next(request["worker"], request["stand_in"])
        return web.Response(status=HTTPStatus.NO_CONTENT) if wanted is None else self.json(wanted)


class ChoreographyView(_ChoreographyView):
    url = API + "/choreographies"
    name = "api:curtain_studio:worker:choreography"

    async def post(self, request: web.Request) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        if (request.content_length or 0) > MAX_FILE_BYTES:
            return self.json({"errors": [f"the file is larger than {MAX_FILE_BYTES // 1_000_000} MB"]}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            return self.json({"stored": await store.store(await request.read())})
        except ChoreographyError as err:
            return self.json({"errors": [str(err)]}, HTTPStatus.BAD_REQUEST)


class UniversalNextView(_ChoreographyView):
    url = API + "/universal/next"
    name = "api:curtain_studio:worker:universal_next"

    async def post(self, request: web.Request) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        if request["waits"]:
            return web.Response(status=HTTPStatus.NO_CONTENT)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or "pieces" not in body:
            return self.json({"errors": ['the body must be {"pieces": [...]}']}, HTTPStatus.BAD_REQUEST)
        try:
            wanted = await store.universal_next(body["pieces"], stand_in=request["stand_in"], covers=body.get("covers") is True)
        except ChoreographyError as err:
            return self.json({"errors": [str(err)]}, HTTPStatus.BAD_REQUEST)
        return web.Response(status=HTTPStatus.NO_CONTENT) if wanted is None else self.json(wanted)


class UniversalView(_ChoreographyView):
    url = API + "/universal"
    name = "api:curtain_studio:worker:universal"

    async def post(self, request: web.Request) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        if (request.content_length or 0) > MAX_FILE_BYTES:
            return self.json({"errors": [f"the file is larger than {MAX_FILE_BYTES // 1_000_000} MB"]}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            key, uid = await store.universal_store(await request.read())
        except ChoreographyError as err:
            return self.json({"errors": [str(err)]}, HTTPStatus.BAD_REQUEST)
        return self.json({"stored": key, "id": uid})


class UniversalFailView(_ChoreographyView):
    url = API + "/universal/{key}/fail"
    name = "api:curtain_studio:worker:universal_fail"

    async def post(self, request: web.Request, key: str) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not all(isinstance(body.get(k), str) for k in ("id", "version", "reason")):
            return self.json_message('the body must be {"id": "...", "version": "...", "reason": "..."}', HTTPStatus.BAD_REQUEST)
        if not await store.universal_fail(key, body["id"], body["version"], body["reason"]):
            return self.json_message("no such song or universal choreography", HTTPStatus.NOT_FOUND)
        return self.json({"failed": key, "id": body["id"]})


class ChoreographyFailView(_ChoreographyView):
    url = API + "/choreographies/{key}/fail"
    name = "api:curtain_studio:worker:choreography_fail"

    async def post(self, request: web.Request, key: str) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        try:
            body = await request.json()
        except ValueError:
            body = None
        flags = [body.get(k, False) for k in ("record_again", "give_back")] if isinstance(body, dict) else []
        if not flags or not isinstance(body.get("reason"), str) or not all(isinstance(f, bool) for f in flags) or all(flags):
            return self.json_message(
                'the body must be {"reason": "...", "record_again": false, "give_back": false}, and only one of the two can be true', HTTPStatus.BAD_REQUEST
            )
        if not await store.fail(key, body["reason"], *flags, stand_in=request["stand_in"]):
            return self.json_message("this worker is not designing this choreography", HTTPStatus.NOT_FOUND)
        return self.json({"failed": key})


class LightsMissingView(_ChoreographyView):
    """The choreographies that still need light for the room."""

    url = API + "/lights/missing"
    name = "api:curtain_studio:worker:lights_missing"

    async def get(self, request: web.Request) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        return self.json({"missing": [] if request["waits"] else store.lights.missing()})


class LightsView(_ChoreographyView):
    """The light of the room for one choreography: a lights file (docs/lights-format.md)."""

    url = API + "/lights/{choreography}"
    name = "api:curtain_studio:worker:lights"

    async def post(self, request: web.Request, choreography: str) -> web.StreamResponse:
        store = await self._choreographies(request)
        if isinstance(store, web.Response):
            return store
        if (request.content_length or 0) > MAX_FILE_BYTES:
            return self.json({"errors": [f"the file is larger than {MAX_FILE_BYTES // 1_000_000} MB"]}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            await store.lights.take(choreography, await request.read())
        except ChoreographyError as err:
            return self.json({"errors": [str(err)]}, HTTPStatus.BAD_REQUEST)
        return self.json({"stored": choreography})


class SongView(_WorkerView):
    """The copy of a song's measurements."""

    url = API + "/songs/{key}"
    name = "api:curtain_studio:worker:song"

    async def get(self, request: web.Request, key: str) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        if queue.measurements is None:
            return self.json_message("Curtain Studio is not ready", HTTPStatus.SERVICE_UNAVAILABLE)
        data = await queue.measurements.get(key)
        if data is None:
            return self.json_message("no measurements of this song", HTTPStatus.NOT_FOUND)
        return web.Response(body=data, content_type="application/zip", headers={"Cache-Control": "no-store"})

    async def put(self, request: web.Request, key: str) -> web.StreamResponse:
        queue = await self._queue(request)
        if isinstance(queue, web.Response):
            return queue
        if queue.measurements is None:
            return self.json_message("Curtain Studio is not ready", HTTPStatus.SERVICE_UNAVAILABLE)
        if not key_ok(key):
            return self.json({"errors": ["this is not the key of a song"]}, HTTPStatus.BAD_REQUEST)
        if not queue.dossiers.has(key):
            return self.json_message("no dossier of this song", HTTPStatus.NOT_FOUND)
        # The length can be missing from the headers, so what arrives is measured too.
        if (request.content_length or 0) > MAX_MEASUREMENTS_BYTES or len(data := await request.read()) > MAX_MEASUREMENTS_BYTES:
            return self.json({"errors": [f"the file is larger than {MAX_MEASUREMENTS_BYTES // 1_000_000} MB"]}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if not data.startswith(ZIP_MAGIC):
            return self.json({"errors": ["the body is not a ZIP file with something in it"]}, HTTPStatus.BAD_REQUEST)
        await queue.measurements.put(key, data)
        return self.json({"stored": key})


WORKER_VIEWS = (
    JobsNextView, JobAudioView, JobCoverView, JobResultView, JobFailView, ChoreographyNextView, ChoreographyView, ChoreographyFailView,
    UniversalNextView, UniversalView, UniversalFailView, SongView,
    LightsMissingView,
    LightsView,
)


# ------------------------------------------------------------------ websocket
def _worker_queue(hass: HomeAssistant) -> WorkerQueue:
    queue = hass.data.get(DOMAIN, {}).get("worker")
    if queue is None:
        raise ValueError("The worker queue is not loaded.")
    return queue


@callback
def _captures(hass: HomeAssistant) -> dict[str, Any]:
    manager = hass.data.get(DOMAIN, {}).get("capture")
    return manager.snapshot() if manager is not None else {}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/worker/token"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_worker_token(hass, connection, msg):
    return {"token": _worker_queue(hass).token, "api": API}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/worker/renew_token"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_worker_renew_token(hass, connection, msg):
    return {"token": await _worker_queue(hass).renew_token(), "api": API}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/worker/status"})
@websocket_api.async_response
@_guard
async def ws_worker_status(hass, connection, msg):
    queue = _worker_queue(hass)
    await queue.prune()
    return {**queue.status(), "captures": _captures(hass)}


WORKER_WS = (ws_worker_token, ws_worker_renew_token, ws_worker_status)
