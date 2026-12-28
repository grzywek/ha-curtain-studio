"""tools/room-preview/model.py turns an OBJ or GLB file into a model for a room file (docs/room-file.md)."""

from __future__ import annotations

import base64
import importlib.util
import json
import struct
from array import array
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).parent
OBJ = (HERE / "fixtures" / "stool.obj").read_text(encoding="utf-8").splitlines()
STOOL: dict[str, Any] = json.loads((HERE / "fixtures" / "room_files.json").read_text(encoding="utf-8"))["room"]["models"]["stool"]

_spec = importlib.util.spec_from_file_location("room_model", HERE.parent / "tools" / "room-preview" / "model.py")
assert _spec and _spec.loader
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


def numbers(model: dict[str, Any]) -> dict[str, Any]:
    data, points, triangles = base64.b64decode(model["data"]), model["points"], sum(part["triangles"] for part in model["parts"])
    return {
        "at": array("H", data[: 6 * points]), "place": array("h", data[6 * points : 10 * points]), "corners": array("H", data[10 * points : 10 * points + 6 * triangles]),
        "normal": array("b", data[10 * points + 6 * triangles : 13 * points + 6 * triangles]), "shade": data[13 * points + 6 * triangles :],
    }


def test_the_test_room_has_what_the_tool_writes() -> None:
    """The page and the server are tested with this model, so it has to be a real one."""
    assert tool.pack(tool.read_obj(OBJ, scale=0.01), [tool.block("cushion:-0.2,0.39,-0.15,0.4,0.1,0.3")], drop=["foot"]) == STOOL


def test_parts_have_the_name_of_their_material_or_of_their_object() -> None:
    model = tool.pack(tool.read_obj(OBJ))
    assert [part["name"] for part in model["parts"]] == ["cushion", "stool", "foot"]
    assert model["size"] == [40, 50, 30]  # without --scale, a unit is a metre
    with pytest.raises(ValueError, match="no part arm. It has: cushion, stool, foot"):
        tool.pack(tool.read_obj(OBJ), drop=["arm"])


def test_every_triangle_looks_outwards() -> None:
    """Also when the file winds its faces the other way than its normals say."""
    turned = [" ".join(["f", *reversed(line.split()[1:])]) if line.startswith("f ") and "/" in line else line for line in OBJ]
    assert any(a != b for a, b in zip(OBJ, turned, strict=True))
    model = tool.pack(tool.read_obj(turned, scale=0.01), drop=["stool", "foot"])
    found, size = numbers(model), model["size"]
    points = [[found["at"][i * 3 + a] / 65535 * size[a] - size[a] / 2 for a in range(3)] for i in range(model["points"])]  # seen from its middle
    for t in range(12):
        a, b, c = (points[k] for k in found["corners"][t * 3 : t * 3 + 3])
        normal = tool._cross(tool._sub(b, a), tool._sub(c, a))
        assert tool._dot(normal, [sum(p[k] for p in (a, b, c)) for k in range(3)]) > 0


def test_places_on_the_cloth_are_metres() -> None:
    """The file's texture coordinates count in pieces of 20 cm; the part without any is laid out along the axes."""
    found = numbers(tool.pack(tool.read_obj(OBJ, scale=0.01), drop=["stool", "foot"]))
    wide = [value / 4000 for value in found["place"][::2]]
    assert max(wide) - min(wide) == pytest.approx(0.4, abs=1e-3)
    found = numbers(tool.pack(tool.read_obj(OBJ, scale=0.01), drop=["cushion", "foot"]))
    high = [value / 4000 for value in found["place"][1::2]]
    assert max(high) == pytest.approx(0.4, abs=1e-3)


def test_sharp_edges_stay_sharp_without_normals() -> None:
    normal = numbers(tool.pack(tool.read_obj(OBJ, scale=0.01), drop=["cushion", "foot"]))["normal"]
    assert {tuple(normal[i : i + 3]) for i in range(0, len(normal), 3)} == {(127, 0, 0), (-127, 0, 0), (0, 127, 0), (0, -127, 0), (0, 0, 127), (0, 0, -127)}


