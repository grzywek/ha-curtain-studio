"""Turn text, clocks and images into 20x20 row-major frames of LED colour bytes."""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from .color import RAINBOW, resolve, rgb_to_byte
from .const import HEIGHT, OFF, PIXELS, WARM_WHITE, WHITE, WIDTH
from .font import FONTS, Font, text_mask, text_width, used_rows

Frame = list[int]


def blank(bg: int = OFF) -> Frame:
    return [bg] * PIXELS


def get_font(name: str) -> Font:
    try:
        return FONTS[name]
    except KeyError as err:
        raise ValueError(f"unknown font {name!r}; use one of {', '.join(FONTS)}") from err


def draw_mask(
    frame: Frame,
    mask: Sequence[Sequence[bool]],
    x0: int,
    y0: int,
    color: int | str,
    *,
    phase: int = 0,
    src_x: int = 0,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> None:
    """Paint lit mask cells onto a width×height frame; colour may be 'rainbow'."""
    for my, row in enumerate(mask):
        y = y0 + my
        if not 0 <= y < height:
            continue
        for x in range(width):
            mx = src_x + x - x0
            if 0 <= mx < len(row) and row[mx]:
                frame[y * width + x] = resolve(color, x + src_x, y, phase)


def wrap_lines(text: str, font: Font, scale: int = 1, width: int = WIDTH) -> list[str]:
    lines: list[str] = []
    for paragraph in text.replace("\r", "").split("\n"):
        current = ""
        for word in paragraph.split(" "):
            if not word:
                continue
            candidate = f"{current} {word}" if current else word
            if text_width(candidate, font, scale) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # Break words longer than the canvas.
            while text_width(word, font, scale) > width:
                cut = len(word)
                while cut > 1 and text_width(word[:cut], font, scale) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        if current or not lines:
            lines.append(current)
    return lines


def render_static(
    text: str,
    *,
    font: str = "normal",
    color: int | str = 255,
    bg: int = OFF,
    scale: int = 1,
    line_gap: int = 1,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> list[Frame]:
    """Centred, word-wrapped text on a width×height canvas; returns one or more pages."""
    f = get_font(font)
    lines = [ln for ln in wrap_lines(text, f, scale, width)] or [""]
    line_h = f.height * scale
    per_page = max(1, (height + line_gap) // (line_h + line_gap))
    pages: list[Frame] = []
    for start in range(0, len(lines), per_page):
        chunk = lines[start : start + per_page]
        # Tight vertical size: trim unused descender rows on the last line.
        tops, bottoms = zip(*(used_rows(ln or " ", f) for ln in chunk))
        top = min(tops) * scale
        last_bottom = (bottoms[-1] + 1) * scale
        total = (len(chunk) - 1) * (line_h + line_gap) + last_bottom - top
        y = (height - total) // 2 - top
        frame = [bg] * (width * height)
        for ln in chunk:
            mask = text_mask(ln, f, scale)
            w = len(mask[0]) if mask and mask[0] else 0
            draw_mask(frame, mask, (width - w) // 2, y, color, width=width, height=height)
            y += line_h + line_gap
        pages.append(frame)
    return pages


def render_marquee(
    text: str,
    *,
    font: str = "normal",
    color: int | str = 255,
    bg: int = OFF,
    scale: int = 1,
    step: int = 1,
    y: int | None = None,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> list[Frame]:
    """Frames that scroll one line of text from right to left across a width×height canvas."""
    f = get_font(font)
    line = " ".join(text.split())
    mask = text_mask(line, f, scale)
    w = len(mask[0]) if mask and mask[0] else 0
    if y is None:
        top, bottom = used_rows(line or " ", f)
        h = (bottom - top + 1) * scale
        y = (height - h) // 2 - top * scale
    frames: list[Frame] = []
    step = max(1, int(step))
    for offset in range(0, w + width + 1, step):
        frame = [bg] * (width * height)
        # Text starts just off the right edge and leaves past the left edge.
        draw_mask(frame, mask, width - offset, y, color, phase=offset, width=width, height=height)
        frames.append(frame)
    return frames


def render_clock(
    hours: int,
    minutes: int,
    *,
    hours_color: int | str = 255,
    minutes_color: int | str = 30,
    bg: int = OFF,
    style: str = "big",
) -> Frame:
    frame = blank(bg)
    if style == "small":
        f = FONTS["small"]
        text = f"{hours:02d}:{minutes:02d}"
        mask = text_mask(text, f)
        w = len(mask[0])
        x0 = (WIDTH - w) // 2
        # Hours in one colour, minutes in the other.
        split = text_width(f"{hours:02d}:", f)
        draw_mask(frame, [row[:split] for row in mask], x0, 7, hours_color)
        draw_mask(frame, [[False] * split + row[split:] for row in mask], x0, 7, minutes_color)
        return frame
    f = FONTS["normal"]
    for text, y, color in ((f"{hours:02d}", 1, hours_color), (f"{minutes:02d}", 12, minutes_color)):
        mask = text_mask(text, f)
        w = len(mask[0])
        draw_mask(frame, mask, (WIDTH - w) // 2, y, color)
    return frame



# ===================================================================== clock faces
CLOCK_STYLES = ["big", "small", "analog", "binary", "date", "time_date", "countdown", "weather"]
# Styles that leave the outer ring free for a seconds border.
BORDER_STYLES = ("big", "small", "time_date", "weather")
SECONDS_MODES = ["off", "dot", "fill"]

WEEKDAYS = {
    "en": ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"],
    "pl": ["PON", "WTO", "ŚRO", "CZW", "PIĄ", "SOB", "NIE"],
}
MONTHS = {
    "en": ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"],
    "pl": ["STY", "LUT", "MAR", "KWI", "MAJ", "CZE", "LIP", "SIE", "WRZ", "PAŹ", "LIS", "GRU"],
}
DAY_WORDS = {"en": ("DAY", "DAYS"), "pl": ("DZIEŃ", "DNI")}

# Temperature → colour steps (°C): purple below -5 … red from 28.
TEMP_STEPS: list[tuple[float, int]] = [(-1000, 140), (-5, 120), (5, 90), (12, 60), (18, 30), (23, 15), (28, 0)]


def temperature_color(value: float) -> int:
    color = TEMP_STEPS[0][1]
    for limit, c in TEMP_STEPS:
        if value >= limit:
            color = c
    return color


def _put_text(frame: Frame, text: str, font_name: str, y: int, color: int | str, *, x: int | None = None, right: int | None = None) -> int:
    """Draw one line; centred unless x (left) or right (last column) is given. Returns its width."""
    f = FONTS[font_name]
    mask = text_mask(text, f)
    w = len(mask[0]) if mask and mask[0] else 0
    if x is None:
        x = right - w + 1 if right is not None else (WIDTH - w) // 2
    draw_mask(frame, mask, x, y, color)
    return w


def _split_time(frame: Frame, a: str, b: str, y: int, ca: int | str, cb: int | str, sep: str = ":") -> None:
    """'HH:MM' in the small font, first part and separator in one colour, the rest in another."""
    f = FONTS["small"]
    mask = text_mask(f"{a}{sep}{b}", f)
    w = len(mask[0])
    x0 = (WIDTH - w) // 2
    split = text_width(f"{a}{sep}", f)
    draw_mask(frame, [row[:split] for row in mask], x0, y, ca)
    draw_mask(frame, [[False] * split + row[split:] for row in mask], x0, y, cb)


def border_pixels() -> list[int]:
    """The 76 edge pixels, clockwise from the top centre."""
    pts = [(x, 0) for x in range(10, WIDTH)]
    pts += [(WIDTH - 1, y) for y in range(1, HEIGHT)]
    pts += [(x, HEIGHT - 1) for x in range(WIDTH - 2, -1, -1)]
    pts += [(0, y) for y in range(HEIGHT - 2, -1, -1)]
    pts += [(x, 0) for x in range(1, 10)]
    return [y * WIDTH + x for x, y in pts]


_BORDER = border_pixels()


def draw_seconds_border(frame: Frame, second: int, color: int, mode: str) -> None:
    n = len(_BORDER)
    idx = min(n - 1, second * n // 60)
    if mode == "fill":
        for i in range(idx + 1):
            frame[_BORDER[i]] = color
    elif mode == "dot":
        frame[_BORDER[idx]] = color


def _ring(radius: float) -> list[tuple[int, int, float]]:
    """Pixels on a circle round the centre with their angle (0 = 12 o'clock, clockwise)."""
    seen: dict[tuple[int, int], float] = {}
    for k in range(720):
        a = k / 720 * 2 * math.pi
        p = (int(round(9.5 + math.sin(a) * radius)), int(round(9.5 - math.cos(a) * radius)))
        seen.setdefault(p, a)
    return sorted(((x, y, a) for (x, y), a in seen.items()), key=lambda t: t[2])


_RIM = _ring(9.2)


def _hand(frame: Frame, angle: float, length: float, color: int) -> None:
    dx, dy = math.sin(angle), -math.cos(angle)
    n = int(length * 2) + 1
    for k in range(1, n + 1):
        d = length * k / n
        x, y = int(round(9.5 + dx * d)), int(round(9.5 + dy * d))
        if 0 <= x < WIDTH and 0 <= y < HEIGHT:
            frame[y * WIDTH + x] = color


def _analog(frame: Frame, now: datetime, hc: int, mc: int, ac: int, seconds: bool) -> None:
    for hour in range(12):
        a = hour * math.pi / 6
        x, y = int(round(9.5 + math.sin(a) * 9.2)), int(round(9.5 - math.cos(a) * 9.2))
        frame[y * WIDTH + x] = ac
        if hour % 3 == 0:
            x2, y2 = int(round(9.5 + math.sin(a) * 8.2)), int(round(9.5 - math.cos(a) * 8.2))
            frame[y2 * WIDTH + x2] = ac
    minute = now.minute
    _hand(frame, (now.hour % 12 + minute / 60) * math.pi / 6, 4.6, hc)
    _hand(frame, minute * math.pi / 30, 7.6, mc)
    for x, y in ((9, 9), (10, 9), (9, 10), (10, 10)):
        frame[y * WIDTH + x] = hc
    if seconds:
        a = now.second * math.pi / 30
        x, y, _ = min(_RIM, key=lambda p: min(abs(p[2] - a), 2 * math.pi - abs(p[2] - a)))
        frame[y * WIDTH + x] = WHITE if WHITE not in (hc, mc, ac) else 0


def _binary(frame: Frame, now: datetime, hc: int, mc: int, ac: int, seconds: bool) -> None:
    digits = [(now.hour // 10, 2, hc), (now.hour % 10, 4, hc), (now.minute // 10, 3, mc), (now.minute % 10, 4, mc)]
    if seconds:
        digits += [(now.second // 10, 3, ac), (now.second % 10, 4, ac)]
    pairs = len(digits) // 2
    cell = 2 if seconds else 3
    gap_pair = 2 if seconds else 3
    width = pairs * (2 * cell + 1) + (pairs - 1) * gap_pair
    x = (WIDTH - width) // 2
    height = 4 * cell + 3
    y0 = (HEIGHT - height) // 2
    zero = 135 if 135 not in (hc, mc, ac) else 120
    for i, (value, bits, color) in enumerate(digits):
        for b in range(bits):
            on = value >> b & 1
            yy = y0 + (3 - b) * (cell + 1)
            for dy in range(cell):
                for dx in range(cell):
                    if on:
                        frame[(yy + dy) * WIDTH + x + dx] = color
                    elif dx == cell // 2 and dy == cell // 2:
                        frame[(yy + dy) * WIDTH + x + dx] = zero
        x += cell + (1 if i % 2 == 0 else 1 + gap_pair)


def parse_target(text: str, now: datetime) -> datetime | None:
    """'2026-12-24', '2026-12-24 18:00', '12-24' (every year), '24.12', '18:30' (every day)."""
    s = str(text or "").strip()
    if not s:
        return None
    tz = now.tzinfo
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=tz)
        except ValueError:
            pass
    for fmt in ("%m-%d", "%d.%m"):
        try:
            d = datetime.strptime(s, fmt)
        except ValueError:
            continue
        t = now.replace(month=d.month, day=d.day, hour=0, minute=0, second=0, microsecond=0)
        return t if t > now else t.replace(year=now.year + 1)
    try:
        h, m = (int(v) for v in s.split(":")[:2])
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)
    except ValueError:
        return None


def countdown_parts(now: datetime, target: datetime | None) -> tuple[str, int]:
    """('days'|'hours'|'minutes'|'done', remaining seconds)."""
    if target is None:
        return ("done", 0)
    left = int((target - now).total_seconds())
    if left <= 0:
        return ("done", 0)
    if left >= 86400:
        return ("days", left)
    if left >= 3600:
        return ("hours", left)
    return ("minutes", left)


def _countdown(frame: Frame, now: datetime, target: datetime | None, label: str, lang: str, hc: int, mc: int, ac: int) -> None:
    kind, left = countdown_parts(now, target)
    label = (label or "").strip().upper()
    if label and text_width(label, FONTS["small"]) > WIDTH:
        label = label[:5]
    if kind == "done":
        _put_text(frame, label or "NOW", "small", 7, ac)
        return
    if kind == "days":
        days = (target.date() - now.date()).days
        word = DAY_WORDS.get(lang, DAY_WORDS["en"])[0 if days == 1 else 1]
        num = str(days)
        font = "normal" if text_width(num, FONTS["normal"]) <= WIDTH else "small"
        if label:
            _put_text(frame, label, "small", 1, ac)
            _put_text(frame, num, font, 7, hc)
            _put_text(frame, word, "small", 15, mc)
        else:
            _put_text(frame, num, font, 3, hc)
            _put_text(frame, word, "small", 13, mc)
        return
    if kind == "hours":
        a, b = f"{left // 3600}", f"{left % 3600 // 60:02d}"
    else:
        a, b = f"{left // 60}", f"{left % 60:02d}"
    if label:
        _put_text(frame, label, "small", 2, ac)
        _split_time(frame, a, b, 9, hc, mc)
        _put_text(frame, "H:M" if kind == "hours" else "M:S", "small", 15, ac)
    else:
        _split_time(frame, a, b, 7, hc, mc)
        _put_text(frame, "H:M" if kind == "hours" else "M:S", "small", 14, ac)


def _weather(frame: Frame, now: datetime, weather: dict[str, Any] | None, hc: int, mc: int, ac: int) -> None:
    from .icons import WEATHER_ICONS, draw_icon  # noqa: PLC0415

    _split_time(frame, f"{now.hour:02d}", f"{now.minute:02d}", 2, hc, mc)
    weather = weather or {}
    icon = WEATHER_ICONS.get(str(weather.get("condition") or ""), None)
    temp = weather.get("temperature")
    if icon:
        draw_icon(frame, icon, 1 if temp is not None else 6, 9)
    if temp is not None:
        try:
            value = float(temp)
        except (TypeError, ValueError):
            return
        text = f"{round(value)}°"
        if text_width(text, FONTS["small"]) > 11:
            text = text[:-1]
        color = temperature_color(value) if weather.get("auto_color", True) else ac
        _put_text(frame, text, "small", 10, color, right=18 if icon else None)


def clock_frame(
    now: datetime,
    *,
    style: str = "big",
    hours_color: int | str = 255,
    minutes_color: int | str = 30,
    accent_color: int = 90,
    bg: int = OFF,
    seconds: str = "off",
    lang: str = "en",
    target: datetime | None = None,
    label: str = "",
    weather: dict[str, Any] | None = None,
) -> Frame:
    """Any clock face for the moment `now`. Only what the time changes differs between frames."""
    lang = lang if lang in WEEKDAYS else "en"
    if style in ("big", "small"):
        frame = render_clock(now.hour, now.minute, hours_color=hours_color, minutes_color=minutes_color, bg=bg, style=style)
    else:
        frame = blank(bg)
    hc = hours_color if isinstance(hours_color, int) else 255
    mc = minutes_color if isinstance(minutes_color, int) else 30
    with_seconds = seconds in ("dot", "fill")
    if style == "analog":
        _analog(frame, now, hc, mc, accent_color, with_seconds)
    elif style == "binary":
        _binary(frame, now, hc, mc, accent_color, with_seconds)
    elif style == "date":
        _put_text(frame, WEEKDAYS[lang][now.weekday()], "small", 1, accent_color)
        _put_text(frame, str(now.day), "normal", 7, hours_color)
        _put_text(frame, MONTHS[lang][now.month - 1], "small", 15, minutes_color)
    elif style == "time_date":
        _split_time(frame, f"{now.hour:02d}", f"{now.minute:02d}", 2, hours_color, minutes_color)
        _put_text(frame, WEEKDAYS[lang][now.weekday()], "small", 8, accent_color)
        _put_text(frame, f"{now.day:02d}.{now.month:02d}", "small", 14, minutes_color)
    elif style == "countdown":
        _countdown(frame, now, target, label, lang, hc, mc, accent_color)
    elif style == "weather":
        _weather(frame, now, weather, hours_color, minutes_color, accent_color)
    if with_seconds and style in BORDER_STYLES:
        draw_seconds_border(frame, now.second, accent_color, seconds)
    return frame


def clock_ticks_every_second(style: str, seconds: str, now: datetime | None = None, target: datetime | None = None) -> bool:
    if seconds in ("dot", "fill") and style in (*BORDER_STYLES, "analog", "binary"):
        return True
    if style == "countdown" and now is not None:
        return countdown_parts(now, target)[0] == "minutes"
    return False

def image_to_frames(
    data: bytes,
    *,
    fit: str = "contain",
    black: float = 0.20,
    white_sat: float = 0.25,
    saturation: float = 1.6,
    max_frames: int = 300,
    rotate: int = 0,
    zoom: float = 1.0,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    hue_shift: int = 0,
    frame_step: int = 1,
    mirror: bool = False,
) -> list[tuple[Frame, int]]:
    """Decode a still or animated image into frames with durations (ms).

    rotate: 0/90/180/270 degrees clockwise. zoom >= 1 crops into the picture;
    pan_x/pan_y (-1..1) move that crop window. hue_shift turns every colour
    (degrees). frame_step keeps every Nth GIF frame (durations are summed).
    """
    from PIL import Image, ImageEnhance, ImageOps, ImageSequence

    img = Image.open(io.BytesIO(data))
    frames: list[tuple[Frame, int]] = []
    step = max(1, int(frame_step))
    pending_ms = 0
    shift = int(round((hue_shift % 360) / 2))
    for index, src in enumerate(ImageSequence.Iterator(img)):
        duration = int(src.info.get("duration", img.info.get("duration", 100)) or 100)
        pending_ms += duration
        if index % step:
            if frames:
                frames[-1] = (frames[-1][0], frames[-1][1] + duration)
                pending_ms = 0
            continue
        if len(frames) >= max_frames:
            break
        rgba = src.convert("RGBA")
        base = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
        base.alpha_composite(rgba)
        rgb = base.convert("RGB")
        if rotate % 360:
            rgb = rgb.rotate(-(rotate % 360), expand=True)
        if mirror:
            rgb = ImageOps.mirror(rgb)
        if zoom and zoom > 1.0:
            cw, ch = max(1, round(rgb.width / zoom)), max(1, round(rgb.height / zoom))
            cx = (rgb.width - cw) / 2 * (1 + max(-1.0, min(1.0, pan_x)))
            cy = (rgb.height - ch) / 2 * (1 + max(-1.0, min(1.0, pan_y)))
            rgb = rgb.crop((round(cx), round(cy), round(cx) + cw, round(cy) + ch))
        small_source = rgb.width <= 2 * WIDTH and rgb.height <= 2 * HEIGHT
        resample = Image.Resampling.NEAREST if small_source else Image.Resampling.BOX
        if fit == "cover":
            pic = ImageOps.fit(rgb, (WIDTH, HEIGHT), method=resample)
        elif fit == "stretch":
            pic = rgb.resize((WIDTH, HEIGHT), resample)
        else:
            pic = ImageOps.contain(rgb, (WIDTH, HEIGHT), method=resample)
            canvas = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
            canvas.paste(pic, ((WIDTH - pic.width) // 2, (HEIGHT - pic.height) // 2))
            pic = canvas
        if saturation and saturation != 1.0:
            pic = ImageEnhance.Color(pic).enhance(saturation)
        px = pic.load()
        frame = [
            rgb_to_byte(*px[x, y], black=black, white_sat=white_sat)
            for y in range(HEIGHT)
            for x in range(WIDTH)
        ]
        if shift:
            frame = [(p + shift) % 180 if p <= 180 else p for p in frame]
        if frames and frames[-1][0] == frame:
            frames[-1] = (frame, frames[-1][1] + pending_ms)
        else:
            frames.append((frame, pending_ms))
        pending_ms = 0
    if not frames:
        raise ValueError("image has no frames")
    return frames


def validate_frame(pixels: Sequence[int]) -> Frame:
    if len(pixels) != PIXELS:
        raise ValueError(f"a frame needs exactly {PIXELS} pixels, got {len(pixels)}")
    out: Frame = []
    for p in pixels:
        if isinstance(p, bool) or not isinstance(p, int) or not (0 <= p <= 180 or p in (WARM_WHITE, OFF, WHITE)):
            raise ValueError(f"invalid pixel value {p!r}")
        out.append(p)
    return out


__all__ = [
    "RAINBOW",
    "Frame",
    "CLOCK_STYLES",
    "blank",
    "clock_frame",
    "image_to_frames",
    "render_clock",
    "render_marquee",
    "render_static",
    "validate_frame",
    "wrap_lines",
]
