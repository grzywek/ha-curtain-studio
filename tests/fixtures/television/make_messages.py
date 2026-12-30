"""Messages of an app on a projector, written with Google's own FlatBuffers library: tests/test_tv_pictures.py reads them.

    uv run --no-project --with flatbuffers==25.2.10 python tests/fixtures/television/make_messages.py

The tables and their fields are those of Hyperion's `hyperion_request.fbs`, in the order in which Universal Ambient Light 2.7.0 writes them.
"""

import base64
import json
from pathlib import Path

import flatbuffers


def message(kind, build):
    b = flatbuffers.Builder(1024)
    command = build(b)
    b.StartObject(2)
    b.PrependUOffsetTRelativeSlot(1, command, 0)
    b.PrependUint8Slot(0, kind, 0)
    b.Finish(b.EndObject())
    return base64.b64encode(bytes(b.Output())).decode()


def register(b):
    origin = b.CreateString("HyperionAndroidGrabber")
    b.StartObject(2)
    b.PrependInt32Slot(1, 100, 0)
    b.PrependUOffsetTRelativeSlot(0, origin, 0)
    return b.EndObject()


def image(width, height, data):
    def build(b):
        pixels = b.CreateByteVector(data)
        b.StartObject(3)
        b.PrependInt32Slot(2, height, -1)
        b.PrependInt32Slot(1, width, -1)
        b.PrependUOffsetTRelativeSlot(0, pixels, 0)
        raw = b.EndObject()
        b.StartObject(3)
        b.PrependInt32Slot(2, -1, -1)
        b.PrependUOffsetTRelativeSlot(1, raw, 0)
        b.PrependUint8Slot(0, 1, 0)
        return b.EndObject()

    return build


def clear(b):
    b.StartObject(1)
    b.PrependInt32Slot(0, 100, 0)
    return b.EndObject()


def color(b):
    b.StartObject(2)
    b.PrependInt32Slot(1, -1, -1)
    b.PrependInt32Slot(0, 0x3366CC, -1)
    return b.EndObject()


def reply():
    """What the server answers to `register`."""
    b = flatbuffers.Builder(64)
    b.StartObject(3)
    b.PrependInt32Slot(2, 100, -1)
    b.Finish(b.EndObject())
    return base64.b64encode(bytes(b.Output())).decode()


RGB = bytes(range(4 * 2 * 3))
RGBA = b"".join(RGB[n : n + 3] + b"\xff" for n in range(0, len(RGB), 3))
OUT = {
    "register": message(4, register), "image": message(2, image(4, 2, RGB)), "image_rgba": message(2, image(4, 2, RGBA)),
    "clear": message(3, clear), "color": message(1, color), "reply": reply(),
}
Path(__file__).with_name("messages.json").write_text(json.dumps(OUT, indent=2) + "\n")
