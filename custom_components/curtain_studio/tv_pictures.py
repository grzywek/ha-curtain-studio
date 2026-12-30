"""Small pictures of what a projector or television shows, sent by an app that runs on it (docs/adr/044).

Several apps for Android TV capture the screen and send it to a Hyperion or HyperHDR server. `Pictures` speaks as much of that server's protocol as they need, so any
of them can feed Curtain Studio:

- One TCP connection, on port 19400. Every message is four bytes with its length (the highest first), then a FlatBuffer with a `Request`.
- A request names itself (`Register`), brings a picture (`Image` with a `RawImage`: width, height, and red, green and blue from the top left, in the values of a screen),
  one colour for everything (`Color`) or says that there is no picture (`Clear`).
- A still picture comes again every second, so a sender that says nothing for a few seconds is gone.

`read` follows the tables of the FlatBuffer by hand: it needs only a few of them, and Curtain Studio has no requirements beyond Home Assistant.

The protocol has no password. So only one address may send, the one the owner has allowed, and nothing here is kept but the last picture.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Callable
from typing import NamedTuple

from .clock import REAL_TIME, TimeSource

_LOGGER = logging.getLogger(__name__)

PORT = 19400
MOST_BYTES = 1920 * 1080 * 4 + 1024  # of one message. The apps send 64 to 512 pixels a row
COLOR, IMAGE, CLEAR, REGISTER = 1, 2, 3, 4  # the kinds of a request
RAW = 1  # the kind of an image


class Picture(NamedTuple):
    """Red, green and blue of every pixel, from the top left, in the values of a screen."""

    width: int
    height: int
    rgb: bytes


class Table:
    """One table of a FlatBuffer. Raises ValueError where the bytes do not hold what they announce."""

    def __init__(self, data: bytes, at: int) -> None:
        self.data, self.at = data, at
        self._fields = at - self._int(at)
        size = self._short(self._fields)
        if size < 4 or self._fields + size > len(data):
            raise ValueError("a table without its list of fields")
        self._count = (size - 4) // 2

    def _unpack(self, kind: str, at: int) -> int:
        if at < 0:
            raise ValueError("a place before the start of the message")
        try:
            return struct.unpack_from(kind, self.data, at)[0]
        except struct.error as err:
            raise ValueError("the message is cut off") from err

    def _int(self, at: int) -> int:
        return self._unpack("<i", at)

    def _short(self, at: int) -> int:
        return self._unpack("<H", at)

    def _place(self, field: int) -> int | None:
        """Where a field's value is, or None if the message leaves it out."""
        away = self._short(self._fields + 4 + 2 * field) if field < self._count else 0
        return self.at + away if away else None

    def byte(self, field: int) -> int:
        at = self._place(field)
        return 0 if at is None else self._unpack("<B", at)

    def number(self, field: int, default: int = -1) -> int:
        at = self._place(field)
        return default if at is None else self._int(at)

    def table(self, field: int) -> Table:
        at = self._place(field)
        if at is None:
            raise ValueError("a part of the message is missing")
        return Table(self.data, at + self._unpack("<I", at))

    def bytes(self, field: int) -> bytes:
        at = self._place(field)
        if at is None:
            return b""
        start = at + self._unpack("<I", at)
        size = self._unpack("<I", start)
        if start + 4 + size > len(self.data):
            raise ValueError("the message is cut off")
        return self.data[start + 4 : start + 4 + size]


def read(message: bytes) -> tuple[int, Picture | None]:
    """The kind of a request, and its picture if it brings one. Raises ValueError with what is wrong."""
    request = Table(message, struct.unpack_from("<I", message)[0]) if len(message) >= 4 else None
    if request is None:
        raise ValueError("the message is cut off")
    kind = request.byte(0)
    if kind == COLOR:
        colour = request.table(1).number(0, 0)
        return kind, Picture(1, 1, bytes((colour >> 16 & 255, colour >> 8 & 255, colour & 255)))
    if kind != IMAGE:
        return kind, None
    image = request.table(1)
    if image.byte(0) != RAW:
        raise ValueError("this kind of picture is not known here. The app has to send RGB")
    raw = image.table(1)
    data, width, height = raw.bytes(0), raw.number(1), raw.number(2)
    if width < 1 or height < 1 or len(data) not in (3 * width * height, 4 * width * height):
        raise ValueError(f"a picture of {width} × {height} pixels came with {len(data)} bytes")
    if len(data) == 4 * width * height:
        rgb = bytearray(3 * width * height)
        for c in range(3):
            rgb[c::3] = data[c::4]
        data = bytes(rgb)
    return kind, Picture(width, height, data)


