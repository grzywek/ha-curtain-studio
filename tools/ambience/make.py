#!/usr/bin/env python3
"""Draw the moods of the ambience (docs/adr/050) and write them for Curtain Studio, into custom_components/curtain_studio/ambience/.

    uv run --no-project --with numpy tools/ambience/make.py [mood ...]     all moods, or some

`tools/ambience/preview.py` makes files for the room preview from the finished moods.

A mood is one field of light over the whole room: the curtain and the strips are windows onto it. It loops without a visible cut, because every movement
is a sum of waves that run a whole number of times in the loop. Dusk and Dawn take half an hour: Dusk ends in the dark, and Dawn stays a bright morning,
whose last two minutes loop.

What the owner asked for (2027-01-02): light without music, slow and without flashes. The lamps on the curtain's left side stay warm in every mood, so
that faces look good in their light.
"""
import json
import math
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HOME = Path(__file__).resolve().parents[2] / "custom_components" / "curtain_studio"
LOOP_S, CURTAIN_FPS, LAMPS_FPS = 120.0, 7.5, 5.0
SLOW_S, SLOW_FPS = 1800.0, 0.5  # dusk and dawn: half an hour
CELLS = 140  # places along the strips, 14 a metre
T = LOOP_S
Y, X = np.mgrid[0:20, 0:20].astype(np.float32)
H = (19 - Y) / 19  # height on the curtain, 0 at the floor
S = (np.arange(CELLS) + 0.5) / 14  # metres along the strips
LINE = 0 * S
# The curtain's limits (docs/curtain-by-wire-pictures.md): what its LEDs cannot show, the most light, and a screen's picture as the curtain needs it
FAINTEST, MOST_LOAD, SCREEN_TO_CURTAIN = 20, 68_000 * 0.985, 1.77


# ------------------------------------------------------------------ colour
def lin(colour):
    """A colour of the web as linear light."""
    v = np.array([int(colour[i : i + 2], 16) for i in (1, 3, 5)]) / 255
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


TO_CONES = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]])
TO_LAB = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099], [0.0259040371, 0.0782717662, -0.8086757660]])


def palette(*stops):
    """A way through colours, mixed as the eye sees them. `stops`: (place from 0 to 1, colour)."""
    at = [place for place, _ in stops]
    lab = np.array([TO_LAB @ np.cbrt(TO_CONES @ lin(colour)) for _, colour in stops])
    grid = np.linspace(0, 1, 512)
    mixed = np.stack([np.interp(grid, at, lab[:, k]) for k in range(3)], -1)
    table = np.clip(((mixed @ np.linalg.inv(TO_LAB).T) ** 3) @ np.linalg.inv(TO_CONES).T, 0, 1).astype(np.float32)
    return lambda v: table[(np.clip(v, 0, 1) * 511).astype(int)]


WARM = lin("#ffb36b")
EMBER = palette((0, "#1a0100"), (0.3, "#6e0d02"), (0.55, "#d93a04"), (0.78, "#ff7a1a"), (1, "#ffc266"))
HONEY = palette((0, "#3a0f02"), (0.28, "#a8400c"), (0.5, "#f08a24"), (0.7, "#ffb257"), (0.86, "#ff9c86"), (1, "#ffe0a3"))
SEA = palette((0, "#010a2e"), (0.3, "#03306e"), (0.55, "#047f97"), (0.78, "#1fd6c0"), (1, "#c4fff0"))
LEAF = palette((0, "#020f08"), (0.3, "#0b4a22"), (0.55, "#2f8f2a"), (0.74, "#9dbf2e"), (0.88, "#ffd24d"), (1, "#fff0b0"))
NIGHT = palette((0, "#02030f"), (0.5, "#0a1038"), (1, "#1c1a5a"))
SIGNS = [lin(c) for c in ("#ffae45", "#ff6a1f", "#ff3f7d", "#26c9d9", "#ffd98a", "#7b5bff", "#ff8a5c", "#2fe0b0")]
POLAR = palette((0, "#1cffa0"), (0.16, "#10e6b4"), (0.34, "#1aa0ee"), (0.55, "#6f45f5"), (0.8, "#c43bd0"), (1, "#ff4fa0"))
SILK = palette((0, "#4a0a6b"), (0.22, "#a50f72"), (0.42, "#f0205e"), (0.6, "#ff5a3c"), (0.78, "#ff9a3c"), (1, "#c23cff"))
BOW = palette(
    (0, "#ff2d3a"), (0.12, "#ff7a1c"), (0.24, "#ffc61f"), (0.37, "#4fd34a"), (0.5, "#12c9b4"), (0.62, "#2a86ff"), (0.75, "#6a45ff"), (0.88, "#d433d6"), (1, "#ff2d3a")
)
FLAME = palette((0, "#4a0e00"), (0.25, "#b83400"), (0.5, "#ff7a14"), (0.75, "#ffb640"), (1, "#fff0c0"))
HEAVEN = palette((0, "#040a5c"), (0.5, "#0a1870"), (0.82, "#232f94"), (1, "#4a3ca6"))  # never so dark that its LEDs go out
MORNING = [  # dawn: the colours low, in the middle and high up, one after another
    ("#0a0a2c", "#05071e", "#020312"), ("#3a1c58", "#161a58", "#0a1038"), ("#b03a5c", "#56307e", "#1c2a70"),
    ("#ff7a3c", "#d85a78", "#4a5ab4"), ("#ffb65a", "#ff9c7c", "#6a94dc"), ("#ffd68c", "#ffcf9e", "#74b6f2"),
]
SKY = [  # dusk: the colours low, in the middle and high up, one after another
    ("#ffd27a", "#ff9a4a", "#f4683f"), ("#ffad4d", "#ff5f4a", "#a83a86"), ("#ff6a3a", "#b0327c", "#3a2a86"),
    ("#7a2050", "#3a2174", "#0c1348"), ("#1a0f3a", "#0a0f3a", "#03051a"), ("#05040f", "#03040f", "#010207"),
]


