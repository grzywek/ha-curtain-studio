"""An encrypted connection over UDP to a device that knows a key of ours: DTLS 1.2 (RFC 6347) with a pre-shared key, as a client.

A Hue bridge takes light in its fast mode only over such a connection, and only with the cipher TLS_PSK_WITH_AES_128_GCM_SHA256 (RFC 5487). Python's `ssl`
speaks no DTLS, and Home Assistant ships no library for it. The part that is needed is small: one cipher, no certificates, no renewal of a session. The
cryptography itself comes from the package `cryptography`, which Home Assistant always has.

`Handshake` only turns datagrams into datagrams, so tests can lead it by hand. `connect` gives it a socket and repeats what gets lost.
`tests/test_dtls.py` lets it talk to OpenSSL.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = b"\xfe\xfd"  # DTLS 1.2
CIPHER = b"\x00\xa8"  # TLS_PSK_WITH_AES_128_GCM_SHA256
CHANGE_CIPHER, ALERT, HANDSHAKE, DATA = 20, 21, 22, 23  # kinds of records
HELLO, SERVER_HELLO, VERIFY, KEY_FROM_SERVER, SERVER_DONE, KEY_FROM_CLIENT, FINISHED = 1, 2, 3, 12, 14, 16, 20  # kinds of handshake messages
REPEAT_S = (0.5, 1.0, 2.0, 4.0)  # after so long without an answer, the last messages go out again


class DtlsError(Exception):
    """The other side refuses, or says something that makes no sense."""


def _prf(secret: bytes, label: bytes, seed: bytes, size: int) -> bytes:
    """The pseudorandom function of TLS 1.2 (RFC 5246, section 5)."""
    seed, out = label + seed, b""
    step = seed
    while len(out) < size:
        step = hmac.digest(secret, step, "sha256")
        out += hmac.digest(secret, step + seed, "sha256")
    return out[:size]


class Handshake:
    """The state of one connection. `begin` and `receive` return the datagrams to send."""

    def __init__(self, identity: bytes, key: bytes) -> None:
        self.identity, self.key = identity, key
        self.done = False
        self._random = os.urandom(32)
        self._flight: list[bytes] = []  # what was sent last, in case it gets lost
        self._said = b""  # all handshake messages, for the check at the end
        self._number = 0  # of our next handshake message
        self._awaits = 0  # the number of the next one from the other side
        self._parts: dict[int, tuple[int, int, bytearray, set[int]]] = {}  # messages that come in pieces
        self._epoch = 0
        self._sequence = [0, 0]  # of our records, before and after the change to the cipher
        self._master = b""
        self._write: tuple[AESGCM, bytes] | None = None
        self._read: tuple[AESGCM, bytes] | None = None

    # ---------------------------------------------------------------- what we say
    def begin(self) -> list[bytes]:
        self._flight = [self._record(HANDSHAKE, self._message(HELLO, self._hello(b"")))]
        self._said = b""  # the first hello and its answer do not count (RFC 6347, section 4.2.1)
        return self._flight

    def again(self) -> list[bytes]:
        """The last messages once more. A repeated record is a new one, with a number of its own."""
        return self._flight

    def data(self, payload: bytes) -> bytes:
        """A datagram with something for the other side."""
        if not self.done:
            raise DtlsError("the connection is not there yet")
        return self._record(DATA, payload)

    def bye(self) -> bytes:
        return self._record(ALERT, b"\x01\x00") if self.done else b""

    def _hello(self, cookie: bytes) -> bytes:
        return VERSION + self._random + b"\x00" + bytes((len(cookie),)) + cookie + struct.pack(">H", len(CIPHER)) + CIPHER + b"\x01\x00"

    def _message(self, kind: int, body: bytes) -> bytes:
        size = len(body).to_bytes(3, "big")
        message = bytes((kind,)) + size + struct.pack(">H", self._number) + bytes(3) + size + body
        self._number += 1
        self._said += message
        return message

    def _record(self, kind: int, payload: bytes) -> bytes:
        place = struct.pack(">H", self._epoch) + self._sequence[self._epoch].to_bytes(6, "big")
        self._sequence[self._epoch] += 1
        if self._epoch:
            cipher, fixed = self._write  # type: ignore[misc]
            payload = place + cipher.encrypt(fixed + place, payload, place + bytes((kind,)) + VERSION + struct.pack(">H", len(payload)))
        return bytes((kind,)) + VERSION + place + struct.pack(">H", len(payload)) + payload

    # ---------------------------------------------------------------- what we hear
    def receive(self, datagram: bytes) -> list[bytes]:
        """Take a datagram and return the answer to it, which may be none. Raises DtlsError when the other side ends the connection."""
        answer: list[bytes] = []
        while len(datagram) >= 13:
            kind, place, size = datagram[0], datagram[3:11], struct.unpack(">H", datagram[11:13])[0]
            payload, datagram = datagram[13 : 13 + size], datagram[13 + size :]
            if len(payload) < size:
                break
            if place[:2] != b"\x00\x00":
                if self._read is None or size < 24:
                    continue
                cipher, fixed = self._read
                try:
                    payload = cipher.decrypt(fixed + payload[:8], payload[8:], place + bytes((kind,)) + VERSION + struct.pack(">H", size - 24))
                except InvalidTag:
                    continue  # not from who knows the key
            elif self.done:
                continue  # nothing without the cipher counts any more
            if kind == ALERT and len(payload) >= 2 and (payload[0] == 2 or payload[1] == 0):
                raise DtlsError(f"the other side ended the connection (alert {payload[1]})")
            if kind == HANDSHAKE:
                answer += self._handshake(payload)
        return answer

    def _handshake(self, payload: bytes) -> list[bytes]:
        answer: list[bytes] = []
        while len(payload) >= 12:
            kind, whole, number = payload[0], int.from_bytes(payload[1:4], "big"), struct.unpack(">H", payload[4:6])[0]
            at, size = int.from_bytes(payload[6:9], "big"), int.from_bytes(payload[9:12], "big")
            piece, payload = payload[12 : 12 + size], payload[12 + size :]
            if len(piece) < size or at + size > whole or whole > 4096:
                raise DtlsError("a message is broken")
            if number < self._awaits:
                continue  # it has come before
            _, _, body, there = self._parts.setdefault(number, (kind, whole, bytearray(whole), set()))
            if len(body) != whole:
                raise DtlsError("a message is broken")
            body[at : at + size] = piece
            there.update(range(at, at + size))
            while (next_one := self._parts.get(self._awaits)) is not None and len(next_one[3]) == next_one[1]:
                del self._parts[self._awaits]
                self._awaits += 1
                answer += self._heard(next_one[0], self._awaits - 1, bytes(next_one[2]))
        return answer

    def _heard(self, kind: int, number: int, body: bytes) -> list[bytes]:
        size = len(body).to_bytes(3, "big")
        whole = bytes((kind,)) + size + struct.pack(">H", number) + bytes(3) + size + body
        if kind == VERIFY:  # it wants the hello again, with its cookie: nobody can then use it against others
            self._flight = [self._record(HANDSHAKE, self._message(HELLO, self._hello(body[3 : 3 + body[2]])))]
            return self._flight
        if kind == FINISHED:
            if not self._master or not hmac.compare_digest(body, self._check(b"server finished")):
                raise DtlsError("the other side has another key")
            self.done, self._flight = True, []
            return []
        self._said += whole
        if kind == SERVER_HELLO:
            if len(body) < 38 or body[:2] != VERSION or body[35 + body[34] : 37 + body[34]] != CIPHER:
                raise DtlsError("the other side wants a version or a cipher that we do not have")
            size_of_key = struct.pack(">H", len(self.key))
            self._master = _prf(size_of_key + bytes(len(self.key)) + size_of_key + self.key, b"master secret", self._random + body[2:34], 48)
            block = _prf(self._master, b"key expansion", body[2:34] + self._random, 40)
            self._write, self._read = (AESGCM(block[:16]), block[32:36]), (AESGCM(block[16:32]), block[36:40])
        elif kind == SERVER_DONE:
            if not self._master:
                raise DtlsError("messages are missing")
            first = self._record(HANDSHAKE, self._message(KEY_FROM_CLIENT, struct.pack(">H", len(self.identity)) + self.identity))
            change = self._record(CHANGE_CIPHER, b"\x01")
            self._epoch = 1
            self._flight = [first + change + self._record(HANDSHAKE, self._message(FINISHED, self._check(b"client finished")))]
            return self._flight
        elif kind != KEY_FROM_SERVER:  # that one only has a hint which key is meant
            raise DtlsError(f"an unknown message ({kind})")
        return []

    def _check(self, label: bytes) -> bytes:
        return _prf(self._master, label, hashlib.sha256(self._said).digest(), 12)


class Connection(asyncio.DatagramProtocol):
    """An open connection. `lost` says why it is over, once it is."""

    def __init__(self, handshake: Handshake) -> None:
        self._handshake = handshake
        self._transport: asyncio.DatagramTransport | None = None
        self.ready = asyncio.Event()  # the handshake is done, or it failed
        self.lost = ""

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: object) -> None:
        try:
            for datagram in self._handshake.receive(data):
                self._transport.sendto(datagram)  # type: ignore[union-attr]
        except DtlsError as err:
            self._end(str(err))
        if self._handshake.done:
            self.ready.set()

    def error_received(self, exc: Exception) -> None:
        self._end(str(exc) or type(exc).__name__)

    def connection_lost(self, exc: Exception | None) -> None:
        self._end("the connection was closed")

    def _end(self, why: str) -> None:
        self.lost = self.lost or why
        self.ready.set()

    def send(self, payload: bytes) -> None:
        if self._transport is not None and not self.lost:
            self._transport.sendto(self._handshake.data(payload))

    def close(self) -> None:
        if self._transport is not None and not self._transport.is_closing():
            if not self.lost and (bye := self._handshake.bye()):
                self._transport.sendto(bye)
            self._transport.close()


async def connect(host: str, port: int, identity: bytes, key: bytes) -> Connection:
    """Open a connection. Raises DtlsError or OSError with the reason, after about 8 seconds if nobody answers."""
    handshake = Handshake(identity, key)
    transport, connection = await asyncio.get_running_loop().create_datagram_endpoint(lambda: Connection(handshake), remote_addr=(host, port))
    datagrams = handshake.begin()
    try:
        for wait in REPEAT_S:
            for datagram in datagrams:
                transport.sendto(datagram)
            try:
                async with asyncio.timeout(wait):
                    await connection.ready.wait()
                break
            except TimeoutError:
                datagrams = handshake.again()
        else:
            raise DtlsError("nobody answered")
        if connection.lost:
            raise DtlsError(connection.lost)
    except BaseException:
        connection.close()
        raise
    return connection
