#!/usr/bin/env python3
"""Turn a 3D model in the OBJ format into a model for a room file (docs/room-file.md).

    python3 tools/room-preview/model.py stool.obj --drop feet --block seat:-0.22,0.66,-0.2,0.44,0.07,0.4

It prints the JSON of one entry of the room file's `models`, and on stderr what it found. The model is put on the floor, its middle at x = z = 0.

- Parts are what the OBJ file gives a material of its own (`usemtl`), or else its objects (`o`). The room file names a material for each.
- Texture coordinates are taken as places on a cloth and scaled so that they are metres. Without any, the cloth is laid on along the three axes.
- `--block` adds a box that stands in for a part when light and shadow are worked out: the part, then x, y, z, width, height and depth in metres, seen from the
  model on the floor. A model without blocks throws no shadow and takes the light of the floor under it.
- A fourth number after a point (`v x y z shade`, 0 to 1) says how much light reaches it in a crease.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import sys
from array import array
from collections.abc import Iterable
from pathlib import Path
from statistics import median
from typing import Any

MAX_POINTS = 65535
CREASE = math.cos(math.radians(45))  # without normals in the file, faces that meet more sharply than this keep their edge


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(a):
    length = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / length, a[1] / length, a[2] / length)


def read_obj(lines: Iterable[str], scale: float = 1.0, z_up: bool = False) -> dict[str, Any]:
    """Points, places on the cloth, normals, and the triangles of each part."""
    turned = (lambda p: (p[0], p[2], -p[1])) if z_up else (lambda p: p)
    points, shades, places, normals, parts = [], [], [], [], {}
    thing, material = "model", None
    for line in lines:
        word, *rest = line.split() or [""]
        if word == "v":
            x, y, z, *more = map(float, rest)
            points.append(turned((x * scale, y * scale, z * scale)))
            shades.append(more[0] if more else 1.0)
        elif word == "vt":
            places.append((float(rest[0]), float(rest[1])))
        elif word == "vn":
            normals.append(_unit(turned(tuple(map(float, rest[:3])))))
        elif word == "o":
            thing, material = " ".join(rest) or "model", None
        elif word == "usemtl":
            material = None if rest in ([], ["None"], ["(null)"]) else " ".join(rest)
        elif word == "f":
            corners = []
            for corner in rest:
                numbers = [int(n) if n else 0 for n in corner.split("/")] + [0, 0]
                corners.append(tuple(n - 1 if n > 0 else (n + len(known) if n < 0 else -1) for n, known in zip(numbers, (points, places, normals), strict=False)))
            triangles = parts.setdefault(material or thing, [])
            triangles.extend((corners[0], corners[k], corners[k + 1]) for k in range(1, len(corners) - 1))
    if not parts:
        raise ValueError("The file has no faces.")
    return {"points": points, "shades": shades, "places": places, "normals": normals, "parts": parts}


def _smooth(points, triangles) -> list[list[tuple[float, float, float]]]:
    """A normal for each corner of each triangle: the mean of the faces around it that lie nearly the same way."""
    flat = [_cross(_sub(points[b[0]], points[a[0]]), _sub(points[c[0]], points[a[0]])) for a, b, c in triangles]
    around: dict[tuple, list[int]] = {}
    for i, triangle in enumerate(triangles):
        for corner in triangle:
            around.setdefault(tuple(round(v, 5) for v in points[corner[0]]), []).append(i)
    out = []
    for i, triangle in enumerate(triangles):
        own = _unit(flat[i])
        near = [[flat[k] for k in around[tuple(round(v, 5) for v in points[c[0]])] if _dot(_unit(flat[k]), own) > CREASE] or [own] for c in triangle]
        out.append([_unit(tuple(sum(n[a] for n in faces) for a in range(3))) for faces in near])
    return out


def pack(obj: dict[str, Any], blocks: Iterable[dict[str, Any]] = (), drop: Iterable[str] = ()) -> dict[str, Any]:
    """The entry for the room file."""
    points, places = obj["points"], obj["places"]
    if unknown := set(drop) - set(obj["parts"]):
        raise ValueError(f"The file has no part {', '.join(sorted(unknown))}. It has: {', '.join(obj['parts'])}.")
    parts = {name: triangles for name, triangles in obj["parts"].items() if name not in set(drop)}
    used = [points[c[0]] for triangles in parts.values() for t in triangles for c in t]
    low, high = ([edge(p[a] for p in used) for a in range(3)] for edge in (min, max))
    size = [max(high[a] - low[a], 1e-4) for a in range(3)]
    corner_at, place_at, corners, normal_at, shade_at = array("H"), array("h"), array("H"), array("b"), array("B")
    known: dict[tuple, int] = {}
    listed = []
    for name, triangles in parts.items():
        ratios = []
        for t in triangles:
            if min(c[1] for c in t) < 0:
                continue
            (a, b, c), (p, q, r) = [points[k[0]] for k in t], [places[k[1]] for k in t]
            area, on_cloth = math.hypot(*_cross(_sub(b, a), _sub(c, a))), abs((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]))
            if area > 1e-12 and on_cloth > 0:
                ratios.append(math.sqrt(area / on_cloth))
        metre = median(ratios) if len(ratios) > len(triangles) / 2 else None
        own = [[obj["normals"][c[2]] for c in t] if min(c[2] for c in t) >= 0 else None for t in triangles]
        if None in own:
            own = _smooth(points, triangles)
        count = 0
        for t, ns in zip(triangles, own, strict=True):
            a, b, c = (points[k[0]] for k in t)
            face = _cross(_sub(b, a), _sub(c, a))
            if _dot(face, face) < 1e-20:
                continue
            order = (0, 1, 2) if _dot(face, tuple(sum(n[k] for n in ns) for k in range(3))) >= 0 else (0, 2, 1)  # the page draws only the side that looks outwards
            axis = max(range(3), key=lambda k: abs(face[k]))
            for k in order:
                corner, n = t[k], ns[k]
                p = points[corner[0]]
                place = tuple(v * metre for v in places[corner[1]]) if metre else ((p[2], p[1]), (p[0], p[2]), (p[0], p[1]))[axis]
                item = (
                    *(min(65535, max(0, round((p[a] - low[a]) / size[a] * 65535))) for a in range(3)),
                    *(min(32767, max(-32768, round(v * 4000))) for v in place),
                    *(round(v * 127) for v in n), min(255, max(0, round(obj["shades"][corner[0]] * 255))),
                )
                if item not in known:
                    known[item] = len(known)
                    corner_at.extend(item[:3]); place_at.extend(item[3:5]); normal_at.extend(item[5:8]); shade_at.append(item[8])  # noqa: E702
                    if len(known) > MAX_POINTS:
                        raise ValueError(f"The model has more than {MAX_POINTS} points. Make it simpler, or leave parts out with --drop.")
                corners.append(known[item])
            count += 1
        listed.append({"name": name, "triangles": count})
    if sys.byteorder == "big":
        for numbers in (corner_at, place_at, corners):
            numbers.byteswap()
    data = b"".join(numbers.tobytes() for numbers in (corner_at, place_at, corners, normal_at, shade_at))
    return {"size": [round(v, 5) for v in size], "points": len(known), "parts": listed, "blocks": list(blocks), "data": base64.b64encode(data).decode()}


def block(text: str) -> dict[str, Any]:
    part, _, numbers = text.rpartition(":")
    values = [float(v) for v in numbers.split(",")]
    if len(values) != 6:
        raise argparse.ArgumentTypeError("a block is part:x,y,z,width,height,depth")
    return {"at": values[:3], "size": values[3:], **({"part": part} if part else {})}


def main() -> None:
    parser = argparse.ArgumentParser(description="Turn an OBJ file into a model for a room file.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--scale", type=float, default=1.0, help="metres for one unit of the file, such as 0.001 for millimetres")
    parser.add_argument("--z-up", action="store_true", help="the file's z axis points up")
    parser.add_argument("--drop", action="append", default=[], help="a part to leave out")
    parser.add_argument("--block", action="append", default=[], type=block, help="part:x,y,z,width,height,depth")
    chosen = parser.parse_args()
    try:
        model = pack(read_obj(chosen.file.read_text(encoding="utf-8", errors="replace").splitlines(), chosen.scale, chosen.z_up), chosen.block, chosen.drop)
    except ValueError as err:
        parser.exit(1, f"{err}\n")
    print(json.dumps(model))
    print(f"{' × '.join(f'{v:.2f}' for v in model['size'])} m, {model['points']} points, parts: {', '.join(f'{p["name"]} ({p["triangles"]} triangles)' for p in model['parts'])}, {len(model['data']) // 1024} KB", file=sys.stderr)


if __name__ == "__main__":
    main()
