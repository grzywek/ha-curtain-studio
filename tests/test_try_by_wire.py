"""The try-out of a curtain on an ESP32 (tools/try_by_wire.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("try_by_wire", Path(__file__).parent.parent / "tools" / "try_by_wire.py")
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)


def test_a_packet_is_what_esphome_reads() -> None:
    """ESPHome's effect `wled`: the kind (2, DRGB), the seconds until the LEDs go dark, then three bytes an LED."""
    data = wire.packet(bytes(range(240)) * 5)
    assert data[0] == 2 and 0 < data[1] < 255  # 255 would keep the last picture for ever
    assert (len(data) - 2) % 3 == 0 and len(data) - 2 == 1200
    assert len(data) <= 1472  # one network packet, and the most the effect reads


def test_every_level_arrives_as_it_was_meant() -> None:
    """ESPHome scales a byte by `color_correct`: v * (1 + 31) / 256, and drops the rest."""
    settings = (Path(__file__).parent.parent / "firmware" / "esphome" / "curtain.yaml").read_text()
    assert "color_correct: [12.2%, 12.2%, 12.2%]" in settings
    scale = int(0.122 * 255)
    sent = wire.packet(bytes(range(31)) + bytes(1169))[2:]
    assert sorted(v * (1 + scale) // 256 for v in sent) == sorted(wire.strands(bytes(range(31)) + bytes(1169)))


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
        sent.append((round(clock["now"], 3), data[2] // wire.BYTE))
        if data[2] == 1 * wire.BYTE:
            clock["now"] += 0.2  # the network hangs

    def sleep(seconds: float) -> None:
        clock["now"] += seconds

    pictures = [(k * 0.06, bytes([k]) * 1200) for k in range(8)]
    counted = wire.stream(send, pictures, lambda: clock["now"], sleep)
    assert [k for _t, k in sent] == [0, 1, 4, 5, 6, 7] and counted == (6, 2)
    assert sent[-1] == (0.42, 7)


def test_without_a_device_the_owner_learns_why(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise ConnectionRefusedError("refused")

    monkeypatch.setattr(wire.socket, "create_connection", refuse)
    with pytest.raises(wire.Trouble, match="No ESPHome device answers at 10.0.0.60"):
        wire.look_for("10.0.0.60")