# ---------------------------------------------------------------- movement
def waves(u, v, tau, seed, size=1.0, quick=3, n=9):
    """A smooth field from -1 to 1 that flows and comes back to its start. `size`: of its shapes, in the units of u and v. `quick`: the most turns in a loop."""
    r = np.random.default_rng(seed)
    out, total = 0.0, 0.0
    for _ in range(n):
        way, often = r.uniform(0, 2 * np.pi), r.uniform(0.6, 1.5)
        turns = int(r.integers(1, quick + 1)) * (1 if r.random() < 0.5 else -1)
        much = (0.6 / often) ** 0.5
        out = out + much * np.sin(2 * np.pi * (often / size * (u * np.cos(way) + v * np.sin(way)) + turns * tau) + r.uniform(0, 2 * np.pi))
        total += much * much / 2
    return np.clip(out / (2.1 * np.sqrt(total)), -1, 1)


def breath(tau, seed, quick):
    """The same for one value."""
    return float(waves(np.zeros(1), np.zeros(1), tau, seed, 1.0, quick)[0])


def borders(u, v, tau, seed, size, n=6):
    """The distance to the border between cells that drift and change their form, in the units of u and v: bright lines there are the net of light in water."""
    r = np.random.default_rng(seed)
    best = np.full(np.shape(u), 1e9, np.float32)
    second = best.copy()
    for i in range(n):
        for j in range(n):
            a, b, c, d = r.uniform(0, 2 * np.pi, 4)
            m, k = r.integers(1, 3, 2) * r.choice((-1, 1), 2)
            x = (i - 0.5 + 0.36 * np.sin(2 * np.pi * m * tau + a) + 0.16 * np.sin(b)) * size
            y = (j - 0.5 + 0.36 * np.sin(2 * np.pi * k * tau + c) + 0.16 * np.sin(d)) * size
            far = np.hypot(u - x, v - y)
            second = np.where(far < best, best, np.minimum(second, far))
            best = np.minimum(best, far)
    return second - best


def swing(tau, turns, phase=0.0):
    return 0.5 - 0.5 * np.cos(2 * np.pi * (turns * tau + phase))


def flicker(tau, r, slow=18, quick=150, n=7):
    """The shiver of a flame, from about -1 to 1: waves of half a second to some seconds. `r`: a flame's own random numbers."""
    turns, phase = r.integers(slow, quick, n), r.uniform(0, 1, n)
    return float(np.sin(2 * np.pi * (turns * tau + phase)).sum() / math.sqrt(n / 2) / 2)


def smooth(a, b, v):
    s = np.clip((v - a) / (b - a), 0, 1)
    return s * s * (3 - 2 * s)


def dot(x, y):
    """One LED's worth of light, shared by its neighbours on the way between them."""
    return (np.clip(1 - np.abs(X - x) / 0.967, 0, 1) * np.clip(1 - np.abs(Y - y) / 0.967, 0, 1))[..., None]


def lit(colours, light):
    return colours * light[..., None]


