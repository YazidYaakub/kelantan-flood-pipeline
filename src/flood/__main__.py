"""python -m flood 2024-11-29: the Flood map of the Kota Bharu area for one Pass."""

import json
import os
import sys
from datetime import date
from pathlib import Path

import rasterio

from flood.area import KOTA_BHARU
from flood.catalogue import fetch_inputs
from flood.run import run

DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")
day = date.fromisoformat(sys.argv[1])
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=4):
    summary = run(
        KOTA_BHARU,
        fetch_inputs(KOTA_BHARU, day, Path("data")),
        day,
        Path("out") / KOTA_BHARU.name,
        DATABASE,
    )
print(json.dumps(summary, indent=2))
