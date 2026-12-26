"""Finds and saves public images for one Monsoon. No account needed."""

import json
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from functools import partial
from pathlib import Path

import duckdb
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds
from shapely import wkb
from shapely.geometry import shape
from shapely.ops import unary_union

from flood import raster
from flood.area import CELL, Area
from flood.overture import RELEASE
from flood.reached import Places
from flood.run import WHOLE, Image, Inputs, Reference
from flood.season import DRY_SEASON, span

API = "https://planetarycomputer.microsoft.com/api"
MICROSOFT = f"{API}/stac/v1"
COPERNICUS = "https://stac.eodc.eu/api/v1"  # the Global Flood Monitoring maps
DIRECTIONS = {"ascending": "north", "descending": "south"}
RADAR = "sentinel-1-rtc"
# Heights of the bare ground, without trees and buildings (GEDTM30). One file for the world, of
# which only the part that is needed is read.
BARE_GROUND = (
    "https://s3.opengeohub.org/global/dtm/v1.2/"
    "gedtm_rf_m_30m_s_20060101_20151231_go_epsg.4326.3855_v1.2.tif"
)


class Store:
    """Keeps the Area's part of every image it is asked for, so nothing is fetched twice."""

    def __init__(self, area: Area, folder: Path):
        self.area, self.folder = area, folder / area.name

    def keep(self, source: str, name: str = "", codes: bool = False) -> str:
        name = name or source.split("?")[0].rsplit("/", 1)[-1]
        # Codes, such as "10 is trees", must never be averaged.
        how = Resampling.nearest if codes else Resampling.bilinear
        for wait in (10, 60, 300, None):
            try:
                with rasterio.Env(
                    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                    GDAL_HTTP_MAX_RETRY=5,
                    GDAL_HTTP_RETRY_DELAY=5,
                ):
                    return raster.keep(self.area, source, self.folder / name, how)
            except rasterio.errors.RasterioError:
                if wait is None:
                    raise
                time.sleep(wait)
        raise AssertionError

    def files(self, collection: str, asset: str, codes: bool, when: str | None = None) -> list[str]:
        found = search(self.area, collection, when)
        # The key to Microsoft's files runs out, so each file asks for a fresh one.
        return [
            self.keep(f"{i['assets'][asset]['href']}?{token(collection)}", codes=codes)
            for i in found
        ]


def ground(area: Area, folder: Path) -> Inputs:
    """What does not change between Passes: the ground and what is on it."""
    store = Store(area, folder)
    return Inputs(
        images=[],
        height=store.files("cop-dem-glo-30", "data", codes=False),
        land_cover=store.files("esa-worldcover", "map", True, "2021-01-01/2021-12-31"),
        water_seen=store.files("jrc-gsw", "occurrence", codes=True),
        reference={},
        places=kept_places(folder),
    )


def listed(area: Area, year: int, direction: str, places: Places) -> tuple[list[Image], list[str]]:
    """The images there are of one Monsoon from one Direction, by address. Nothing is fetched.

    Also returns the days of Passes that cover too little of the Area to be used.
    """

    def image(item: dict) -> Image:
        facts, assets = item["properties"], item["assets"]
        # Older entries do not say when they were processed. The product name still tells two
        # corrections of the same image apart.
        version = f"{facts.get('s1:processing_datetime', '')} {_product(assets['vh']['href'])}"
        day = date.fromisoformat(facts["datetime"][:10])
        return Image(
            item["id"], day, direction, assets["vh"]["href"], assets["vv"]["href"], version
        )

    items, too_small = radar(area, year, direction, places)
    return [image(i) for i in items], too_small


def _product(address: str) -> str:
    return address.split("/")[-3]


def monsoon(area: Area, images: list[Image], days: list[date], folder: Path) -> Inputs:
    """Fetches everything needed to map these Passes."""
    inputs, store = ground(area, folder), Store(area, folder)

    def fetched(image: Image) -> Image:
        files = {
            kind: store.keep(f"{address}?{token(RADAR)}", f"{_product(address)}-{kind}.tif")
            for kind, address in (("vh", image.vh), ("vv", image.vv))
        }
        return replace(image, **files)

    with ThreadPoolExecutor(6) as pool:
        needed = [i for i in images if i.day in days or i.day.month in DRY_SEASON]
        needed = list(pool.map(fetched, needed))
        references = dict(zip(days, pool.map(partial(official_map, store), days), strict=True))
    return replace(inputs, images=needed, reference=references)