# ------------------------------------------------------------------- the moods
# Each gives the curtain (20, 20, 3), the strips (CELLS, 3) and three lamps: the warm one and two with the colours of the mood. Linear light, 0 to 1.
def embers(tau, _t):
    """Embers glow low on the curtain. Now and then, a spark rises."""
    x, y = X + 1.6 * waves(X, Y, tau, 1, 14, 2), Y + 1.6 * waves(X, Y, tau, 2, 14, 2)
    vein = 1 - np.abs(waves(x, y * 1.3, tau, 3, 9.5, 2))
    edge = 0.50 + 0.16 * waves(X, 0 * X, tau, 5, 13, 3)
    heat = smooth(edge + 0.18, edge - 0.34, H) * (0.22 + 0.78 * smooth(0.52, 1.0, vein)) * (0.62 + 0.38 * waves(X, Y, tau, 4, 16, 4)) * 1.25
    curtain = lit(EMBER(heat), 0.15 + 0.85 * smooth(0.08, 0.5, heat))
    for i in range(16):
        r = np.random.default_rng(100 + i)
        start, lasts = T * (i + r.uniform(0, 0.8)) / 16, r.uniform(5, 8)
        age = (tau * T - start) % T
        if age < lasts:
            p = age / lasts
            x = r.uniform(2, 17) + 1.5 * math.sin(age * r.uniform(0.5, 0.9) + r.uniform(0, 6))
            curtain = np.maximum(curtain, dot(x, 12.5 - 12.5 * p) * EMBER(0.95 - 0.5 * p) * (1 - p) ** 0.8)
    q = (0.18 + 0.72 * smooth(0.45, 1, 1 - np.abs(waves(S, LINE, tau, 6, 1.1, 2)))) * (0.6 + 0.4 * waves(S, LINE, tau, 7, 2.0, 4))
    warm = lin("#ff8f45") * (0.07 + 0.02 * breath(tau, 8, 6))
    return curtain * 0.95, lit(EMBER(0.25 + 0.5 * q), 0.8 * q), (warm, warm * 0.3, warm * 0.3)


def golden_hour(tau, _t):
    """Low sun through a light curtain, with folds that move in the draught. The brightest mood."""
    lean = X + 0.16 * Y + 1.5 * waves(X, Y, tau, 11, 26, 2)
    fold = 0.5 + 0.5 * np.sin(2 * np.pi * (lean / 8.5 + 0.22 * waves(X, Y, tau, 12, 30, 2)) + 2 * np.pi * tau)
    sun = np.exp(-(((X - 12.5 - 4 * math.sin(2 * np.pi * tau)) / 9.5) ** 2 + ((Y - 11) / 10.5) ** 2))
    v = 0.30 + 0.24 * fold + 0.38 * sun * (0.55 + 0.45 * fold)
    curtain = lit(HONEY(v + 0.05 * waves(X, Y, tau, 14, 9, 3)), 0.26 + 0.74 * smooth(0.25, 0.95, v)) * 0.83
    f = 0.5 + 0.5 * waves(S, LINE, tau, 15, 1.7, 2)
    side = lin("#ff9d5c") * 0.34
    return curtain, lit(HONEY(0.38 + 0.42 * f), 0.55 + 0.45 * f), (WARM * 0.62, side, side)


def velvet(tau, _t):
    """Heavy folds in plum, raspberry and apricot. For guests."""
    f = ((0.95 * X - 0.34 * Y + 1.9 * waves(X, Y, tau, 71, 24, 2)) / 7.6 + 2 * tau) % 1
    rise = np.where(f < 0.72, f / 0.72, (1 - f) / 0.28)
    tone = 0.06 + 0.52 * (0.5 + 0.5 * waves(X, Y, tau, 73, 26, 2)) + 0.26 * rise
    strips = lit(SILK(0.08 + 0.78 * (0.5 + 0.5 * waves(S, LINE, tau, 74, 2.1, 3))), 0.6 + 0.4 * waves(S, LINE, tau, 75, 1.3, 3))
    g = breath(tau, 76, 3)
    lamps = lin("#ffa878") * 0.24, SILK(0.25 + 0.15 * g) * 0.42, SILK(0.70 - 0.12 * g) * 0.36
    return lit(SILK(tone), 0.11 + 0.80 * smooth(0, 1, rise) ** 1.3), strips, lamps


def lagoon(tau, _t):
    """The net of light that the sun draws on the bottom of warm, shallow water."""
    x, y = X + 1.1 * waves(X, Y, tau, 21, 12, 3), Y + 1.1 * waves(X, Y, tau, 22, 12, 3)
    net = np.maximum(1 - borders(x, y, tau, 23, 6.4) / 1.9, 0) * (0.55 + 0.45 * waves(X, Y, tau, 24, 17, 3))
    v = np.clip(np.maximum(0.255, 0.27 + 0.10 * waves(X, Y, tau, 25, 18, 2) + 0.10 * H) + 0.66 * net, 0, 1)
    w = 0.34 + 0.12 * waves(S, LINE, tau, 27, 2.5, 2) + 0.5 * np.maximum(1 - borders(S * 9, LINE + 9, tau, 26, 9.0, 11) / 3.0, 0)
    g = breath(tau, 28, 4)
    lamps = WARM * 0.05, lin("#0a86b8") * (0.20 + 0.06 * g), lin("#12b3a6") * (0.20 - 0.06 * g)
    return lit(SEA(v), 0.66 + 0.34 * smooth(0.3, 0.95, v)), lit(SEA(w), 0.9 * (0.22 + 0.78 * w)), lamps


