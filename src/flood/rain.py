"""Daily rainfall over Kelantan from CHIRPS, one small file per day."""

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
LONGEST = 30  # days of rain looked at before a Pass


def fetch(passes: list[date], folder: Path) -> list[date]:
    """Saves the rain of the days before each Pass. Returns the days not published yet."""
    days = sorted({p - timedelta(n) for p in passes for n in range(1, LONGEST + 1)})
    wanted = _absent(days, folder)
    folder.mkdir(parents=True, exist_ok=True)
    for year in sorted({d.year for d in wanted}):
        for kind in KINDS:
            missing = [
                d for d in wanted if d.year == year and not (folder / f"{d}.parquet").exists()
            ]
            if not missing:
                continue
            listed = _open(f"{SOURCE}/{kind}/{year}/").decode()
            files = {f[-14:-4]: f for f in re.findall(r'href="([^"]+\.tif)"', listed)}
            for day in missing:
                if name := files.get(f"{day:%Y.%m.%d}"):
                    source = f"/vsicurl/{SOURCE}/{kind}/{year}/{name}"
                    _patiently(partial(_save, source, day, folder))
    return _absent(wanted, folder)


def _absent(days: list[date], folder: Path) -> list[date]:
    return [d for d in days if not (folder / f"{d}.parquet").exists()]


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
    write(rows, folder / f"{day}.parquet")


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
