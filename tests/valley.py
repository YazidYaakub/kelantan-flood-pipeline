"""A made-up valley whose flood risk is known: the lower, the wetter.

120 by 120 Cells. A river runs south through the middle. The ground rises to both sides, and
falls a little to the south. Everything the flood risk map reads is written here by hand.
"""

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import planted
from planted import AREA, SIZE, write
from rasterio.warp import transform

from flood import history, rain, relief
from flood.reached import Places

RIVER = 60  # column
FOREST = np.s_[0:120, 100:120]
RICE = np.s_[0:60, 30:50]
# How far from the river the water came, in Cells, after how much rain in the week before.
PASSES = {
    date(2018, 11, 20): (25, 210),
    date(2018, 11, 26): (45, 10),  # wide water in a dry week: farm water
    date(2019, 11, 20): (20, 280),  # sealed
    date(2020, 11, 20): (15, 210),
    date(2021, 11, 20): (20, 210),
    date(2022, 11, 20): (15, 280),  # sealed
    date(2023, 11, 20): (25, 280),
    date(2024, 11, 20): (20, 210),
}


def height() -> np.ndarray:
    rows, cols = np.mgrid[:SIZE, :SIZE]
    return (abs(cols - RIVER) * 0.4 + (SIZE - rows) * 0.05).astype("float32")


def make(folder: Path) -> tuple[Places, Path, Path]:
    """Returns the places, the folder with rain, and the outputs of the steps before."""
    out, water = folder / "out", folder / "rain"
    cols = np.mgrid[:SIZE, :SIZE][1]
    away = abs(cols - RIVER)
    cover = np.full((SIZE, SIZE), 30, "uint8")
    cover[RICE], cover[FOREST] = 40, 10
    ground = height()
    layers = {
        "height": ground,
        "slope": np.full_like(ground, 2),
        "river_metres": (away * 10).astype("float32"),
        "above_river": (away * 0.4).astype("float32"),
        "above_surroundings": (away * 0.4 - 10).astype("float32"),
        "land_cover": cover,
    }
    for name, values in layers.items():
        write(out / "land" / f"{name}.tif", values)
    relief.make(AREA, [write(folder / "height.tif", ground)], out, margin=0)

    for day, (reach, _) in PASSES.items():
        found = (away < reach).astype("uint8")
        found[FOREST] = 255
        found[:, RIVER - 1 : RIVER + 2] = 2
        write(out / "flood_map" / f"{day}.tif", found, nodata=255)
        (out / "passes").mkdir(exist_ok=True)
        facts = {"day": str(day), "monsoon": day.year, "partial": False}
        (out / "passes" / f"{day}.json").write_text(json.dumps(facts))

    for day in PASSES:
        history.count(AREA, out, day.year)

    middle = AREA.left + SIZE * 5, AREA.top - SIZE * 5
    (lon,), (lat,) = transform(AREA.crs, "EPSG:4326", *([v] for v in middle))
    square = lon - 0.05, lat - 0.05, lon + 0.05, lat + 0.05
    # Two dry neighbours, and between them one with no value, as at sea.
    east = square[0] + 0.1, square[1], square[2] + 0.1, square[3]
    north = square[0], square[1] + 0.1, square[2], square[3] + 0.1
    water.mkdir()
    for day, (_, week) in PASSES.items():
        for n in range(1, 8):
            before = day - timedelta(n)
            file = rain.file_of(before, water, ".final.parquet")
            if not file.exists():
                rain.write(
                    [(before, *square, week / 7), (before, *east, 0), (before, *north, 0)], file
                )
    return planted.places(folder), water, out