def test_a_file_with_another_axis_up() -> None:
    assert tool.pack(tool.read_obj(OBJ, scale=0.01, z_up=True))["size"] == [0.4, 0.3, 0.5]


def test_a_material_holds_until_the_next_one() -> None:
    lines = ["v 0 0 0", "v 1 0 0", "v 0 1 0", "usemtl oak", "o first", "f 1 2 3", "o second", "f 1 2 3"]
    assert {name: len(found) for name, found in tool.read_obj(lines)["parts"].items()} == {"oak": 2}


def glb(**more: Any) -> bytes:
    """A leaf of one triangle, 100 units high, that a node lays down and makes a hundred times smaller; and a pot."""
    points, normals = struct.pack("<9f", 0, 0, 0, 50, 0, 0, 0, 0, 100), struct.pack("<9f", *(0, -1, 0) * 3)
    places, corners, picture = struct.pack("<6f", 0, 1, 0.5, 1, 0, 0), struct.pack("<3H", 0, 1, 2), b"a picture of a leaf"
    data, views = b"", []
    for piece in (points, normals, places, corners, picture):
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(piece)})
        data += piece + bytes(-len(piece) % 4)
    primitive = {"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3}
    document = {
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "buffers": [{"byteLength": len(data)}], "bufferViews": views,
        "nodes": [{"children": [1, 2], "scale": [0.01, 0.01, 0.01], "rotation": [-(0.5**0.5), 0, 0, 0.5**0.5]}, {"mesh": 0}, {"mesh": 1, "translation": [0, 0, -100]}],
        "meshes": [{"primitives": [{**primitive, "material": 0}]}, {"name": "pot", "primitives": [{"attributes": {"POSITION": 0}}]}],
        "materials": [{"name": "leaf", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}], "textures": [{"source": 0}], "images": [{"bufferView": 4, "mimeType": "image/jpeg"}],
        "accessors": [{"bufferView": i, "componentType": 5126, "count": 3, "type": kind} for i, kind in enumerate(("VEC3", "VEC3", "VEC2"))] + [{"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"}],
        **more,
    }
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    return struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(data)) + struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(data), b"BIN\0") + data


def test_a_glb_file_stands_as_its_nodes_put_it() -> None:
    """The leaf lies along z in the file, and its node lifts it up."""
    read = tool.read_glb(glb())
    assert {name: len(found) for name, found in read["parts"].items()} == {"leaf": 1, "pot": 1}
    assert [pytest.approx(p, abs=1e-6) for p in read["points"][:3]] == [(0, 0, 0), (0.5, 0, 0), (0, 1, 0)]
    assert read["points"][3] == pytest.approx((0, -1, 0), abs=1e-6)
    assert read["normals"][0] == pytest.approx((0, 0, 1), abs=1e-6)


def test_a_painted_texture_keeps_its_places_and_a_model_its_proportions() -> None:
    model = tool.pack(tool.read_glb(glb()), drop=["pot"], height=0.4, picture=True)
    assert model["size"][:2] == [0.2, 0.4]
    place = numbers(model)["place"]
    assert {(place[i] / 4000, place[i + 1] / 4000) for i in range(0, 6, 2)} == {(0, 0), (0.5, 0), (0, 1)}  # from the bottom, where GLB counts from the top
    assert tool.images_of(glb()) == {"leaf.jpeg": b"a picture of a leaf"}


def test_a_file_that_gives_no_model_is_refused() -> None:
    with pytest.raises(ValueError, match="no faces"):
        tool.read_obj(["v 0 0 0"])
    with pytest.raises(ValueError, match="not a GLB file"):
        tool.read_glb(b"solid")
    with pytest.raises(ValueError, match="KHR_draco_mesh_compression"):
        tool.read_glb(glb(extensionsRequired=["KHR_draco_mesh_compression"]))
    with pytest.raises(ValueError, match="in another file"):
        tool.read_glb(glb(buffers=[{"uri": "leaf.bin", "byteLength": 4}]))
