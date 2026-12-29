"""The curtain's pictures in the lighting modes (docs/adr/033)."""

from __future__ import annotations

import random

import pytest

from custom_components.curtain_studio import moods
from custom_components.curtain_studio.choreography import FPS, PICTURE_BYTES
from custom_components.curtain_studio.moods import CALM, NORMAL, PARTY, Mood


def pictures(values: list[int]) -> bytes:
    return b"".join(bytes([v]) * PICTURE_BYTES for v in values)


def shown(data: bytes) -> list[int]:
    return [data[n * PICTURE_BYTES] for n in range(len(data) // PICTURE_BYTES)]


def test_calm_spreads_a_flash_over_a_second() -> None:
    """The owner on 2026-12-29: in calm, no sharp changes while people sit and talk."""
    calm = shown(moods.soften(pictures([0] * 30 + [255] + [0] * 30)))
    assert max(calm) <= 255 * moods.CALM_SHARE / 16 + 1
    assert sum(1 for v in calm if v) == 16


def test_calm_never_jumps_and_keeps_its_share_of_the_light() -> None:
    calm = shown(moods.soften(pictures([200] * 30 + [0] * 30)))
    assert calm[0] == pytest.approx(200 * moods.CALM_SHARE, abs=1) and calm[-1] == 0
    assert max(abs(a - b) for a, b in zip(calm, calm[1:], strict=False)) <= 200 * moods.CALM_SHARE / 16 + 1


def test_calm_is_the_mean_of_each_value_by_itself() -> None:
    """Large integers calculate the 1200 values of a picture at once: none may leak into its neighbour."""
    rng = random.Random(3)
    data = bytes(rng.choice((0, 7, 128, 255)) for _ in range(40 * PICTURE_BYTES))
    calm = moods.soften(data)
    for n, i in ((0, 0), (5, 1199), (20, 600), (39, 3)):
        around = [data[min(max(k, 0), 39) * PICTURE_BYTES + i] for k in range(n - 8, n + 8)]
        assert calm[n * PICTURE_BYTES + i] == sum(around) * 11 // 256
    assert moods.soften(b"") == b""


def test_two_pictures_are_mixed_value_by_value() -> None:
    a, b = bytes(range(256)), bytes(reversed(range(256)))
    assert moods.mixed(a, b, 0) == a and moods.mixed(a, b, 1) == b
    assert all(abs(m - (x + (y - x) * 0.25)) <= 1 for m, x, y in zip(moods.mixed(a, b, 0.25), a, b, strict=True))


def test_another_mode_takes_over_within_a_second() -> None:
    now = shown(moods.changed(pictures([0] * 60), pictures([240] * 60), 20.4))
    assert now[:20] == [0] * 20 and now[20 + FPS :] == [240] * (40 - FPS)
    steps = [b - a for a, b in zip(now[19:], now[20 : 21 + FPS], strict=False)]
    assert all(10 <= step <= 20 for step in steps)
    assert shown(moods.changed(pictures([0] * 5), pictures([240] * 5), 9)) == [0] * 5


def test_a_scene_becomes_calm_and_comes_back() -> None:
    mood, frame = Mood(), [200] * PICTURE_BYTES
    assert mood.picture(frame, 0.0, NORMAL) is frame
    calm = [mood.picture(frame if k % 2 else [0] * PICTURE_BYTES, k / FPS, CALM)[0] for k in range(1, 90)]
    late = calm[45:]
    assert max(late) - min(late) < 20 and max(late) < 130  # it changes from 0 to 200 with every picture
    for k in range(90, 90 + 2 * FPS):
        out = mood.picture(frame, k / FPS, NORMAL)
    assert out is frame


def test_a_scene_swells_with_the_beats_in_party_only() -> None:
    frame, beats = [200] * PICTURE_BYTES, [k * 0.5 for k in range(40)]

    def light(mode: str, times: list[float], when: list[float]) -> list[int]:
        mood = Mood()
        return [mood.picture(frame, t, mode, when, t)[0] for t in times]

    times = [k / FPS for k in range(3 * FPS)]
    party = light(PARTY, times, beats)
    assert max(party[FPS:]) >= 195 and min(party[FPS:]) == pytest.approx(200 * moods.LOW, abs=2)
    assert light(NORMAL, times, beats) == [200] * len(times)
    assert light(PARTY, times, []) == [200] * len(times)  # nobody knows the beats


def test_a_fast_song_swells_at_most_three_times_a_second() -> None:
    mood, beats = Mood(), [k * 0.2 for k in range(100)]
    light = [mood.picture([200] * PICTURE_BYTES, k / 60, PARTY, beats, k / 60)[0] for k in range(60, 60 * 6)]
    ups = sum(1 for a, b in zip(light, light[1:], strict=False) if b - a > 20)
    assert ups <= 3 * 5
