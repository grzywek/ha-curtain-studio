"""Animated effects for the 20x20 curtain.

Every LED can only be a vivid hue (byte 0..180), white (255) or off (254) – there
is no per-LED dimming – so effects work with colour and shape, not brightness.

Two kinds:
  live   – Home Assistant computes every frame and uploads it (only changed LEDs
           are sent, ~0.7 s per frame on the fast profile).
  smooth – one tileable picture that the curtain itself moves (loop up/down/left/
           right, blink, breathe). Perfectly fluid, no uploads after the first.
"""

from __future__ import annotations

import datetime
import math
import random
from dataclasses import dataclass
from typing import Any

from . import new_year
from .color import NAMED, ON_SCREEN, parse_color, rgb_to_byte
from .const import HEIGHT, OFF, PIXELS, WHITE, WIDTH

Frame = list[int]

RED, ORANGE, AMBER, YELLOW, LIME, GREEN, MINT, CYAN, SKY, BLUE, INDIGO, PURPLE, MAGENTA, PINK = (
    0, 15, 20, 30, 45, 60, 75, 90, 100, 120, 135, 140, 150, 165,
)

PALETTES: dict[str, list[int]] = {
    "rainbow": [RED, ORANGE, YELLOW, LIME, GREEN, CYAN, BLUE, PURPLE, MAGENTA, PINK],
    "christmas": [RED, GREEN, WHITE, AMBER],
    "warm": [RED, ORANGE, AMBER, YELLOW, PINK],
    "cool": [CYAN, SKY, BLUE, INDIGO, PURPLE, MINT],
    "aurora": [GREEN, MINT, CYAN, SKY, PURPLE, MAGENTA],
    "party": [MAGENTA, CYAN, YELLOW, LIME, PINK, BLUE],
    "ice": [WHITE, CYAN, SKY, BLUE],
    "fire": [RED, ORANGE, AMBER, YELLOW],
    "polska": [WHITE, RED],
    "love": [RED, PINK, MAGENTA, 172],
    "classic": [RED, 24, WHITE],
    "golden": [27, 23, 19, 15, 11, 7],
}
# Colour params accept a palette name, "multi" (= rainbow palette) or any single colour.
PALETTE_CHOICES = ["rainbow", "christmas", "classic", "golden", "warm", "cool", "aurora", "party", "ice", "fire", "polska", "love"]
COLOR_CHOICES = ["white", *[c for c in NAMED if c not in ("off", "black", "none", "white")]]


@dataclass
class Param:
    key: str
    label: str
    kind: str  # "palette" | "color" | "int" | "choice" | "bool"
    default: Any
    min: int | None = None
    max: int | None = None
    options: list[str] | None = None

    def as_dict(self) -> dict[str, Any]:
        d = {"key": self.key, "label": self.label, "kind": self.kind, "default": self.default}
        if self.min is not None:
            d["min"] = self.min
            d["max"] = self.max
        if self.kind == "palette":
            d["options"] = PALETTE_CHOICES + COLOR_CHOICES
        elif self.kind == "color":
            d["options"] = COLOR_CHOICES
        elif self.options:
            d["options"] = self.options
        return d


def palette(value: Any) -> list[int]:
    """A palette name, 'multi', or one colour (→ a one-colour palette)."""
    if value in (None, "", "multi"):
        return PALETTES["rainbow"]
    if isinstance(value, str) and value in PALETTES:
        return PALETTES[value]
    c = parse_color(value, WHITE)
    return [c if isinstance(c, int) else WHITE]


def one_color(value: Any, default: int = WHITE) -> int:
    c = parse_color(value, default)
    return c if isinstance(c, int) else default


def blank() -> Frame:
    return [OFF] * PIXELS


def put(frame: Frame, x: float, y: float, color: int) -> None:
    xi, yi = int(round(x)), int(round(y))
    if 0 <= xi < WIDTH and 0 <= yi < HEIGHT:
        frame[yi * WIDTH + xi] = color


class Effect:
    id = ""
    name = ""
    kind = "live"  # live | smooth
    icon = "mdi:creation"
    description = ""
    params: list[Param] = []
    # Seconds between frames (0 = as fast as the curtain takes them).
    interval = 0.0
    # Smooth effects: native movement + speed of the curtain.
    movement = "still"
    # Whether `light` has its pictures in full colour, for a curtain by wire.
    full_colour = False
    # The first frame of a preview, for an effect that begins in the dark.
    preview_from = 0

    def __init__(self, seed: int | None = None, **values: Any) -> None:
        self.rng = random.Random(seed)
        self.p = {p.key: values.get(p.key, p.default) for p in self.params}
        for p in self.params:
            if p.kind == "int":
                try:
                    v = int(self.p[p.key])
                except (TypeError, ValueError):
                    v = int(p.default)
                self.p[p.key] = max(p.min, min(p.max, v))
            elif p.kind == "bool":
                self.p[p.key] = bool(self.p[p.key])
            elif p.kind == "choice" and self.p[p.key] not in (p.options or []):
                self.p[p.key] = p.default
        self.t = 0
        self.setup()

    def setup(self) -> None:
        pass

    def next(self) -> Frame:
        frame = self.render()
        self.t += 1
        return frame

    def render(self) -> Frame:
        raise NotImplementedError

    def light(self, t: float) -> Frame:
        """The picture `t` seconds after the effect began: red, green and blue of every LED, as linear light. It may run in a thread."""
        raise NotImplementedError

    @property
    def native_speed(self) -> int:
        return int(self.p.get("speed", 40))

    @classmethod
    def describe(cls) -> dict[str, Any]:
        return {
            "id": cls.id,
            "name": cls.name,
            "kind": cls.kind,
            "icon": cls.icon,
            "description": cls.description,
            "movement": cls.movement,
            "params": [p.as_dict() for p in cls.params],
        }


EFFECTS: dict[str, type[Effect]] = {}


def register(cls: type[Effect]) -> type[Effect]:
    EFFECTS[cls.id] = cls
    return cls


def make_effect(effect_id: str, params: dict[str, Any] | None = None, seed: int | None = None) -> Effect:
    try:
        cls = EFFECTS[effect_id]
    except KeyError as err:
        raise ValueError(f"unknown effect {effect_id!r}; use one of {', '.join(EFFECTS)}") from err
    return cls(seed=seed, **(params or {}))


SPEED = Param("speed", "Curtain speed", "int", 40, 0, 100)


# ============================================================================ live
@register
class Fire(Effect):
    id = "fire"
    name = "Fire"
    icon = "mdi:fire"
    description = "Flickering flames rising from the bottom."
    params = [
        Param("scheme", "Colours", "choice", "fire", options=["fire", "blue", "green", "purple", "rainbow"]),
        Param("height", "Flame height", "int", 2, 1, 3),
    ]
    SCHEMES = {
        "fire": [RED, RED, ORANGE, ORANGE, AMBER, YELLOW, YELLOW, WHITE],
        "blue": [INDIGO, BLUE, BLUE, SKY, CYAN, CYAN, WHITE, WHITE],
        "green": [GREEN, GREEN, LIME, LIME, YELLOW, YELLOW, WHITE, WHITE],
        "purple": [MAGENTA, PURPLE, PURPLE, PINK, PINK, WHITE, WHITE, WHITE],
        "rainbow": [PURPLE, BLUE, CYAN, GREEN, YELLOW, ORANGE, RED, WHITE],
    }

    def setup(self) -> None:
        self.heat = [[0] * WIDTH for _ in range(HEIGHT)]
        self.colors = self.SCHEMES[self.p["scheme"]]

    def render(self) -> Frame:
        top = len(self.colors)
        cool = {1: 0.8, 2: 0.55, 3: 0.4}[self.p["height"]]
        for x in range(WIDTH):
            self.heat[HEIGHT - 1][x] = top if self.rng.random() < 0.82 else top - 2
        for y in range(HEIGHT - 1):
            for x in range(WIDTH):
                src = self.heat[y + 1][min(WIDTH - 1, max(0, x + self.rng.randint(-1, 1)))]
                drop = 1 if self.rng.random() < cool else 0
                if self.rng.random() < cool * 0.25:
                    drop += 1
                self.heat[y][x] = max(0, src - drop)
        frame = blank()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                h = self.heat[y][x]
                if h > 0:
                    frame[y * WIDTH + x] = self.colors[min(top, h) - 1]
        return frame


@register
class Plasma(Effect):
    id = "plasma"
    name = "Plasma"
    icon = "mdi:blur"
    description = "Slowly flowing waves of colour over the whole curtain."
    params = [
        Param("palette", "Colours", "choice", "rainbow", options=["rainbow", "warm", "cool", "aurora", "party"]),
        Param("zoom", "Wave size", "int", 2, 1, 4),
        Param("flow", "Flow speed", "int", 2, 1, 5),
    ]
    RANGES = {"rainbow": (0, 180), "warm": (-25, 35), "cool": (85, 150), "aurora": (55, 150), "party": (120, 200)}

    def render(self) -> Frame:
        lo, hi = self.RANGES[self.p["palette"]]
        k = 0.55 / self.p["zoom"]
        t = self.t * 0.22 * self.p["flow"]
        frame = blank()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                v = (
                    math.sin(x * k + t)
                    + math.sin(y * k * 1.3 - t * 0.8)
                    + math.sin((x + y) * k * 0.7 + t * 0.6)
                    + math.sin(math.hypot(x - 9.5 + 4 * math.sin(t * 0.3), y - 9.5) * k * 1.6 - t)
                )
                hue = lo + (v + 4) / 8 * (hi - lo)
                hue = int(round(hue / 6)) * 6  # coarser steps = fewer LEDs change per frame
                frame[y * WIDTH + x] = hue % 181 if hue >= 0 else 180 + hue
        return frame


@register
class Matrix(Effect):
    id = "matrix"
    name = "Code rain"
    icon = "mdi:matrix"
    description = "Falling streams of code with bright heads."
    params = [
        Param("color", "Colour", "color", "green"),
        Param("density", "Streams", "int", 3, 1, 5),
    ]

    def setup(self) -> None:
        self.drops: list[list[float]] = []  # x, y, length, speed
        self.color = one_color(self.p["color"], GREEN)

    def render(self) -> Frame:
        want = 3 + self.p["density"] * 2
        while len(self.drops) < want:
            self.drops.append([self.rng.randrange(WIDTH), -self.rng.randint(0, 12), self.rng.randint(4, 9), self.rng.choice([1, 1, 2])])
        frame = blank()
        alive = []
        for d in self.drops:
            x, y, length, speed = d
            for i in range(int(length)):
                put(frame, x, y - i, WHITE if i == 0 else self.color)
            d[1] += speed
            if d[1] - length < HEIGHT:
                alive.append(d)
        self.drops = alive
        return frame