def meadow(tau, _t):
    """Wind moves through tall grass in slow waves, with fireflies above."""
    column = np.arange(20, dtype=np.float32)
    gust = 0.5 + 0.5 * np.sin(2 * np.pi * (column / 17 - 6 * tau) + 1.1 * waves(column, 0 * column, tau, 31, 12, 3))
    blades = np.random.default_rng(311).permutation(np.linspace(-2.6, 2.4, 20))  # each has its own height
    high = 10.4 + blades - 2.2 * gust + 1.2 * waves(column, 0 * column, tau, 32, 12, 2)
    at = np.clip(X - 1.5 * gust[None, :] * H, 0, 19)  # the wind bends them, more at the top
    low = at.astype(int)
    tip = high[low] * (1 - (at - low)) + high[np.minimum(low + 1, 19)] * (at - low)
    up = np.clip((19 - Y) / np.maximum(tip, 1), 0, 1)
    shine = (0.35 + 0.65 * gust[None, :]) * up**1.6
    curtain = lit(LEAF(0.37 + 0.13 * up + 0.42 * shine), np.clip(Y - 18 + tip, 0, 1) * (0.78 + 0.22 * shine))
    for k, height in enumerate((2.2, 5.6, 3.6, 7.0, 1.8, 4.8, 6.6, 2.8, 5.2)):
        r = np.random.default_rng(330 + k)
        a, b, c, d = (2 * np.pi * int(w) * tau + p for w, p in zip(r.integers(1, 4, 4), r.uniform(0, 2 * np.pi, 4), strict=True))
        x, y = 1.5 + 2.1 * k + 1.6 * math.sin(a) + 0.8 * math.sin(b), height + 1.3 * math.sin(c) + 0.7 * math.sin(d)
        curtain = np.maximum(curtain, dot(x, y) * lin("#e9ff6a") * smooth(0.45, 0.95, swing(tau, int(r.integers(9, 17)), r.random())))
    g = (0.5 + 0.5 * np.sin(2 * np.pi * (S / 3.4 - 6 * tau))) ** 2  # the same wind
    lamps = lin("#ffc070") * 0.17, lin("#7fa83a") * 0.10, lin("#ffcf6a") * 0.10
    return curtain, lit(LEAF(0.40 + 0.38 * g), 0.28 + 0.62 * g), lamps


def city(tau, _t):
    """Blurred city lights behind a wet window. Now and then, a drop runs down and takes their light along."""
    curtain = NIGHT(0.25 + 0.5 * (1 - H) + 0.25 * waves(X, Y, tau, 41, 18, 2)) * 0.5
    for i in range(13):
        r = np.random.default_rng(400 + i)
        size = r.uniform(1.5, 3.1)
        x = (i * 7.3 + r.uniform(0, 3)) % 20 + 1.4 * math.sin(2 * np.pi * (tau * r.integers(1, 3) + r.random()))
        y = 5 + (i * 5.7) % 13 + 0.9 * math.sin(2 * np.pi * (tau * r.integers(1, 3) + r.random()))
        on = smooth(0.12, 0.55, swing(tau, int(r.integers(2, 5)), r.random()))
        far = np.hypot(X - x, Y - y)
        disc = np.clip(size + 0.5 - far, 0, 1) * (0.68 + 0.32 * smooth(size - 1.3, size - 0.2, far))
        curtain = np.maximum(curtain, lit(SIGNS[i % 8], disc * on * (0.42 + 0.3 * r.random())))
    for i in range(18):
        r = np.random.default_rng(450 + i)
        start, lasts = T * (i + r.uniform(0, 0.7)) / 18, r.uniform(5, 9)
        age, column = (tau * T - start) % T, int(r.integers(0, 20))
        if age < lasts:
            p = age / lasts
            y = -1 + 22 * (p + 0.055 * math.sin(6 * np.pi * p))  # it stops and runs on
            run = 0.75 * np.clip(1 - np.abs(Y - y) / 0.967, 0, 1) + np.where((Y < y) & (Y > y - 4), 0.30 * (1 - (y - Y) / 4), 0)
            near = curtain[:, max(0, column - 2) : column + 3].max(axis=(0, 1))
            drop = lit(0.5 * near / max(float(near.max()), 1e-3) + 0.5 * lin("#a9c8ff"), run)
            curtain = np.where((X == column)[..., None], np.maximum(curtain, drop), curtain)
    strips = NIGHT(0.6 + 0.4 * waves(S, LINE, tau, 42, 1.5, 2)) * 0.8
    for i, colour in enumerate((SIGNS[0], SIGNS[2], SIGNS[3])):
        strips = strips + lit(colour, 0.55 * smooth(0.30, 0.85, waves(S + 3 * i, LINE, tau, 43 + i, 1.5, 2)))
    car = (tau * 4) % 1  # one passes in the street every half minute, and its light crosses the room
    if car < 0.36:
        strips = strips + lit(lin("#ffdca8"), 0.45 * np.exp(-(((S + 1.5 - 13 * smooth(0, 0.36, car)) / 0.75) ** 2)))
    return curtain, np.clip(strips, 0, 1), (WARM * 0.06, lin("#5a4bd6") * 0.10, lin("#ff9a3d") * 0.13)


