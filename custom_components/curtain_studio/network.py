"""How well the devices of a show are reached over the network, for the page Sync (docs/adr/030).

`Network` pings them every few seconds while a show runs or somebody looks at the page, and keeps half an hour of answers. The pings run in a
thread of their own: timed by Home Assistant's event loop, a busy Home Assistant would look like a slow network. Only addresses in the
home network are pinged.

The pings are made by icmplib, which comes with Home Assistant. Where it is missing, or where Home Assistant may not send pings, `error` says so.
"""

from __future__ import annotations

import ipaddress
import socket
import statistics
from collections import deque
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

EVERY_S = 2.0
ANSWER_S = 1.0  # a later answer counts as lost
KEPT_S = 1800.0
LATELY_S = 300.0  # what the numbers on the page are about
LEAST = 5  # pings before a share of lost ones means anything
GONE = 3  # so many lost in a row: the device is not there
LOST_WARN, LOST_BAD = 0.01, 0.05
SLOW_WARN_S, SLOW_BAD_S = 0.05, 0.15  # a picture for a curtain leaves every 0.067 s
BINS, BIN_S = 60, 10.0  # the small chart: ten minutes
WEAK_WARN, WEAK_BAD = -70, -80  # dBm

Ping = Callable[[list[str]], Awaitable[dict[str, float | None]]]


class PingImpossible(Exception):
    """Pings cannot be sent from here."""


_privileged: bool | None = None


def local_address(host: str) -> str | None:
    """The IP address of a host in the home network, or None if it is somewhere else or nobody knows it. Blocks."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            address = ipaddress.ip_address(socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)[0][4][0])
        except (OSError, ValueError, IndexError):
            return None
    return str(address) if address.is_private or address.is_link_local else None


def ping(hosts: list[str]) -> dict[str, float | None]:
    """Seconds until each host answered; None: it did not. Hosts outside the home network are left out. Blocks: run it in a thread."""
    global _privileged  # noqa: PLW0603 - found out once
    try:
        from icmplib import ICMPLibError, SocketPermissionError, ping as one  # noqa: PLC0415 - may be missing
    except ImportError as err:
        raise PingImpossible("This version of Home Assistant can't send pings.") from err
    if _privileged is None:
        for privileged in (True, False):
            try:
                one("127.0.0.1", count=0, timeout=0, privileged=privileged)
            except SocketPermissionError:
                continue
            _privileged = privileged
            break
        else:
            raise PingImpossible("Home Assistant is not allowed to send pings on this computer.")
    known = {host: address for host in hosts if (address := local_address(host)) is not None}
    if not known:
        return {}
    addresses = sorted(set(known.values()))

    def ask(address: str) -> float | None:
        answer = one(address, count=1, timeout=ANSWER_S, privileged=_privileged)
        return answer.avg_rtt / 1000 if answer.is_alive else None

    # A thread for each device: icmplib's multiping, which asks them all in one event loop, lost 3 of 100 answers that the system's
    # own ping got at the same time (2026-12-28). On this page, that would have looked like a bad network.
    try:
        with ThreadPoolExecutor(len(addresses), "curtain_studio ping") as threads:
            answers = dict(zip(addresses, threads.map(ask, addresses), strict=True))
    except (ICMPLibError, OSError) as err:
        raise PingImpossible(f"Pings failed: {err}") from err
    return {host: answers[address] for host, address in known.items()}


def host_of(address: str) -> str | None:
    """The host in an address such as http://10.0.0.5:8791."""
    try:
        return urlsplit(address if "//" in address else f"//{address}").hostname
    except ValueError:
        return None


def worst_of(*levels: str | None) -> str | None:
    """The most serious of some levels: bad, warn, ok or None for unknown."""
    order = ("bad", "warn", "ok")
    return next((level for level in order if level in levels), None)


class Series:
    """Values over time, None where there was no answer."""

    def __init__(self, kept_s: float = KEPT_S) -> None:
        self.kept_s = kept_s
        self.values: deque[tuple[float, float | None]] = deque()

    def add(self, at: float, value: float | None) -> None:
        self.values.append((at, value))
        while self.values[0][0] < at - self.kept_s:
            self.values.popleft()

    def since(self, at: float) -> list[float | None]:
        return [v for t, v in self.values if t >= at]

    def chart(self, now: float) -> list[float | None | bool]:
        """The largest value in each of the last BINS stretches of BIN_S; False where one was lost, None where nothing was measured."""
        bins: list[float | None | bool] = [None] * BINS
        for t, value in self.values:
            i = BINS - 1 - int((now - t) / BIN_S)
            if not 0 <= i < BINS or t > now or bins[i] is False:
                continue
            bins[i] = False if value is None else max(value, bins[i] or 0.0)
        return bins


def of_pings(series: Series, now: float) -> dict[str, Any]:
    """What the page shows of a device's pings: times in milliseconds."""
    lately = series.since(now - LATELY_S)
    came = sorted(v for v in lately if v is not None)
    lost = 1 - len(came) / len(lately) if lately else 0.0
    level = None
    slow = came[min(len(came) - 1, int(0.95 * len(came)))] if came else None
    if lately and len(lately) >= GONE and all(v is None for v in lately[-GONE:]):
        level = "bad"
    elif len(lately) >= LEAST:
        level = "ok"
        if lost > LOST_BAD or slow is None or slow > SLOW_BAD_S:
            level = "bad"
        elif lost > LOST_WARN or slow > SLOW_WARN_S:
            level = "warn"

    def ms(value: float | None) -> float | None:
        return None if value is None else round(value * 1000, 1)

    return {
        "now_ms": ms(lately[-1]) if lately else None, "typical_ms": ms(statistics.median(came)) if came else None, "slow_ms": ms(slow),
        "worst_ms": ms(came[-1]) if came else None, "lost": round(lost, 4), "lost_count": len(lately) - len(came), "count": len(lately), "level": level,
        "gone": level == "bad" and all(v is None for v in lately[-GONE:]),
        "chart": [v if v is None or v is False else ms(v) for v in series.chart(now)],
    }


def signal_level(dbm: float | None) -> str | None:
    if dbm is None:
        return None
    return "bad" if dbm <= WEAK_BAD else "warn" if dbm <= WEAK_WARN else "ok"


class Network:
    """The pings of all devices that somebody asked for."""

    def __init__(self, ping_all: Ping) -> None:
        self.ping_all = ping_all
        self.hosts: dict[str, Series] = {}
        self.error: str | None = None

    async def look(self, hosts: set[str], now: float) -> None:
        """Ping these once."""
        if not hosts:
            return
        try:
            answers = await self.ping_all(sorted(hosts))
        except PingImpossible as err:
            self.error = str(err)
            return
        self.error = None
        for host, seconds in answers.items():
            self.hosts.setdefault(host, Series()).add(now, seconds)
        for host in [h for h, s in self.hosts.items() if s.values[-1][0] < now - KEPT_S]:
            del self.hosts[host]

    def of(self, host: str | None, now: float) -> dict[str, Any] | None:
        series = self.hosts.get(host) if host else None
        return of_pings(series, now) if series is not None else None
