"""Finds and saves public images for one Monsoon. No account needed."""

import json
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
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
from flood.run import DRY_SEASON, WHOLE, Image, Inputs, Reference

API = "https://planetarycomputer.microsoft.com/api"
MICROSOFT = f"{API}/stac/v1"
COPERNICUS = "https://stac.eodc.eu/api/v1"  # the Global Flood Monitoring maps
DIRECTIONS = {"ascending": "north", "descending": "south"}
MONSOON = (11, 12)
RADAR = "sentinel-1-rtc"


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


def monsoon(area: Area, year: int, direction: str, folder: Path) -> tuple[Inputs, list[str]]:
    """Everything needed to map one Monsoon from one Direction.

    Also returns the days of Passes that cover too little of the Area to be used.
    """
    inputs, store = ground(area, folder), Store(area, folder)
    items, too_small = radar(area, year, direction, inputs.places)

    def image(item: dict) -> Image:
        facts = item["properties"]
        product = item["assets"]["vh"]["href"].split("/")[-3]
        files = [
            store.keep(f"{item['assets'][kind]['href']}?{token(RADAR)}", f"{product}-{kind}.tif")
            for kind in ("vh", "vv")
        ]
        day = date.fromisoformat(facts["datetime"][:10])
        # Older entries do not say when they were processed. The product name still tells two
        # corrections of the same image apart.
        version = f"{facts.get('s1:processing_datetime', '')} {product}"
        return Image(item["id"], day, direction, *files, version)

    def reference(day: date) -> Reference:
        maps = [i["assets"] for i in search(area, "GFM", whole_day(day), COPERNICUS)]
        # A few recent ones do not say yet where they cannot judge, so they cannot be compared.
        maps = [m for m in maps if "exclusion_mask" in m]
        return Reference(
            flooded=[store.keep(m["ensemble_flood_extent"]["href"], codes=True) for m in maps],
            excluded=[store.keep(m["exclusion_mask"]["href"], codes=True) for m in maps],
        )

    with ThreadPoolExecutor(6) as pool:
        images = list(pool.map(image, items))
        days = sorted({i.day for i in images if i.day.month in MONSOON})
        references = dict(zip(days, pool.map(reference, days), strict=True))
    return replace(inputs, images=images, reference=references), too_small


def radar(area: Area, year: int, direction: str, places: Places) -> tuple[list[dict], list[str]]:
    """The images of Passes that cover the Area, and the days of those that do not."""
    land = land_shape(area, places)
    when = f"{year}-{DRY_SEASON[0]:02d}-01T00:00:00Z/{year}-{MONSOON[-1]}-31T23:59:59Z"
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
        elif int(day[5:7]) in MONSOON:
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
    query = {"collections": [collection], "bbox": box(area), "limit": 250}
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