def northern_lights(tau, _t):
    """Green and violet veils over a dark horizon, with a few stars."""
    curtain = np.zeros((20, 20, 3), np.float32)
    for i in range(16):
        r = np.random.default_rng(500 + i)
        star = np.array([0.75, 0.85, 1.0]) * (0.10 + 0.30 * swing(tau, int(r.integers(5, 12)), r.random()))
        curtain[int(r.integers(0, 15)), int(r.integers(0, 20))] += star
    for j, (foot, size, light) in enumerate(((13.5, 15, 1.0), (8.0, 12, 0.6))):
        up = foot + 3.4 * waves(X, 0 * X, tau, 51 + j, 17, 3) + 1.0 * waves(X, 0 * X, tau, 53 + j, 7, 5) - Y
        ray = 0.5 + 0.5 * waves(X + 0.25 * up, 0 * X, tau, 55 + j, 4.6, 6)
        veil = np.clip(up + 1, 0, 1) * np.exp(-np.maximum(up, 0) / (0.62 * size * (0.45 + 0.55 * ray)))
        p = veil * (0.35 + 0.65 * ray) * smooth(-0.55, 0.45, waves(X, 0 * X, tau, 57 + j, 24, 2)) * light
        curtain = np.maximum(curtain * (1 - 0.8 * p[..., None]), lit(POLAR(np.maximum(up, 0) / 12.5 + 0.10 * waves(X, Y, tau, 59, 16, 2)), p))
    h, q = 0.5 + 0.5 * waves(S, LINE, tau, 60, 2.2, 3), smooth(0.1, 0.9, 0.5 + 0.5 * waves(S, LINE, tau, 61, 1.2, 4))
    g = breath(tau, 62, 4)
    lamps = WARM * 0.04, lin("#4a35d8") * (0.13 + 0.05 * g), lin("#10b98f") * (0.13 - 0.05 * g)
    return curtain, lit(POLAR(0.8 * h), 0.14 + 0.72 * q), lamps


def rainbow(tau, _t):
    """All colours flow through the room, from the curtain along the strips."""
    bend = 2.6 * waves(X, Y, tau, 91, 24, 2)
    hue = (0.62 * X + 0.45 * (19 - Y) + bend) / 21 - 3 * tau
    sheen = 0.5 + 0.5 * np.sin(2 * np.pi * ((X - 0.7 * Y + 1.8 * waves(X, Y, tau, 92, 18, 2)) / 9.5 + 2 * tau))
    strips = lit(BOW((-S / 4.2 - 3 * tau) % 1), 0.62 + 0.28 * waves(S, LINE, tau, 93, 1.4, 3))
    first, second = (-0.30 - 3 * tau) % 1, (-0.45 - 3 * tau) % 1
    return lit(BOW(hue % 1), 0.17 + 0.62 * sheen**1.4), strips, (lin("#ffb98a") * 0.12, BOW(first) * 0.24, BOW(second) * 0.24)


def dusk(tau, _t):
    """Half an hour from sunset to stars to darkness. For falling asleep: at the end, everything is off."""
    p = min(1.0, tau / 0.97)
    u = p * (len(SKY) - 1)
    i = min(int(u), len(SKY) - 2)
    low, middle, high = ((1 - u + i) * lin(a) + (u - i) * lin(b) for a, b in zip(SKY[i], SKY[i + 1], strict=True))
    h = np.clip(H + 0.07 * waves(X, Y, tau, 81, 15, 30), 0, 1)[..., None]
    light = (1 - p) ** 0.5
    sky = np.where(h < 0.45, low + (middle - low) * h / 0.45, middle + (high - middle) * (h - 0.45) / 0.55)
    curtain = lit(sky, (0.72 + 0.28 * waves(X, Y * 3.2, tau, 82, 20, 25)) * (0.42 + 0.5 * light))
    sun = np.clip(3.4 - np.hypot(X - 13, Y - (13 + 23 * p)), 0, 1)[..., None]
    curtain = curtain * (1 - sun) + sun * lin("#ffdf9a")
    # The sky does not fade below what an LED can show, where it would go off all at once: its LEDs go out one after another.
    last = 0.56 + 0.24 * np.random.default_rng(899).random((20, 20, 1))
    least = np.maximum(1, 0.125 * smooth(last, last - 0.05, p) / np.maximum(curtain.max(axis=-1, keepdims=True), 1e-3))
    curtain = np.where(p < last, least * curtain, 0)
    for k in range(20):
        r = np.random.default_rng(800 + k)
        on = smooth(0.45 + 0.25 * r.random(), 0.72 + 0.2 * r.random(), p) * smooth(1.0, 0.94, p)
        star = np.array([1, 0.94, 0.85]) * on * (0.25 + 0.35 * swing(tau, int(r.integers(70, 140)), r.random()))
        curtain[int(r.integers(0, 17)), int(r.integers(0, 20))] += star
    goes = smooth(1.0, 0.86, p)
    w = (0.5 + 0.5 * waves(S, LINE, tau, 83, 2.2, 25))[:, None]
    strips = (low * w + middle * (1 - w)) * (0.12 + 0.75 * light) * goes
    lamps = lin("#ff9d55") * 0.34 * (1 - smooth(0, 0.6, p)), middle * 0.25 * light * goes, low * 0.25 * light * goes
    return np.clip(curtain, 0, 1) * 0.78 * goes, strips, lamps


