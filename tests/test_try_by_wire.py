"""The try-out of a curtain on an ESP32 (tools/try_by_wire.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

spec = importlib.util.spec_from_file_location("try_by_wire", Path(__file__).parent.parent / "tools" / "try_by_wire.py")
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)


def test_a_packet_is_what_wled_reads() -> None:
    """The fields WLED's handleDDPPacket looks at: push, three bytes an LED, the display, offset 0 and the length."""
    picture = bytes(range(240)) * 5
    data = wire.packet(picture, 0)
    assert data[0] & 0x01 and data[0] >> 6 == 1
    assert (data[2] & 0b00111000) >> 3 == 0b001 and data[3] == 1
    assert int.from_bytes(data[4:8], "big") == 0 and int.from_bytes(data[8:10], "big") == 1200
    assert data[10:] == picture and len(data) < 1472  # one network packet
    assert [wire.packet(picture, n)[1] for n in (0, 14, 15)] == [1, 15, 1]  # 0 would mean "not numbered"


def test_the_curtain_counts_strands_from_the_right() -> None:
    """index = (19 - x) * 20 + y, seen from the front."""
    rows = bytearray(1200)
    rows[(3 * 20 + 19) * 3] = 7  # the rightmost strand, fourth from the top
    rows[(0 * 20 + 0) * 3] = 9  # top left
    sent = wire.strands(bytes(rows))
    assert sent[3 * 3] == 7 and sent[19 * 20 * 3] == 9
    assert wire.strands(wire.mirrored(bytes(rows)))[0] == 9


def test_a_late_picture_is_left_out_and_the_others_keep_their_time() -> None:
    clock = {"now": 0.0}
    sent: list[tuple[float, int]] = []

    def send(data: bytes) -> None:
        sent.append((round(clock["now"], 3), data[10]))
        if data[10] == 1:
            clock["now"] += 0.2  # the network hangs

    def sleep(seconds: float) -> None:
        clock["now"] += seconds

    pictures = [(k * 0.06, bytes([k]) * 1200) for k in range(8)]
    counted = wire.stream(send, pictures, lambda: clock["now"], sleep)
    assert [k for _t, k in sent] == [0, 1, 4, 5, 6, 7] and counted == (6, 2)
    assert sent[-1] == (0.42, 7)


def test_another_wled_gets_no_settings_and_no_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {"/json/cfg": {"hw": {"led": {"ins": [{"type": 37, "len": 400}]}}}, "/json/info": {"leds": {"count": 400}}}
    changed: list[str] = []

    def ask(_host: str, path: str, body: Any = None) -> Any:
        if body is not None:
            changed.append(path)
        return answers.get(path)

    monkeypatch.setattr(wire, "ask", ask)
    assert wire.look_at("wled") is False  # the curtain's WLED, not set up as a matrix yet
    answers["/json/info"]["leds"]["matrix"] = {"w": 20, "h": 20}
    assert wire.look_at("wled") is True
    answers["/json/cfg"]["hw"]["led"]["ins"][0]["type"] = 22  # a WS2812 strip
    with pytest.raises(wire.Trouble, match="not set up for the curtain"):
        wire.setup("wled")
    assert not changed
