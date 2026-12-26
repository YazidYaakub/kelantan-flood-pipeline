"""The shape of the land: where water gathers, and where the ground is hollow or round.

Worked out on 30 metre squares, as fine as the height data really is, and for a wider area than
the map, because rivers bring water in from outside it.
"""

from pathlib import Path

import duckdb
import numpy as np
import pyflwdir
import rasterio
from affine import Affine
from rasterio import features
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from scipy import ndimage
from shapely import wkb

from flood import raster
from flood.area import CELL, Area
from flood.reached import Places

SIDE = 30  # metres
AROUND = 33  # squares, about a kilometre
FAR = 5_000  # metres: beyond this the nearest river says little
MARGIN = 30_000  # metres around the map
EVEN_OUT = 3  # squares: the even bare ground is known only roughly
EVEN_OUT_BENDS = 9  # squares, 270 metres: bends are far more sensitive to that
FLATTEST = 0.001  # metres up per metre: keeps the index finite
NO_BEND = 0.005  # metres up per metre. On flatter ground a bend is only noise
SHARPEST = 5  # hundredths per metre. A sharper turn than every 20 metres is noise


def make(area: Area, bare: list[str], places: Places, out: Path, margin: int = MARGIN) -> None:
    """`bare` holds heights without trees and buildings, or towns and forests look safe."""
    ground, place = _ground(area, bare, margin)
    river = _rivers(area, places, ground.shape, place)
    layers = {
        "height": lambda: ground,
        "slope": lambda: np.degrees(np.arctan(_steepness(ground))),
        "above_surroundings": lambda: above_surroundings(ground),
        "above_river": lambda: above_river(ground, river),
        "wetness": lambda: wetness(ground, place),
        "curvature": lambda: curvature(ground),
    }
    unknown = np.isnan(ground)
    nearest = ndimage.distance_transform_edt(unknown, return_distances=False, return_indices=True)
    for name, work in layers.items():
        # Gaps, as over water, take the nearest value.
        values = work()[tuple(nearest)].astype("float32")
        raster.write(area, out / "risk" / f"{name}.tif", _on_cells(area, values, place), np.nan)


def above_surroundings(ground: np.ndarray) -> np.ndarray:
    """Metres above the mean of the kilometre around."""
    known = ~np.isnan(ground)
    total, count = (
        ndimage.uniform_filter(v.astype("float32"), AROUND) for v in (np.nan_to_num(ground), known)
    )
    return ground - total / np.maximum(count, 1 / AROUND**2)


def above_river(ground: np.ndarray, river: np.ndarray) -> np.ndarray:
    """Metres above the nearest river or canal. Far from any, metres above the sea."""
    river = river & ~np.isnan(ground)
    if not river.any():
        return ground
    away, nearest = ndimage.distance_transform_edt(~river, return_indices=True)
    return np.where(away * SIDE < FAR, ground - ground[tuple(nearest)], ground)


def wetness(ground: np.ndarray, place: Affine) -> np.ndarray:
    """The topographic wetness index: high where much land drains through a gentle slope."""
    known = ~np.isnan(ground)
    filled = np.where(known, ground, -9999).astype("float32")
    flow = pyflwdir.from_dem(filled, nodata=-9999, transform=place, latlon=False)
    drains = flow.upstream_area(unit="m2")  # its own square included
    slope = np.maximum(_steepness(ground), FLATTEST)
    index = np.log(np.maximum(drains, SIDE**2) / SIDE / slope)
    return np.where(known, index, np.nan).astype("float32")


def curvature(ground: np.ndarray) -> np.ndarray:
    """Plan curvature, in hundredths per metre: below zero in hollows, where water comes
    together, and above zero on ridges. Flat ground has none."""
    even = _even(ground, EVEN_OUT_BENDS)
    zy, zx = np.gradient(even, SIDE)
    zyy, zyx = np.gradient(zy, SIDE)
    _, zxx = np.gradient(zx, SIDE)
    steep = zx**2 + zy**2
    bend = -(zxx * zy**2 - 2 * zyx * zx * zy + zyy * zx**2)
    flat = steep < NO_BEND**2
    turn = 100 * bend / np.where(flat, 1, steep) ** 1.5
    return np.where(flat, 0, np.clip(turn, -SHARPEST, SHARPEST)).astype("float32")


def _steepness(ground: np.ndarray) -> np.ndarray:
    down, across = np.gradient(_even(ground, EVEN_OUT), SIDE)
    return np.hypot(down, across)


def _rivers(area: Area, places: Places, shape: tuple, place: Affine) -> np.ndarray:
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    lines = db.execute(
        f"""SELECT ST_AsWKB(ST_Transform(geometry, 'OGC:CRS84', '{area.crs}'))
        FROM read_parquet('{places.rivers}') WHERE class IN ('river', 'canal')"""
    ).fetchall()
    shapes = [wkb.loads(bytes(line)) for (line,) in lines]
    return features.rasterize(shapes, shape, transform=place, all_touched=True).astype(bool)


def _even(ground: np.ndarray, squares: int) -> np.ndarray:
    return ndimage.uniform_filter(np.nan_to_num(ground), squares)


def _ground(area: Area, height: list[str], margin: int) -> tuple[np.ndarray, Affine]:
    left, top = area.left - margin, area.top + margin
    rows, cols = (-(-(n * CELL + 2 * margin) // SIDE) for n in (area.height, area.width))
    place = Affine(SIDE, 0, left, 0, -SIDE, top)
    ground = np.full((rows, cols), np.nan, "float32")
    for file in height:
        with (
            rasterio.open(file) as src,
            WarpedVRT(
                src,
                crs=area.crs,
                transform=place,
                width=cols,
                height=rows,
                resampling=Resampling.average,
                dtype="float32",
                nodata=float("nan"),
            ) as vrt,
        ):
            values = vrt.read(1)
        ground = np.where(np.isnan(ground), values, ground)
    return ground, place


def _on_cells(area: Area, values: np.ndarray, place: Affine) -> np.ndarray:
    """Every Cell takes the value of the square its middle lies in."""
    x = area.left + (np.arange(area.width) + 0.5) * CELL
    y = area.top - (np.arange(area.height) + 0.5) * CELL
    cols, rows = ((x - place.c) // SIDE).astype(int), ((place.f - y) // SIDE).astype(int)
    return np.round(values, 2)[np.ix_(rows, cols)]
