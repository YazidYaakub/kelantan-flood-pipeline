"""Makes the Flood map of one Pass by comparing it with the Dry image."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
from rasterio.enums import Resampling
from scipy import ndimage

from flood import raster
from flood.area import CELL, Area
from flood.reached import Places, reached

DRY, FLOODED, PERMANENT_WATER, UNKNOWN = 0, 1, 2, 255

# VH limits were fixed before any comparison with the Reference flood map. VV was added after
# the first one showed wet fields mapped as flood; its limit is a textbook value, not a fitted one.
LOW_SIGNAL = {"vh": -20, "vv": -15}  # dB: open water looks dark in both, wet fields only in VH
CLEAR_DROP = -3  # dB: half the usual strength
DRY_SEASON = (8, 9, 10)  # months, just before the Monsoon
SMOOTHING = 5  # Cells
ALWAYS_WATER = 75  # percent of the time it was water, 1984 to 2020
EVEN_OUT = 9  # Cells
HIDDEN = (10, 50, 95)  # land cover: trees, buildings, mangroves. Radar cannot see under them
WHOLE = 0.95  # share of the Area a Pass must cover to be counted
SMALLEST = 50  # Cells, half a hectare
STEEP = 10  # degrees: hillsides cast radar shadows that look like water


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


def images_for(inputs: Inputs, day: date) -> tuple[list[Image], list[Image]]:
    """A Pass's own images, and those of its Dry image: same Direction, same year."""
    after = [i for i in inputs.images if i.day == day]
    direction = after[0].direction
    dry = [
        i
        for i in inputs.images
        if i.direction == direction and i.day.year == day.year and i.day.month in DRY_SEASON
    ]
    return after, dry


def run(area: Area, inputs: Inputs, day: date, out: Path, database: str) -> dict:
    after, dry_images = images_for(inputs, day)
    dry_days = sorted({i.day for i in dry_images})
    flooded = np.ones((area.height, area.width), bool)
    seen, judged = flooded.copy(), flooded.copy()
    for kind, low in LOW_SIGNAL.items():
        now = decibels(strength(area, after, day, kind))
        dry = [strength(area, dry_images, d, kind) for d in dry_days]
        usual = decibels(np.nanmedian(dry, axis=0))
        flooded &= (now < low) & (now - usual < CLEAR_DROP)
        seen &= ~np.isnan(now)
        judged &= ~np.isnan(now) & ~np.isnan(usual)
    flooded = without_specks(flooded)
    result = np.where(flooded, FLOODED, DRY).astype("uint8")
    ground = raster.read(area, inputs.height)
    steepness = slope(ground)
    cover = raster.read(area, inputs.land_cover, Resampling.nearest)
    for name, values in (("height", ground), ("slope", steepness), ("land_cover", cover)):
        raster.write(area, out / "land" / f"{name}.tif", values, nodata=float("nan"))
    hidden = np.isin(cover, HIDDEN)
    result[hidden & ~flooded] = UNKNOWN
    result[raster.read(area, inputs.water_seen, Resampling.nearest) >= ALWAYS_WATER] = (
        PERMANENT_WATER
    )
    result[~judged] = UNKNOWN
    result[steepness > STEEP] = UNKNOWN
    raster.write(area, out / "flood_map" / f"{day}.tif", result, nodata=UNKNOWN)
    names = {"dry": DRY, "flooded": FLOODED, "permanent_water": PERMANENT_WATER, "unknown": UNKNOWN}
    return {
        "day": str(day),
        "direction": after[0].direction,
        "dry_days": [str(d) for d in dry_days],
        "covered": float(seen.mean()),
        "partial": bool(seen.mean() < WHOLE),
        "hectares": {n: int((result == v).sum()) * CELL**2 / 10_000 for n, v in names.items()},
        "agreement": agreement(area, result, inputs.reference[day]),
        **reached(area, result == FLOODED, inputs.places, str(day), out, database),
    }


def agreement(area: Area, ours: np.ndarray, reference: Reference) -> dict:
    """How far two Flood maps overlap, in hectares, on Cells both can judge."""
    theirs = raster.read(area, reference.flooded, Resampling.nearest)
    excluded = raster.read(area, reference.excluded, Resampling.nearest)
    judged = np.isin(ours, (DRY, FLOODED)) & ~np.isnan(theirs) & (excluded == 0)
    counts = {
        "judged": judged,
        "both": judged & (ours == FLOODED) & (theirs == 1),
        "only_ours": judged & (ours == FLOODED) & (theirs == 0),
        "only_reference": judged & (ours == DRY) & (theirs == 1),
    }
    hectares = {name: int(cells.sum()) * CELL**2 / 10_000 for name, cells in counts.items()}
    either = hectares["both"] + hectares["only_ours"] + hectares["only_reference"]
    return {**hectares, "overlap": hectares["both"] / either if either else None}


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
