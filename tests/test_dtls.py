"""The encrypted connection to a Hue bridge, against a server of OpenSSL (custom_components/curtain_studio/dtls.py)."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from custom_components.curtain_studio.dtls import DtlsError, Handshake, connect

KEY, IDENTITY = bytes(range(16)), b"an-application"


def _openssl() -> str | None:
    """One that speaks DTLS with a pre-shared key. macOS's own does not."""
    for each in ("/opt/homebrew/bin/openssl", "/opt/homebrew/opt/openssl@3/bin/openssl", shutil.which("openssl")):
        if each and Path(each).exists() and b"OpenSSL 3" in subprocess.run([each, "version"], capture_output=True, check=False).stdout:
            return each
    return None


OPENSSL = _openssl()


@pytest.fixture
def server(socket_enabled) -> Iterator[tuple[int, subprocess.Popen]]:
    if OPENSSL is None:
        pytest.skip("needs OpenSSL 3")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    process = subprocess.Popen(
        [OPENSSL, "s_server", "-dtls1_2", "-accept", f"127.0.0.1:{port}", "-nocert", "-psk_identity", IDENTITY.decode(), "-psk", KEY.hex(), "-cipher", "PSK-AES128-GCM-SHA256", "-quiet"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    yield port, process
    process.kill()
    process.communicate()


async def test_openssl_understands_us(server: tuple[int, subprocess.Popen]) -> None:
    port, process = server
    await asyncio.sleep(0.3)
    connection = await connect("127.0.0.1", port, IDENTITY, KEY)
    for n in range(20):
        connection.send(b"picture %02d\n" % n)
    read = lambda: process.stdout.read(20 * 11)  # type: ignore[union-attr]  # noqa: E731
    assert await asyncio.wait_for(asyncio.to_thread(read), 5) == b"".join(b"picture %02d\n" % n for n in range(20))
    assert not connection.lost
    connection.close()


async def test_a_wrong_key_is_noticed(server: tuple[int, subprocess.Popen]) -> None:
    port, _ = server
    await asyncio.sleep(0.3)
    with pytest.raises(DtlsError):
        await connect("127.0.0.1", port, IDENTITY, bytes(16))


def test_broken_datagrams_change_nothing() -> None:
    handshake = Handshake(IDENTITY, KEY)
    handshake.begin()
    for junk in (b"", b"\x16", bytes(13), b"\x16\xfe\xfd" + bytes(8) + b"\x00\x05abc", b"\x17\xfe\xfd\x00\x01" + bytes(6) + b"\x00\x30" + bytes(48)):
        assert handshake.receive(junk) == []
    assert not handshake.done and handshake.bye() == b""
    with pytest.raises(DtlsError):
        handshake.data(b"too early")
    with pytest.raises(DtlsError, match="alert 40"):
        handshake.receive(b"\x15\xfe\xfd" + bytes(8) + b"\x00\x02\x02\x28")