def registered(priority: int) -> bytes:
    """The answer to `Register`, with its length: a `Reply` that only repeats the priority."""
    # The place of the table, its list of fields (10 bytes; the table has 8; only the third field is there, 4 bytes in), 2 bytes to fill up, the table.
    reply = struct.pack("<IHHHHHHii", 16, 10, 8, 0, 0, 4, 0, 12, priority)
    return struct.pack(">I", len(reply)) + reply


class Pictures:
    """The server for the app, from `start` until `stop`, with the last picture that came."""

    def __init__(self, allowed: Callable[[str], bool], changed: Callable[[], None], time: TimeSource = REAL_TIME) -> None:
        """`allowed`: whether an address may send. `changed` is called when somebody comes or goes, and with the first picture."""
        self.time = time
        self.latest: Picture | None = None
        self.at = -1e9  # when it came
        self.sender: str | None = None  # the address that is connected
        self.refused: str | None = None  # the last one that was not allowed
        self.problem = ""
        self._allowed, self._changed = allowed, changed
        self._server: asyncio.Server | None = None
        self._writer: asyncio.StreamWriter | None = None

    @property
    def running(self) -> bool:
        return self._server is not None

    async def start(self, port: int = PORT) -> None:
        """Raises OSError if another program has the port."""
        if self._server is None:
            self._server = await asyncio.start_server(self._talk, port=port)

    async def stop(self) -> None:
        server, self._server = self._server, None
        self._hang_up()
        self.latest, self.refused, self.problem = None, None, ""
        if server is not None:
            server.close()

    def _hang_up(self) -> None:
        writer, self._writer = self._writer, None
        self.sender = None
        if writer is not None:
            writer.close()

    def forget(self) -> None:
        """End the connection, because another address may send from now on."""
        self._hang_up()
        self.latest = self.refused = None

    async def _talk(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        address = (writer.get_extra_info("peername") or ("",))[0].removeprefix("::ffff:")
        if not self._allowed(address):
            writer.close()
            if address != self.refused:
                _LOGGER.info("Television: %s wants to send pictures and is not allowed to", address)
                self.refused = address
                self._changed()
            return
        self._hang_up()  # an app that lost its connection comes back before the old one is seen to be dead
        self._writer, self.sender, self.refused, self.problem = writer, address, None, ""
        self._changed()
        try:
            while True:
                size = struct.unpack(">I", await reader.readexactly(4))[0]
                if not 0 < size <= MOST_BYTES:
                    raise ValueError(f"a message of {size} bytes")
                self._take(await reader.readexactly(size), writer)
        except (asyncio.IncompleteReadError, OSError):
            pass  # it has gone
        except ValueError as err:
            self.problem = f"Curtain Studio cannot read what the app on the projector sent: {err}."
            _LOGGER.warning("Television, %s: %s", address, self.problem)
        finally:
            writer.close()
            if self._writer is writer:
                self._writer, self.sender, self.latest = None, None, None
                self._changed()

    def _take(self, message: bytes, writer: asyncio.StreamWriter) -> None:
        kind, picture = read(message)
        if self._writer is not writer:
            return  # another connection has taken its place
        if kind == REGISTER:
            writer.write(registered(Table(message, struct.unpack_from("<I", message)[0]).table(1).number(1, 0)))
        elif kind == CLEAR:
            self.latest = None
        elif picture is not None:
            first, self.latest, self.at = self.latest is None, picture, self.time.now()
            if first:
                self._changed()


__all__ = ["CLEAR", "COLOR", "IMAGE", "PORT", "REGISTER", "Picture", "Pictures", "read", "registered"]
