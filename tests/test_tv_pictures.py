"""The server that an app on the projector sends its pictures to (tv_pictures.py). The messages are written with Google's own FlatBuffers library."""

from __future__ import annotations

import asyncio
import base64
import json
import struct
from pathlib import Path

import pytest

from custom_components.curtain_studio.tv_pictures import CLEAR, IMAGE, REGISTER, Picture, Pictures, read, registered

MESSAGES = {name: base64.b64decode(text) for name, text in json.loads((Path(__file__).parent / "fixtures" / "television" / "messages.json").read_text()).items()}
RGB = bytes(range(24))


def test_the_messages_of_an_app_are_read() -> None:
    assert read(MESSAGES["image"]) == (IMAGE, Picture(4, 2, RGB))
    assert read(MESSAGES["image_rgba"]) == (IMAGE, Picture(4, 2, RGB))  # some send a fourth value for each pixel
    assert read(MESSAGES["color"])[1] == Picture(1, 1, bytes((0x33, 0x66, 0xCC)))
    assert read(MESSAGES["clear"]) == (CLEAR, None) and read(MESSAGES["register"]) == (REGISTER, None)


def test_the_answer_says_the_same_as_that_of_the_library() -> None:
    answer = registered(100)
    assert struct.unpack(">I", answer[:4])[0] == len(answer) - 4 == len(MESSAGES["reply"])
    assert answer[-4:] == MESSAGES["reply"][-4:]


def test_a_broken_message_is_refused_and_never_read_beyond_its_end() -> None:
    whole = MESSAGES["image"]
    for size in range(len(whole)):
        with pytest.raises(ValueError):
            read(whole[:size])
    for at in range(len(whole)):
        for value in (0, 0x7F, 0xFF):
            broken = bytearray(whole)
            broken[at] = value
            try:
                _kind, picture = read(bytes(broken))
            except ValueError:
                continue
            assert picture is None or len(picture.rgb) == 3 * picture.width * picture.height


class App:
    """An app on the projector."""

    async def connect(self, port: int) -> App:
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", port)
        return self

    async def send(self, *names: str) -> None:
        for name in names:
            self.writer.write(struct.pack(">I", len(MESSAGES[name])) + MESSAGES[name])
        await self.writer.drain()

    async def gone(self) -> bool:
        try:
            return await asyncio.wait_for(self.reader.read(), 2) == b""
        except OSError:
            return True


async def until(wanted) -> None:
    async with asyncio.timeout(2):
        while not wanted():
            await asyncio.sleep(0.005)


@pytest.fixture
async def server(socket_enabled, unused_tcp_port):
    told: list[None] = []
    allowed = {"127.0.0.1"}
    pictures = Pictures(allowed.__contains__, lambda: told.append(None))
    await pictures.start(unused_tcp_port)
    pictures.port, pictures.told, pictures.may = unused_tcp_port, told, allowed
    yield pictures
    await pictures.stop()


async def test_an_app_connects_sends_and_leaves(server) -> None:
    app = await App().connect(server.port)
    await app.send("register", "image")
    await until(lambda: server.latest is not None)
    assert server.latest == Picture(4, 2, RGB) and server.sender == "127.0.0.1"
    assert await app.reader.readexactly(len(registered(100))) == registered(100)
    await app.send("clear")
    await until(lambda: server.latest is None)
    app.writer.close()
    await until(lambda: server.sender is None)


async def test_only_the_projector_may_send(server) -> None:
    server.may.clear()
    app = await App().connect(server.port)
    assert await app.gone()
    assert (server.refused, server.sender, server.latest) == ("127.0.0.1", None, None)


async def test_an_app_that_comes_back_takes_the_place_of_its_dead_connection(server) -> None:
    old = await App().connect(server.port)
    await until(lambda: server.sender is not None)
    new = await App().connect(server.port)
    assert await old.gone()
    await new.send("image")
    await until(lambda: server.latest is not None)
    assert server.sender == "127.0.0.1"


@pytest.mark.parametrize("sent", [b"\xff\xff\xff\xff", b"GET / HTTP/1.1\r\n\r\n", b"\x00\x00\x00\x04\xff\xff\xff\xff"])
async def test_something_else_than_a_picture_ends_the_connection_and_is_told(server, sent: bytes) -> None:
    app = await App().connect(server.port)
    app.writer.write(sent)
    assert await app.gone()
    await until(lambda: server.sender is None)
    assert "cannot read" in server.problem
