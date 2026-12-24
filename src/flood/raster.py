"""Reads images onto an Area's Cells, and writes results."""

from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.shutil import copy
from rasterio.vrt import WarpedVRT

from flood.area import Area


def read(area: Area, files: list[str], resampling=Resampling.bilinear) -> np.ndarray:
    """Files that lie side by side, as one grid. Cells no file covers are NaN."""
    grid = np.full((area.height, area.width), np.nan, "float32")
    for file in files:
        with (
            rasterio.open(file) as src,
            WarpedVRT(
                src,
                crs=area.crs,
                transform=area.transform,
                width=area.width,
                height=area.height,
                resampling=resampling,
                dtype="float32",
                nodata=float("nan"),  # marks what lies outside the file, which it may not say
            ) as vrt,
        ):
            values = vrt.read(1)
        grid = np.where(np.isnan(grid), values, grid)
    return grid


def write(area: Area, file: Path, values: np.ndarray, nodata) -> None:
    """A Cloud Optimized GeoTIFF: readers can fetch just the part they need."""
    file.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        "driver": "GTiff",
        "width": area.width,
        "height": area.height,
        "count": 1,
        "dtype": values.dtype,
        "crs": area.crs,
        "transform": area.transform,
        "nodata": nodata,
    }
    with rasterio.MemoryFile() as memory:
        with memory.open(**profile) as f:
            f.write(values, 1)
        with memory.open() as f:
            copy(f, file, driver="COG", compress="DEFLATE", overview_resampling="nearest")


def keep(area: Area, source: str, file: Path, resampling: Resampling) -> str:
    """The Area's part of a remote image, saved once and reused."""
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        part = file.with_suffix(".part")
        with (
            rasterio.open(source) as src,
            WarpedVRT(
                src,
                crs=area.crs,
                transform=area.transform,
                width=area.width,
                height=area.height,
                resampling=resampling,
                dtype="float32",
                nodata=float("nan"),
            ) as vrt,
        ):
            copy(
                vrt,
                part,
                driver="GTiff",
                tiled=True,
                compress="ZSTD",
                predictor=3,
                sparse_ok=True,
                bigtiff="IF_SAFER",
                discard_lsb=12,  # radar is far noisier than what this drops
            )
        part.rename(file)
    return str(file)
