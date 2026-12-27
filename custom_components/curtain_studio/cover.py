"""The colours of the playing song's album cover, for the time until its show is ready (docs/adr/011).

A show needs beats, and those take seconds to arrive or never come. The cover is there as soon as the song is,
so auto shows put its colours on the curtains first. They flow like the singing app's background (ground.py).

A song's scene can take its colours from the cover too (`scene_colors.py`, docs/adr/015).
"""

from __future__ import annotations

import asyncio
import io
from typing import Any

from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER
from homeassistant.core import HomeAssistant

from .backdrop import lane
from .fixtures import CurtainFixture
from .ground import Ground
from .scene_colors import cover_palette, scene_palette, to_hex
from .showmodel import normalize_show

COVER_LABEL = "Album colours"
COVER_WAIT_S = 3.0  # a show may be ready by then
MAX_COVER_BYTES = 10_000_000
SIDE = 32  # cells of the small picture the colours come from
BLUR = 0.05  # of the side: shapes and letters go, colours stay
PALETTE_SIDE = 48  # the small picture a scene's colours come from; nothing is blurred, or small spots of colour would go


class CoverMissing(Exception):
    """The song has no cover to take colours from; the message says why."""


async def player_cover(hass: HomeAssistant, player: str) -> bytes:
    """The picture of what `player` plays, as its integration hands it out."""
    # By its plain name: the constant for this key moved between modules after Home Assistant 2025.1.
    component = hass.data.get(MEDIA_PLAYER)
    entity = component.get_entity(player) if component is not None else None
    if entity is None:
        raise CoverMissing(f"{player} has no album cover to show.")
    try:
        async with asyncio.timeout(COVER_WAIT_S):
            data, _content_type = await entity.async_get_media_image()
    except TimeoutError as err:
        raise CoverMissing(f"The album cover did not arrive within {COVER_WAIT_S:.0f} seconds.") from err
    if not data:
        raise CoverMissing("The song has no album cover.")
    if len(data) > MAX_COVER_BYTES:
        raise CoverMissing(f"The album cover is too large ({len(data) // 1_000_000} MB).")
    return data


def _small(data: bytes, side: int) -> Any:
    from PIL import Image, ImageOps  # noqa: PLC0415

    try:
        with Image.open(io.BytesIO(data)) as img:
            return ImageOps.fit(img.convert("RGB"), (side, side), method=Image.Resampling.BOX)
    except (OSError, ValueError, Image.DecompressionBombError) as err:
        raise CoverMissing(f"The album cover cannot be read: {err}.") from err


def cover_colours(data: bytes, style: str, strength: str) -> list[str]:
    """A scene's palette with the cover's colours in it. Reads an image file: run it in an executor."""
    palette = scene_palette(style, cover_palette(_small(data, PALETTE_SIDE).tobytes()), strength)
    if palette is None:
        raise CoverMissing("The album cover has no colours, so the scene keeps its own.")
    return palette


def cover_hexes(data: bytes) -> list[str]:
    """The cover's own five colours, none if it has no colour. Reads an image file: run it in an executor."""
    return [to_hex(c) for c in cover_palette(_small(data, PALETTE_SIDE).tobytes()) or ()]


def cover_ground(data: bytes) -> Ground:
    """The cover as a small soft picture. Reads an image file: run it in an executor."""
    from PIL import ImageFilter  # noqa: PLC0415

    small = _small(data, SIDE)
    soft = small.filter(ImageFilter.GaussianBlur(SIDE * BLUR))
    return Ground(SIDE, SIDE, soft.tobytes())


async def cover_show(hass: HomeAssistant, player: str, song: dict[str, Any], curtains: list[CurtainFixture]) -> dict[str, Any]:
    """A show of the playing song's cover colours on `curtains`. Raises CoverMissing."""
    data = await player_cover(hass, player)
    ground = await hass.async_add_executor_job(cover_ground, data)
    return normalize_show(
        hass,
        {
            "name": f"{COVER_LABEL}: {song.get('title') or 'song'}"[:80],
            "origin": {"kind": "fallback", "label": COVER_LABEL},
            "song": song,
            "analysis": {},
            "lanes": [lane(fx, ground.look()) for fx in curtains],
        },
    )