CANDLES = (2, 14, 1.1), (5, 7, 0.95), (8, 17, 1.15), (11, 10, 1.0), (14, 16, 1.05), (16, 7, 0.95), (18, 13, 1.0)  # column, row, size


def candles(tau, _t):
    """Small flames float in the dark and flicker in the draught."""
    curtain = np.zeros((20, 20, 3), np.float32)
    for k, (x, y, size) in enumerate(CANDLES):
        r = np.random.default_rng(1000 + k)
        draught = 0.9 * waves(np.array([x]), np.array([y]), tau, 101, 14, 14)[0] + 0.35 * flicker(tau, r, 30, 120)
        light = 0.84 + 0.13 * flicker(tau, r) + 0.06 * draught
        high = 5.0 * size * (1 + 0.10 * flicker(tau, r, 20, 90))
        up = (y + 0.6 - Y) / high  # 0 at the wick, 1 at the tip
        wide = 1.3 * size * np.clip(np.minimum(up / 0.34, (1 - up) / 0.60), 0, 1) ** 0.85  # a drop: narrow at the wick, widest at a third
        side = np.abs(X - x - draught * np.clip(up, 0, 1) ** 1.5)
        flame = np.clip(wide + 0.5 - side, 0, 1) * (up > 0) * (up < 1.05)
        curtain = np.maximum(curtain, lit(FLAME(np.clip(0.97 - 0.58 * np.clip(up, 0, 1) - 0.20 * side, 0, 1)), flame * light))
    strips = np.zeros((CELLS, 3))
    for k in range(29):  # tea lights on a shelf: a warm pool of light under each, and nearly dark between them
        r = np.random.default_rng(1100 + k)
        at, light = (k + 0.5) * 10 / 29 + r.uniform(-0.09, 0.09), 0.72 + 0.16 * flicker(tau, r)
        pool = np.exp(-(((S - at) / 0.115) ** 2))
        strips = np.maximum(strips, lit(FLAME(0.30 + 0.42 * pool), (0.07 + 0.93 * pool) * light * r.uniform(0.7, 1)))
    shiver = [0.9 + 0.10 * flicker(tau, np.random.default_rng(1200 + k), 12, 70) for k in range(3)]
    return np.clip(curtain, 0, 1), strips, tuple(lin(c) * much * s for c, much, s in zip(("#ff9a48", "#ff7a26", "#ff8a36"), (0.17, 0.09, 0.09), shiver, strict=True))


