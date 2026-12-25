"""Where a picture lands on the curtain: the visible area, size, position and mirroring (docs/adr/009).

Sources draw what the audience should see: a 20×20 picture, or text at the size they are asked for.
`to_curtain` turns that into what the LEDs get. It is the only place that knows about the visible area
and the mirror, so effects, the gallery, text, playlists, the schedule and music shows follow them
without knowing. The engine calls it on every frame it uploads.

A frame holds one colour byte for each pixel, or red, green and blue of each as linear light (a curtain by wire,
docs/adr/014). Both are placed by the same rule. Only the shrinking differs.

Coordinates are as the audience sees the curtain. With `mirror` the audience watches it from behind
(through a window), so the LEDs get every row reversed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any

from .color import is_rgb
from .const import HEIGHT, OFF, WIDTH

Frame = list[int]

FIT = "fit"
ORIGINAL = "original"
SIZE_MODES = (FIT, ORIGINAL)
MIN_SIDE = 3
FULL = (WIDTH, HEIGHT)
PLACE_KEYS = ("size", "x", "y", "mirror")
# Seen from behind, the curtain's own leftward movement runs rightwards.
MIRROR_MOVES = {"left": "right", "right": "left", "loop_left": "loop_right", "loop_right": "loop_left"}
FLIP_MOVES = {"up": "down", "down": "up", "loop_up": "loop_down", "loop_down": "loop_up"}
# When a picture is shrunk, a dark pixel counts less than a lit one. Down to half size at most four old pixels
# fall in a new one, so one lit pixel among three dark ones wins with any weight below 1/3.
OFF_WEIGHT = 0.3


def _whole(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a whole number")
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if not isinstance(value, int):
        raise ValueError(f"{name} must be a whole number")
    return value


def _flag(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


@dataclass(frozen=True)
class CurtainView:
    """A curtain's visible area (as the audience sees it), its mirroring and how pictures fit the area."""

    x: int = 0
    y: int = 0
    width: int = WIDTH
    height: int = HEIGHT
    mirror: bool = False
    flip_vertical: bool = False
    size: str = FIT

    @classmethod
    def from_dict(cls, data: Any) -> CurtainView:
        """A checked view; a missing key keeps its default. Raises ValueError with a readable reason."""
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("the curtain's view must be an object")
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown view settings: {', '.join(unknown)}")
        base = cls()
        x = _whole(data.get("x", base.x), "x")
        y = _whole(data.get("y", base.y), "y")
        width = _whole(data.get("width", base.width), "width")
        height = _whole(data.get("height", base.height), "height")
        if not (0 <= x and MIN_SIDE <= width and x + width <= WIDTH):
            raise ValueError(f"the visible area must be at least {MIN_SIDE} columns wide and lie within the {WIDTH} columns")
        if not (0 <= y and MIN_SIDE <= height and y + height <= HEIGHT):
            raise ValueError(f"the visible area must be at least {MIN_SIDE} rows high and lie within the {HEIGHT} rows")
        size = data.get("size", base.size)
        if size not in SIZE_MODES:
            raise ValueError(f"size must be one of {', '.join(SIZE_MODES)}")
        return cls(
            x=x,
            y=y,
            width=width,
            height=height,
            mirror=_flag(data.get("mirror", base.mirror), "mirror"),
            flip_vertical=_flag(data.get("flip_vertical", base.flip_vertical), "flip_vertical"),
            size=size,
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def plain(self) -> bool:
        """The whole curtain shows and nothing is mirrored: frames go out as they are."""
        return (self.x, self.y, self.width, self.height) == (0, 0, WIDTH, HEIGHT) and not self.mirror and not self.flip_vertical

    def _size(self, place: dict[str, Any] | None) -> str | int:
        return (place or {}).get("size") or self.size

    def canvas(self, place: dict[str, Any] | None) -> tuple[int, int]:
        """The size a source that can draw at any size (text) should draw at."""
        size = self._size(place)
        if size == FIT:
            return self.width, self.height
        if size == ORIGINAL:
            return FULL
        return int(size), int(size)

    def box(self, place: dict[str, Any] | None) -> tuple[int, int, int, int]:
        """Where the picture goes, as the audience sees it: x, y, width, height (may reach past the area)."""
        p = place or {}
        width, height = self.canvas(p)
        x = p["x"] if p.get("x") is not None else self.x + (self.width - width) // 2
        y = p["y"] if p.get("y") is not None else self.y + (self.height - height) // 2
        return x, y, width, height


def validate_place(place: Any) -> dict[str, Any] | None:
    """A checked placement for one item; None or a missing key means the curtain's setting.

    size: "fit" (the visible area), "original" (20×20, one LED per pixel) or a side of 3-20 LEDs.
    x, y: the picture's top-left corner on the curtain, as the audience sees it (-19 to 19);
    unset, the picture is centred in the visible area. mirror: true/false overrides the curtain's."""
    if place is None:
        return None
    if not isinstance(place, dict):
        raise ValueError("place must be an object with size, x, y and mirror")
    unknown = sorted(set(place) - set(PLACE_KEYS))
    if unknown:
        raise ValueError(f"unknown placement settings: {', '.join(unknown)}")
    out: dict[str, Any] = {}
    size = place.get("size")
    if size is not None:
        if size in SIZE_MODES:
            out["size"] = size
        else:
            if isinstance(size, str):
                raise ValueError(f"size must be {', '.join(SIZE_MODES)} or {MIN_SIDE}-{WIDTH}")
            side = _whole(size, "size")
            if not MIN_SIDE <= side <= WIDTH:
                raise ValueError(f"size must be {', '.join(SIZE_MODES)} or {MIN_SIDE}-{WIDTH}")
            out["size"] = side
    for key in ("x", "y"):
        value = place.get(key)
        if value is not None:
            value = _whole(value, key)
            if not -(WIDTH - 1) <= value <= WIDTH - 1:
                raise ValueError(f"{key} must be between {-(WIDTH - 1)} and {WIDTH - 1}")
            out[key] = value
    if place.get("mirror") is not None:
        out["mirror"] = _flag(place["mirror"], "mirror")
    return out or None


def merge_place(*places: dict[str, Any] | None) -> dict[str, Any] | None:
    """Placements combined key by key; a later one wins (a playlist step over the item's own)."""
    out: dict[str, Any] = {}
    for place in places:
        for key, value in (place or {}).items():
            if value is not None:
                out[key] = value
    return out or None


def resample(frame: Frame, src_w: int, src_h: int, dst_w: int, dst_h: int) -> Frame:
    """Scale a picture for LEDs: each new pixel takes the colour of the old pixels whose centres fall in it.

    Every old pixel lands in exactly one new pixel, and a dark one counts less than a lit one, so single
    pixels and one-pixel lines of pixel art survive down to half size. Colours are never mixed: a colour
    byte is a hue, and the average of two hues is a third colour."""
    if (src_w, src_h) == (dst_w, dst_h):
        return list(frame)
    to_x = [min(dst_w - 1, int((x + 0.5) * dst_w / src_w)) for x in range(src_w)]
    to_y = [min(dst_h - 1, int((y + 0.5) * dst_h / src_h)) for y in range(src_h)]
    votes: list[dict[int, float]] = [{} for _ in range(dst_w * dst_h)]
    for y in range(src_h):
        row = to_y[y] * dst_w
        for x in range(src_w):
            color = frame[y * src_w + x]
            cell = votes[row + to_x[x]]
            cell[color] = cell.get(color, 0.0) + (OFF_WEIGHT if color == OFF else 1.0)
    out: Frame = []
    for index, cell in enumerate(votes):
        if cell:
            out.append(max(cell, key=lambda c: (cell[c], c != OFF)))
        else:
            # Growing a picture: no old centre falls in this pixel, so it takes the nearest old one.
            tx, ty = index % dst_w, index // dst_w
            out.append(frame[int((ty + 0.5) * src_h / dst_h) * src_w + int((tx + 0.5) * src_w / dst_w)])
    return out


Light = tuple[float, float, float]
DARK: Light = (0, 0, 0)


def _shares(src: int, dst: int) -> list[list[tuple[int, float]]]:
    """For each new pixel along one side: the old ones it covers and how much of it each takes (together 1)."""
    out = []
    for new in range(dst):
        start, end = new * src / dst, (new + 1) * src / dst
        cover = [(old, min(end, old + 1) - max(start, old)) for old in range(int(start), min(src, int(end) + 1))]
        out.append([(old, share / (end - start)) for old, share in cover if share > 1e-9])
    return out


def mix(pixels: list[Light], src_w: int, src_h: int, dst_w: int, dst_h: int) -> list[Light]:
    """Scale a picture of red, green and blue: each new pixel gets the mean light of the area it covers."""
    across, down = _shares(src_w, dst_w), _shares(src_h, dst_h)
    out: list[Light] = []
    for rows in down:
        for columns in across:
            r = g = b = 0.0
            for y, share_y in rows:
                for x, share_x in columns:
                    pixel = pixels[y * src_w + x]
                    share = share_x * share_y
                    r += pixel[0] * share
                    g += pixel[1] * share
                    b += pixel[2] * share
            out.append((r, g, b))
    return out


def _pixels(frame: Frame) -> list[Light]:
    return list(zip(frame[0::3], frame[1::3], frame[2::3], strict=True))


def _reverse_rows(frame: Frame) -> Frame:
    return [frame[y * WIDTH + WIDTH - 1 - x] for y in range(HEIGHT) for x in range(WIDTH)]


def _upside_down(frame: Frame) -> Frame:
    return [frame[(HEIGHT - 1 - y) * WIDTH + x] for y in range(HEIGHT) for x in range(WIDTH)]


def to_curtain(
    frame: Frame,
    movement: str = "still",
    view: CurtainView | None = None,
    place: dict[str, Any] | None = None,
    *,
    size: tuple[int, int] = FULL,
) -> tuple[Frame, str]:
    """What the LEDs get for a picture a source drew, and the curtain's own movement for it.

    `size` is the picture's width and height (20×20, or the canvas a text was drawn on). The picture is
    scaled into its box (see CurtainView.box), keeping its proportions, placed, and cut to the visible
    area; the pixels outside stay off. Then it is mirrored for the curtain."""
    view = view or CurtainView()
    src_w, src_h = size
    rgb = is_rgb(frame, src_w * src_h)
    if not rgb and len(frame) != src_w * src_h:
        raise ValueError(f"a {src_w}×{src_h} picture has {src_w * src_h} pixels, not {len(frame)}")
    if not place and size == FULL and view.plain:
        return list(frame), movement
    if rgb:
        frame = _pixels(frame)
    p = place or {}
    mirror = view.mirror if p.get("mirror") is None else bool(p["mirror"])
    box_x, box_y, box_w, box_h = view.box(p)
    if (src_w, src_h) == (box_w, box_h):
        content, cw, ch, ox, oy = frame, src_w, src_h, box_x, box_y
    else:
        scale = min(box_w / src_w, box_h / src_h)
        cw, ch = max(1, round(src_w * scale)), max(1, round(src_h * scale))
        content = (mix if rgb else resample)(frame, src_w, src_h, cw, ch)
        ox, oy = box_x + (box_w - cw) // 2, box_y + (box_h - ch) // 2
    x0, x1 = view.x, view.x + view.width
    y0, y1 = view.y, view.y + view.height
    layout = [DARK if rgb else OFF] * (WIDTH * HEIGHT)
    for cy in range(ch):
        y = oy + cy
        if not y0 <= y < y1:
            continue
        for cx in range(cw):
            x = ox + cx
            if x0 <= x < x1:
                layout[y * WIDTH + x] = content[cy * cw + cx]
    if mirror != view.mirror:
        # This item is mirrored (or not) against the curtain's setting: inside the visible area.
        for y in range(y0, y1):
            start = y * WIDTH
            layout[start + x0 : start + x1] = layout[start + x0 : start + x1][::-1]
    out = _reverse_rows(layout) if view.mirror else layout
    if view.flip_vertical:
        out = _upside_down(out)
    if mirror:
        movement = MIRROR_MOVES.get(movement, movement)
    if view.flip_vertical:
        movement = FLIP_MOVES.get(movement, movement)
    if rgb:
        out = [round(value) for pixel in out for value in pixel]
    return out, movement


def corner(view: CurtainView) -> int:
    """The LED, as an index into what the LEDs get, that the audience sees in the top left corner of the visible area."""
    x = WIDTH - 1 - view.x if view.mirror else view.x
    y = HEIGHT - 1 - view.y if view.flip_vertical else view.y
    return y * WIDTH + x


def audience_view(frame: Frame, view: CurtainView) -> Frame:
    """The LEDs' picture as the audience sees it (what the panel's stage draws, in tests)."""
    out = _reverse_rows(frame) if view.mirror else list(frame)
    return _upside_down(out) if view.flip_vertical else out
