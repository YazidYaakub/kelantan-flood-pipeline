"""How often each Cell flooded in the Monsoons before a given one."""

from pathlib import Path

import numpy as np
import rasterio

from flood import raster
from flood.area import Area
from flood.pipeline import summaries
from flood.run import DRY, FLOODED, UNKNOWN


def count(area: Area, out: Path, monsoon: int) -> None:
    """Counts, for one Monsoon, how often each Cell was judged and how often it was flooded."""
    shape = area.height, area.width
    judged, flooded = np.zeros(shape, "uint8"), np.zeros(shape, "uint8")
    for day in days_of(out, monsoon):
        with rasterio.open(out / "flood_map" / f"{day}.tif") as f:
            found = f.read(1)
        judged += (found == FLOODED) | (found == DRY)
        flooded += found == FLOODED
    folder = out / "counts"
    raster.write(area, folder / f"{monsoon}-judged.tif", judged, nodata=None)
    raster.write(area, folder / f"{monsoon}-flooded.tif", flooded, nodata=None)


def before(area: Area, out: Path, monsoon: int) -> list[int]:
    """Writes what percent of the earlier Passes flooded each Cell. Returns their Monsoons."""
    shape = area.height, area.width
    judged, flooded = np.zeros(shape, "uint16"), np.zeros(shape, "uint16")
    earlier = sorted(
        m
        for f in (out / "counts").glob("*-judged.tif")
        if (m := int(f.name.split("-")[0])) < monsoon
    )
    for m in earlier:
        for total, kind in ((judged, "judged"), (flooded, "flooded")):
            with rasterio.open(out / "counts" / f"{m}-{kind}.tif") as f:
                total += f.read(1)
    percent = np.full(shape, UNKNOWN, "uint8")
    some = judged > 0
    percent[some] = np.round(100 * flooded[some] / judged[some])
    raster.write(area, out / "history" / f"{monsoon}.tif", percent, nodata=UNKNOWN)
    return earlier


def days_of(out: Path, monsoon: int) -> list[str]:
    """The whole Passes of a Monsoon."""
    return [
        day for day, p in summaries(out).items() if p["monsoon"] == monsoon and not p["partial"]
    ]
