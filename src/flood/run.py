"""Makes the Flood map of one Pass by comparing it with the Dry image."""

import time
import warnings
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
from rasterio import features
from rasterio.enums import Resampling
from scipy import ndimage
from shapely import wkb

from flood import raster
from flood.area import CELL, Area
from flood.reached import Places, reached
from flood.season import DRY_SEASON, monsoon_of

DRY, FLOODED, PERMANENT_WATER, UNKNOWN = 0, 1, 2, 255

# VH limits were fixed before any comparison with the Reference flood map. VV was added after
# the first one showed wet fields mapped as flood; its limit is a textbook value, not a fitted one.
LOW_SIGNAL = {"vh": -20, "vv": -15}  # dB: open water looks dark in both, wet fields only in VH
CLEAR_DROP = -3  # dB: half the usual strength
SMOOTHING = 5  # Cells
ALWAYS_WATER = 75  # percent of the time it was water, 1984 to 2020
EVEN_OUT = 9  # Cells
HIDDEN = (10, 50, 95)  # land cover: trees, buildings, mangroves. Radar cannot see under them
MARGIN = 128  # Cells around a block, so its edges come out the same as the middle
FAR = 5_000  # metres: beyond this the exact distance to a river says little
WHOLE = 0.95  # share of the Area a Pass must cover to be counted
SMALLEST = 50  # Cells, half a hectare
STEEP = 10  # degrees: hillsides cast radar shadows that look like water
COARSE = 10  # Cells: how wet the ground looks is kept per 100 metres, as single Cells are grainy
AROUND = 11  # of those squares, about a kilometre
NO_SIGNAL = -32768
SURROUNDINGS = 101  # Cells, about a kilometre


@dataclass(frozen=True)
class Image:
    name: str
    day: date
    direction: str
    vh: str  # the radar image comes in two types
    vv: str
    version: str = ""  # when it was processed: a corrected image has the same name, but is newer


@dataclass(frozen=True)
class Reference:
    """The Reference flood map of the same Pass."""

    flooded: list[str]
    excluded: list[str]  # where its makers say radar cannot tell


@dataclass(frozen=True)
class Inputs:
    images: list[Image]
    height: list[str]
    land_cover: list[str]
    water_seen: list[str]
    reference: dict[date, Reference]
    places: Places


def images_for(images: list[Image], day: date) -> tuple[list[Image], list[Image]]:
    """A Pass's own images, and those of its Dry image: same Direction, same Monsoon."""
    after = [i for i in images if i.day == day]
    direction = after[0].direction
    dry = [
        i
        for i in images
        if i.direction == direction and i.day.year == monsoon_of(day) and i.day.month in DRY_SEASON
    ]
    return after, dry


def run(area: Area, inputs: Inputs, day: date, out: Path, database: str) -> dict:
    began = time.monotonic()
    after, dry = images_for(inputs.images, day)
    inside = covered_by(area, inputs.places.districts)  # the rest is sea or a neighbour's land
    result = np.full(inside.shape, UNKNOWN, "uint8")
    drops = np.full(inside.shape, NO_SIGNAL, "int16")
    seen = 0
    agreed = Counter()
    for block, place, trim, _ in area.blocks(MARGIN):
        if not inside[place].any():
            continue
        found, visible, drop = flood_map(block, inputs, day, after, dry)
        drops[place] = np.where(np.isnan(drop), NO_SIGNAL, np.clip(drop, -30, 30) * 10)[trim]
        found[trim][~inside[place]] = UNKNOWN
        result[place] = found[trim]
        seen += int((visible[trim] & inside[place]).sum())
        agreed.update(agreement(block, found, trim, inputs.reference[day]))
    raster.write(area, out / "flood_map" / f"{day}.tif", result, nodata=UNKNOWN)
    raster.write(area, out / "signal" / f"{day}.tif", coarse_signal(drops), nodata=NO_SIGNAL)
    del drops
    raster.write(area, out / "nearby" / f"{day}.tif", flooded_nearby(result), nodata=UNKNOWN)
    names = {"dry": DRY, "flooded": FLOODED, "permanent_water": PERMANENT_WATER}
    cells = {name: int((result == value).sum()) for name, value in names.items()}
    cells["unknown"] = int(inside.sum()) - sum(cells.values())
    either = agreed["both"] + agreed["only_ours"] + agreed["only_reference"]
    covered = seen / int(inside.sum())
    mapped = time.monotonic()
    places = reached(area, result == FLOODED, inputs.places, str(day), out, database)
    return {
        "day": str(day),
        "monsoon": monsoon_of(day),
        "direction": after[0].direction,
        "images": len(after),
        "dry_images": len(dry),
        "dry_days": sorted({str(i.day) for i in dry}),
        "covered": covered,
        "partial": covered < WHOLE,
        "hectares": {name: hectares(n) for name, n in cells.items()},
        "agreement": {
            **{name: hectares(n) for name, n in agreed.items()},
            "overlap": agreed["both"] / either if either else None,
        },
        **places,
        "seconds": {
            "map": round(mapped - began, 1),
            "reached": round(time.monotonic() - mapped, 1),
        },
    }