def official_map(store: Store, day: date) -> Reference:
    maps = [i["assets"] for i in search(store.area, "GFM", whole_day(day), COPERNICUS)]
    # A few recent ones do not say yet where they cannot judge, so they cannot be compared.
    maps = [m for m in maps if "exclusion_mask" in m]
    return Reference(
        flooded=[store.keep(m["ensemble_flood_extent"]["href"], codes=True) for m in maps],
        excluded=[store.keep(m["exclusion_mask"]["href"], codes=True) for m in maps],
    )


def official_grids(area: Area, folder: Path, day: date) -> tuple[np.ndarray, np.ndarray]:
    """What the Copernicus map says of every Cell, and where it could not judge."""
    found = official_map(Store(area, folder), day)
    return tuple(raster.read(area, f, Resampling.nearest) for f in (found.flooded, found.excluded))


def radar(area: Area, year: int, direction: str, places: Places) -> tuple[list[dict], list[str]]:
    """The images of Passes that cover the Area, and the days of those that do not."""
    land = land_shape(area, places)
    first, last = span(year)
    when = f"{year}-{DRY_SEASON[0]:02d}-01T00:00:00Z/{last}T23:59:59Z"
    by_pass = defaultdict(list)
    for item in search(area, RADAR, when):
        facts = item["properties"]
        if DIRECTIONS[facts["sat:orbit_state"]] == direction:
            by_pass[facts["datetime"][:10], facts["sat:relative_orbit"]].append(item)
    used, too_small = [], []
    for (day, _), items in sorted(by_pass.items()):
        seen = unary_union([shape(i["geometry"]) for i in items]).intersection(land)
        if seen.area / land.area >= WHOLE:
            used += items
        elif day >= str(first):
            too_small.append(day)
    return used, too_small


def land_shape(area: Area, places: Places):
    """The districts' land inside the Area, in longitude and latitude."""
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial")
    west, south, east, north = box(area)
    (land,) = db.execute(
        f"""SELECT ST_AsWKB(ST_Intersection(ST_Union_Agg(geometry),
            ST_SetCRS(ST_MakeEnvelope({west}, {south}, {east}, {north}), 'OGC:CRS84')))
        FROM read_parquet('{places.districts}')"""
    ).fetchone()
    return wkb.loads(bytes(land))


def kept_places(folder: Path) -> Places:
    """Saved by flood.overture."""
    return Places(
        *(str(folder / "overture" / RELEASE / f"{n}.parquet") for n in Places.__annotations__)
    )


def box(area: Area) -> tuple[float, float, float, float]:
    right, bottom = area.left + area.width * CELL, area.top - area.height * CELL
    return transform_bounds(area.crs, "EPSG:4326", area.left, bottom, right, area.top)


def whole_day(day: date) -> str:
    return f"{day}T00:00:00Z/{day}T23:59:59Z"


def search(area: Area, collection: str, when: str | None = None, api: str = MICROSOFT) -> list:
    query = {
        "collections": [collection],
        "bbox": box(area),
        "limit": 1_000 if api == MICROSOFT else 250,
    }
    if when:
        query["datetime"] = when
    request = urllib.request.Request(
        f"{api}/search", json.dumps(query).encode(), {"Content-Type": "application/json"}
    )
    found = fetch(request)
    if any(link["rel"] == "next" for link in found["links"]):
        raise RuntimeError(f"{collection}: more than one page of results")
    return sorted(found["features"], key=lambda item: item["id"])


_tokens: dict[str, tuple[float, str]] = {}


def token(collection: str) -> str:
    """A short-lived key that Microsoft hands to anyone who asks."""
    made, key = _tokens.get(collection, (0, ""))
    if time.time() - made > 600:
        key = fetch(f"{API}/sas/v1/token/{collection}")["token"]
        _tokens[collection] = time.time(), key
    return key


def fetch(request) -> dict:
    for wait in (5, 20, 60, 120, None):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.load(response)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if wait is None:
                raise
            time.sleep(wait)
    raise AssertionError
