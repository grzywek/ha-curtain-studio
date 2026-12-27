"""Another app's colours on the curtain while it plays a song (docs/adr/010).

The app (Wokal, which shows a song's lyrics on a projector) plays the song itself and shows a soft picture
behind the lyrics. It sends that picture, the song's beats and the moment it is at; the curtain shows the
same colours, which flow slowly. The picture has to keep the cover's own colours: how pale they are decides
how many LEDs are white (docs/adr/012), and a cream made stronger arrives as an orange.

API v1, under ``/api/curtain_studio/backdrop/v1``. Every request carries ``Authorization: Bearer <key>``; the
key is made here, shown in the panel and opens only these views (api_token.py).

- ``GET``            the home's name, the version and the curtains to choose from.
- ``PUT song``       the open song: ``{"session", "app", "song": {"title", "artist", "duration"}, "ground":
  {"width", "height", "rgb"}, "beats": {"source": "beats"|"onsets", "times", "strong"} | null, "curtains":
  [id, ...], "rate", "position", "playing"}``. The same session again replaces what it sent before (another
  tempo, beats found meanwhile). A new session replaces the last one.
- ``POST position``  ``{"session", "position", "playing"}`` at every start, pause, jump and loop, and every
  few seconds in between. 409 when Curtain Studio does not know the session: send the song again.
- ``POST end``       ``{"session"}``: the song was closed.
- ``GET colours?session=<session>``  the colours of the choreography that plays with the open song: ``{"session", "choreography",
  "colours": [{"at", "colours", "light"}, ...]}`` (choreography_colours.py), for the app's own picture and whatever else is in the room.
  Without a choreography, ``choreography`` is null and the list empty. 409 as above.

The answers to ``song`` and ``position`` have ``choreography``: an id that changes when other colours belong to the song, or null. The app asks for
the colours when it reads another id than before.

Times are seconds of the song. `rate` is how many of them pass in a second; the show is built in seconds of
the clock on the wall (`position / rate`), as the runner needs it.

A song that has a choreography plays it on curtains by wire, like a song on a media player (choreography.py). Wokal's titles leave out a
recording's version, so title, artist and length say which song it is. The other curtains show the picture's colours or the chosen scene.

The curtain keeps one brightness. It used to pulse with `beats`, and the owner found that the whole curtain
blinking looked broken (docs/adr/010). Optional opening scenes use markers for motion at constant brightness.
Every `pulses` in an answer is false. Both stay in v1 because Wokal sends the one and reads the other.

A session is a show like any other (runner.py): one lane per curtain with one look, `choreography`, `ground` or `prelude` (sources.py).
It ends LINGER_S after the app closes the song, so that the next one takes over without a gap, or
STALE_S after the app's last word. A curtain that was off when the session began is switched off again.
"""

from __future__ import annotations

import asyncio
import logging
from http import HTTPStatus
from typing import Any

import voluptuous as vol
from aiohttp import web
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store

from .api_token import bearer_ok, new_token
from .choreography import SIGNAL_CHOREOGRAPHY, Choreographies, ChoreographyError, what
from .choreography_colours import colours_of
from .clock import REAL_TIME, PushedClock, TimeSource, Track
from .const import DOMAIN
from .fixtures import CurtainFixture
from .ground import Ground
from .prelude import select_style
from .runner import NO_FIXTURE_LEFT, CurtainWorker, ShowManager, ShowRunner
from .scene_colors import OWN, cover_palette, scene_palette
from .showmodel import MAX_BEATS, MAX_SONG_S, normalize_show
from .ws import _guard

_LOGGER = logging.getLogger(__name__)

API = "/api/curtain_studio/backdrop/v1"
STORE_KEY = f"{DOMAIN}.backdrop"
STORE_VERSION = 1
SOURCE = "app"  # stands where a show names its media player

STALE_S = 45.0  # the app says where it is every few seconds; this long without a word and it is gone
LINGER_S = 20.0  # between two songs the curtain keeps its picture; a scene moves on for the first part of it (runner.BETWEEN_S)
RETRY_S = 10.0  # after Bluetooth failed