def shooting_stars(tau, _t):
    """A clear night sky. Now and then, a star falls."""
    curtain = HEAVEN(np.clip(1 - H + 0.16 * waves(X, Y, tau, 111, 22, 2), 0, 1))
    placed = []
    for k in range(34):
        r = np.random.default_rng(1300 + k)
        while True:  # two neighbours would look like a line
            y, x = int(r.integers(0, 20)), int(r.integers(0, 20))
            if all(max(abs(y - b), abs(x - a)) > 1 for b, a in placed):
                break
        placed.append((y, x))
        twinkle = 0.35 + 0.65 * swing(tau, int(r.integers(6, 22)), r.random())
        star = lin(("#fff4e0", "#cfe0ff", "#ffd9b0")[k % 3]) * (0.20 + 0.55 * r.random() ** 2) * twinkle
        curtain[y, x] = np.maximum(curtain[y, x], star)
    strips = HEAVEN(0.45 + 0.35 * waves(S, LINE, tau, 112, 2.4, 2)) * 0.6
    for k in range(46):
        r = np.random.default_rng(1400 + k)
        strips[int(r.integers(0, CELLS))] += lin("#dfe8ff") * 0.34 * swing(tau, int(r.integers(5, 16)), r.random()) ** 3
    for k in range(9):  # every 13 seconds or so, each from another place, down to the left or to the right
        r = np.random.default_rng(1500 + k)
        since = (tau * T - T * (k + 0.15 + 0.6 * r.random()) / 9) % T
        way, slope, fast = (-1 if k % 2 else 1), r.uniform(0.38, 0.72), 13.5
        x0, y0 = (r.uniform(-1, 7) if way > 0 else r.uniform(12, 20)), r.uniform(0.5, 7)
        if since < 3.2:
            long = math.hypot(1, slope)
            along = ((X - x0) * way + (Y - y0) * slope) / long
            aside = np.abs(-(X - x0) * way * slope + (Y - y0)) / long
            head = min(since * fast, 15.5)
            goes = smooth(1.45, 0.95, since)  # the head burns out, and its trail fades behind it
            ago = since - along / fast
            trail = np.where((along >= -0.3) & (along <= head), np.exp(-np.maximum(ago, 0) / 0.42), 0) * np.clip(1.15 - aside, 0, 1)
            point = np.clip(1 - np.hypot(along - head, aside) / 1.25, 0, 1) * goes
            curtain = np.maximum(curtain, lit(lin("#8fb4ff"), 0.62 * trail) + lit(lin("#fffaf0"), point))
            far = np.exp(-(((S - 10 * since / 1.9) / 0.34) ** 2)) * smooth(1.9, 1.2, since) * (k % 3 == 0)  # every third one crosses the room
            strips = strips + lit(lin("#b9d0ff"), 0.5 * far)
    return np.clip(curtain, 0, 1), np.clip(strips, 0, 1), (WARM * 0.04, lin("#3d5bd0") * 0.09, lin("#5a4bc8") * 0.08)


def dawn(tau, t):
    """Half an hour from darkness to a bright morning. The light rises slowly and stays."""
    p = min(1.0, t / (SLOW_S - T))  # the last two minutes are a loop, and so is every movement
    small = t / T
    u = smooth(0, 1, p) * 0.35 + p * 0.65
    u *= len(MORNING) - 1
    i = min(int(u), len(MORNING) - 2)
    low, middle, high = ((1 - u + i) * lin(a) + (u - i) * lin(b) for a, b in zip(MORNING[i], MORNING[i + 1], strict=True))
    h = np.clip(H + 0.06 * waves(X, Y, small, 121, 15, 2), 0, 1)[..., None]
    sky = np.where(h < 0.45, low + (middle - low) * h / 0.45, middle + (high - middle) * (h - 0.45) / 0.55)
    curtain = lit(sky, (0.80 + 0.20 * waves(X, Y * 3, small, 122, 20, 2)) * (0.45 + 0.47 * p))
    first = 0.06 + 0.24 * np.random.default_rng(1600).random((20, 20, 1)) * (0.45 + 0.55 * H[..., None])  # the LEDs near the horizon wake first
    least = np.maximum(1, 0.125 * smooth(first, first + 0.05, p) / np.maximum(curtain.max(axis=-1, keepdims=True), 1e-3))
    curtain = np.where(p > first, least * curtain, 0)
    for k in range(20):
        r = np.random.default_rng(800 + k)  # the stars of dusk
        star = np.array([1, 0.94, 0.85]) * smooth(0.42, 0.12 + 0.15 * r.random(), p) * (0.22 + 0.30 * swing(small, int(r.integers(4, 9)), r.random()))
        curtain[int(r.integers(0, 17)), int(r.integers(0, 20))] += star * smooth(0, 0.01, p)
    rise = smooth(0.42, 1.0, p)
    sun = np.clip(3.3 - np.hypot(X - 6.5, Y - (22.5 - 15.5 * rise)), 0, 1)[..., None]
    curtain = curtain * (1 - sun) + sun * (lin("#ffb35a") * (1 - rise) + lin("#ffe9b0") * rise)
    w = (0.5 + 0.5 * waves(S, LINE, small, 123, 2.2, 2))[:, None]
    comes = smooth(0.05, 1.0, p)
    strips = (low * w + middle * (1 - w)) * (0.95 * comes)
    warm = lin("#ff7a2a") * (1 - p) + lin("#ffd3a0") * p
    return np.clip(curtain, 0, 1), strips, (warm * 0.95 * smooth(0.18, 1, p) ** 1.3, low * 0.75 * comes, middle * 0.75 * comes)


