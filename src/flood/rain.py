"""Daily rainfall over Kelantan from CHIRPS, one small file per day.

CHIRPS comes out days or weeks late. Until then a day is filled in from Open-Meteo, a coarser
source that does not always agree, and its file says so.
"""

import json
import re
import time
import urllib.request
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import duckdb
import numpy as np
import rasterio
import rasterio.errors
from rasterio.windows import from_bounds

SOURCE = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily"
# How the files of each kind end, best first. The final figures come out weeks later.
KINDS = {"final/sat": ".final.parquet", "prelim/sat": ".prelim.parquet"}
KELANTAN = (101.2, 4.5, 102.7, 6.4)
BACKUP_SOURCE = "https://archive-api.open-meteo.com/v1/archive"
BACKUP = ".backup.parquet"
BACKUP_STEP = 0.25  # degrees between the points asked for
LONGEST = 30  # days of rain looked at before a Pass


def fetch(passes: list[date], folder: Path) -> list[date]:
    """Saves the rain of the days before each Pass. Returns the days CHIRPS does not have yet.

    Each day has one file, of the best kind there is. Final figures are never fetched again.
    """
    days = sorted({p - timedelta(n) for p in passes for n in range(1, LONGEST + 1)})
    folder.mkdir(parents=True, exist_ok=True)
    refused = None
    try:
        for kind, ending in KINDS.items():
            _fetch_kind(kind, ending, days, folder)
    except (OSError, rasterio.errors.RasterioIOError) as e:
        refused = e
        print(f"going on without the main rain server: {e}", flush=True)
    late = [d for d in days if not _has(d, folder)]
    if refused and not squares(folder):
        raise refused
    try:
        _fill(late, folder)
    except OSError as e:  # those Passes then go without, and are listed
        print(f"no backup rain either: {e}")
    return late


def _fetch_kind(kind: str, ending: str, days: list[date], folder: Path) -> None:
    """Fetches the days that have no file of this kind or a better one."""
    better = list(KINDS.values())[: list(KINDS).index(kind) + 1]
    wanted = [d for d in days if not any(file_of(d, folder, e).exists() for e in better)]
    for year in sorted({d.year for d in wanted}):
        listed = fetched(f"{SOURCE}/{kind}/{year}/").decode()
        files = {f[-14:-4]: f for f in re.findall(r'href="([^"]+\.tif)"', listed)}
        for day in (d for d in wanted if d.year == year):
            if name := files.get(f"{day:%Y.%m.%d}"):
                source = f"/vsicurl/{SOURCE}/{kind}/{year}/{name}"
                patiently(partial(_save, source, day, file_of(day, folder, ending)))
                for worse in {*KINDS.values(), BACKUP} - set(better):
                    file_of(day, folder, worse).unlink(missing_ok=True)


def _has(day: date, folder: Path) -> bool:
    return any(file_of(day, folder, ending).exists() for ending in KINDS.values())


def file_of(day: date, folder: Path, ending: str) -> Path:
    return folder / f"{day}{ending}"


def squares(folder: Path) -> list[tuple]:
    """The squares of the CHIRPS map, from any day it was fetched for."""
    own = (f for f in sorted(folder.glob("*.parquet")) if not f.name.endswith(BACKUP))
    if not (file := next(own, None)):
        return []
    return duckdb.sql(f"SELECT DISTINCT west, south, east, north FROM '{file}'").fetchall()