def hectares(cells: int) -> float:
    return cells * CELL**2 / 10_000


def covered_by(area: Area, file: str, where: str = "true", touched: bool = False) -> np.ndarray:
    """Which Cells lie under the shapes in a file."""
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    shapes = db.execute(
        f"""SELECT ST_AsWKB(ST_Transform(geometry, 'OGC:CRS84', '{area.crs}'))
        FROM read_parquet('{file}') WHERE {where}"""
    ).fetchall()
    return features.rasterize(
        [wkb.loads(bytes(s)) for (s,) in shapes],
        out_shape=(area.height, area.width),
        transform=area.transform,
        all_touched=touched,
        dtype="uint8",
    ).astype(bool)


def flood_map(block: Area, inputs: Inputs, day: date, after, dry) -> tuple[np.ndarray, ...]:
    """The Flood map of a block, which of its Cells the satellite saw, and how many dB stronger
    than usual their VH signal is. Wet ground is weaker."""
    flooded = np.ones((block.height, block.width), bool)
    seen, judged = flooded.copy(), flooded.copy()
    drop = {}
    for kind, low in LOW_SIGNAL.items():
        now = decibels(strength(block, after, day, kind))
        before = [strength(block, dry, d, kind) for d in sorted({i.day for i in dry})]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # Cells no dry image covers
            usual = decibels(np.nanmedian(before, axis=0))
        drop[kind] = now - usual
        flooded &= (now < low) & (drop[kind] < CLEAR_DROP)
        seen &= ~np.isnan(now)
        judged &= ~np.isnan(now) & ~np.isnan(usual)
    flooded = without_specks(flooded)
    result = np.where(flooded, FLOODED, DRY).astype("uint8")
    cover = raster.read(block, inputs.land_cover, Resampling.nearest)
    result[np.isin(cover, HIDDEN) & ~flooded] = UNKNOWN
    water_seen = raster.read(block, inputs.water_seen, Resampling.nearest)
    result[water_seen >= ALWAYS_WATER] = PERMANENT_WATER
    result[~judged] = UNKNOWN
    result[slope(raster.read(block, inputs.height)) > STEEP] = UNKNOWN
    return result, seen, drop["vh"]


def coarse_signal(drops: np.ndarray) -> np.ndarray:
    """The mean of every 100 metre square, in tenths of a dB."""
    there = drops != NO_SIGNAL
    total, count = squares(np.where(there, drops, 0)), squares(there)
    mean = np.full(total.shape, NO_SIGNAL, "int16")
    np.floor_divide(total, count, out=mean, where=count > 0, casting="unsafe")
    return spread(mean, drops.shape)


def flooded_nearby(found: np.ndarray) -> np.ndarray:
    """What percent of the judged ground within about half a kilometre is flooded."""
    wet = squares(found == FLOODED).astype("float32")
    judged = squares((found == FLOODED) | (found == DRY)).astype("float32")
    wet, judged = (ndimage.uniform_filter(v, AROUND, mode="constant") for v in (wet, judged))
    some = judged * AROUND**2 >= 0.5  # at least one judged Cell
    percent = np.full(wet.shape, UNKNOWN, "uint8")
    percent[some] = np.clip(np.round(100 * wet[some] / judged[some]), 0, 100)
    return spread(percent, found.shape)


def squares(values: np.ndarray) -> np.ndarray:
    """Adds up every 100 metre square. The last ones may be cut off by the edge."""
    rows, cols = (np.arange(0, n, COARSE) for n in values.shape)
    by_row = np.add.reduceat(values, rows, axis=0, dtype="int32")
    return np.add.reduceat(by_row, cols, axis=1)


