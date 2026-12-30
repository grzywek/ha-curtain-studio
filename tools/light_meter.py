"""How much light songs give a room, and how much of a song it is dark: the numbers of docs/adr/034, calculated from the files.

    PYTHONPATH=. .venv/bin/python tools/light_meter.py room.json songs/*/lights.cslt --lamps shelf,trough --darkness 0,70

Each lights file needs its `choreography.csch` beside it. `room.json` is a room file (docs/room-file.md) with the lumens and the strength of each lamp.
For each mode and Darkness, it prints the medians of all songs: the light of the curtain and of the lamps in lumens, the light of the brightest
moments, and the share of a song in which the room is dark (less than 5 % of those).
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from custom_components.curtain_studio import darkness, moods
from custom_components.curtain_studio.choreography import FPS, PICTURE_BYTES, bar_times, beats_of, read_file
from custom_components.curtain_studio.lamps import STRENGTH, brightest
from custom_components.curtain_studio.lights_file import SHARES, LightsFile, read

SEEN = (0.30, 0.60, 0.10)  # how much red, green and blue add to what the eye calls bright
CURTAIN_LUMENS, LAMP_LUMENS = 60, 400  # where the room file says nothing
SQUARES = bytes(round(255 * share) for share in SHARES)


def light(data: bytes) -> float:
    """The mean light of some cells in linear bytes, from 0 to 1."""
    return sum(part * sum(data[c::3]) for c, part in enumerate(SEEN)) / (len(data) / 3 * 255)


def meter(file: LightsFile, header: dict, pictures: bytes, mode: str, dark: int, lights: dict[str, dict], chosen: list[str]) -> tuple[float, ...]:
    """One song in one mode: the median of the curtain and of the lamps, the brightest moments, and the dark share."""
    design, beats, duration = file.modes[mode], [float(t) for t in beats_of(header)["times"]], header["song"]["duration"]
    if design.picture_count:
        pictures = moods.own_pictures(design, len(pictures) // PICTURE_BYTES)
    song = darkness.Song(pictures, beats, bar_times(header), duration, file.parts)
    plays, pictures = darkness.shaped_lamps(design, song, dark), darkness.shaped_curtain(design, song, dark)
    curtain_lumens = next((one.get("lumens", CURTAIN_LUMENS) for one in lights.values() if one["kind"] == "curtain"), CURTAIN_LUMENS)
    curtain, lamps = [], []
    for n in range(len(pictures) // PICTURE_BYTES):
        curtain.append(curtain_lumens * light(pictures[n * PICTURE_BYTES : (n + 1) * PICTURE_BYTES]))
        moment = min(plays.count - 1, int(n / FPS * plays.fps))
        lamps.append(sum(
            lights[name].get("lumens", LAMP_LUMENS) * brightest({"strength": lights[name].get("strength", STRENGTH), "party": lights[name].get("party")}, mode)
            * light(bytes(plays.moment(moment, file.by_id[name])).translate(SQUARES))
            for name in chosen if name in file.by_id
        ))
    together = [a + b for a, b in zip(curtain, lamps, strict=True)]
    peak = statistics.quantiles(together, n=100)[98]
    return statistics.median(curtain), statistics.median(lamps), peak, sum(value < 0.05 * peak for value in together) / len(together)


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("room", type=Path)
    ask.add_argument("lights", type=Path, nargs="+")
    ask.add_argument("--lamps", default="", help="ids from the room file, separated by commas; all strips and spots that the songs name if missing")
    ask.add_argument("--modes", default="normal,party")
    ask.add_argument("--darkness", default="0,60,70", help="from 0 to 100, separated by commas")
    given = ask.parse_args()
    lights = {one["id"]: one for one in json.loads(given.room.read_text())["lights"]}
    songs = [(read(path.read_bytes()), *read_file((path.parent / "choreography.csch").read_bytes())) for path in given.lights]
    print("mode     darkness   curtain    lamps   brightest   dark")
    for mode in given.modes.split(","):
        for dark in map(int, given.darkness.split(",")):
            found = [
                meter(file, header, pictures, mode, dark, lights, given.lamps.split(",") if given.lamps else [one for one in file.by_id if one in lights])
                for file, header, pictures in songs if mode in file.modes
            ]
            curtain, lamps, peak, share = (statistics.median(values) for values in zip(*found, strict=True))
            print(f"{mode:8} {dark:8} {curtain:9.1f} {lamps:8.1f} {peak:11.0f} {share:6.0%}")


if __name__ == "__main__":
    main()
