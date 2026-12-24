"""Finds public images in Microsoft's Planetary Computer. No account needed."""

import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from rasterio.enums import Resampling
from rasterio.warp import transform_bounds

from flood import raster
from flood.area import CELL, Area
from flood.overture import RELEASE
from flood.reached import Places
from flood.run import DRY_SEASON, Image, Inputs, Reference

API = "https://planetarycomputer.microsoft.com/api"
MICROSOFT = f"{API}/stac/v1"
COPERNICUS = "https://stac.eodc.eu/api/v1"  # the Global Flood Monitoring maps
DIRECTIONS = {"ascending": "north", "descending": "south"}


def fetch_inputs(area: Area, day: date, folder: Path) -> Inputs:
    """The Area's part of every image, downloaded once."""
    found = find(area, day)

    def keep(source: str, resampling=Resampling.bilinear) -> str:
        name = source.split("?")[0].rsplit("/", 1)[-1]
        # Radar files are all called the same; their folder tells them apart.
        if "sentinel1" in source:
            name = "-".join(source.split("?")[0].split("/")[-3::2])
        return raster.keep(area, source, folder / area.name / name, resampling)

    def keep_codes(source: str) -> str:
        """For maps whose values are codes, which must never be averaged."""
        return keep(source, Resampling.nearest)

    with ThreadPoolExecutor(6) as pool:
        both = list(pool.map(lambda i: (keep(i.vh), keep(i.vv)), found.images))
        return Inputs(
            places=kept_places(folder),
            images=[
                Image(i.name, i.day, i.direction, *files)
                for i, files in zip(found.images, both, strict=True)
            ],
            height=list(pool.map(keep, found.height)),
            land_cover=list(pool.map(keep_codes, found.land_cover)),
            water_seen=list(pool.map(keep_codes, found.water_seen)),
            reference=Reference(
                flooded=list(pool.map(keep_codes, found.reference.flooded)),
                excluded=list(pool.map(keep_codes, found.reference.excluded)),
            ),
        )


def kept_places(folder: Path) -> Places:
    """Saved by flood.overture."""
    return Places(
        *(str(folder / "overture" / RELEASE / f"{n}.parquet") for n in Places.__annotations__)
    )


def find(area: Area, day: date) -> Inputs:
    """The images of one Pass and its Dry season, with the ground's height and usual water."""
    whole_day = f"{day}T00:00:00Z/{day}T23:59:59Z"
    dry = f"{day.year}-{DRY_SEASON[0]:02d}-01T00:00:00Z/{day.year}-{DRY_SEASON[-1]}-31T23:59:59Z"
    images = [
        Image(
            item["id"],
            date.fromisoformat(item["properties"]["datetime"][:10]),
            DIRECTIONS[item["properties"]["sat:orbit_state"]],
            item["assets"]["vh"]["href"],
            item["assets"]["vv"]["href"],
        )
        for when in (dry, whole_day)
        for item in search(area, "sentinel-1-rtc", when)
    ]
    flood_maps = [item["assets"] for item in search(area, "GFM", whole_day, COPERNICUS)]
    return Inputs(
        places=kept_places(Path("data")),
        images=signed("sentinel-1-rtc", images),
        height=files(area, "cop-dem-glo-30", "data"),
        land_cover=files(area, "esa-worldcover", "map", "2021-01-01/2021-12-31"),
        water_seen=files(area, "jrc-gsw", "occurrence"),
        reference=Reference(
            flooded=[a["ensemble_flood_extent"]["href"] for a in flood_maps],
            excluded=[a["exclusion_mask"]["href"] for a in flood_maps],
        ),
    )


def files(area: Area, collection: str, asset: str, when: str | None = None) -> list[str]:
    key = token(collection)
    return [f"{i['assets'][asset]['href']}?{key}" for i in search(area, collection, when)]


def signed(collection: str, images: list[Image]) -> list[Image]:
    key = token(collection)
    return [Image(i.name, i.day, i.direction, f"{i.vh}?{key}", f"{i.vv}?{key}") for i in images]


def search(
    area: Area, collection: str, when: str | None = None, api: str = MICROSOFT
) -> list[dict]:
    right, bottom = area.left + area.width * CELL, area.top - area.height * CELL
    box = transform_bounds(area.crs, "EPSG:4326", area.left, bottom, right, area.top)
    query = {"collections": [collection], "bbox": box, "limit": 250}
    if when:
        query["datetime"] = when
    request = urllib.request.Request(
        f"{api}/search", json.dumps(query).encode(), {"Content-Type": "application/json"}
    )
    found = fetch(request)
    if any(link["rel"] == "next" for link in found["links"]):
        raise RuntimeError(f"{collection}: more than one page of results")
    return sorted(found["features"], key=lambda item: item["id"])


def token(collection: str) -> str:
    """A short-lived key that Microsoft hands to anyone who asks."""
    return fetch(f"{API}/sas/v1/token/{collection}")["token"]


def fetch(request) -> dict:
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)