@register
class Twinkle(Effect):
    id = "twinkle"
    name = "Twinkle"
    icon = "mdi:shimmer"
    description = "Lights sparkle on and off at random, like fairy lights."
    params = [
        Param("colors", "Colours", "palette", "christmas"),
        Param("density", "How many", "int", 3, 1, 6),
        Param("background", "Background", "choice", "off", options=["off", "red", "green", "blue", "purple", "white"]),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        bg = self.p["background"]
        self.bg = OFF if bg in (None, "", "off") else one_color(bg, OFF)
        self.lit: dict[int, list[int]] = {}

    def render(self) -> Frame:
        for i in list(self.lit):
            self.lit[i][1] -= 1
            if self.lit[i][1] <= 0:
                del self.lit[i]
        for _ in range(self.p["density"] * 3):
            i = self.rng.randrange(PIXELS)
            if i not in self.lit:
                self.lit[i] = [self.rng.choice(self.colors), self.rng.randint(2, 6)]
        frame = [self.bg] * PIXELS
        for i, (c, _) in self.lit.items():
            frame[i] = c
        return frame


@register
class Fireworks(Effect):
    id = "fireworks"
    name = "Fireworks"
    icon = "mdi:firework"
    description = "Rockets climb and burst into colourful sparks."
    params = [
        Param("colors", "Colours", "palette", "rainbow"),
        Param("rockets", "Rockets at once", "int", 2, 1, 4),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.rockets: list[list[float]] = []  # x, y, apex
        self.sparks: list[list[float]] = []  # x, y, vx, vy, life, color

    def render(self) -> Frame:
        if len(self.rockets) < self.p["rockets"] and self.rng.random() < 0.5:
            self.rockets.append([self.rng.randint(3, WIDTH - 4), HEIGHT - 1, self.rng.randint(3, 8)])
        frame = blank()
        flying = []
        for r in self.rockets:
            put(frame, r[0], r[1], WHITE)
            put(frame, r[0], r[1] + 1, AMBER)
            r[1] -= 2
            if r[1] <= r[2]:
                color = self.rng.choice(self.colors)
                n = self.rng.randint(14, 20)
                for k in range(n):
                    a = 2 * math.pi * k / n + self.rng.uniform(-0.15, 0.15)
                    sp = self.rng.uniform(1.0, 1.9)
                    self.sparks.append([r[0], r[2], math.cos(a) * sp, math.sin(a) * sp, self.rng.randint(5, 7), color])
            else:
                flying.append(r)
        self.rockets = flying
        alive = []
        for s in self.sparks:
            put(frame, s[0] - s[2] * 0.6, s[1] - s[3] * 0.6, s[5])
            put(frame, s[0], s[1], s[5] if s[4] > 1 else WHITE)
            s[0] += s[2]
            s[1] += s[3]
            s[2] *= 0.85
            s[3] = s[3] * 0.85 + 0.18
            s[4] -= 1
            if s[4] > 0:
                alive.append(s)
        self.sparks = alive
        return frame


@register
class Aurora(Effect):
    id = "aurora"
    name = "Aurora"
    icon = "mdi:weather-night"
    description = "Northern lights: soft bands of green, cyan and violet drifting across the sky."
    params = [
        Param("palette", "Colours", "choice", "aurora", options=["aurora", "cool", "warm", "rainbow"]),
        Param("stars", "Stars", "bool", True),
    ]

    def setup(self) -> None:
        self.colors = {
            "aurora": [GREEN, MINT, CYAN, SKY, PURPLE, MAGENTA],
            "cool": [CYAN, SKY, BLUE, INDIGO, PURPLE, MAGENTA],
            "warm": [YELLOW, AMBER, ORANGE, RED, PINK, MAGENTA],
            "rainbow": [RED, YELLOW, GREEN, CYAN, BLUE, PURPLE],
        }[self.p["palette"]]
        self.star_cells = [self.rng.randrange(PIXELS) for _ in range(9)]

    def render(self) -> Frame:
        t = self.t * 0.35
        frame = blank()
        if self.p["stars"]:
            for i in self.star_cells:
                if self.rng.random() < 0.85:
                    frame[i] = WHITE
        for band, (base, amp, k, sp) in enumerate(((7.0, 3.0, 0.42, 1.0), (11.0, 2.4, 0.31, -0.7))):
            for x in range(WIDTH):
                yc = base + amp * math.sin(x * k + t * sp) + 1.2 * math.sin(x * 0.9 - t * 0.6 + band)
                thick = 2.2 + 1.2 * math.sin(x * 0.5 + t * 0.8 + band * 2)
                for y in range(HEIGHT):
                    d = y - yc
                    if -thick <= d <= thick * 1.6:
                        idx = int((d + thick) / (thick * 2.6) * (len(self.colors) - 1) + band)
                        frame[y * WIDTH + x] = self.colors[max(0, min(len(self.colors) - 1, idx))]
        return frame


@register
class Ripple(Effect):
    id = "ripple"
    name = "Ripples"
    icon = "mdi:water-outline"
    description = "Rings spread out like drops falling into water."
    params = [Param("colors", "Colours", "palette", "cool"), Param("drops", "Drops", "int", 2, 1, 4)]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.rings: list[list[float]] = []  # cx, cy, r, color

    def render(self) -> Frame:
        if len(self.rings) < self.p["drops"] * 2 and self.rng.random() < 0.45:
            self.rings.append([self.rng.uniform(3, 16), self.rng.uniform(3, 16), 0.0, self.rng.choice(self.colors)])
        frame = blank()
        alive = []
        for ring in self.rings:
            cx, cy, r, c = ring
            for y in range(HEIGHT):
                for x in range(WIDTH):
                    if abs(math.hypot(x - cx, y - cy) - r) < 0.55:
                        frame[y * WIDTH + x] = c
            ring[2] += 1.3
            if ring[2] < 16:
                alive.append(ring)
        self.rings = alive
        return frame


@register
class Rainbow(Effect):
    id = "rainbow"
    name = "Rainbow"
    icon = "mdi:looks"
    description = "A rainbow that keeps shifting – every LED changes, so it updates about once a second."
    params = [
        Param("shape", "Shape", "choice", "diagonal", options=["diagonal", "horizontal", "vertical", "circle", "spiral"]),
        Param("flow", "Flow speed", "int", 2, 1, 5),
    ]

    def render(self) -> Frame:
        shape = self.p["shape"]
        shift = self.t * 6 * self.p["flow"]
        frame = blank()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                if shape == "horizontal":
                    v = x * 9
                elif shape == "vertical":
                    v = y * 9
                elif shape == "circle":
                    v = math.hypot(x - 9.5, y - 9.5) * 13
                elif shape == "spiral":
                    v = (math.atan2(y - 9.5, x - 9.5) / math.pi + 1) * 90 + math.hypot(x - 9.5, y - 9.5) * 6
                else:
                    v = (x + y) * 4.5
                frame[y * WIDTH + x] = int(v + shift) % 180
        return frame


@register
class Life(Effect):
    id = "life"
    name = "Game of Life"
    icon = "mdi:grid"
    description = "Conway's cellular automaton; colour shows how old each cell is. Restarts when it settles."
    params = [Param("colors", "Colours", "choice", "cool", options=["cool", "warm", "rainbow", "aurora"])]

    def setup(self) -> None:
        self.age_colors = {
            "cool": [WHITE, CYAN, SKY, BLUE, INDIGO, PURPLE],
            "warm": [WHITE, YELLOW, AMBER, ORANGE, RED, PINK],
            "rainbow": [WHITE, YELLOW, GREEN, CYAN, BLUE, MAGENTA],
            "aurora": [WHITE, LIME, GREEN, MINT, CYAN, PURPLE],
        }[self.p["colors"]]
        self._seed()

    def _seed(self) -> None:
        self.age = [1 if self.rng.random() < 0.33 else 0 for _ in range(PIXELS)]
        self.history: list[tuple[int, ...]] = []

    def render(self) -> Frame:
        frame = blank()
        for i, a in enumerate(self.age):
            if a:
                frame[i] = self.age_colors[min(a, len(self.age_colors)) - 1]
        alive = [1 if a else 0 for a in self.age]
        nxt = [0] * PIXELS
        for y in range(HEIGHT):
            for x in range(WIDTH):
                n = 0
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if dx or dy:
                            n += alive[((y + dy) % HEIGHT) * WIDTH + (x + dx) % WIDTH]
                i = y * WIDTH + x
                if alive[i] and n in (2, 3):
                    nxt[i] = self.age[i] + 1
                elif not alive[i] and n == 3:
                    nxt[i] = 1
        key = tuple(1 if a else 0 for a in nxt)
        if sum(key) < 6 or key in self.history:
            self._seed()
        else:
            self.age = nxt
            self.history = (self.history + [key])[-8:]
        return frame


@register
class Bounce(Effect):
    id = "bounce"
    name = "Bouncing balls"
    icon = "mdi:basketball"
    description = "Little balls bounce around and leave a short trail."
    params = [
        Param("colors", "Colours", "palette", "party"),
        Param("balls", "Balls", "int", 4, 1, 8),
        Param("trail", "Trails", "bool", True),
    ]

    def setup(self) -> None:
        colors = palette(self.p["colors"])
        self.balls = []
        for i in range(self.p["balls"]):
            a = self.rng.uniform(0, 2 * math.pi)
            sp = self.rng.uniform(0.9, 1.6)
            self.balls.append([self.rng.uniform(1, 18), self.rng.uniform(1, 18), math.cos(a) * sp, math.sin(a) * sp, colors[i % len(colors)], []])

    def render(self) -> Frame:
        frame = blank()
        for b in self.balls:
            if self.p["trail"]:
                for tx, ty in b[5]:
                    put(frame, tx, ty, b[4])
            # 2x2 ball
            for dx in (0, 1):
                for dy in (0, 1):
                    put(frame, b[0] + dx, b[1] + dy, WHITE if (dx, dy) == (0, 0) else b[4])
            b[5] = (b[5] + [(b[0], b[1])])[-3:]
            b[0] += b[2]
            b[1] += b[3]
            if b[0] < 0 or b[0] > WIDTH - 2:
                b[2] = -b[2]
                b[0] = max(0, min(WIDTH - 2, b[0]))
            if b[1] < 0 or b[1] > HEIGHT - 2:
                b[3] = -b[3]
                b[1] = max(0, min(HEIGHT - 2, b[1]))
        return frame


@register
class Snowfall(Effect):
    id = "snowfall"
    name = "Snowfall"
    icon = "mdi:weather-snowy-heavy"
    description = "Snowflakes drift down and pile up; when the drift gets deep it melts and starts again."
    params = [
        Param("density", "Snow", "int", 3, 1, 5),
        Param("color", "Snow colour", "color", "white"),
        Param("sky", "Sky", "choice", "off", options=["off", "blue", "indigo"]),
    ]

    def setup(self) -> None:
        self.flakes: list[list[float]] = []
        self.ground = [HEIGHT] * WIDTH  # first snow row per column
        self.color = one_color(self.p["color"], WHITE)
        self.sky = {"off": OFF, "blue": BLUE, "indigo": INDIGO}[self.p["sky"]]

    def render(self) -> Frame:
        for _ in range(self.p["density"]):
            if self.rng.random() < 0.6:
                self.flakes.append([self.rng.randrange(WIDTH), 0.0])
        frame = [self.sky] * PIXELS
        for x in range(WIDTH):
            for y in range(self.ground[x], HEIGHT):
                frame[y * WIDTH + x] = self.color
        alive = []
        for f in self.flakes:
            f[0] = min(WIDTH - 1, max(0, f[0] + self.rng.choice((-1, 0, 0, 1))))
            f[1] += 1
            x, y = int(f[0]), int(f[1])
            if y >= self.ground[x] - 1:
                self.ground[x] = max(0, self.ground[x] - 1)
                # Let piles slide so the drift stays smooth.
                for nx in (x - 1, x + 1):
                    if 0 <= nx < WIDTH and self.ground[nx] - self.ground[x] > 2:
                        self.ground[x] += 1
                        self.ground[nx] -= 1
                        break
            else:
                frame[y * WIDTH + x] = self.color
                alive.append(f)
        self.flakes = alive
        if min(self.ground) <= HEIGHT - 9:
            self.ground = [HEIGHT] * WIDTH
        return frame


@register
class Storm(Effect):
    id = "storm"
    name = "Rain storm"
    icon = "mdi:weather-lightning-rainy"
    description = "Slanted rain with the odd lightning bolt."
    params = [Param("rain", "Rain", "int", 3, 1, 5), Param("lightning", "Lightning", "bool", True)]

    def setup(self) -> None:
        self.drops: list[list[int]] = []

    def render(self) -> Frame:
        frame = blank()
        for _ in range(self.p["rain"] + 1):
            self.drops.append([self.rng.randrange(-4, WIDTH), 0])
        alive = []
        for d in self.drops:
            put(frame, d[0], d[1], SKY)
            put(frame, d[0] - 1, d[1] - 1, BLUE)
            d[0] += 1
            d[1] += 2
            if d[1] < HEIGHT + 1:
                alive.append(d)
        self.drops = alive
        if self.p["lightning"] and self.rng.random() < 0.09:
            x = self.rng.randint(4, 15)
            for y in range(0, 15):
                put(frame, x, y, WHITE if y % 4 else YELLOW)
                x += self.rng.choice((-1, 0, 1))
        return frame


@register
class Radar(Effect):
    id = "radar"
    name = "Radar"
    icon = "mdi:radar"
    description = "A sweeping radar beam with blips."
    params = [Param("color", "Colour", "color", "green")]

    def setup(self) -> None:
        self.color = one_color(self.p["color"], GREEN)
        self.blips = [(self.rng.uniform(2, 9), self.rng.uniform(0, 2 * math.pi)) for _ in range(4)]

    def render(self) -> Frame:
        frame = blank()
        cx = cy = 9.5
        a = self.t * 0.45
        for y in range(HEIGHT):
            for x in range(WIDTH):
                r = math.hypot(x - cx, y - cy)
                if 9.0 < r < 10.2:
                    frame[y * WIDTH + x] = self.color
        for k, col in ((0.0, WHITE), (0.18, self.color), (0.36, self.color)):
            ang = a - k
            for s in range(1, 10):
                put(frame, cx + math.cos(ang) * s, cy + math.sin(ang) * s, col)
        for r, ang in self.blips:
            diff = (a - ang) % (2 * math.pi)
            if diff < 1.6:
                put(frame, cx + math.cos(ang) * r, cy + math.sin(ang) * r, RED)
        return frame


HEART = [".#.#.", "#####", "#####", ".###.", "..#.."]


@register
class Hearts(Effect):
    id = "hearts"
    name = "Floating hearts"
    icon = "mdi:heart-multiple"
    description = "Little hearts float up the curtain."
    params = [Param("colors", "Colours", "palette", "warm"), Param("count", "Hearts", "int", 3, 1, 5)]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.hearts: list[list[float]] = []

    def render(self) -> Frame:
        if len(self.hearts) < self.p["count"] and self.rng.random() < 0.4:
            self.hearts.append([self.rng.randint(0, WIDTH - 5), HEIGHT, self.rng.choice(self.colors), self.rng.uniform(0, 6)])
        frame = blank()
        alive = []
        for h in self.hearts:
            x0 = h[0] + round(math.sin(h[3] + self.t * 0.6))
            for dy, row in enumerate(HEART):
                for dx, ch in enumerate(row):
                    if ch == "#":
                        put(frame, x0 + dx, h[1] + dy, h[2])
            h[1] -= 1
            if h[1] > -5:
                alive.append(h)
        self.hearts = alive
        return frame


@register
class Warp(Effect):
    id = "warp"
    name = "Warp stars"
    icon = "mdi:star-shooting"
    description = "Flying through space – stars stream out from the centre."
    params = [Param("colors", "Colours", "palette", "ice"), Param("stars", "Stars", "int", 3, 1, 5)]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.stars: list[list[float]] = []

    def render(self) -> Frame:
        while len(self.stars) < 6 + self.p["stars"] * 4:
            a = self.rng.uniform(0, 2 * math.pi)
            self.stars.append([a, self.rng.uniform(0.5, 3.0), self.rng.choice(self.colors)])
        frame = blank()
        alive = []
        for s in self.stars:
            x = 9.5 + math.cos(s[0]) * s[1]
            y = 9.5 + math.sin(s[0]) * s[1]
            put(frame, x, y, s[2])
            if s[1] > 4:
                put(frame, 9.5 + math.cos(s[0]) * (s[1] - 1.2), 9.5 + math.sin(s[0]) * (s[1] - 1.2), s[2])
            s[1] *= 1.35
            if s[1] < 15:
                alive.append(s)
        self.stars = alive
        return frame


@register
class Lava(Effect):
    id = "lava"
    name = "Lava lamp"
    icon = "mdi:lava-lamp"
    description = "Blobs of colour slowly merge and split."
    params = [Param("palette", "Colours", "choice", "warm", options=["warm", "cool", "party", "aurora"]), Param("blobs", "Blobs", "int", 4, 2, 6)]

    def setup(self) -> None:
        self.colors = {
            "warm": [RED, ORANGE, YELLOW],
            "cool": [BLUE, CYAN, WHITE],
            "party": [PURPLE, MAGENTA, PINK],
            "aurora": [GREEN, MINT, CYAN],
        }[self.p["palette"]]
        self.blobs = [
            [self.rng.uniform(3, 16), self.rng.uniform(3, 16), self.rng.uniform(-0.5, 0.5), self.rng.uniform(-0.6, 0.6), self.rng.uniform(2.2, 3.4)]
            for _ in range(self.p["blobs"])
        ]

    def render(self) -> Frame:
        frame = blank()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                v = sum(b[4] ** 2 / ((x - b[0]) ** 2 + (y - b[1]) ** 2 + 0.5) for b in self.blobs)
                if v > 2.6:
                    frame[y * WIDTH + x] = self.colors[2]
                elif v > 1.5:
                    frame[y * WIDTH + x] = self.colors[1]
                elif v > 0.95:
                    frame[y * WIDTH + x] = self.colors[0]
        for b in self.blobs:
            b[0] += b[2]
            b[1] += b[3]
            if not 1 < b[0] < 18:
                b[2] = -b[2]
            if not 1 < b[1] < 18:
                b[3] = -b[3]
        return frame


@register
class Equalizer(Effect):
    id = "equalizer"
    name = "Equalizer"
    icon = "mdi:equalizer"
    description = "Dancing music bars, green to red."
    params = [Param("style", "Colours", "choice", "classic", options=["classic", "rainbow", "ice"])]

    def setup(self) -> None:
        self.levels = [self.rng.randint(3, 12) for _ in range(10)]

    def render(self) -> Frame:
        frame = blank()
        style = self.p["style"]
        for i in range(10):
            target = int(self.rng.triangular(1, HEIGHT, 7))
            self.levels[i] = max(1, min(HEIGHT, self.levels[i] + max(-4, min(4, target - self.levels[i]))))
            for k in range(self.levels[i]):
                y = HEIGHT - 1 - k
                if style == "rainbow":
                    c = (i * 18) % 180
                elif style == "ice":
                    c = WHITE if k >= self.levels[i] - 1 else (CYAN if k > 9 else BLUE)
                else:
                    c = GREEN if k < 10 else (YELLOW if k < 15 else RED)
                for dx in (0, 1):
                    put(frame, i * 2 + dx, y, c)
        return frame


# ======================================================================= wow pack
def _line(frame: Frame, x0: float, y0: float, x1: float, y1: float, color: int) -> None:
    n = int(max(abs(x1 - x0), abs(y1 - y0), 1) * 1.2) + 1
    for k in range(n + 1):
        put(frame, x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, color)


def _flag_pixel(name: str, x: int, y: int) -> int:
    """One pixel of a 20x20 flag (colours the curtain can show; black = off)."""
    if name == "eu":
        return BLUE
    if name == "poland":
        return WHITE if y < 10 else RED
    if name == "ukraine":
        return SKY if y < 10 else YELLOW
    if name == "germany":
        return OFF if y < 7 else RED if y < 14 else AMBER
    if name == "france":
        return BLUE if x < 7 else WHITE if x < 13 else RED
    if name == "italy":
        return GREEN if x < 7 else WHITE if x < 13 else RED
    if name == "sweden":
        return YELLOW if 6 <= x <= 8 or 8 <= y <= 11 else BLUE
    if name == "norway":
        if 6 <= x <= 7 or 9 <= y <= 10:
            return BLUE
        if 5 <= x <= 8 or 8 <= y <= 11:
            return WHITE
        return RED
    if name == "uk":
        if 8 <= x <= 11 or 8 <= y <= 11:
            return RED if (9 <= x <= 10 or 9 <= y <= 10) else WHITE
        if abs(x - y) <= 1 or abs(x + y - 19) <= 1:
            return RED if (x == y or x + y == 19) else WHITE
        return BLUE
    if name == "usa":
        if x < 9 and y < 9:
            return WHITE if (x % 2 == 1 and y % 2 == 1) else BLUE
        return RED if (y // 2) % 2 == 0 else WHITE
    if name == "rainbow":
        return [RED, ORANGE, YELLOW, GREEN, BLUE, PURPLE][min(5, y * 6 // HEIGHT)]
    return WHITE


FLAGS = ["eu", "poland", "ukraine", "germany", "france", "italy", "sweden", "norway", "uk", "usa", "rainbow"]


@register
class Flag(Effect):
    id = "flag"
    name = "Waving flag"
    icon = "mdi:flag-variant"
    description = "A flag rippling in the wind. The EU flag's ring of stars slowly turns."
    params = [
        Param("flag", "Flag", "choice", "eu", options=FLAGS),
        Param("wave", "Wind", "int", 2, 0, 3),
    ]

    def setup(self) -> None:
        name = self.p["flag"]
        self.base = [_flag_pixel(name, x, y) for y in range(HEIGHT) for x in range(WIDTH)]

    def render(self) -> Frame:
        base = list(self.base)
        if self.p["flag"] == "eu":
            a0 = self.t * 0.12
            for k in range(12):
                a = a0 + k * math.pi / 6
                put(base, 9.5 + math.cos(a) * 6.3, 9.5 + math.sin(a) * 6.3, YELLOW)
        amp = self.p["wave"]
        if not amp:
            return base
        frame = blank()
        for x in range(WIDTH):
            # Waves travel left to right; the pole side (x=0) barely moves.
            off = round(amp * (0.35 + 0.65 * x / (WIDTH - 1)) * math.sin(x * 0.42 - self.t * 0.9))
            for y in range(HEIGHT):
                sy = y - off
                if 0 <= sy < HEIGHT:
                    frame[y * WIDTH + x] = base[sy * WIDTH + x]
        return frame


@register
class Cube(Effect):
    id = "cube"
    name = "Spinning cube"
    icon = "mdi:cube-outline"
    description = "A glowing 3D wireframe cube tumbling in space."
    params = [Param("color", "Colours", "palette", "cool"), Param("size", "Size", "int", 2, 1, 3)]

    def setup(self) -> None:
        self.colors = palette(self.p["color"])
        self.pts = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        self.edges = [(i, j) for i in range(8) for j in range(i + 1, 8) if sum(a != b for a, b in zip(self.pts[i], self.pts[j])) == 1]

    def render(self) -> Frame:
        frame = blank()
        ax, ay = self.t * 0.13, self.t * 0.2
        s = 3.6 + self.p["size"] * 1.2
        proj = []
        for x, y, z in self.pts:
            y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
            x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
            f = 4.2 / (4.2 + z)
            proj.append((9.5 + x * s * f, 9.5 + y * s * f, z))
        # Far edges first so near ones are drawn on top.
        order = sorted(range(len(self.edges)), key=lambda n: -(proj[self.edges[n][0]][2] + proj[self.edges[n][1]][2]))
        for n in order:
            i, j = self.edges[n]
            c = self.colors[(n // 4 + self.t // 12) % len(self.colors)]
            _line(frame, proj[i][0], proj[i][1], proj[j][0], proj[j][1], c)
        return frame


@register
class Kaleidoscope(Effect):
    id = "kaleidoscope"
    name = "Kaleidoscope"
    icon = "mdi:flare"
    description = "Mirror-symmetric patterns that keep folding into new shapes."
    params = [Param("colors", "Colours", "palette", "party"), Param("pieces", "Pieces", "int", 5, 3, 8)]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.bits = [
            [self.rng.uniform(0, 9.5), self.rng.uniform(0, 9.5), self.rng.uniform(-0.6, 0.6), self.rng.uniform(-0.6, 0.6), self.rng.choice(self.colors)]
            for _ in range(self.p["pieces"])
        ]

    def render(self) -> Frame:
        frame = blank()
        for b in self.bits:
            b[0] += b[2]
            b[1] += b[3]
            for i, lim in ((0, 9.5), (1, 9.5)):
                if not 0 <= b[i] <= lim:
                    b[i + 2] = -b[i + 2]
                    b[i] = max(0.0, min(lim, b[i]))
            if self.rng.random() < 0.03:
                b[4] = self.rng.choice(self.colors)
            for dx, dy in ((0, 0), (1, 0), (0, 1)):
                x, y = int(b[0]) + dx, int(b[1]) + dy
                if x > 9 or y > 9:
                    continue
                for px, py in ((x, y), (y, x)):
                    for mx, my in ((px, py), (19 - px, py), (px, 19 - py), (19 - px, 19 - py)):
                        frame[my * WIDTH + mx] = b[4]
        return frame


@register
class Meteors(Effect):
    id = "meteors"
    name = "Meteor shower"
    icon = "mdi:meteor"
    description = "Shooting stars streak diagonally across a starry sky."
    params = [Param("color", "Colours", "palette", "ice"), Param("count", "Meteors", "int", 3, 1, 6), Param("stars", "Stars", "bool", True)]

    def setup(self) -> None:
        self.colors = palette(self.p["color"])
        self.stars = [self.rng.randrange(PIXELS) for _ in range(14)] if self.p["stars"] else []
        self.m: list[list[float]] = []

    def render(self) -> Frame:
        frame = blank()
        for i in self.stars:
            if self.rng.random() > 0.08:
                frame[i] = WHITE if i % 3 else SKY
        if len(self.m) < self.p["count"] and self.rng.random() < 0.35:
            self.m.append([self.rng.uniform(-6, 18), -1.0, self.rng.uniform(1.2, 2.0), self.rng.choice(self.colors)])
        alive = []
        for m in self.m:
            for k in range(5):
                put(frame, m[0] - k * 0.8, m[1] - k * 0.8, WHITE if k == 0 else m[3])
            m[0] += m[2]
            m[1] += m[2]
            if m[1] - 4 < HEIGHT and m[0] - 4 < WIDTH:
                alive.append(m)
        self.m = alive
        return frame


@register
class Helix(Effect):
    id = "helix"
    name = "DNA helix"
    icon = "mdi:dna"
    description = "A double helix twisting upward, with rungs between the strands."
    params = [Param("colors", "Colours", "choice", "classic", options=["classic", "rainbow", "ice"])]

    def render(self) -> Frame:
        frame = blank()
        style = self.p["colors"]
        a_col, b_col = {"classic": (CYAN, MAGENTA), "ice": (WHITE, SKY)}.get(style, (RED, BLUE))
        for y in range(HEIGHT):
            ph = y * 0.5 + self.t * 0.25
            xa = 9.5 + 6.5 * math.sin(ph)
            xb = 9.5 - 6.5 * math.sin(ph)
            front_a = math.cos(ph) > 0
            if (y + self.t) % 4 == 0 and abs(xa - xb) > 2:
                rung = PALETTES["rainbow"][(y + self.t) % 10] if style == "rainbow" else INDIGO if style != "ice" else BLUE
                lo, hi = sorted((xa, xb))
                for x in range(int(round(lo)) + 1, int(round(hi))):
                    frame[y * WIDTH + x] = rung
            ca = PALETTES["rainbow"][y % 10] if style == "rainbow" else a_col
            cb = PALETTES["rainbow"][(y + 5) % 10] if style == "rainbow" else b_col
            # Draw the back strand first.
            for x, c in ((xb, cb), (xa, ca)) if front_a else ((xa, ca), (xb, cb)):
                put(frame, x, y, c)
        return frame


@register
class Galaxy(Effect):
    id = "galaxy"
    name = "Spiral galaxy"
    icon = "mdi:creation"
    description = "A two-armed galaxy slowly turning around its bright core."
    params = [Param("colors", "Colours", "palette", "cool")]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.stars = []
        for arm in (0, math.pi):
            for k in range(40):
                r = 1.6 + k * 0.21
                self.stars.append((r, arm + r * 0.62 + self.rng.gauss(0, 0.1), self.colors[k * len(self.colors) // 40]))
        for _ in range(8):
            self.stars.append((self.rng.uniform(5, 11), self.rng.uniform(0, 2 * math.pi), WHITE))

    def render(self) -> Frame:
        frame = blank()
        rot = self.t * 0.09
        for r, a, c in self.stars:
            ang = a + rot
            put(frame, 9.5 + math.cos(ang) * r, 9.5 + math.sin(ang) * r * 0.85, c)
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            frame[(9 + dy) * WIDTH + 9 + dx] = WHITE
        for x, y in ((8, 9), (11, 10), (9, 8), (10, 11)):
            frame[y * WIDTH + x] = YELLOW
        return frame


@register
class Ocean(Effect):
    id = "ocean"
    name = "Ocean waves"
    icon = "mdi:waves"
    description = "Rolling sea with white crests under a sky – or a sunset."
    params = [Param("sky", "Sky", "choice", "sunset", options=["sunset", "night", "off"]), Param("waves", "Waves", "int", 2, 1, 3)]

    def render(self) -> Frame:
        frame = blank()
        sky = self.p["sky"]
        amp = 0.6 + self.p["waves"] * 0.55
        sun_y = 6
        for x in range(WIDTH):
            h = 11 + amp * math.sin(x * 0.5 - self.t * 0.6) + 0.6 * math.sin(x * 1.3 + self.t * 0.9)
            top = int(round(h))
            for y in range(HEIGHT):
                i = y * WIDTH + x
                if y < top:
                    if sky == "sunset":
                        if math.hypot(x - 13, y - sun_y) < 3.2:
                            frame[i] = YELLOW if math.hypot(x - 13, y - sun_y) < 2 else ORANGE
                        elif y >= top - 2:
                            frame[i] = OFF
                        else:
                            frame[i] = [PURPLE, MAGENTA, PINK, RED, ORANGE, AMBER, AMBER, AMBER, AMBER, AMBER, AMBER, AMBER][min(11, y)] if y < 9 else OFF
                    elif sky == "night" and (x * 7 + y * 13) % 23 == 0:
                        frame[i] = WHITE
                elif y == top:
                    frame[i] = WHITE
                elif y == top + 1:
                    frame[i] = CYAN
                else:
                    frame[i] = BLUE if (y + x + self.t // 3) % 7 else SKY
        return frame


@register
class Orbits(Effect):
    id = "orbits"
    name = "Solar system"
    icon = "mdi:orbit"
    description = "Planets circling the sun on their own orbits."
    params = [Param("rings", "Show orbits", "bool", False)]

    PLANETS = ((3.2, 0.30, CYAN, 0), (5.4, 0.19, RED, 1), (7.4, 0.12, GREEN, 0), (9.4, 0.08, AMBER, 1))

    def render(self) -> Frame:
        frame = blank()
        if self.p["rings"]:
            for y in range(HEIGHT):
                for x in range(WIDTH):
                    r = math.hypot(x - 9.5, y - 9.5)
                    if any(abs(r - p[0]) < 0.35 for p in self.PLANETS) and (x + y) % 2 == 0:
                        frame[y * WIDTH + x] = INDIGO
        for y in range(8, 12):
            for x in range(8, 12):
                if math.hypot(x - 9.5, y - 9.5) < 2:
                    frame[y * WIDTH + x] = YELLOW if math.hypot(x - 9.5, y - 9.5) < 1 else ORANGE
        for r, speed, c, big in self.PLANETS:
            a = self.t * speed + r
            px, py = 9.5 + math.cos(a) * r, 9.5 + math.sin(a) * r
            put(frame, px, py, c)
            if big:
                put(frame, px + 1, py, c)
                put(frame, px, py + 1, c)
                put(frame, px + 1, py + 1, c)
        return frame


@register
class Heartbeat(Effect):
    id = "heartbeat"
    name = "Heartbeat monitor"
    icon = "mdi:heart-pulse"
    description = "A hospital-monitor line drawing heartbeats across the curtain."
    params = [Param("color", "Colour", "color", "lime"), Param("heart", "Beating heart", "bool", True)]

    BEAT = [0, 0, 0, 0, 1, 0, -1, 7, -5, 0, 0, 1, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0]

    def setup(self) -> None:
        self.color = one_color(self.p["color"], LIME)
        self.trace = [None] * WIDTH

    def render(self) -> Frame:
        frame = blank()
        head = self.t % WIDTH
        self.trace[head] = self.BEAT[self.t % len(self.BEAT)]
        base = 13
        prev = None
        for x in range(WIDTH):
            v = self.trace[x]
            if v is None or x in ((head + 1) % WIDTH, (head + 2) % WIDTH):
                prev = None
                continue
            y = base - v
            c = WHITE if x == head else self.color
            if prev is not None and abs(prev - y) > 1:
                for yy in range(min(prev, y), max(prev, y) + 1):
                    put(frame, x, yy, c)
            put(frame, x, y, c)
            prev = y
        if self.p["heart"]:
            big = self.t % len(self.BEAT) in (7, 8, 9)
            rows = BIG_HEART_SMALL if big else HEART
            ox = 1 if big else 2
            for dy, row in enumerate(rows):
                for dx, ch in enumerate(row):
                    if ch == "#":
                        put(frame, ox + dx, 1 + dy, RED)
        return frame


BIG_HEART_SMALL = [".##.##.", "#######", "#######", ".#####.", "..###..", "...#..."]


@register
class Aquarium(Effect):
    id = "aquarium"
    name = "Aquarium"
    icon = "mdi:fish"
    description = "Little fish swim past swaying seaweed while bubbles rise."
    params = [Param("fish", "Fish", "int", 3, 1, 5), Param("water", "Water", "choice", "off", options=["off", "blue", "indigo"])]

    FISH = [".###.#", "######", ".###.#"]

    def setup(self) -> None:
        self.fish = [self._new_fish(start=True) for _ in range(self.p["fish"])]
        self.bubbles: list[list[float]] = []

    def _new_fish(self, start: bool = False) -> list:
        right = self.rng.random() < 0.5
        x = self.rng.uniform(-4, 18) if start else (-6 if right else WIDTH)
        return [x, self.rng.randint(1, 13), 1 if right else -1, self.rng.choice([ORANGE, YELLOW, RED, PINK, CYAN, LIME]), self.rng.uniform(0.5, 1.0)]

    def render(self) -> Frame:
        water = {"blue": BLUE, "indigo": INDIGO}.get(self.p["water"], OFF)
        frame = [water] * PIXELS
        for x in range(WIDTH):
            frame[19 * WIDTH + x] = AMBER
        for sx, h in ((2, 6), (6, 4), (14, 7), (17, 5)):
            for k in range(h):
                put(frame, sx + round(math.sin(self.t * 0.4 + k * 0.6 + sx) * 0.6 * (k / h)), 18 - k, GREEN)
        if self.rng.random() < 0.25:
            self.bubbles.append([self.rng.choice([3, 9, 15]), 18.0])
        alive = []
        for b in self.bubbles:
            put(frame, b[0] + round(math.sin(b[1])), b[1], WHITE if water == OFF else CYAN)
            b[1] -= 1
            if b[1] >= 0:
                alive.append(b)
        self.bubbles = alive
        for i, f in enumerate(self.fish):
            f[0] += f[2] * f[4]
            x0 = round(f[0])
            for dy, row in enumerate(self.FISH):
                for dx, ch in enumerate(row if f[2] < 0 else row[::-1]):
                    if ch == "#":
                        put(frame, x0 + dx, f[1] + dy, f[3])
            eye = x0 + (1 if f[2] < 0 else 4)
            put(frame, eye, f[1] + 1, WHITE)
            if (f[2] > 0 and f[0] > WIDTH + 1) or (f[2] < 0 and f[0] < -7):
                self.fish[i] = self._new_fish()
        return frame


# ================================================================ games & cosy pack
def _sprite(frame: Frame, rows: list[str], x0: float, y0: float, colors: dict[str, int]) -> None:
    """Draw a small picture: one character per pixel, '.' is transparent."""
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            if ch != ".":
                put(frame, x0 + dx, y0 + dy, colors.get(ch, WHITE))


CHOMPER = {
    "open": [".###.", "###..", "##...", "###..", ".###."],
    "half": [".###.", "####.", "###..", "####.", ".###."],
    "shut": [".###.", "#####", "#####", "#####", ".###."],
}
BUG = [".#.#.", "..#..", ".W#W.", "#####", "#.#.#"]


@register
class Chase(Effect):
    id = "chase"
    name = "Chomper chase"
    icon = "mdi:emoticon-excited-outline"
    description = "A hungry chomper eats its way through three rows of dots, with little bugs on its tail."
    params = [
        Param("color", "Chomper", "color", "yellow"),
        Param("chasers", "Bugs", "int", 2, 0, 3),
        Param("dots", "Dots", "color", "white"),
    ]
    LANES = (3, 10, 16)
    BUG_COLORS = (RED, CYAN, PINK)

    def setup(self) -> None:
        self.color = one_color(self.p["color"], YELLOW)
        self.dot = one_color(self.p["dots"], WHITE)
        self.lap = WIDTH + 6
        self.s = 0
        self._refill()

    def _refill(self) -> None:
        self.dots = {(x, y) for y in self.LANES for x in range(1, WIDTH, 3)}

    def _pos(self, s: int) -> tuple[int, int, int]:
        lane = (s // self.lap) % len(self.LANES)
        u = s % self.lap
        right = lane % 2 == 0
        return (u - 5 if right else WIDTH - u), self.LANES[lane] - 2, 1 if right else -1

    def render(self) -> Frame:
        if self.s % (self.lap * len(self.LANES)) == 0:
            self._refill()
        x, y, d = self._pos(self.s)
        for dx in range(5):
            self.dots.discard((x + dx, y + 2))
        frame = blank()
        for dx, dy in self.dots:
            frame[dy * WIDTH + dx] = self.dot
        for k in range(self.p["chasers"]):
            s = self.s - 8 * (k + 1)
            if s >= 0:
                bx, by, _ = self._pos(s)
                _sprite(frame, BUG, bx, by, {"#": self.BUG_COLORS[k], "W": WHITE})
        mouth = ("open", "half", "shut", "half")[self.t % 4]
        rows = CHOMPER[mouth] if d > 0 else [r[::-1] for r in CHOMPER[mouth]]
        _sprite(frame, rows, x, y, {"#": self.color})
        self.s += 1
        return frame


TETROMINOES = {
    "I": ([(0, 0), (1, 0), (2, 0), (3, 0)], CYAN),
    "O": ([(0, 0), (1, 0), (0, 1), (1, 1)], YELLOW),
    "T": ([(0, 0), (1, 0), (2, 0), (1, 1)], PURPLE),
    "S": ([(1, 0), (2, 0), (0, 1), (1, 1)], GREEN),
    "Z": ([(0, 0), (1, 0), (1, 1), (2, 1)], RED),
    "J": ([(0, 0), (0, 1), (1, 1), (2, 1)], BLUE),
    "L": ([(2, 0), (0, 1), (1, 1), (2, 1)], ORANGE),
}


def _rotations(cells: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    out: list[list[tuple[int, int]]] = []
    cur = cells
    for _ in range(4):
        mx, my = min(c[0] for c in cur), min(c[1] for c in cur)
        norm = sorted((x - mx, y - my) for x, y in cur)
        if norm not in out:
            out.append(norm)
        cur = [(y, -x) for x, y in cur]
    return out


@register
class Blocks(Effect):
    id = "blocks"
    name = "Falling blocks"
    icon = "mdi:view-grid-plus"
    description = "Blocks fall, slide into place and full rows flash away – the curtain plays by itself."
    params = [
        Param("colors", "Colours", "choice", "classic", options=["classic", "rainbow", "ice", "fire"]),
        Param("cell", "Block size", "int", 2, 1, 2),
    ]

    def setup(self) -> None:
        self.cell = self.p["cell"]
        self.cols, self.rows = WIDTH // self.cell, HEIGHT // self.cell
        self.board: list[list[int | None]] = [[None] * self.cols for _ in range(self.rows)]
        scheme = self.p["colors"]
        pals = {"rainbow": PALETTES["rainbow"], "ice": [WHITE, CYAN, SKY, BLUE], "fire": [RED, ORANGE, AMBER, YELLOW]}
        self.piece_colors = {
            k: (c if scheme == "classic" else pals[scheme][i % len(pals[scheme])]) for i, (k, (_, c)) in enumerate(TETROMINOES.items())
        }
        self.flash: list[int] = []
        self.flash_t = 0
        self._spawn()

    def _fits(self, cells: list[tuple[int, int]], px: int, py: int) -> bool:
        for x, y in cells:
            cx, cy = px + x, py + y
            if not 0 <= cx < self.cols or cy >= self.rows:
                return False
            if cy >= 0 and self.board[cy][cx] is not None:
                return False
        return True

    def _score(self, cells: list[tuple[int, int]], px: int, py: int) -> float:
        b = [row[:] for row in self.board]
        for x, y in cells:
            if py + y < 0:
                return -1e9
            b[py + y][px + x] = 1
        lines = sum(all(c is not None for c in row) for row in b)
        b = [[None] * self.cols for _ in range(lines)] + [row for row in b if not all(c is not None for c in row)]
        heights, holes = [], 0
        for x in range(self.cols):
            h, seen = 0, False
            for y in range(self.rows):
                if b[y][x] is not None:
                    if not seen:
                        h, seen = self.rows - y, True
                elif seen:
                    holes += 1
            heights.append(h)
        bump = sum(abs(heights[i] - heights[i + 1]) for i in range(self.cols - 1))
        return lines * 0.76 - sum(heights) * 0.51 - holes * 3.6 - bump * 0.18 + self.rng.random() * 0.05

    def _spawn(self) -> None:
        kind = self.rng.choice(list(TETROMINOES))
        best = None
        for rot in _rotations(TETROMINOES[kind][0]):
            w = max(c[0] for c in rot) + 1
            for px in range(self.cols - w + 1):
                py = -2
                if not self._fits(rot, px, py):
                    continue
                while self._fits(rot, px, py + 1):
                    py += 1
                score = self._score(rot, px, py)
                if best is None or score > best[0]:
                    best = (score, rot, px)
        self.color = self.piece_colors[kind]
        if best is None or best[0] < -1e8:
            # The stack reached the top: clear it and start over.
            self.board = [[None] * self.cols for _ in range(self.rows)]
            best = (0, _rotations(TETROMINOES[kind][0])[0], self.cols // 2 - 1)
        _, self.cells, self.target = best
        w = max(c[0] for c in self.cells) + 1
        self.px = max(0, min(self.cols - w, self.cols // 2 - w // 2))
        self.py = -max(c[1] for c in self.cells) - 1

    def render(self) -> Frame:
        if self.flash:
            self.flash_t += 1
            if self.flash_t > 2:
                keep = [row for y, row in enumerate(self.board) if y not in self.flash]
                self.board = [[None] * self.cols for _ in range(len(self.flash))] + keep
                self.flash = []
                self._spawn()
        else:
            if self.px != self.target:
                step = 1 if self.target > self.px else -1
                if self._fits(self.cells, self.px + step, self.py):
                    self.px += step
            if self._fits(self.cells, self.px, self.py + 1):
                self.py += 1
            else:
                for x, y in self.cells:
                    if self.py + y >= 0:
                        self.board[self.py + y][self.px + x] = self.color
                full = [y for y, row in enumerate(self.board) if all(c is not None for c in row)]
                if full:
                    self.flash, self.flash_t = full, 0
                else:
                    self._spawn()
        frame = blank()
        c = self.cell

        def cell(cx: int, cy: int, col: int) -> None:
            for dy in range(c):
                for dx in range(c):
                    put(frame, cx * c + dx, cy * c + dy, col)

        for y, row in enumerate(self.board):
            for x, col in enumerate(row):
                if col is not None:
                    cell(x, y, WHITE if y in self.flash and self.flash_t % 2 == 0 else col)
        if not self.flash:
            for x, y in self.cells:
                if self.py + y >= 0:
                    cell(self.px + x, self.py + y, self.color)
        return frame


@register
class Snake(Effect):
    id = "snake"
    name = "Snake"
    icon = "mdi:snake"
    description = "A snake hunts apples and grows longer – it steers itself and starts over when stuck."
    params = [
        Param("colors", "Snake", "palette", "green"),
        Param("apple", "Apple", "color", "red"),
        Param("cell", "Cell size", "int", 2, 1, 2),
    ]

    def setup(self) -> None:
        self.cols, self.rows = WIDTH // self.p["cell"], HEIGHT // self.p["cell"]
        self.colors = palette(self.p["colors"])
        self.apple_c = one_color(self.p["apple"], RED)
        self._reset()

    def _reset(self) -> None:
        cy = self.rows // 2
        self.body = [(2, cy), (1, cy), (0, cy)]
        self.dead = 0
        self._apple()

    def _apple(self) -> None:
        free = [(x, y) for y in range(self.rows) for x in range(self.cols) if (x, y) not in self.body]
        self.apple = self.rng.choice(free) if free else None

    def _near(self, c: tuple[int, int]) -> list[tuple[int, int]]:
        x, y = c
        return [
            (x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)) if 0 <= x + dx < self.cols and 0 <= y + dy < self.rows
        ]

    def _area(self, start: tuple[int, int], blocked: set) -> int:
        seen, todo = {start}, [start]
        while todo:
            for n in self._near(todo.pop()):
                if n not in seen and n not in blocked:
                    seen.add(n)
                    todo.append(n)
        return len(seen)

    def _first_step(self, goal: tuple[int, int], blocked: set) -> tuple[int, int] | None:
        head = self.body[0]
        prev: dict = {head: None}
        todo = [head]
        while todo:
            nxt = []
            for c in todo:
                for n in self._near(c):
                    if n in prev or n in blocked:
                        continue
                    prev[n] = c
                    if n == goal:
                        while prev[n] != head:
                            n = prev[n]
                        return n
                    nxt.append(n)
            todo = nxt
        return None

    def _step(self) -> bool:
        blocked = set(self.body[:-1])
        move = self._first_step(self.apple, blocked) if self.apple else None
        # Only take the short way if there is still room to move afterwards.
        if move is not None and self._area(move, blocked) < len(self.body) + 2:
            move = None
        if move is None:
            options = [n for n in self._near(self.body[0]) if n not in blocked]
            if not options:
                return False
            move = max(options, key=lambda n: self._area(n, blocked | {self.body[0]}))
        self.body.insert(0, move)
        if move == self.apple:
            self._apple()
        else:
            self.body.pop()
        return True

    def render(self) -> Frame:
        if self.dead:
            self.dead += 1
            if self.dead > 4:
                self._reset()
        elif not self._step() or self.apple is None:
            self.dead = 1
        frame = blank()
        c = self.p["cell"]

        def cell(cx: int, cy: int, col: int) -> None:
            for dy in range(c):
                for dx in range(c):
                    put(frame, cx * c + dx, cy * c + dy, col)

        if self.apple:
            cell(*self.apple, self.apple_c)
        for i, (x, y) in enumerate(self.body):
            if self.dead:
                col = RED if self.dead % 2 else WHITE
            elif i == 0:
                col = WHITE
            else:
                col = self.colors[(i // 2) % len(self.colors)]
            cell(x, y, col)
        return frame


SMALL_HEART = ["#.#", "###", ".#."]
MID_HEART = [".#.#.", "#####", ".###.", "..#.."]


@register
class HeartRain(Effect):
    id = "heart_rain"
    name = "Raining hearts"
    icon = "mdi:heart-flash"
    description = "Hearts big and small drift down the curtain."
    params = [Param("colors", "Colours", "palette", "love"), Param("count", "Hearts", "int", 5, 2, 9)]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.hearts: list[list] = []

    def render(self) -> Frame:
        if len(self.hearts) < self.p["count"] and self.rng.random() < 0.5:
            big = self.rng.random() < 0.4
            shape = MID_HEART if big else SMALL_HEART
            speed = 1.0 if big else self.rng.choice((0.5, 1.0))
            self.hearts.append([self.rng.randint(0, WIDTH - len(shape[0])), -len(shape), speed, self.rng.choice(self.colors), shape])
        frame = blank()
        alive = []
        for h in sorted(self.hearts, key=lambda h: len(h[4])):
            _sprite(frame, h[4], h[0], int(h[1]), {"#": h[3]})
            h[1] += h[2]
            if h[1] < HEIGHT:
                alive.append(h)
        self.hearts = alive
        return frame


# Sky rows 0..15 (top to bottom) from night to full day.
SKY_KEYS = [
    [OFF] * 16,
    [OFF] * 8 + [INDIGO, INDIGO, PURPLE, PURPLE, MAGENTA, MAGENTA, RED, RED],
    [OFF] * 3 + [INDIGO, INDIGO, PURPLE, PURPLE, MAGENTA, MAGENTA, PINK, RED, RED, ORANGE, ORANGE, AMBER, AMBER],
    [BLUE] * 3 + [SKY] * 4 + [CYAN] * 3 + [YELLOW, YELLOW, AMBER, AMBER, ORANGE, ORANGE],
    [BLUE] * 7 + [SKY] * 9,
]
CRESCENT = [".##.", "##..", "#...", "##..", ".##."]


@register
class Sunrise(Effect):
    id = "sunrise"
    name = "Sunrise"
    icon = "mdi:weather-sunset-up"
    description = "Night fades into dawn and the sun climbs over the hills – or sets again."
    params = [
        Param("mode", "Show", "choice", "sunrise", options=["sunrise", "sunset", "day_cycle"]),
        Param("pace", "Pace", "int", 2, 1, 5),
    ]

    def setup(self) -> None:
        self.stars = [(self.rng.randrange(WIDTH), self.rng.randrange(11)) for _ in range(12)]
        self.hills = [16 + round(1.2 * math.sin(x * 0.45) + 0.8 * math.sin(x * 0.21 + 1)) for x in range(WIDTH)]

    def _elevation(self) -> float:
        n = 70 / self.p["pace"]  # frames for one rise
        mode = self.p["mode"]
        if mode == "day_cycle":
            return max(-1.0, min(1.0, math.sin(self.t / (2 * n) * math.pi - math.pi / 2) * 1.15))
        hold = 18 / self.p["pace"] + 8
        k = self.t % int(n + hold)
        v = min(1.0, k / n)
        if mode == "sunset":
            v = 1.0 - v
        return -1.0 + v * 2.0

    def render(self) -> Frame:
        e = self._elevation()
        # Each sky row turns from one keyframe to the next, the rows near the horizon first.
        pos = (e + 1.0) / 2.0 * (len(SKY_KEYS) - 1)
        frame = blank()
        for y in range(16):
            k = max(0, min(len(SKY_KEYS) - 1, int(round(pos + (y - 8) * 0.04))))
            frame[y * WIDTH: y * WIDTH + WIDTH] = [SKY_KEYS[k][y]] * WIDTH
        for x, y in self.stars:
            if frame[y * WIDTH + x] == OFF and (x * 7 + y + self.t // 3) % 11:
                frame[y * WIDTH + x] = WHITE
        if e < -0.55:
            _sprite(frame, CRESCENT, 3, 2, {"#": WHITE})
        sy = 15.5 - e * 11
        r = 2.4
        for y in range(HEIGHT):
            for x in range(WIDTH):
                d = math.hypot(x - 13, y - sy)
                if d < r:
                    frame[y * WIDTH + x] = YELLOW if (e > 0.25 or d < r - 1) else ORANGE
        for x in range(WIDTH):
            for y in range(self.hills[x], HEIGHT):
                if e > -0.2:
                    c = GREEN
                else:
                    c = (INDIGO if e > -0.6 else OFF) if y == self.hills[x] else OFF
                frame[y * WIDTH + x] = c
        return frame


@register
class Candles(Effect):
    id = "candles"
    name = "Candlelight"
    icon = "mdi:candle"
    description = "Candles with softly flickering, swaying flames."
    params = [
        Param("count", "Candles", "int", 1, 1, 3),
        Param("wax", "Wax", "color", "white"),
        Param("flicker", "Flicker", "int", 2, 1, 3),
    ]

    def setup(self) -> None:
        layouts = {1: [(8, 12)], 2: [(4, 11), (12, 13)], 3: [(2, 13), (8, 10), (14, 14)]}
        self.candles = [[x, top, 5, 0] for x, top in layouts[self.p["count"]]]  # x, body top, flame height, sway
        self.wax = one_color(self.p["wax"], WHITE)

    def render(self) -> Frame:
        frame = blank()
        f = self.p["flicker"]
        for c in self.candles:
            x, top = c[0], c[1]
            if self.rng.random() < 0.25 * f:
                c[2] = max(4, min(6, c[2] + self.rng.choice((-1, 1))))
            if self.rng.random() < 0.15 * f:
                c[3] = self.rng.choice((-1, 1)) if c[3] == 0 else 0
            for y in range(top, HEIGHT):
                for dx in range(4):
                    frame[y * WIDTH + x + dx] = self.wax
            yb, cx, h, s = top - 1, x + 1, c[2], c[3]
            put(frame, cx, yb, BLUE)
            put(frame, cx + 1, yb, BLUE)
            for k in (1, 2):
                put(frame, cx - 1, yb - k, ORANGE)
                put(frame, cx, yb - k, WHITE if k == 1 else YELLOW)
                put(frame, cx + 1, yb - k, YELLOW)
                put(frame, cx + 2, yb - k, ORANGE)
            put(frame, cx + min(s, 0), yb - 3, YELLOW)
            put(frame, cx + 1 + max(s, 0), yb - 3, ORANGE)
            for k in range(4, h + 1):
                put(frame, cx + (1 if s > 0 else 0) + (s if k > 4 else 0), yb - k, RED if k == h else ORANGE)
        return frame


@register
class AuroraForest(Effect):
    id = "aurora_forest"
    name = "Aurora over the forest"
    icon = "mdi:pine-tree"
    description = "Northern-light curtains of rays ripple above snowy pines under the stars."
    params = [
        Param("palette", "Colours", "choice", "aurora", options=["aurora", "cool", "warm", "rainbow"]),
        Param("trees", "Trees", "bool", True),
    ]
    COLORS = {
        "aurora": [GREEN, GREEN, MINT, CYAN, PURPLE, MAGENTA],
        "cool": [CYAN, SKY, BLUE, INDIGO, PURPLE, MAGENTA],
        "warm": [YELLOW, AMBER, ORANGE, RED, PINK, MAGENTA],
        "rainbow": [GREEN, YELLOW, ORANGE, RED, PURPLE, BLUE],
    }

    def setup(self) -> None:
        self.colors = self.COLORS[self.p["palette"]]
        self.stars = [(self.rng.randrange(WIDTH), self.rng.randrange(9)) for _ in range(10)]

    def render(self) -> Frame:
        t = self.t * 0.3
        frame = blank()
        for x, y in self.stars:
            frame[y * WIDTH + x] = WHITE
        for x in range(WIDTH):
            # The lower edge waves; each ray's length flickers.
            edge = 8.0 + 2.0 * math.sin(x * 0.33 + t) + 1.0 * math.sin(x * 0.8 - t * 1.4)
            ray = 0.5 + 0.5 * math.sin(x * 1.7 + t * 0.9) * math.sin(x * 0.45 - t * 0.5)
            if ray < 0.18:
                continue
            top = edge - 2.5 - ray * 6
            for y in range(max(0, int(round(top))), int(round(edge)) + 1):
                d = (edge - y) / max(1.0, edge - top)
                frame[y * WIDTH + x] = self.colors[min(len(self.colors) - 1, int(d * len(self.colors)))]
        for x in range(WIDTH):
            frame[19 * WIDTH + x] = WHITE
            if x % 7 == 3 or x % 9 == 7:
                frame[18 * WIDTH + x] = WHITE
        if self.p["trees"]:
            for tx, h in ((3, 5), (9, 4), (15, 6)):
                for k in range(h):
                    w = (k + 2) // 2 if k else 0
                    for dx in range(-w, w + 1):
                        put(frame, tx + dx, 18 - h + k, GREEN)
                put(frame, tx, 18, AMBER)
        return frame


@register
class StarryNight(Effect):
    id = "starry_night"
    name = "Starry night"
    icon = "mdi:moon-waning-crescent"
    description = "A calm night sky: stars twinkle one by one, now and then a shooting star, and the moon."
    params = [
        Param("colors", "Stars", "palette", "ice"),
        Param("stars", "How many", "int", 3, 1, 5),
        Param("shooting", "Shooting stars", "int", 3, 0, 5),
        Param("moon", "Moon", "bool", True),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        cells = self.rng.sample(range(PIXELS), 12 + self.p["stars"] * 6)
        moon = self.p["moon"]
        self.stars = {i: self.rng.choice(self.colors) for i in cells if not (moon and i % WIDTH > 13 and i // WIDTH < 8)}
        self.dark: dict[int, int] = {}
        self.shot: list[float] | None = None

    def render(self) -> Frame:
        frame = blank()
        for i in list(self.dark):
            self.dark[i] -= 1
            if self.dark[i] <= 0:
                del self.dark[i]
        if self.rng.random() < 0.6:
            self.dark[self.rng.choice(list(self.stars))] = self.rng.randint(1, 3)
        for i, c in self.stars.items():
            if i not in self.dark:
                frame[i] = c
        if self.p["moon"]:
            _sprite(frame, [".##..", "##...", "#....", "#....", "##...", ".##.."], 15, 1, {"#": YELLOW})
        if self.shot is None and self.p["shooting"] and self.rng.random() < 0.025 * self.p["shooting"]:
            self.shot = [self.rng.uniform(2, 14), self.rng.uniform(0, 4), self.rng.choice((-1.6, 1.6))]
        if self.shot:
            x, y, vx = self.shot
            for k in range(5):
                put(frame, x - vx * k * 0.6, y - k * 0.6, WHITE if k == 0 else (YELLOW if k < 3 else AMBER))
            self.shot[0] += vx
            self.shot[1] += 1.6
            if not (-6 < self.shot[0] < WIDTH + 6 and self.shot[1] < 13):
                self.shot = None
        return frame


def ring_pixels(radius: float, cx: float = 9.5, cy: float = 9.5) -> list[tuple[int, int]]:
    """Pixels on a circle, clockwise from 12 o'clock."""
    pts: dict[tuple[int, int], float] = {}
    for k in range(720):
        a = k / 720 * 2 * math.pi
        p = (int(round(cx + math.sin(a) * radius)), int(round(cy - math.cos(a) * radius)))
        if p not in pts:
            pts[p] = a
    return sorted(pts, key=pts.get)


@register
class Loading(Effect):
    id = "loading"
    name = "Loading ring"
    icon = "mdi:loading"
    description = "A spinner: a glowing tail chases round a ring – or eight dots take turns."
    params = [
        Param("colors", "Colours", "palette", "cool"),
        Param("style", "Style", "choice", "ring", options=["ring", "double", "dots"]),
        Param("size", "Size", "int", 7, 3, 9),
        Param("tail", "Tail", "int", 8, 2, 20),
        Param("track", "Show track", "bool", False),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.ring = ring_pixels(self.p["size"] + 0.2)

    def render(self) -> Frame:
        frame = blank()
        track = (BLUE if self.colors[0] == INDIGO else INDIGO) if self.p["track"] else OFF
        if self.p["style"] == "dots":
            r = self.p["size"] - 0.5
            for k in range(8):
                a = k / 8 * 2 * math.pi
                x, y = 9.5 + math.sin(a) * r, 9.5 - math.cos(a) * r
                age = (self.t - k) % 8
                c = WHITE if age == 0 else self.colors[(age - 1) % len(self.colors)] if age < 3 else track
                for dx, dy in ((-0.5, -0.5), (0.5, -0.5), (-0.5, 0.5), (0.5, 0.5)):
                    put(frame, x + dx, y + dy, c)
            return frame
        n = len(self.ring)
        for x, y in self.ring:
            frame[y * WIDTH + x] = track
        tail = min(self.p["tail"], n // (2 if self.p["style"] == "double" else 1) - 2)
        heads = [self.t % n] if self.p["style"] == "ring" else [self.t % n, (self.t + n // 2) % n]
        for head in heads:
            for k in range(tail, -1, -1):
                x, y = self.ring[(head - k) % n]
                frame[y * WIDTH + x] = WHITE if k == 0 else self.colors[min(len(self.colors) - 1, (k - 1) * len(self.colors) // tail)]
        return frame


@register
class XmasLights(Effect):
    id = "xmas_lights"
    name = "Christmas lights"
    icon = "mdi:string-lights"
    description = "Strings of bulbs draped across the curtain – chasing, running or twinkling."
    params = [
        Param("colors", "Colours", "palette", "christmas"),
        Param("mode", "Pattern", "choice", "chase", options=["chase", "running", "alternate", "twinkle"]),
        Param("strings", "Strings", "int", 3, 2, 4),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        n = self.p["strings"]
        self.bulbs: list[tuple[int, int]] = []
        for s in range(n):
            y0 = 1 + s * (18 // n)
            sag = 3 if n > 2 else 5
            for x in range(s % 2, WIDTH, 2):
                self.bulbs.append((x, int(round(y0 + sag * (1 - ((x - 9.5) / 10) ** 2)))))
        self.on = [True] * len(self.bulbs)

    def render(self) -> Frame:
        frame = blank()
        mode, cols, t = self.p["mode"], self.colors, self.t
        for i, (x, y) in enumerate(self.bulbs):
            if mode == "chase":
                c = cols[(i + t) % len(cols)]
            elif mode == "running":
                c = cols[i % len(cols)] if (i - t) % 3 == 0 else OFF
            elif mode == "alternate":
                c = cols[i % len(cols)] if (i + t) % 2 == 0 else OFF
            else:
                if self.rng.random() < 0.12:
                    self.on[i] = not self.on[i]
                c = cols[i % len(cols)] if self.on[i] else OFF
            put(frame, x, y, c)
        return frame


GOLD = 24


def _advent_candles_today() -> int:
    """How many Advent candles burn today: one more each Sunday from the first of Advent."""
    today = datetime.date.today()
    year = today.year if today.month >= 9 else today.year - 1
    xmas = datetime.date(year, 12, 25)
    # The first Sunday of Advent is the fourth Sunday before Christmas Day.
    first = xmas - datetime.timedelta(days=(xmas.weekday() + 1) % 7 or 7) - datetime.timedelta(weeks=3)
    if today < first or today > datetime.date(year + 1, 1, 6):
        return 4
    return min(4, (today - first).days // 7 + 1)


@register
class ChristmasTree(Effect):
    id = "xmas_tree"
    name = "Christmas tree"
    icon = "mdi:pine-tree"
    description = "A tree with twinkling baubles and a shining star on top, snow falling around it."
    params = [
        Param("colors", "Lights", "palette", "classic"),
        Param("twinkle", "Twinkle", "int", 2, 1, 3),
        Param("snow", "Snow", "bool", True),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.tree: set[tuple[int, int]] = set()
        for y in range(3, 17):
            tier, k = divmod(y - 3, 5)
            half = 0.6 + k * 1.1 + tier * 1.4
            for x in range(WIDTH):
                if abs(x - 9.5) <= half:
                    self.tree.add((x, y))
        # Lights follow garlands that wrap diagonally round the tree.
        self.bulbs = [
            [x, y, self.colors[i % len(self.colors)]]
            for i, (x, y) in enumerate(sorted(p for p in self.tree if (p[0] + 2 * p[1]) % 6 == 0 and p[1] > 3))
        ]
        self.dark: dict[int, int] = {}
        self.flakes = [[self.rng.randrange(WIDTH), self.rng.randrange(HEIGHT)] for _ in range(9)]

    def render(self) -> Frame:
        frame = blank()
        if self.p["snow"]:
            for f in self.flakes:
                f[1] += 1
                if f[1] > 18:
                    f[0], f[1] = self.rng.randrange(WIDTH), 0
                put(frame, f[0], f[1], WHITE)
            for x in range(WIDTH):
                frame[19 * WIDTH + x] = WHITE
        for x, y in self.tree:
            frame[y * WIDTH + x] = GREEN
        for x in (9, 10):
            for y in (17, 18):
                frame[y * WIDTH + x] = ORANGE
        for i in list(self.dark):
            self.dark[i] -= 1
            if self.dark[i] <= 0:
                del self.dark[i]
        for _ in range(self.p["twinkle"]):
            self.dark[self.rng.randrange(len(self.bulbs))] = self.rng.randint(1, 2)
        sparkle = self.rng.randrange(len(self.bulbs))
        for i, (x, y, c) in enumerate(self.bulbs):
            if i not in self.dark:
                frame[y * WIDTH + x] = WHITE if i == sparkle and c != WHITE else c
        # The star: a solid heart and rays that shimmer.
        _sprite(frame, [".##.", "####", ".##."], 8, 0, {"#": YELLOW})
        if self.t % 2:
            for x, y in ((7, 1), (12, 1)):
                put(frame, x, y, GOLD)
        else:
            for x, y in ((8, 0), (11, 0), (8, 2), (11, 2)):
                put(frame, x, y, GOLD)
        return frame


@register
class Baubles(Effect):
    id = "baubles"
    name = "Swinging baubles"
    icon = "mdi:ornament"
    description = "Shiny baubles hanging on golden threads, swinging gently."
    params = [
        Param("colors", "Baubles", "palette", "classic"),
        Param("count", "Baubles", "int", 3, 2, 4),
        Param("swing", "Swing", "int", 2, 1, 3),
    ]

    def setup(self) -> None:
        colors = palette(self.p["colors"])
        n = self.p["count"]
        lengths = {2: [7, 11], 3: [9, 5, 11], 4: [6, 10, 4, 9]}[n]
        self.baubles = [
            (3.0 + i * 13.5 / (n - 1), lengths[i], colors[i % len(colors)], self.rng.uniform(0, 2 * math.pi))
            for i in range(n)
        ]

    def render(self) -> Frame:
        frame = blank()
        amp = 0.12 + 0.07 * self.p["swing"]
        for px, length, c, phase in self.baubles:
            a = amp * math.sin(self.t * 2 * math.pi / 12 + phase)
            bx, by = px + length * math.sin(a), length * math.cos(a)
            steps = int(length) + 1
            for k in range(0, steps, 2):
                put(frame, px + (bx - px) * k / steps, by * k / steps, GOLD)
            put(frame, bx, by, YELLOW)
            cx, cy = int(round(bx)), int(round(by)) + 3
            for y in range(cy - 2, cy + 3):
                for x in range(cx - 2, cx + 3):
                    if abs(x - cx) + abs(y - cy) < 4:
                        put(frame, x, y, c)
            put(frame, cx - 1, cy - 1, WHITE if c != WHITE else SKY)
        return frame


@register
class Advent(Effect):
    id = "advent"
    name = "Advent wreath"
    icon = "mdi:candle"
    description = "A green wreath with four candles – one more is lit each Sunday of Advent."
    params = [
        Param("lit", "Lit", "choice", "auto", options=["auto", "1", "2", "3", "4"]),
        Param("candles", "Candles", "choice", "purple", options=["purple", "red", "white", "gold"]),
        Param("berries", "Berries", "bool", True),
    ]
    CANDLES = {
        "purple": [PURPLE, PURPLE, PINK, PURPLE],
        "red": [RED, RED, RED, RED],
        "white": [WHITE, WHITE, WHITE, WHITE],
        "gold": [GOLD, GOLD, GOLD, GOLD],
    }
    XS = (2, 6, 12, 16)

    def setup(self) -> None:
        self.lit = _advent_candles_today() if self.p["lit"] == "auto" else int(self.p["lit"])
        self.wax = self.CANDLES[self.p["candles"]]
        self.ring: dict[tuple[int, int], int] = {}
        for y in range(12, HEIGHT):
            for x in range(WIDTH):
                d = ((x - 9.5) / 10.0) ** 2 + ((y - 15.6) / 3.6) ** 2
                hole = ((x - 9.5) / 5.6) ** 2 + ((y - 15.0) / 1.3) ** 2
                if d <= 1.0 and hole > 1.0:
                    berry = self.p["berries"] and (x * 5 + y * 3) % 11 == 0
                    self.ring[(x, y)] = RED if berry else GREEN
        self.sway = [0] * 4

    def render(self) -> Frame:
        frame = blank()
        # Back half of the wreath, candles, then the front half over their feet.
        for (x, y), c in self.ring.items():
            if y < 14:
                frame[y * WIDTH + x] = c
        for i, x in enumerate(self.XS):
            for y in range(9, 15):
                for dx in (0, 1):
                    frame[y * WIDTH + x + dx] = self.wax[i]
            if i < self.lit:
                if self.rng.random() < 0.35:
                    self.sway[i] = self.rng.choice((0, 0, 1, -1))
                s = self.sway[i]
                put(frame, x, 8, ORANGE)
                put(frame, x + 1, 8, ORANGE)
                put(frame, x + (1 if s > 0 else 0), 7, YELLOW)
                put(frame, x + (1 if s > 0 else 0) + (s if s < 0 else 0), 6, AMBER if self.rng.random() < 0.7 else OFF)
        for (x, y), c in self.ring.items():
            if y >= 14:
                frame[y * WIDTH + x] = c
        return frame


@register
class Icicles(Effect):
    id = "icicles"
    name = "Icicle lights"
    icon = "mdi:snowflake-melt"
    description = "Strings of icicle lights hanging from the top, with drops of light running down them."
    params = [
        Param("colors", "Colours", "palette", "ice"),
        Param("drops", "Drops", "int", 3, 1, 5),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.strands = [(x, self.rng.choice((5, 7, 9, 11, 13, 15))) for x in range(0, WIDTH, 2)]
        self.heads: dict[int, int] = {}

    def render(self) -> Frame:
        frame = blank()
        cols = self.colors
        base = cols[-1] if len(cols) > 1 else cols[0]
        head = cols[0] if len(cols) > 1 else (WHITE if base != WHITE else YELLOW)
        tail = cols[1] if len(cols) > 2 else head
        for x in range(WIDTH):
            frame[x] = base
        for i, (x, length) in enumerate(self.strands):
            for y in range(1 + i % 2, length - 1, 2):
                frame[y * WIDTH + x] = base
            frame[(length - 1) * WIDTH + x] = tail
        for i in list(self.heads):
            self.heads[i] += 1
            if self.heads[i] > self.strands[i][1] + 1:
                del self.heads[i]
        if len(self.heads) < self.p["drops"] and self.rng.random() < 0.6:
            free = [i for i in range(len(self.strands)) if i not in self.heads]
            self.heads[self.rng.choice(free)] = 1
        for i, y in self.heads.items():
            x, length = self.strands[i]
            for k, c in ((0, head), (1, tail), (2, tail)):
                if 1 <= y - k < length:
                    frame[(y - k) * WIDTH + x] = c
        return frame


SLEIGH = {
    0: [".c.......a.a.", "SwS.......ddn", "SSSShhhdddd..", "SSS....d..d..", "RRRR........."],
    1: [".c.......a.a.", "SwS.......ddn", "SSSShhhdddd..", "SSS.....dd...", "RRRR........."],
}


@register
class Sleigh(Effect):
    id = "sleigh"
    name = "Santa's sleigh"
    icon = "mdi:gift-outline"
    description = "Santa and his reindeer fly across the starry sky, leaving a trail of golden sparkles."
    params = [
        Param("moon", "Moon", "bool", True),
        Param("trail", "Sparkle trail", "bool", True),
    ]

    def setup(self) -> None:
        self.stars = [self.rng.randrange(PIXELS) for _ in range(16)]
        self.sparks: list[list[float]] = []

    def render(self) -> Frame:
        frame = blank()
        for k, i in enumerate(self.stars):
            if (k + self.t // 2) % 7:
                frame[i] = WHITE
        if self.p["moon"]:
            _sprite(frame, [".##..", "##...", "#....", "#....", "##...", ".##.."], 15, 1, {"#": YELLOW})
        cycle = 44
        k = self.t % cycle
        x = k - 14
        y = 9 + 2.5 * math.sin(k * 0.25)
        if self.p["trail"] and -12 < x < WIDTH:
            self.sparks.append([x + self.rng.uniform(-0.5, 0.5), y + 4 + self.rng.uniform(-0.5, 0.5), 0])
        trail = [YELLOW, GOLD, AMBER, ORANGE, RED]
        for s in self.sparks:
            put(frame, s[0], s[1], trail[int(s[2])])
            s[1] += 0.35
            s[2] += 1
        self.sparks = [s for s in self.sparks if s[2] < len(trail)]
        if x < WIDTH:
            _sprite(
                frame, SLEIGH[self.t % 2], x, round(y),
                {"S": RED, "R": GOLD, "c": RED, "w": WHITE, "h": GOLD, "d": ORANGE, "a": AMBER, "n": RED},
            )
        return frame


# ------------------------------------------------------------- warm orange only
@register
class WarmStar(Effect):
    id = "warm_star"
    name = "Glowing star"
    icon = "mdi:star-four-points-outline"
    description = "A big paper star glowing in warm orange, its light pulsing out to the tips."
    params = [
        Param("colors", "Colours", "palette", "golden"),
        Param("sparkle", "Sparkle", "int", 2, 0, 4),
    ]

    def setup(self) -> None:
        self.colors = palette(self.p["colors"])
        self.cells: list[tuple[int, float]] = []
        for y in range(HEIGHT):
            for x in range(WIDTH):
                dx, dy = x - 9.5, y - 9.5
                d = math.hypot(dx, dy)
                a = math.atan2(dy, dx)
                k = round(a / (math.pi / 4))
                length = 9.6 if k % 2 == 0 else 6.8
                off = a - k * math.pi / 4
                u, v = d * math.cos(off), abs(d * math.sin(off))
                if d <= 2.3 or (u <= length and v <= 2.1 * (1 - u / length) + 0.35):
                    self.cells.append((y * WIDTH + x, d))
        star = {c for c, _ in self.cells}
        self.outside = [i for i in range(PIXELS) if i not in star]

    def render(self) -> Frame:
        frame = blank()
        cols = self.colors
        n = len(cols)
        pulse = (self.t % 14) * 0.9
        for i, d in self.cells:
            k = min(n - 1, int(d / 10 * n))
            if abs(d - pulse) < 1.0:
                k = max(0, k - 2)
            frame[i] = cols[k]
        for _ in range(self.p["sparkle"]):
            frame[self.rng.choice(self.outside)] = cols[min(1, n - 1)]
        return frame


# Gabled town houses as on Gdańsk's Long Market or an Amsterdam canal, drawn as
# warm outlines: (left wall, right wall, eaves row, gable half-widths from the apex
# down, outline colour). Neighbours share a wall.
TOWN = [
    (0, 5, 9, [0.5, 0.5, 1.5, 1.5], ORANGE),
    (5, 9, 11, [0, 1], AMBER),
    (9, 14, 8, [0.5, 1.5, 1.5, 0.5, 1.5], 9),
    (14, 19, 10, [0.5, 1.5, 2.5], ORANGE),
]


@register
class OldTown(Effect):
    id = "old_town"
    name = "Old town"
    icon = "mdi:home-city-outline"
    description = "Narrow gabled town houses in warm orange, like Gdańsk or Amsterdam: windows light up and go dark while snow drifts down."
    params = [
        Param("windows", "Window life", "int", 2, 1, 3),
        Param("snow", "Snow", "bool", True),
    ]

    def setup(self) -> None:
        owner = [-1] * PIXELS
        for h, (x0, x1, top, gable, _c) in enumerate(TOWN):
            cx = (x0 + x1) / 2
            for k, half in enumerate(gable):
                y = top - len(gable) + k
                for x in range(x0, x1 + 1):
                    if abs(x - cx) <= half + 0.01:
                        owner[y * WIDTH + x] = h
            for y in range(top, HEIGHT):
                for x in range(x0, x1 + 1):
                    owner[y * WIDTH + x] = h
        self.base = blank()
        self.windows: list[int] = []
        for i, h in enumerate(owner):
            if h < 0:
                continue
            x, y = i % WIDTH, i // WIDTH
            x0, x1, top, gable, color = TOWN[h]
            sky = any(
                0 <= x + dx < WIDTH and 0 <= y + dy < HEIGHT and owner[(y + dy) * WIDTH + x + dx] < 0
                for dx, dy in ((1, 0), (-1, 0), (0, -1), (0, 1))
            )
            if sky or x in (x0, x1) or y == HEIGHT - 1:
                self.base[i] = color
        for x0, x1, top, gable, color in TOWN:
            inner = list(range(x0 + 1, x1))
            cols = [inner[0], inner[-1]]
            for y in range(top + 1, 16, 2):
                self.windows += [y * WIDTH + x for x in cols]
            mid = inner[len(inner) // 2 - (1 if len(inner) % 2 == 0 else 0):][: 2 - len(inner) % 2]
            for x in mid:
                for y in (17, 18):
                    self.base[y * WIDTH + x] = AMBER
            attic = top - 2
            for x in mid:
                if self.base[attic * WIDTH + x] == OFF and owner[attic * WIDTH + x] >= 0:
                    self.windows.append(attic * WIDTH + x)
        self.owner = owner
        self.lit = {i: self.rng.random() < 0.65 for i in self.windows}
        self.shade = {i: self.rng.choice((YELLOW, YELLOW, GOLD)) for i in self.windows}
        self.flakes = [[self.rng.uniform(0, 19), self.rng.uniform(0, 10)] for _ in range(7)]

    def render(self) -> Frame:
        frame = list(self.base)
        for _ in range(self.p["windows"]):
            if self.rng.random() < 0.5:
                i = self.rng.choice(self.windows)
                self.lit[i] = not self.lit[i]
        for i in self.windows:
            frame[i] = self.shade[i] if self.lit[i] else OFF
        if self.p["snow"]:
            for f in self.flakes:
                f[1] += 0.7
                f[0] += self.rng.choice((-0.4, 0, 0.4))
                xi, yi = int(round(f[0])) % WIDTH, int(round(f[1]))
                if yi >= HEIGHT or self.owner[yi * WIDTH + xi] >= 0:
                    f[0], f[1] = self.rng.uniform(0, 19), 0.0
                    continue
                frame[yi * WIDTH + xi] = AMBER
        return frame


@register
class Pong(Effect):
    id = "pong"
    name = "Table tennis"
    icon = "mdi:table-tennis"
    description = "Two paddles rally a ball across the net and keep score."
    params = [Param("left", "Left player", "color", "cyan"), Param("right", "Right player", "color", "pink")]

    def setup(self) -> None:
        from .font import FONTS, text_mask  # noqa: PLC0415

        self.digits = [text_mask(str(n), FONTS["small"]) for n in range(10)]
        self.cols = (one_color(self.p["left"], CYAN), one_color(self.p["right"], PINK))
        self.pad = [10.0, 10.0]
        self.score = [0, 0]
        self._serve(self.rng.choice((-1, 1)))

    def _serve(self, d: int) -> None:
        self.ball = [9.5, self.rng.uniform(9, 15)]
        self.v = [float(d), self.rng.choice((-0.5, 0.5, -1.0, 1.0))]
        self.miss = self.rng.random() < 0.3

    def render(self) -> Frame:
        b, v = self.ball, self.v
        b[0] += v[0]
        b[1] += v[1]
        if b[1] < 7 or b[1] > 19:
            v[1] = -v[1]
            b[1] = max(7.0, min(19.0, b[1]))
        side = 0 if v[0] < 0 else 1
        # The paddle the ball flies to follows it; sometimes it is too slow.
        near = abs(b[0] - (0 if side == 0 else 19)) < 6
        target = b[1] - 1.5 + (4 if self.miss and near else 0)
        self.pad[side] = max(7.0, min(16.0, self.pad[side] + max(-1.0, min(1.0, target - self.pad[side]))))
        px = 1 if side == 0 else 18
        if (side == 0 and b[0] <= px + 0.5) or (side == 1 and b[0] >= px - 0.5):
            if self.pad[side] - 0.5 <= b[1] <= self.pad[side] + 3.5:
                v[0] = -v[0]
                v[1] = max(-1.0, min(1.0, round((b[1] - self.pad[side] - 1.5) * 0.5) * 0.5)) or 0.5
                b[0] = px + (1 if side == 0 else -1)
                self.miss = self.rng.random() < 0.18
            else:
                self.score[1 - side] = (self.score[1 - side] + 1) % 10
                self._serve(1 if side == 0 else -1)
        frame = blank()
        for y in range(7, HEIGHT, 2):
            frame[y * WIDTH + 9] = INDIGO
            frame[y * WIDTH + 10] = INDIGO
        for i, s in enumerate(self.score):
            for dy, row in enumerate(self.digits[s]):
                for dx, on in enumerate(row):
                    if on:
                        put(frame, (5 if i == 0 else 12) + dx, 1 + dy, self.cols[i])
        for i, x in enumerate((1, 18)):
            for k in range(4):
                put(frame, x, round(self.pad[i]) + k, self.cols[i])
        put(frame, b[0], b[1], WHITE)
        return frame


@register
class Fireflies(Effect):
    id = "fireflies"
    name = "Fireflies"
    icon = "mdi:bee-flower"
    description = "Fireflies drift over the grass on a summer night, blinking on and off."
    params = [
        Param("count", "Fireflies", "int", 7, 3, 12),
        Param("color", "Glow", "color", "lime"),
        Param("grass", "Grass", "bool", True),
    ]

    def setup(self) -> None:
        self.color = one_color(self.p["color"], LIME)
        self.flies = [[self.rng.uniform(1, 18), self.rng.uniform(2, 15), 0.0, 0.0, self.rng.randint(0, 13)] for _ in range(self.p["count"])]
        self.grass = [self.rng.choice((1, 2, 2, 3)) for _ in range(WIDTH)]

    def render(self) -> Frame:
        frame = blank()
        if self.p["grass"]:
            for x, h in enumerate(self.grass):
                for k in range(h):
                    frame[(19 - k) * WIDTH + x] = GREEN
        for f in self.flies:
            f[2] = max(-0.6, min(0.6, f[2] + self.rng.uniform(-0.25, 0.25)))
            f[3] = max(-0.4, min(0.4, f[3] + self.rng.uniform(-0.2, 0.2)))
            f[0] = max(0.0, min(19.0, f[0] + f[2]))
            f[1] = max(0.0, min(15.0, f[1] + f[3]))
            f[4] = (f[4] + 1) % 14
            if f[4] < 7:
                put(frame, f[0], f[1], YELLOW if f[4] == 3 else self.color)
        return frame


# ========================================================================== smooth
class Smooth(Effect):
    kind = "smooth"

    def render(self) -> Frame:
        if not hasattr(self, "_picture"):
            self._picture = self.picture()
        return list(self._picture)

    def picture(self) -> Frame:
        raise NotImplementedError


@register
class SnowDrift(Smooth):
    id = "snow_drift"
    name = "Gentle snow"
    icon = "mdi:snowflake"
    description = "Snowflakes glide down smoothly – the curtain moves them itself."
    movement = "loop_down"
    params = [Param("color", "Colour", "palette", "white"), Param("density", "Snow", "int", 3, 1, 6), SPEED]

    def picture(self) -> Frame:
        colors = palette(self.p["color"])
        frame = blank()
        for x in range(WIDTH):
            for _ in range(self.p["density"] // 2 + (1 if self.rng.random() < (self.p["density"] % 2) / 2 + 0.3 else 0)):
                frame[self.rng.randrange(HEIGHT) * WIDTH + x] = self.rng.choice(colors)
        return frame


@register
class RainDrift(Smooth):
    id = "rain_drift"
    name = "Gentle rain"
    icon = "mdi:weather-pouring"
    description = "Streaks of rain falling smoothly."
    movement = "loop_down"
    params = [Param("color", "Colour", "palette", "ice"), Param("density", "Rain", "int", 3, 1, 6), SPEED]

    def picture(self) -> Frame:
        colors = palette(self.p["color"])
        frame = blank()
        for x in range(WIDTH):
            if self.rng.random() < 0.35 + self.p["density"] * 0.1:
                y0 = self.rng.randrange(HEIGHT)
                c = self.rng.choice(colors)
                for k in range(self.rng.randint(2, 4)):
                    frame[((y0 + k) % HEIGHT) * WIDTH + x] = c
        return frame


@register
class StarDrift(Smooth):
    id = "star_drift"
    name = "Passing stars"
    icon = "mdi:star-four-points"
    description = "A starry sky sliding slowly sideways."
    movement = "loop_left"
    params = [Param("color", "Colours", "palette", "ice"), Param("density", "Stars", "int", 3, 1, 6), SPEED]

    def picture(self) -> Frame:
        colors = palette(self.p["color"])
        frame = blank()
        for _ in range(12 + self.p["density"] * 6):
            frame[self.rng.randrange(PIXELS)] = self.rng.choice(colors)
        return frame


@register
class RainbowScroll(Smooth):
    id = "rainbow_scroll"
    name = "Rainbow river"
    icon = "mdi:looks"
    description = "Rainbow stripes flowing smoothly."
    movement = "loop_left"
    params = [Param("direction", "Direction", "choice", "left", options=["left", "right", "up", "down"]), SPEED]

    def setup(self) -> None:
        self.movement = "loop_" + self.p["direction"]

    def picture(self) -> Frame:
        vertical = self.p["direction"] in ("left", "right")
        return [int(((x if vertical else y) * 9)) % 180 for y in range(HEIGHT) for x in range(WIDTH)]


@register
class Bubbles(Smooth):
    id = "bubbles"
    name = "Bubbles"
    icon = "mdi:chart-bubble"
    description = "Bubbles rising smoothly."
    movement = "loop_up"
    params = [Param("color", "Colours", "palette", "cool"), Param("count", "Bubbles", "int", 4, 2, 7), SPEED]

    def picture(self) -> Frame:
        colors = palette(self.p["color"])
        frame = blank()
        for _ in range(self.p["count"]):
            cx, cy, r = self.rng.randrange(WIDTH), self.rng.randrange(HEIGHT), self.rng.choice((1, 1.5, 2))
            c = self.rng.choice(colors)
            for y in range(HEIGHT):
                for x in range(WIDTH):
                    dx = min(abs(x - cx), WIDTH - abs(x - cx))
                    dy = min(abs(y - cy), HEIGHT - abs(y - cy))
                    if abs(math.hypot(dx, dy) - r) < 0.5:
                        frame[y * WIDTH + x] = c
        return frame


@register
class Confetti(Smooth):
    id = "confetti"
    name = "Party blink"
    icon = "mdi:party-popper"
    description = "Colourful confetti blinking – the curtain does the blinking."
    movement = "blink"
    params = [Param("color", "Colours", "palette", "party"), Param("density", "Confetti", "int", 3, 1, 6), SPEED]

    def picture(self) -> Frame:
        colors = palette(self.p["color"])
        frame = blank()
        for _ in range(30 + self.p["density"] * 20):
            frame[self.rng.randrange(PIXELS)] = self.rng.choice(colors)
        return frame


@register
class Glow(Smooth):
    id = "glow"
    name = "Breathing glow"
    icon = "mdi:lightbulb-on-outline"
    description = "The whole curtain in one colour (or a gradient), gently breathing."
    movement = "breathe"
    params = [Param("color", "Colours", "palette", "warm"), Param("pattern", "Pattern", "choice", "gradient", options=["solid", "gradient", "stripes", "dots"]), SPEED]

    def picture(self) -> Frame:
        colors = palette(self.p["color"])
        pat = self.p["pattern"]
        frame = blank()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                if pat == "solid":
                    c = colors[0]
                elif pat == "gradient":
                    c = colors[min(len(colors) - 1, y * len(colors) // HEIGHT)]
                elif pat == "stripes":
                    c = colors[(x // 2) % len(colors)]
                else:
                    c = colors[(x + y) % len(colors)] if (x + y) % 2 == 0 else OFF
                frame[y * WIDTH + x] = c
        return frame


@register
class NewYear(Effect):
    """The film of new_year.py. On Bluetooth, an LED has no dim or pale colours and a picture takes longer, so there it is only an outline of it."""

    id = "new_year"
    name = "New Year"
    icon = "mdi:glass-flute"
    description = "A three-minute film in full colour: a sparkler writing the year, a snowy town, fireworks, a toast, wishes in Polish and the first sunrise. For curtains connected by wire."
    interval = 0.5
    full_colour = True
    preview_from = 52  # the whole year stands there

    def setup(self) -> None:
        self.year = (datetime.date.today() + datetime.timedelta(days=31)).year  # in December it is the next one already

    def light(self, t: float) -> Frame:
        return list(new_year.picture(t, self.year))

    def render(self) -> Frame:
        light = self.light(self.t * self.interval)
        return [rgb_to_byte(*(ON_SCREEN[value] for value in light[at : at + 3]), black=0.4, white_sat=0.35) for at in range(0, len(light), 3)]


def effect_list() -> list[dict[str, Any]]:
    return [cls.describe() for cls in EFFECTS.values()]


ROLL = {
    "loop_left": (1, 0),
    "loop_right": (-1, 0),
    "loop_up": (0, 1),
    "loop_down": (0, -1),
}


def simulate_movement(pic: Frame, movement: str) -> list[Frame]:
    """Frames that imitate the curtain's own native movement of one picture."""
    if movement in ROLL:
        dx, dy = ROLL[movement]
        return [
            [pic[((y + dy * k) % HEIGHT) * WIDTH + (x + dx * k) % WIDTH] for y in range(HEIGHT) for x in range(WIDTH)]
            for k in range(WIDTH)
        ]
    if movement in ("up", "down", "left", "right"):
        # Slides in once and stays.
        dx, dy = {"left": (1, 0), "right": (-1, 0), "up": (0, 1), "down": (0, -1)}[movement]
        out = []
        for k in range(WIDTH, -1, -1):
            out.append(
                [
                    pic[(y + dy * k) * WIDTH + x + dx * k]
                    if 0 <= x + dx * k < WIDTH and 0 <= y + dy * k < HEIGHT
                    else OFF
                    for y in range(HEIGHT)
                    for x in range(WIDTH)
                ]
            )
        return out
    if movement == "blink":
        return [pic, blank()] * 4
    return [pic]


def preview_frames(effect: Effect, count: int = 30) -> list[Frame]:
    """Frames for the page preview; smooth effects are simulated by rolling the picture."""
    if effect.kind != "smooth":
        effect.t = effect.preview_from
        return [effect.next() for _ in range(count)]
    return simulate_movement(effect.next(), effect.movement)