def _number(low: float, high: float):
    def check(value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
            raise vol.Invalid(f"must be a number from {low:g} to {high:g}")
        return float(value)

    return check


def _ground(value: Any) -> Ground:
    try:
        return Ground.from_dict(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


_TIMES = vol.All([_number(0, MAX_SONG_S)], vol.Length(max=MAX_BEATS))
_SESSION = vol.All(str, vol.Length(min=1, max=64))
SONG_SCHEMA = vol.Schema(
    {
        vol.Required("session"): _SESSION,
        vol.Optional("app", default=""): vol.All(str, vol.Length(max=120)),
        vol.Required("song"): {
            vol.Required("title"): vol.All(str, vol.Length(min=1, max=200)),
            vol.Optional("artist", default=""): vol.All(str, vol.Length(max=200)),
            vol.Required("duration"): _number(1, MAX_SONG_S),
        },
        vol.Required("ground"): _ground,
        vol.Optional("beats", default=None): vol.Any(
            None,
            {
                vol.Required("source"): vol.In(["beats", "onsets"]),
                vol.Required("times"): _TIMES,
                vol.Optional("strong", default=list): _TIMES,
            },
        ),
        vol.Optional("curtains", default=list): vol.All([str], vol.Length(max=16)),
        vol.Optional("rate", default=1.0): _number(0.25, 4),
        vol.Optional("position", default=0.0): _number(0, MAX_SONG_S),
        vol.Optional("playing", default=False): bool,
    }
)
POSITION_SCHEMA = vol.Schema(
    {vol.Required("session"): _SESSION, vol.Required("position"): _number(0, MAX_SONG_S), vol.Required("playing"): bool}
)
END_SCHEMA = vol.Schema({vol.Required("session"): _SESSION})


class UnknownSession(HomeAssistantError):
    """The app speaks of a session Curtain Studio does not have (it restarted, or another one took over)."""


# ----------------------------------------------------------------- the show
def lane(fixture: CurtainFixture, look: dict[str, Any]) -> dict[str, Any]:
    """One curtain's lane: one continuous look from start to end, at the curtain's own brightness."""
    return {
        "name": fixture.name,
        "fixtures": [fixture.id],
        "cues": [{"t": 0, "look": look}],
        "accents": [],
        "brightness": [],
    }


def scene_colours(data: dict[str, Any], scene: str, strength: str) -> list[str] | None:
    """The scene's palette with colours of the app's picture in it; None if it keeps its own."""
    if scene == "ground" or strength == OWN:
        return None
    return scene_palette(select_style(scene, data["song"]), cover_palette(data["ground"].pixels), strength)


def build_show(
    hass: HomeAssistant, data: dict[str, Any], fixtures: list[CurtainFixture], scene: str = "ground",
    palette: list[str] | None = None, choreography: str | None = None, opens: list[float] | None = None,
) -> dict[str, Any]:
    """The session's show, validated like a saved one. `palette`: a scene's colours, if not its own (`scene_colours`). `choreography`: what
    curtains by wire play instead, and `opens`, when its bars start in the song.

    The beat light follows the choreography's bars, else the app's beats. Loud moments (`onsets`) have no first one in each bar."""
    rate, song = data["rate"], data["song"]
    length = song["duration"] / rate
    marks = data.get("beats") or {}
    if scene == "ground":
        look = data["ground"].look()
    else:
        style = select_style(scene, song)
        look = {"type": "prelude", "style": style, "rate": rate, "times": marks.get("times", []), "strong": marks.get("strong", [])}
        if palette is not None:
            look["palette"] = palette
    own = {"type": "choreography", "id": choreography, "rate": rate} if choreography else look
    bars = [t / rate for t in opens or (marks.get("strong", []) if marks.get("source") == "beats" else [])]
    return normalize_show(
        hass,
        {
            "name": song["title"],
            "song": {"title": song["title"], "artist": song["artist"], "duration": length},
            "origin": {"kind": "backdrop", "label": data["app"][:80]},
            "analysis": {"duration": length, "bars": [t for t in bars if t <= length]},
            "lanes": [lane(fx, own if fx.engine.capabilities["rgb"] else look) for fx in fixtures],
        },
    )


# ------------------------------------------------------------------ sessions
class Session:
    """One open song of the app."""

    def __init__(self, data: dict[str, Any], clock: PushedClock, now: float) -> None:
        self.data = data
        self.id: str = data["session"]
        self.clock = clock
        self.runner: ShowRunner | None = None
        self.choreography: str | None = None  # the one that plays
        self.edition: str | None = None  # which file it is
        self.colours: list[dict[str, Any]] | None = None  # its colours, once the app has asked
        self.missing: list[str] = []
        self.was_off: set[str] = set()
        self.seen = now
        self.closing: float | None = None  # when the closed song's session ends
        self.failed_at: float | None = None

    @property
    def rate(self) -> float:
        return self.data["rate"]

    @property
    def recording(self) -> Track:
        """The song at its own tempo, to look up its choreography. With a `source`, a title counts without its version."""
        song = self.data["song"]
        return Track("", song["title"], song["artist"], "", song["duration"], SOURCE)


class BackdropManager:
    """The app's key and its one session."""

    def __init__(
        self, hass: HomeAssistant, shows: ShowManager, time_source: TimeSource = REAL_TIME, *, choreographies: Choreographies | None = None
    ) -> None:
        self.hass = hass
        self.shows = shows
        self.time = time_source
        self.choreographies = choreographies
        self._unsub = async_dispatcher_connect(hass, SIGNAL_CHOREOGRAPHY, self._choreography_changed)
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self.recent: list[dict[str, Any]] = []
        self.token = ""
        self.session: Session | None = None
        self.last_app: dict[str, Any] | None = None
        self._lock = asyncio.Lock()
        self._changed = asyncio.Event()
        self._watch: asyncio.Task | None = None

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self.token = str(stored.get("token") or "")
            recent = stored.get("recent")
            if isinstance(recent, list):
                self.recent = [s for s in recent if isinstance(s, dict)][:100]
        if not self.token:
            await self.renew_token()

    def _stored(self) -> dict[str, Any]:
        return {"token": self.token, "recent": self.recent}

    def _remember(self, song: dict[str, Any]) -> None:
        # This is display history. Metadata alone cannot identify a recording for a show.
        entry = {key: song[key] for key in ("artist", "title", "duration")}
        if self.recent and entry == self.recent[0]:
            return
        self.recent = [entry, *(s for s in self.recent if s != entry)][:100]
        self._store.async_delay_save(self._stored, 5)

    async def renew_token(self) -> str:
        self.token = new_token()
        await self._store.async_save(self._stored())
        return self.token

    # --------------------------------------------------------------- the API
    def curtains(self) -> list[dict[str, Any]]:
        fixtures, _missing = self.shows.resolve_fixtures(None)
        return [
            {"id": fx.id, "name": fx.name, "available": fx.engine.link.available, "pulses": False}
            for fx in fixtures
            if isinstance(fx, CurtainFixture)
        ]

    async def open(self, data: dict[str, Any]) -> dict[str, Any]:
        """The app opened a song, or sends the open one again with something changed."""
        async with self._lock:
            now = self.time.now()
            song = data["song"]
            clock = PushedClock(Track(data["session"], song["title"], song["artist"], "", song["duration"] / data["rate"]), self.time)
            clock.push(data["position"] / data["rate"], data["playing"])
            session = Session(data, clock, now)
            before, self.session = self.session, session
            self.last_app = {"name": data["app"], "seen": self.time.utcnow().isoformat()}
            same = before is not None and before.id == session.id and before.data["curtains"] == data["curtains"]
            if same:
                session.choreography, session.edition, session.colours = before.choreography, before.edition, before.colours
            if same and self._taken(before):
                # Only its tempo or beats changed: whoever took the curtain keeps it until the next song.
                session.runner, session.was_off = before.runner, before.was_off
            else:
                await self._launch(session, before)
                if before is not None:
                    await self._drop_left_out(before, session)
            self._remember(song)
            self._keep_watch()
            return self.report(session)

    async def position(self, data: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            session = self._known(data["session"])
            now = self.time.now()
            reopened = session.closing is not None
            session.seen, session.closing = now, None
            if reopened and session.runner is not None:
                session.runner.move_on(False)
            session.clock.push(data["position"] / session.rate, data["playing"])
            if self._failed(session):
                if session.failed_at is None:
                    session.failed_at = now
                elif now - session.failed_at >= RETRY_S:
                    session.failed_at = None
                    await self._launch(session, session)
            self._changed.set()
            return self.report(session)

    async def end(self, data: dict[str, Any]) -> None:
        """The app closed the song. The curtain keeps the picture a little longer: the next song may follow."""
        async with self._lock:
            session = self._known(data["session"])
            session.clock.push(session.clock.position(), False)
            session.closing = self.time.now() + LINGER_S
            if session.runner is not None and not session.runner.done:
                session.runner.move_on()
            self._changed.set()

    def _known(self, session_id: str) -> Session:
        if self.session is None or self.session.id != session_id:
            raise UnknownSession("Curtain Studio does not know this session. Send the song again.")
        return self.session

    # ------------------------------------------------------------ the session
    async def _launch(self, session: Session, before: Session | None) -> None:
        """Start the session's show. `before` had the curtains until now: the last song, or this one's failed try."""
        found, session.missing = self.shows.resolve_fixtures(session.data["curtains"] or None)
        fixtures = [fx for fx in found if isinstance(fx, CurtainFixture)]
        if not fixtures:
            session.runner = None
            _LOGGER.warning("Curtain Studio has no curtain for %s: %s", session.data["app"] or "the app", "; ".join(session.missing))
            return
        # A curtain that still shows this app's colours was found off or on earlier; any other is looked at now.
        held = {w.fixture.id for w in self._workers(before) if w.engine.job_serial == w.serial} if before else set()
        off = {fx.id for fx in fixtures if fx.engine.showing == "off" or fx.engine.link.state.get("power") is False}
        session.was_off = (before.was_off & held if before else set()) | (off - held)
        settings = self.shows.store.settings()
        scene = settings.get("wokal_scene", "ground")
        palette = await self.hass.async_add_executor_job(scene_colours, session.data, scene, settings.get("scene_colours", OWN))
        session.choreography, opens = await self._choreography(session, fixtures)
        edition = self.choreographies.edition(session.choreography) if session.choreography and self.choreographies else None
        if edition != session.edition:
            session.edition, session.colours = edition, None
        show = build_show(self.hass, session.data, fixtures, scene, palette, session.choreography, opens)
        by_id = {fx.id: fx for fx in fixtures}
        lanes: list[Any] = [(ln, by_id[ln["fixtures"][0]]) for ln in show["lanes"]]
        session.runner = await self.shows.start_pushed(show, SOURCE, session.clock, lanes)

    async def _choreography(self, session: Session, fixtures: list[CurtainFixture]) -> tuple[str | None, list[float]]:
        """The choreography that plays with the open song, and when its bars start."""
        store, track = self.choreographies, session.recording
        if store is None or not any(fx.engine.capabilities["rgb"] for fx in fixtures):
            return None, []
        store.try_again(track)
        while (choice := store.find(track)).id is not None:  # one that cannot be read is left out the next time
            try:
                return choice.id, await store.bars(choice.id) or await store.analysed_bars(track)
            except ChoreographyError as err:
                _LOGGER.warning("Curtain Studio cannot play the choreography of %s: %s", track.describe(), err)
        return None, []

    async def colours(self, session_id: str) -> dict[str, Any]:
        """The colours of the choreography on the curtain, for what the app shows itself."""
        while (edition := self.report(session := self._known(session_id))["choreography"]) is not None:
            if session.colours is not None:
                return {"session": session.id, "choreography": edition, "colours": session.colours}
            try:
                pictures = await self.choreographies.pictures(session.choreography)
            except ChoreographyError as err:
                raise HomeAssistantError(f"The choreography cannot be read: {err}") from err
            found = await self.hass.async_add_executor_job(colours_of, pictures)
            if session.edition == edition:  # else another one took its place meanwhile
                session.colours = found
        return {"session": session.id, "choreography": None, "colours": []}

    @callback
    def _choreography_changed(self, key: str | None, change: str) -> None:
        session = self.session
        if session is None or self.choreographies is None or not self.choreographies.changes(session.recording, session.choreography, key, change):
            return
        self.hass.async_create_background_task(self._again(session), name="curtain_studio backdrop choreography")

    async def _again(self, session: Session) -> None:
        """Another choreography plays with the open song, from the same place in it. Whoever took the curtain keeps it."""
        async with self._lock:
            if self.session is session and session.closing is None and session.runner is not None and not session.runner.done:
                await self._launch(session, session)

    @staticmethod
    def _workers(session: Session) -> list[CurtainWorker]:
        return [w for w in session.runner.workers if isinstance(w, CurtainWorker)] if session.runner else []

    def _failed(self, session: Session) -> bool:
        """Every curtain dropped out by itself (Bluetooth). One that something else took over stays with it:
        whoever pressed a button in the panel meant it."""
        runner = session.runner
        return (
            runner is not None
            and runner.done
            and runner.reason == NO_FIXTURE_LEFT
            and all(w.engine.job_serial == w.serial for w in self._workers(session))
        )

    def _taken(self, session: Session) -> bool:
        return session.runner is not None and session.runner.done and not self._failed(session)

    async def _drop_left_out(self, before: Session, session: Session) -> None:
        """Curtains the new song does not use go back to how they were."""
        if before.runner is not None:
            await before.runner.stop("another song was opened")  # does nothing when the new show ended it already
        used = {w.fixture.id for w in self._workers(session)}
        await self._put_back([w for w in self._workers(before) if w.fixture.id not in used], before.was_off)
        session.was_off = {key for key in session.was_off if key in used}

    async def _put_back(self, workers: list[CurtainWorker], was_off: set[str]) -> None:
        for worker in workers:
            if worker.fixture.id not in was_off or worker.engine.job_serial != worker.serial:
                continue  # it was on, or something else has it now
            try:
                await worker.engine.turn_off(origin="show")
            except Exception as err:  # noqa: BLE001 - the other curtains get their turn; the log and the panel say it
                _LOGGER.warning("Curtain Studio could not switch %s off after the song: %s", worker.fixture.name, err)
                worker.engine._changed(error=f"could not switch off: {err}")  # noqa: SLF001

    async def _finish(self, reason: str) -> None:
        async with self._lock:
            session, self.session = self.session, None
            if session is None or session.runner is None:
                return
            await session.runner.stop(reason)
            await self._put_back(self._workers(session), session.was_off)

    def _keep_watch(self) -> None:
        self._changed.set()
        if self._watch is None or self._watch.done():
            self._watch = self.hass.async_create_background_task(self._watching(), name="curtain_studio backdrop")

    async def _watching(self) -> None:
        """Ends the session when the song was closed, or when the app fell silent."""
        while (session := self.session) is not None:
            self._changed.clear()
            until = session.closing if session.closing is not None else session.seen + STALE_S
            left = until - self.time.now()
            if left <= 0:
                await self._finish("the song was closed" if session.closing is not None else "the app stopped reporting")
                return
            await self.time.wait([self._changed], left)

    async def shutdown(self) -> None:
        self._unsub()
        await self._finish("Home Assistant is stopping")

    # ---------------------------------------------------------------- status
    def report(self, session: Session) -> dict[str, Any]:
        """What the app hears back: whether its colours are on the curtain, and if not, why."""
        runner = session.runner
        if runner is None:
            state, detail = "no_curtain", "; ".join(session.missing)
        elif not runner.done:
            state, detail = "showing", "; ".join([*session.missing, *runner.errors[-1:]])
        elif self._failed(session):
            state, detail = "failed", "; ".join(runner.errors[-2:])
        else:
            state, detail = "taken", runner.reason or ""
        return {"session": session.id, "state": state, "detail": detail, "pulses": False,
                "choreography": session.edition if state == "showing" else None}

    def status(self) -> dict[str, Any]:
        session = self.session
        return {
            "recent": list(self.recent),
            "app": dict(self.last_app) if self.last_app else None,
            "curtains": self.curtains(),
            "session": None
            if session is None
            else {**self.report(session), "title": session.data["song"]["title"], "artist": session.data["song"]["artist"],
                  "playing": session.clock.playing, "plays": what(session.choreography) if session.choreography else None},
        }


# ---------------------------------------------------------------------- views
class _BackdropView(HomeAssistantView):
    """The app's key on every request; Home Assistant's own login is not used."""

    requires_auth = False

    def _manager(self, request: web.Request) -> BackdropManager | web.Response:
        manager: BackdropManager | None = request.app[KEY_HASS].data.get(DOMAIN, {}).get("backdrop")
        if manager is None:
            return self.json_message("Curtain Studio is not ready", HTTPStatus.SERVICE_UNAVAILABLE)
        if not bearer_ok(request, manager.token):
            return self.json_message("invalid key", HTTPStatus.UNAUTHORIZED)
        return manager

    async def _run(self, request: web.Request, schema: vol.Schema, work: str) -> web.Response:
        manager = self._manager(request)
        if isinstance(manager, web.Response):
            return manager
        try:
            data = schema(await request.json())
        except vol.Invalid as err:
            return self.json_message(str(err), HTTPStatus.BAD_REQUEST)
        except ValueError as err:
            return self.json_message(f"the body is not JSON: {err}", HTTPStatus.BAD_REQUEST)
        try:
            return self.json(await getattr(manager, work)(data) or {})
        except UnknownSession as err:
            return self.json_message(str(err), HTTPStatus.CONFLICT)
        except HomeAssistantError as err:
            return self.json_message(str(err), HTTPStatus.SERVICE_UNAVAILABLE)


class BackdropView(_BackdropView):
    url = API
    name = "api:curtain_studio:backdrop"

    async def get(self, request: web.Request) -> web.Response:
        manager = self._manager(request)
        if isinstance(manager, web.Response):
            return manager
        from . import VERSION  # noqa: PLC0415

        return self.json({"home": manager.hass.config.location_name, "version": VERSION, "curtains": manager.curtains()})


class BackdropSongView(_BackdropView):
    url = API + "/song"
    name = "api:curtain_studio:backdrop:song"

    async def put(self, request: web.Request) -> web.Response:
        return await self._run(request, SONG_SCHEMA, "open")


class BackdropPositionView(_BackdropView):
    url = API + "/position"
    name = "api:curtain_studio:backdrop:position"

    async def post(self, request: web.Request) -> web.Response:
        return await self._run(request, POSITION_SCHEMA, "position")


class BackdropEndView(_BackdropView):
    url = API + "/end"
    name = "api:curtain_studio:backdrop:end"

    async def post(self, request: web.Request) -> web.Response:
        return await self._run(request, END_SCHEMA, "end")


class BackdropColoursView(_BackdropView):
    url = API + "/colours"
    name = "api:curtain_studio:backdrop:colours"

    async def get(self, request: web.Request) -> web.Response:
        manager = self._manager(request)
        if isinstance(manager, web.Response):
            return manager
        try:
            return self.json(await manager.colours(request.query.get("session", "")))
        except UnknownSession as err:
            return self.json_message(str(err), HTTPStatus.CONFLICT)
        except HomeAssistantError as err:
            return self.json_message(str(err), HTTPStatus.SERVICE_UNAVAILABLE)


BACKDROP_VIEWS = (BackdropView, BackdropSongView, BackdropPositionView, BackdropEndView, BackdropColoursView)


# ------------------------------------------------------------------ websocket
def _backdrop(hass: HomeAssistant) -> BackdropManager:
    manager = hass.data.get(DOMAIN, {}).get("backdrop")
    if manager is None:
        raise ValueError("The backdrop API is not loaded.")
    return manager


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/backdrop/token"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_backdrop_token(hass, connection, msg):
    return {"token": _backdrop(hass).token, "api": API}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/backdrop/renew_token"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_backdrop_renew_token(hass, connection, msg):
    return {"token": await _backdrop(hass).renew_token(), "api": API}


@websocket_api.websocket_command({vol.Required("type"): "curtain_studio/backdrop/status"})
@websocket_api.async_response
@_guard
async def ws_backdrop_status(hass, connection, msg):
    return _backdrop(hass).status()


BACKDROP_WS = (ws_backdrop_token, ws_backdrop_renew_token, ws_backdrop_status)
