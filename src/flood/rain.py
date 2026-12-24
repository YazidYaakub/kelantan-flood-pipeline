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
KINDS = ("final/sat", "prelim/sat")  # the final figures come out weeks later
KELANTAN = (101.2, 4.5, 102.7, 6.4)
BACKUP_SOURCE = "https://archive-api.open-meteo.com/v1/archive"
BACKUP = ".backup.parquet"
BACKUP_STEP = 0.25  # degrees between the points asked for
LONGEST = 30  # days of rain looked at before a Pass


def fetch(passes: list[date], folder: Path) -> list[date]:
    """Saves the rain of the days before each Pass. Returns the days not published yet."""
    days = sorted({p - timedelta(n) for p in passes for n in range(1, LONGEST + 1)})
    wanted = _absent(days, folder)
    folder.mkdir(parents=True, exist_ok=True)
    for year in sorted({d.year for d in wanted}):
        for kind in KINDS:
            missing = [d for d in wanted if d.year == year and not file_of(d, folder).exists()]
            if not missing:
                continue
            listed = _open(f"{SOURCE}/{kind}/{year}/").decode()
            files = {f[-14:-4]: f for f in re.findall(r'href="([^"]+\.tif)"', listed)}
            for day in missing:
                if name := files.get(f"{day:%Y.%m.%d}"):
                    source = f"/vsicurl/{SOURCE}/{kind}/{year}/{name}"
                    _patiently(partial(_save, source, day, folder))
                    file_of(day, folder, backup=True).unlink(missing_ok=True)
    late = _absent(wanted, folder)
    try:
        _fill(late, folder)
    except OSError as e:  # those Passes then go without, and are listed
        print(f"no backup rain either: {e}")
    return late


def _absent(days: list[date], folder: Path) -> list[date]:
    return [d for d in days if not file_of(d, folder).exists()]


def file_of(day: date, folder: Path, backup: bool = False) -> Path:
    return folder / f"{day}{BACKUP if backup else '.parquet'}"


def _save(source: str, day: date, folder: Path) -> None:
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
    write(rows, file_of(day, folder))


def _fill(days: list[date], folder: Path) -> None:
    """Gives each square of the CHIRPS map the backup rain of the nearest point."""
    if not days:
        return
    squares = duckdb.sql(
        f"SELECT DISTINCT west, south, east, north FROM '{folder}/20*[0-9].parquet'"
    ).fetchall()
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
    when = f"start_date={min(days)}&end_date={max(days)}"
    answers = json.loads(_open(f"{BACKUP_SOURCE}?{places}&daily=precipitation_sum&{when}"))
    fell = [
        dict(zip(a["daily"]["time"], a["daily"]["precipitation_sum"], strict=True)) for a in answers
    ]
    middle = [((w + e) / 2, (s + n) / 2) for w, s, e, n in squares]
    nearest = [int(np.argmin((lon - x) ** 2 + (lat - y) ** 2)) for x, y in middle]
    for day in days:
        if all(point.get(str(day)) is not None for point in fell):
            rows = [
                (day, *sq, float(fell[i][str(day)])) for sq, i in zip(squares, nearest, strict=True)
            ]
            write(rows, file_of(day, folder, backup=True))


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


def _open(url: str) -> bytes:
    def ask() -> bytes:
        with urllib.request.urlopen(url, timeout=90) as response:
            return response.read()

    return _patiently(ask)


def _patiently(ask):
    """Asks again after a pause: the server is often busy, and then refuses or times out."""
    for wait in (5, 20, 60, 120, 300):
        try:
            return ask()
        except (OSError, rasterio.errors.RasterioIOError) as e:
            print(f"the rain server failed, asking again in {wait} s: {e}", flush=True)
            time.sleep(wait)
    return ask()