def spread(values: np.ndarray, shape: tuple) -> np.ndarray:
    """Gives every Cell the value of its 100 metre square."""
    return values.repeat(COARSE, axis=0).repeat(COARSE, axis=1)[: shape[0], : shape[1]]


def land(area: Area, inputs: Inputs, out: Path) -> None:
    """What the ground is like on the Area's Cells. Saved layer by layer, to fit in memory."""

    def empty(value=np.nan, kind="float32"):
        return np.full((area.height, area.width), value, kind)

    def save(name: str, values: np.ndarray, nodata=float("nan")) -> None:
        if values.dtype == "float32":
            np.round(values, 1, out=values)  # finer than the sources are, and the files halve
        raster.write(area, out / "land" / f"{name}.tif", values, nodata)

    height, grids = empty(), {"slope": empty(), "above_surroundings": empty()}
    cover = empty(0, "uint8")
    for block, place, trim, _ in area.blocks(MARGIN):
        ground = raster.read(block, inputs.height)
        height[place] = ground[trim]
        grids["slope"][place] = slope(ground)[trim]
        even = np.nan_to_num(ground)
        above = even - ndimage.uniform_filter(even, SURROUNDINGS)
        grids["above_surroundings"][place] = above[trim]
        found = raster.read(block, inputs.land_cover, Resampling.nearest)
        cover[place] = np.nan_to_num(found[trim])
    save("land_cover", cover, nodata=0)
    save("height", height)
    for name in list(grids):
        save(name, grids.pop(name))
    del cover

    height = np.nan_to_num(height, copy=False)
    in_river = covered_by(area, inputs.places.rivers, "class IN ('river', 'canal')", touched=True)
    metres = empty(FAR)
    above_river = height.copy()  # far from any river: above the sea
    for _, place, trim, around in area.blocks(FAR // CELL):
        if (river := in_river[around]).any():
            cells, nearest = ndimage.distance_transform_edt(~river, return_indices=True)
            away = cells[trim] * CELL
            metres[place] = np.minimum(away, FAR)
            above = height[place] - height[around][tuple(nearest)][trim]
            above_river[place] = np.where(away < FAR, above, height[place])
    save("river_metres", metres)
    save("above_river", above_river)


def agreement(block: Area, ours: np.ndarray, trim: tuple, reference: Reference) -> dict[str, int]:
    """How many Cells two Flood maps agree on, among those both can judge."""
    theirs = raster.read(block, reference.flooded, Resampling.nearest)
    excluded = raster.read(block, reference.excluded, Resampling.nearest)
    judged = np.isin(ours, (DRY, FLOODED)) & ~np.isnan(theirs) & (excluded == 0)
    counts = {
        "judged": judged,
        "both": judged & (ours == FLOODED) & (theirs == 1),
        "only_ours": judged & (ours == FLOODED) & (theirs == 0),
        "only_reference": judged & (ours == DRY) & (theirs == 1),
    }
    return {name: int(cells[trim].sum()) for name, cells in counts.items()}


def strength(area: Area, images: list[Image], day: date, kind: str) -> np.ndarray:
    return raster.read(area, [getattr(i, kind) for i in images if i.day == day])


def decibels(values: np.ndarray) -> np.ndarray:
    """Radar images are grainy, so each Cell takes the middle value of its neighbours."""
    missing = np.isnan(values)
    if missing.all():
        return values
    # Fill gaps with the nearest Cell, or they would spread to their neighbours.
    nearest = ndimage.distance_transform_edt(missing, return_distances=False, return_indices=True)
    smooth = ndimage.median_filter(values[tuple(nearest)], SMOOTHING)
    smooth[missing] = np.nan
    return 10 * np.log10(np.maximum(smooth, 1e-6))


def slope(height: np.ndarray) -> np.ndarray:
    """In degrees. The height data includes trees and roofs, so it is evened out first."""
    height = ndimage.uniform_filter(height, EVEN_OUT)
    down, across = np.gradient(height, CELL)
    return np.degrees(np.arctan(np.hypot(down, across)))


def without_specks(flooded: np.ndarray) -> np.ndarray:
    patches, _ = ndimage.label(flooded, np.ones((3, 3)))
    size = np.bincount(patches.ravel())
    size[0] = 0  # the ground between patches
    return size[patches] >= SMALLEST