MOODS = {  # in the order of the page, with the colours of its button
    "embers": ("Embers", embers, ("#2a0300", "#a81c04", "#ff6a14", "#ffb45a")),
    "candles": ("Candles", candles, ("#2a0a00", "#a8400c", "#ffa53a", "#ffe2a0")),
    "golden_hour": ("Golden hour", golden_hour, ("#a8400c", "#f08a24", "#ffb257", "#ff9c86")),
    "velvet": ("Velvet", velvet, ("#4a0a6b", "#c8146a", "#ff4a4a", "#ff9a3c")),
    "lagoon": ("Lagoon", lagoon, ("#021a52", "#047f97", "#1fd6c0", "#b4fbec")),
    "meadow": ("Meadow", meadow, ("#0b4a22", "#2f8f2a", "#9dbf2e", "#ffd24d")),
    "city": ("City after rain", city, ("#0a1038", "#ff3f7d", "#ffae45", "#26c9d9")),
    "northern_lights": ("Northern lights", northern_lights, ("#10e6b4", "#1aa0ee", "#6f45f5", "#c43bd0")),
    "shooting_stars": ("Shooting stars", shooting_stars, ("#050a2e", "#16246e", "#3d3a9c", "#cfe0ff")),
    "rainbow": ("Rainbow", rainbow, ("#ff2d3a", "#ffc61f", "#12c9b4", "#2a86ff", "#d433d6")),
    "dusk": ("Dusk", dusk, ("#ffad4d", "#e0455a", "#5a2a86", "#0c1348")),
    "dawn": ("Dawn", dawn, ("#1b1a5c", "#a83a86", "#ff8a4a", "#ffe2a0", "#8cc8ff")),
}


# ------------------------------------------------------------------- the files
def for_curtain(pictures):
    """What the curtain gets for pictures as a screen shows them: the eye sees its dim LEDs brighter. An LED that is too faint stays off."""
    top = pictures.max(axis=-1, keepdims=True)
    return np.rint(np.where(top < FAINTEST, 0, pictures) * (top / 255) ** (SCREEN_TO_CURTAIN - 1)).astype(np.uint8)


def load(pictures):
    """What each picture asks of the curtain's wires: LEDs far from the cable count more (levels.h in the firmware)."""
    place = np.arange(1, 21)
    way = place * (40 - place) / 40
    strands = pictures.astype(float).sum(axis=(1, 3))
    return np.maximum(strands.sum(axis=1), strands @ (way**3 / np.mean(way**3)))


def make(mood):
    name, paint, colours = MOODS[mood]
    slow = mood in ("dusk", "dawn")
    seconds, curtain_fps, lamps_fps = (SLOW_S, SLOW_FPS, SLOW_FPS) if slow else (LOOP_S, CURTAIN_FPS, LAMPS_FPS)
    if mood == "shooting_stars":
        curtain_fps = lamps_fps = 15.0  # a falling star moves by one LED from picture to picture
    repeats = {"dusk": None, "dawn": SLOW_S - LOOP_S}.get(mood, 0.0)  # the second at which the loop begins. None: the mood ends in the dark
    count, moments = round(seconds * curtain_fps), round(seconds * lamps_fps)
    raw = np.clip(np.stack([paint(n / count, n / curtain_fps)[0] for n in range(count)]), 0, 1) * 255
    most = float(load(for_curtain(raw)).max())
    if most > MOST_LOAD:  # one brightness for the whole mood, so that the curtain never pumps
        raw *= (MOST_LOAD / most) ** (1 / SCREEN_TO_CURTAIN)
    pictures = for_curtain(raw)
    light = np.stack([np.concatenate([strips, np.stack(lamps)]) for _, strips, lamps in (paint(n / moments, n / lamps_fps) for n in range(moments))])
    body = pictures.tobytes() + np.rint(255 * np.sqrt(np.clip(light, 0, 1))).astype(np.uint8).tobytes()
    head = {"id": mood, "name": name, "about": paint.__doc__, "colours": colours, "seconds": seconds, "repeats": repeats}
    head |= {"curtain_fps": curtain_fps, "lamps_fps": lamps_fps, "cells": CELLS}
    packed = json.dumps(head).encode()
    (HOME / "ambience").mkdir(exist_ok=True)
    (HOME / "ambience" / f"{mood}.csam").write_bytes(b"CSAM\x01" + len(packed).to_bytes(4, "big") + packed + zlib.compress(body, 9))
    steps = np.abs(np.diff(raw, axis=0)).mean(axis=(1, 2, 3)) * curtain_fps
    seam = np.abs(raw[-1] - raw[round((repeats or 0) * curtain_fps)]).mean() * curtain_fps
    return f"{mood:16s} {(HOME / 'ambience' / f'{mood}.csam').stat().st_size // 1000:4d} kB  load {load(pictures).max():6.0f}  change a second {steps.mean():.1f}, most {steps.max():.1f}, at the seam {seam:.1f}"


if __name__ == "__main__":
    wanted = [name for name in sys.argv[1:] if name in MOODS] or list(MOODS)
    with ProcessPoolExecutor(8) as pool:
        for line in pool.map(make, wanted):
            print(line, flush=True)
    (HOME / "ambience" / "order.json").write_text(json.dumps(list(MOODS)) + "\n")
