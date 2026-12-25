"""Weekly schedule: time windows that put library items, effects, clocks... on the curtain.

Rules are checked in order; the first enabled rule whose window contains "now"
wins. A window is a start and end time on chosen weekdays (the day it starts);
times are "HH:MM" or "sunrise"/"sunset" with an optional +/- minutes offset, and
a window may cross midnight. When no rule applies, the fallback runs: nothing
(keep whatever is shown), "off", or any action.

Applying happens only when the winning rule changes, so a manual show from the
page or an automation stays until the schedule's next change ("Resume" applies
the current rule again at once).

Several curtains (docs/adr/004): a rule names the curtains it is for, or none
for every curtain. Each curtain can switch the schedule off for itself and can
have its own fallback; "enabled" and "fallback" at the top are the defaults for
curtains without their own setting.
"""

from __future__ import annotations

import copy
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import uuid4

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .sources import validate_action
from .wire import NotByWire

_LOGGER = logging.getLogger(__name__)

SIGNAL_SCHEDULE = f"{DOMAIN}_schedule"
MAX_RULES = 60
TIME_RE = re.compile(r"^\s*(?:(\d{1,2}):(\d{2})|(sunrise|sunset)\s*(?:([+-])\s*(\d{1,3}))?)\s*$", re.I)
RETRY_AFTER = timedelta(seconds=90)


def parse_when(value: str) -> tuple[str, int, int] | None:
    m = TIME_RE.match(str(value or ""))
    if not m:
        return None
    if m.group(1) is not None:
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 24 or mi > 59 or (h == 24 and mi):
            return None
        return ("clock", h, mi)
    offset = int(m.group(5) or 0) * (-1 if m.group(4) == "-" else 1)
    return (m.group(3).lower(), offset, 0)


def _curtain_list(value: Any) -> list[str] | None:
    """A rule's curtains as upper-case addresses; None (or empty) = every curtain."""
    if value in (None, "", []):
        return None
    items = value if isinstance(value, list) else [value]
    clean = sorted({str(v).strip().upper() for v in items if str(v).strip()})
    return clean or None


def rule_applies(rule: dict[str, Any], curtain: str | None) -> bool:
    """Whether a rule is for this curtain. curtain=None asks about any curtain."""
    wanted = _curtain_list(rule.get("curtain"))
    return curtain is None or wanted is None or curtain.upper() in wanted


