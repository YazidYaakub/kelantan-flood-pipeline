"""Turns a run's results into the pictures and numbers the web page shows."""

import json
import shutil
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import rasterio
from rasterio.io import MemoryFile

from flood import forecast, learn, models, rain, risk
from flood.area import CELL, Area
from flood.reached import Places
from flood.run import DRY, FLOODED, PERMANENT_WATER

CHANCE = (255, 176, 59)
HIGH, MODERATE, FIELDS = (232, 72, 72), (245, 183, 66), (120, 200, 120)
LAND, SEEN, WATER = (22, 27, 31), (48, 58, 64), (17, 42, 62)
FLOOD = (64, 178, 255)


def build(area: Area, places: Places, fell: Path, out: Path, site: Path) -> None:
    results = json.loads((out / "results.json").read_text())
    data = site / "data"
    whole = [p for p in results["passes"] if not p["partial"]]
    peak = max(whole, key=_flooded)
    views = _views(area)
    shutil.rmtree(data, ignore_errors=True)
    week = rain.week_before([date.fromisoformat(p["day"]) for p in whole], fell, places.districts)
    outlines = {}
    for name, view in views.items():
        (data / name).mkdir(parents=True)
        _land(out, data / name / "land.webp", view)
        row, col, height, width, scale = view
        outlines[name] = {
            "width": width // scale,
            "height": height // scale,
            "districts": _outlines(
                places, area, (area.left + col * CELL, area.top - row * CELL), scale
            ),
        }
        for p in shown(whole):
            _flood(out / "flood_map" / f"{p['day']}.tif", data / name / f"{p['day']}.webp", view)
    page = {
        "seconds": results["seconds"],
        "dataset": {k: v for k, v in results["dataset"].items() if k != "made_from"},
        "passes": [_short(p) | {"rain_week": week[date.fromisoformat(p["day"])]} for p in whole],
        "shown": [p["day"] for p in shown(whole)],
        "peak": peak["day"],
        "views": outlines,
        "forecast": _latest_forecast(out, data, views),
        "missed": _missed(out),
        "record": _record(out, data, views),
        "model": _model(out),
        "look_back": _look_back(out, data, views),
        "risk": _risk(out, data, views, results.get("risk")),
    }
    (data / "results.json").write_text(json.dumps(page, separators=(",", ":")) + "\n")


def shown(whole: list[dict]) -> list[dict]:
    """The Passes in the Replay: the largest flood of each Monsoon, and all of the latest one."""
    latest = max(p["monsoon"] for p in whole)
    largest = {}
    for p in whole:
        if p["monsoon"] not in largest or _flooded(p) > _flooded(largest[p["monsoon"]]):
            largest[p["monsoon"]] = p
    return [p for p in whole if p["monsoon"] == latest or largest[p["monsoon"]] is p]


def _flooded(p: dict) -> float:
    return p["hectares"]["flooded"]


def _short(p: dict) -> dict:
    names = "day monsoon hectares agreement districts images dry_images seconds".split()
    return {name: p[name] for name in names}


def _latest_forecast(out: Path, data: Path, views: dict) -> dict | None:
    if not (made := forecast.records(out)):
        return None
    record = made[-1]
    _chances(out / "forecasts" / record["issue_day"], data, views, "forecast", record["leads"])
    return record


def _missed(out: Path) -> list[str]:
    """Days without a Forecast, between the first and the latest."""
    made = [r["issue_day"] for r in forecast.records(out)]
    if not made:
        return []
    first, last = (date.fromisoformat(d) for d in (made[0], made[-1]))
    days = (first + timedelta(n) for n in range((last - first).days))
    return [str(d) for d in days if str(d) not in made and forecast.has_forecast(d)]


def _record(out: Path, data: Path, views: dict) -> list[dict]:
    """What was said before each Pass, and how it turned out."""
    log = learn.log(out)
    for entry in log[-learn.SHOWN :]:
        for scored in entry["forecasts"]:
            folder = out / "forecasts" / scored["issue_day"]
            lead = str(scored["lead"])
            if (folder / f"chance-{lead}.tif").exists():
                _chances(folder, data, views, f"said-{entry['day']}", [lead])
                scored["picture"] = True
    return log