def week_before(days: list[date], folder: Path, districts: str) -> dict[date, float | None]:
    """Millimetres in the seven days before each day, on average over the districts' land. None
    if one of the seven is missing, because that must not look like dry weather."""
    asked = {day: [day - timedelta(n) for n in range(1, 8)] for day in days}
    files = {}
    for day in {d for week in asked.values() for d in week}:
        for ending in (*KINDS.values(), BACKUP):
            if (file := file_of(day, folder, ending)).exists():
                files[day] = str(file)
                break
    if not files:
        return dict.fromkeys(days)
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial")
    db.execute(
        f"""CREATE TABLE land AS SELECT ST_SetCRS(ST_Union_Agg(geometry), '') AS shape
        FROM read_parquet('{districts}')"""
    )
    fell = dict(
        db.execute(
            """WITH rain AS (FROM read_parquet($1)),
            inside AS (
                SELECT west, south FROM (SELECT DISTINCT west, south, east, north FROM rain), land
                WHERE ST_Intersects(shape, ST_MakeEnvelope(west, south, east, north))
            )
            SELECT day, avg(mm) FROM rain JOIN inside USING (west, south) GROUP BY day""",
            [list(files.values())],
        ).fetchall()
    )
    return {
        day: sum(fell[d] for d in week) if all(d in fell for d in week) else None
        for day, week in asked.items()
    }


def _save(source: str, day: date, file: Path) -> None:
    with rasterio.Env(
        GDAL_HTTP_MAX_RETRY=2,
        GDAL_HTTP_RETRY_DELAY=5,
        GDAL_HTTP_TIMEOUT=60,
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    ):
        with rasterio.open(source) as f:
            window = from_bounds(*KELANTAN, f.transform).round_offsets().round_lengths()
            values = f.read(1, window=window)
            t = f.window_transform(window)
    rows = [
        (day, t.c + c * t.a, t.f + (r + 1) * t.e, t.c + (c + 1) * t.a, t.f + r * t.e, float(mm))
        for (r, c), mm in np.ndenumerate(values)
        if mm >= 0  # the sea has no value
    ]
    write(rows, file)


def points(found: list[tuple]) -> tuple[str, list[int]]:
    """The points to ask Open-Meteo for, as part of its address, and which is nearest to each
    square of the CHIRPS map."""
    west, south, east, north = KELANTAN
    lon, lat = (
        axis.ravel()
        for axis in np.meshgrid(
            np.arange(west, east, BACKUP_STEP), np.arange(south, north, BACKUP_STEP)
        )
    )
    places = "&".join(
        f"{name}={','.join(f'{v:.3f}' for v in values)}"
        for name, values in (("latitude", lat), ("longitude", lon))
    )
    middle = [((w + e) / 2, (s + n) / 2) for w, s, e, n in found]
    return places, [int(np.argmin((lon - x) ** 2 + (lat - y) ** 2)) for x, y in middle]


def _fill(days: list[date], folder: Path) -> None:
    """Gives each square of the CHIRPS map the backup rain of the nearest point."""
    if not days:
        return
    places, nearest = points(found := squares(folder))
    when = f"start_date={min(days)}&end_date={max(days)}"
    answers = json.loads(fetched(f"{BACKUP_SOURCE}?{places}&daily=precipitation_sum&{when}"))
    fell = [
        dict(zip(a["daily"]["time"], a["daily"]["precipitation_sum"], strict=True)) for a in answers
    ]
    for day in days:
        if all(point.get(str(day)) is not None for point in fell):
            rows = [
                (day, *sq, float(fell[i][str(day)])) for sq, i in zip(found, nearest, strict=True)
            ]
            write(rows, file_of(day, folder, BACKUP))


def write(rows: list[tuple], file: Path) -> None:
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE rain (day DATE, west DOUBLE, south DOUBLE, "
        "east DOUBLE, north DOUBLE, mm DOUBLE)"
    )
    db.executemany("INSERT INTO rain VALUES (?, ?, ?, ?, ?, ?)", rows)
    part = file.with_suffix(".part")
    db.execute(f"COPY rain TO '{part}' (FORMAT parquet)")
    part.rename(file)


def fetched(url: str) -> bytes:
    def ask() -> bytes:
        with urllib.request.urlopen(url, timeout=90) as response:
            return response.read()

    return patiently(ask)


def patiently(ask):
    """Asks again after a pause: servers are sometimes busy, and then refuse or time out."""
    for wait in (5, 20, 60, 120, 300):
        try:
            return ask()
        except (OSError, rasterio.errors.RasterioIOError) as e:
            print(f"the server failed, asking again in {wait} s: {e}", flush=True)
            time.sleep(wait)
    return ask()
