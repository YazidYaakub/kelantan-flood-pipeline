"""Turns a run's results into the pictures and numbers the web page shows."""

import json
import shutil
from pathlib import Path

import duckdb
import numpy as np
import rasterio
from rasterio.io import MemoryFile

from flood import river
from flood.area import CELL, Area
from flood.reached import Places
from flood.run import DRY, FLOODED, PERMANENT_WATER

GUESS = (255, 176, 59)
LAND, SEEN, WATER = (22, 27, 31), (48, 58, 64), (17, 42, 62)
FLOOD = (64, 178, 255)


def build(area: Area, places: Places, out: Path, site: Path) -> None:
    results = json.loads((out / "results.json").read_text())
    data = site / "data"
    shutil.rmtree(data, ignore_errors=True)
    whole = [p for p in results["passes"] if not p["partial"]]
    peak = max(whole, key=lambda p: p["hectares"]["flooded"])
    views = {}
    for name, (row, col, height, width, scale) in _views(area).items():
        window = rasterio.windows.Window(col, row, width, height)
        folder = data / name
        folder.mkdir(parents=True)
        seen = np.zeros((height // scale, width // scale))
        for p in whole:
            with rasterio.open(out / "flood_map" / f"{p['day']}.tif") as f:
                cells = f.read(1, window=window)
            wet = _share(cells == FLOODED, scale)
            seen = np.maximum(seen, _share(np.isin(cells, (DRY, FLOODED)), scale))
            # A pixel holds many Cells. Its strength says how much of it is under water.
            alpha = np.where(wet > 0, 60 + 195 * np.sqrt(wet), 0)
            _picture(folder / f"{p['day']}.webp", FLOOD, alpha)
            water = _share(cells == PERMANENT_WATER, scale)
        with rasterio.open(out / "land" / "land_cover.tif") as f:
            on_land = _share(~np.isin(f.read(1, window=window), (0, 80)), scale) > 0.5
        base = np.where((seen > 0.5)[..., None], SEEN, LAND)
        base = np.where((water > 0.4)[..., None] | ~on_land[..., None], WATER, base)
        _picture(folder / "land.webp", base, None)
        box = area.left + col * CELL, area.top - row * CELL
        views[name] = {
            "width": width // scale,
            "height": height // scale,
            "districts": _outlines(places, area, box, scale),
        }
    if results["model"]:
        _guess(area, out, data, results["model"]["guess"]["day"])
    names = ("area", "places", "too_small", "cells", "model", "seconds")
    keep = {k: results[k] for k in names}
    keep["river"] = river.flow(sorted({p["monsoon"] for p in whole}))
    dataset = {k: v for k, v in results["dataset"].items() if k != "made_from"}
    page = {**keep, "dataset": dataset, "passes": whole, "peak": peak["day"], "views": views}
    (data / "results.json").write_text(json.dumps(page, separators=(",", ":")) + "\n")


def _guess(area: Area, out: Path, data: Path, day: str) -> None:
    """The model's Guess, on the same ground as the first view."""
    name, (row, col, height, width, scale) = next(iter(_views(area).items()))
    with rasterio.open(out / "guess.tif") as f:
        cells = f.read(1, window=rasterio.windows.Window(col, row, width, height))
    there = _share(cells != 255, scale)
    total = _share(np.where(cells == 255, 0, cells / 100), scale)
    chance = np.divide(total, there, out=np.zeros_like(total), where=there > 0)
    # As strong as the Guess, and fainter where few of the pixel's Cells could be judged.
    alpha = 255 * chance * np.sqrt(there)
    _picture(data / name / "guess.webp", GUESS, alpha)


def _views(area: Area) -> dict:
    """The part of the grid each view shows, and how many Cells make one pixel."""
    if area.name == "kelantan":
        return {"north": (0, 5_600, 7_200, 9_000, 6), "state": (0, 0, 18_816, 14_816, 16)}
    return {"north": (0, 0, area.height, area.width, 4)}


def _share(cells: np.ndarray, scale: int) -> np.ndarray:
    rows, cols = cells.shape[0] // scale, cells.shape[1] // scale
    blocks = cells[: rows * scale, : cols * scale].reshape(rows, scale, cols, scale)
    return blocks.mean(axis=(1, 3))


def _picture(file: Path, colour, alpha: np.ndarray | None) -> None:
    if alpha is None:
        bands = np.moveaxis(np.asarray(colour, "uint8"), -1, 0)
    else:
        bands = np.stack(
            [*(np.full(alpha.shape, c, "uint8") for c in colour), alpha.astype("uint8")]
        )
    profile = {"width": bands.shape[2], "height": bands.shape[1], "count": len(bands)}
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", dtype="uint8", photometric="RGB", **profile) as f:
            f.write(bands)
        with memory.open() as f:
            rasterio.shutil.copy(f, file, driver="WEBP", QUALITY=80, LOSSLESS="NO")
    file.with_suffix(".webp.aux.xml").unlink(missing_ok=True)


def _outlines(places: Places, area: Area, corner: tuple, scale: int) -> list[dict]:
    """District borders as drawing instructions, in the view's pixels."""
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    left, top = corner
    size = scale * CELL
    rows = db.execute(f"""
        WITH moved AS (
            SELECT name, ST_SimplifyPreserveTopology(ST_Affine(
                ST_Transform(geometry, 'OGC:CRS84', '{area.crs}'),
                {1 / size}, 0, 0, {1 / size}, {-left / size}, {-top / size}), 0.8) AS shape
            FROM read_parquet('{places.districts}'))
        SELECT name, ST_AsSVG(shape, false, 0), ST_X(ST_PointOnSurface(shape)),
            ST_Y(ST_PointOnSurface(shape)) FROM moved ORDER BY name""").fetchall()
    return [{"name": n, "path": path, "x": round(x), "y": round(-y)} for n, path, x, y in rows]