def _model(out: Path) -> dict | None:
    if not (out / "model" / "choice.json").exists():
        return None
    in_use = models.load(out / "model" / "in_use.joblib")
    choice = json.loads((out / "model" / "choice.json").read_text())
    tested = {
        name: {k: t[k] for k in ("ranking", "all", "by_rain", "steady")}
        for name, t in choice["tested"].items()
    }
    return {
        "in_use": in_use.name,
        "trained_until": in_use.trained_until,
        "chosen": choice["chosen"],
        "learner": choice["learner"],
        "limit": choice["limit"],
        "tested": tested,
        "kept_aside": choice["kept_aside"],
    }


def _look_back(out: Path, data: Path, views: dict) -> dict | None:
    file = out / "look_back" / "score.json"
    if not file.exists():
        return None
    scored = json.loads(file.read_text())
    _chances(out / "look_back" / scored["issue_day"], data, views, "look-back", ["1"])
    return scored


def _risk(out: Path, data: Path, views: dict, found: dict | None) -> dict | None:
    if found and found["shown"]:
        for name, view in views.items():
            _levels(out, data / name, view)
    return found and {k: v for k, v in found.items() if k != "passes"}


def _levels(out: Path, folder: Path, view: tuple) -> None:
    """High and Moderate risk, fainter where it is only an estimate, and where the crops are."""
    row, col, height, width, scale = view
    window = rasterio.windows.Window(col, row, width, height)
    with rasterio.open(out / "risk" / "levels.tif") as f:
        levels = f.read(1, window=window)
    with rasterio.open(out / "land" / "land_cover.tif") as f:
        fields = _share((f.read(1, window=window) == risk.RICE) & (levels > 0), scale)
    colour, strength = np.zeros((*fields.shape, 3)), np.zeros(fields.shape)
    for level, its in ((risk.HIGH, HIGH), (risk.MODERATE, MODERATE)):
        for added, strong in ((0, 1), (risk.UNCHECKED, 0.5)):
            share = _share(levels == level + added, scale) * strong
            colour += share[..., None] * np.array(its)
            strength += share
    colour /= np.maximum(strength, 1e-6)[..., None]
    _picture(folder / "risk.webp", np.moveaxis(colour, -1, 0), 255 * np.sqrt(strength))
    _picture(folder / "fields.webp", FIELDS, 110 * np.sqrt(fields))


def _chances(folder: Path, data: Path, views: dict, name: str, leads) -> None:
    """How likely flooding is, as strong as the chance."""
    for view, (row, col, height, width, scale) in views.items():
        window = rasterio.windows.Window(col, row, width, height)
        for lead in leads:
            with rasterio.open(folder / f"chance-{lead}.tif") as f:
                cells = f.read(1, window=window)
            there = _share(cells != forecast.NO_CHANCE, scale)
            total = _share(np.where(cells == forecast.NO_CHANCE, 0, cells / 100), scale)
            chance = np.divide(total, there, out=np.zeros_like(total), where=there > 0)
            # Fainter where few of the pixel's Cells could ever be judged.
            _picture(data / view / f"{name}-{lead}.webp", CHANCE, 255 * chance * np.sqrt(there))


def _flood(source: Path, file: Path, view: tuple) -> None:
    row, col, height, width, scale = view
    with rasterio.open(source) as f:
        cells = f.read(1, window=rasterio.windows.Window(col, row, width, height))
    wet = _share(cells == FLOODED, scale)
    # A pixel holds many Cells. Its strength says how much of it is under water.
    _picture(file, FLOOD, np.where(wet > 0, 60 + 195 * np.sqrt(wet), 0))


def _land(out: Path, file: Path, view: tuple) -> None:
    """The ground: the sea and rivers, what radar can judge, and what it cannot."""
    row, col, height, width, scale = view
    window = rasterio.windows.Window(col, row, width, height)
    maps = sorted((out / "flood_map").glob("*.tif"))[-6:]  # both Directions are among them
    seen = np.zeros((height // scale, width // scale))
    for source in maps:
        with rasterio.open(source) as f:
            cells = f.read(1, window=window)
        seen = np.maximum(seen, _share(np.isin(cells, (DRY, FLOODED)), scale))
        water = _share(cells == PERMANENT_WATER, scale)
    with rasterio.open(out / "land" / "land_cover.tif") as f:
        on_land = _share(~np.isin(f.read(1, window=window), (0, 80)), scale) > 0.5
    base = np.where((seen > 0.5)[..., None], SEEN, LAND)
    base = np.where((water > 0.4)[..., None] | ~on_land[..., None], WATER, base)
    _picture(file, base, None)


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
            [
                *(np.broadcast_to(np.asarray(c, "uint8"), alpha.shape) for c in colour),
                alpha.astype("uint8"),
            ]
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