class Scheduler:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store = Store(hass, 1, f"{DOMAIN}.schedule")
        self.config: dict[str, Any] = {"enabled": False, "rules": [], "fallback": None, "curtains": {}}
        self._unsub: CALLBACK_TYPE | None = None
        # Per curtain: what the scheduler last applied and the engine job it started.
        self._applied: dict[str, dict[str, Any]] = {}
        self.status: dict[str, Any] = {"active": None, "until": None, "next": None, "next_at": None, "curtains": {}}

    async def async_load(self) -> None:
        stored = await self.store.async_load()
        if isinstance(stored, dict):
            self.config.update({k: stored[k] for k in ("enabled", "rules", "fallback", "curtains") if k in stored})
        # Version 2.3.0 stored a rule's curtain as one address string.
        for rule in self.config["rules"]:
            rule["curtain"] = _curtain_list(rule.get("curtain"))
        if not isinstance(self.config.get("curtains"), dict):
            self.config["curtains"] = {}

    @callback
    def start(self) -> None:
        if self._unsub is None:
            self._unsub = async_track_time_interval(self.hass, self._tick, timedelta(seconds=15))
        self.hass.async_create_task(self.tick())

    @callback
    def shutdown(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    # ----------------------------------------------------------------- config
    async def save(self, config: dict[str, Any]) -> dict[str, Any]:
        rules_in = config.get("rules", self.config["rules"])
        if not isinstance(rules_in, list) or len(rules_in) > MAX_RULES:
            raise ValueError(f"at most {MAX_RULES} rules")
        rules = []
        for raw in rules_in:
            if not isinstance(raw, dict):
                raise ValueError("each rule must be an object")
            name = str(raw.get("name") or "").strip()[:80] or "Rule"
            days = sorted({int(d) for d in raw.get("days", range(7)) if 0 <= int(d) <= 6})
            if not days:
                raise ValueError(f"{name}: pick at least one day")
            for key in ("start", "end"):
                if parse_when(raw.get(key, "")) is None:
                    raise ValueError(f"{name}: {key} must be HH:MM or sunrise/sunset ±minutes")
            action = validate_action(self.hass, raw.get("action"))
            brightness = raw.get("brightness")
            if brightness not in (None, ""):
                brightness = max(1, min(100, int(brightness)))
            else:
                brightness = None
            rules.append(
                {
                    "id": str(raw.get("id") or uuid4().hex[:10]),
                    "name": name,
                    "enabled": bool(raw.get("enabled", True)),
                    "days": days,
                    "start": str(raw["start"]).strip(),
                    "end": str(raw["end"]).strip(),
                    "action": action,
                    "brightness": brightness,
                    "curtain": _curtain_list(raw.get("curtain")),
                }
            )
        fallback = config.get("fallback", self.config.get("fallback"))
        if fallback is not None:
            fallback = validate_action(self.hass, fallback)
        curtains = self._clean_curtains(config.get("curtains", self.config.get("curtains")))
        self.config = {
            "enabled": bool(config.get("enabled", self.config["enabled"])),
            "rules": rules,
            "fallback": fallback,
            "curtains": curtains,
        }
        await self.store.async_save(self.config)
        # Re-evaluate at once; changed rules apply now.
        self._applied.clear()
        await self.tick()
        return self.snapshot()

    def _clean_curtains(self, raw: Any) -> dict[str, dict[str, Any]]:
        """Per-curtain settings: {"AA:BB…": {"enabled": bool, "fallback": action or None}}.

        A missing key means "use the default at the top"; a present "fallback"
        of None means "keep whatever is shown" for that curtain.
        """
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("curtains must be an object keyed by curtain address")
        clean: dict[str, dict[str, Any]] = {}
        for address, settings in raw.items():
            if not isinstance(settings, dict):
                raise ValueError(f"settings for {address} must be an object")
            entry: dict[str, Any] = {}
            if "enabled" in settings and settings["enabled"] is not None:
                entry["enabled"] = bool(settings["enabled"])
            if "fallback" in settings:
                fb = settings["fallback"]
                entry["fallback"] = None if fb is None else validate_action(self.hass, fb)
            if entry:
                clean[str(address).upper()] = entry
        return clean

    def enabled_for(self, address: str) -> bool:
        own = self.config.get("curtains", {}).get(address.upper(), {})
        return bool(own.get("enabled", self.config["enabled"]))

    def fallback_for(self, address: str) -> dict[str, Any] | None:
        own = self.config.get("curtains", {}).get(address.upper(), {})
        return own["fallback"] if "fallback" in own else self.config.get("fallback")

    async def set_enabled(self, enabled: bool, curtains: list[str] | None = None) -> None:
        """Switch the schedule on or off for the given curtains, or as the default for all.

        Without curtains this is the page's main switch: it sets the default
        and drops every curtain's own on/off, so all curtains follow it.
        """
        per = self.config.setdefault("curtains", {})
        if curtains is None:
            self.config["enabled"] = bool(enabled)
            for address in list(per):
                per[address].pop("enabled", None)
                if not per[address]:
                    del per[address]
            targets = None
        else:
            targets = [c.upper() for c in curtains]
            for address in targets:
                per.setdefault(address, {})["enabled"] = bool(enabled)
        await self.store.async_save(self.config)
        await self.resume(targets)
        # The status may not change, the switches and the page must still redraw.
        async_dispatcher_send(self.hass, SIGNAL_SCHEDULE)

    async def resume(self, curtains: list[str] | None = None) -> None:
        """Apply the current rule again now, on the given curtains or on all."""
        if curtains is None:
            self._applied.clear()
        else:
            for address in curtains:
                self._applied.pop(address.upper(), None)
        await self.tick()

    def snapshot(self) -> dict[str, Any]:
        return {"config": copy.deepcopy(self.config), "status": dict(self.status)}

    # ------------------------------------------------------------------- time
    def _moment(self, when: str, day: date) -> datetime | None:
        parsed = parse_when(when)
        if parsed is None:
            return None
        kind, a, b = parsed
        if kind == "clock":
            base = datetime.combine(day, time(0, 0), tzinfo=dt_util.get_default_time_zone())
            return base + timedelta(hours=a, minutes=b)
        event = get_astral_event_date(self.hass, kind, day)
        if event is None:
            return None
        return dt_util.as_local(event) + timedelta(minutes=a)

    def windows(self, rule: dict[str, Any], around: datetime, days_back: int = 1, days_ahead: int = 8):
        """(start, end) windows of a rule that start on the days around 'around'."""
        today = around.date()
        for offset in range(-days_back, days_ahead + 1):
            day = today + timedelta(days=offset)
            if day.weekday() not in rule["days"]:
                continue
            start = self._moment(rule["start"], day)
            end = self._moment(rule["end"], day)
            if start is None or end is None:
                continue
            if end <= start:
                end_next = self._moment(rule["end"], day + timedelta(days=1))
                if end_next is None:
                    continue
                end = end_next
            yield start, end

    def active_rule(self, now: datetime, curtain: str | None = None) -> tuple[dict[str, Any] | None, datetime | None]:
        for rule in self.config["rules"]:
            if not rule.get("enabled", True) or not rule_applies(rule, curtain):
                continue
            for start, end in self.windows(rule, now, days_back=1, days_ahead=0):
                if start <= now < end:
                    return rule, end
        return None, None

    def next_change(self, now: datetime, curtain: str | None = None) -> tuple[str | None, datetime | None]:
        best: tuple[str | None, datetime | None] = (None, None)
        for rule in self.config["rules"]:
            if not rule.get("enabled", True) or not rule_applies(rule, curtain):
                continue
            for start, _end in self.windows(rule, now, days_back=0, days_ahead=7):
                if start > now and (best[1] is None or start < best[1]):
                    best = (rule["name"], start)
        return best

    # ------------------------------------------------------------------- tick
    async def _tick(self, _now: datetime) -> None:
        await self.tick()

    async def tick(self) -> None:
        from . import engines  # noqa: PLC0415

        now = dt_util.now()
        status: dict[str, Any] = {"active": None, "until": None, "next": None, "next_at": None, "curtains": {}}
        nxt, nxt_at = self.next_change(now)
        status["next"], status["next_at"] = nxt, nxt_at.isoformat() if nxt_at else None
        for engine in list(engines(self.hass).values()):
            rule, until = self.active_rule(now, engine.address)
            if status["active"] is None and rule is not None:
                status["active"], status["until"] = rule["name"], until.isoformat() if until else None
            own_next, own_next_at = self.next_change(now, engine.address)
            status["curtains"][engine.address] = {
                "enabled": self.enabled_for(engine.address),
                "active": rule["name"] if rule else None,
                "until": until.isoformat() if until else None,
                "next": own_next,
                "next_at": own_next_at.isoformat() if own_next_at else None,
            }
            if not self.enabled_for(engine.address):
                continue
            if engine.running and engine.status.get("origin") == "show":
                # A music show has the curtain; the rule applies once the show is over.
                continue
            key = rule["id"] if rule else "__fallback__"
            applied = self._applied.get(engine.address)
            if applied and applied["key"] == key:
                # Same slot. Retry only when our own job failed (e.g. curtain out of reach).
                if (
                    engine.job_serial == applied["serial"]
                    and not engine.running
                    and engine.status.get("error")
                    and now - applied["at"] > RETRY_AFTER
                ):
                    _LOGGER.info("Schedule: retrying %s after error: %s", key, engine.status["error"])
                else:
                    continue
            await self._apply(engine, rule, until, key, now)
        if status != self.status:
            self.status = status
            async_dispatcher_send(self.hass, SIGNAL_SCHEDULE)

    async def _apply(self, engine, rule, until, key, now) -> None:
        if rule is None:
            action = self.fallback_for(engine.address)
            name = "fallback"
            brightness = None
        else:
            action = rule["action"]
            name = rule["name"]
            brightness = rule.get("brightness")
        serial = engine.job_serial
        try:
            if action is not None:
                if brightness:
                    engine.brightness = brightness
                duration = (until - now).total_seconds() + 1 if until else None
                serial = await engine.play(action, duration=duration, origin="schedule", name=name)
                _LOGGER.info("Schedule: %s on %s", name, engine.display_name)
        except NotByWire as err:
            _LOGGER.warning("Schedule: %s skips %s: %s", engine.display_name, name, err)
            engine._changed(error=f"The schedule skips {name}: {err}")  # noqa: SLF001
            serial = None  # matches no job, so tick() does not try again
        except Exception as err:  # noqa: BLE001 - keep the scheduler alive
            _LOGGER.warning("Schedule: could not start %s: %s", name, err)
            engine._changed(error=f"schedule {name}: {err}")  # noqa: SLF001
            # Switching off and native modes move the serial before their Bluetooth command fails. Remember the
            # serial as the failure left it, so the retry in tick() recognises the failure as its own.
            serial = engine.job_serial
        self._applied[engine.address] = {"key": key, "serial": serial, "at": now}
