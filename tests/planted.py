"""A made-up piece of land with a Planted flood, so the right answer is known.

120 by 120 Cells of ordinary ground. Every answer below was drawn by hand here,
not worked out by the pipeline.
"""

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import rasterio
from affine import Affine
from rasterio.warp import transform

from flood import rain, rain_ahead
from flood.area import Area
from flood.run import Image, Inputs, Places, Reference

SIZE = 120
AREA = Area("planted", "EPSG:32648", left=400_000, top=680_000, width=SIZE, height=SIZE, block=50)
FLOOD_DAY = date(2024, 11, 29)
PARTIAL_DAY = date(2024, 12, 4)  # seen from the north, a third of the land only
AFTER_DAY = date(2024, 12, 5)  # seen from the south, the water is gone

FIELD_DARK = 0.007  # about -21 dB
# What the Reference flood map says: the same flood, 5 Cells further east, partly not judged.
REFERENCE_FLOOD = np.s_[20:60, 35:85]
REFERENCE_EXCLUDED = np.s_[20:30, 0:120]
JANUARY_DAY = date(2025, 1, 10)  # the same Monsoon, in the next calendar year
GROUND, WATER = 0.040, 0.0025  # radar strength: about -14 dB and -26 dB
VV_IS_STRONGER = 4  # times, so ground is -8 dB and water -20 dB
OTHER_SIDE = 0.0125  # the same ground from the other Direction: -19 dB

FLOOD = np.s_[20:60, 30:80]
RIVER = np.s_[90:96, 0:120]
SPECK = np.s_[70:76, 10:16]  # 0.36 hectares: too small to trust
HILL = np.s_[0:120, 100:120]
FLAT_COLS = 96  # evening out the height blurs the foot of the hill by up to 4 Cells
HILLSIDE = np.s_[0:120, 100:116]  # and flattens it as much at the edge of the map
FLOOD_ON_HILL = np.s_[30:50, 104:116]
FIELD = np.s_[66:86, 40:70]  # smooth ground, always dark from the south but not from the north
TREES = np.s_[8:11, 50:53]  # the height data includes treetops
FOREST = np.s_[62:88, 82:92]  # hides whatever is under it
TOWN = np.s_[98:106, 50:70]
FLOODED_CLEARING = np.s_[20:60, 30:35]  # called forest, but water is in plain sight
PADDY = np.s_[2:18, 70:92]  # a newly planted field: dark in VH only, so it is not open water
MISSING = np.s_[110:120, 0:40]


def corners(block, reach=2) -> np.ndarray:
    """Cells at a block's corners. Smoothing may round these off, so they are not judged."""
    mask = np.zeros((SIZE, SIZE), bool)
    rows, cols = block
    for r in (rows.start, rows.stop - reach):
        for c in (cols.start, cols.stop - reach):
            mask[r : r + reach, c : c + reach] = True
    return mask


def write(path: Path, values: np.ndarray, nodata=None, first_col=0) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=values.shape[1],
        height=values.shape[0],
        count=1,
        dtype=values.dtype,
        crs=AREA.crs,
        transform=AREA.transform * Affine.translation(first_col, 0),
        nodata=nodata,
    ) as f:
        f.write(values, 1)
    return str(path)


def inputs(folder: Path) -> Inputs:
    """Dry season images from both Directions, then the flood seen from one of them."""

    def image(name, day, direction, vh, vv=None):
        if vv is None:
            vv = np.where(vh == -32768, vh, vh * VV_IS_STRONGER)
        files = [
            write(folder / f"{name}-{n}.tif", v, nodata=-32768) for n, v in (("vh", vh), ("vv", vv))
        ]
        return Image(name, day, direction, *files)

    def ground(strength, field=GROUND):
        values = np.full((SIZE, SIZE), strength, "float32")
        values[RIVER] = WATER
        values[FIELD] = field
        return values

    images = []
    for i in range(3):
        images.append(
            image(f"dry-south-{i}", date(2024, 9, 1 + 12 * i), "south", ground(GROUND, FIELD_DARK))
        )
        images.append(
            image(f"dry-north-{i}", date(2024, 9, 3 + 12 * i), "north", ground(OTHER_SIDE))
        )
    images.append(image("dry-north-3", date(2024, 10, 9), "north", ground(OTHER_SIDE)))
    # One dry day was wet after a storm. The middle value must ignore it.
    images.append(image("dry-storm", date(2024, 10, 20), "south", np.full_like(ground(0), WATER)))

    flood = ground(GROUND, FIELD_DARK)
    for block in (FLOOD, SPECK, FLOOD_ON_HILL):
        flood[block] = WATER
    flood[MISSING] = -32768
    flood_vv = np.where(flood == -32768, flood, flood * VV_IS_STRONGER)
    flood[PADDY] = WATER
    images.append(image("flood", FLOOD_DAY, "south", flood, flood_vv))
    images.append(images[-1])  # delivered twice
    partial = ground(OTHER_SIDE)
    partial[:, 40:] = -32768
    images.append(image("partial", PARTIAL_DAY, "north", partial))
    images.append(image("after", AFTER_DAY, "south", ground(GROUND, FIELD_DARK)))
    images.append(image("january", JANUARY_DAY, "south", flood, flood_vv))

    height = np.zeros((SIZE, SIZE), "float32")
    height[HILL] = np.arange(1, 21) * 5.0  # climbs 5 m every 10 m: about 27 degrees
    height[TREES] = 10
    water_seen = np.zeros((SIZE, SIZE), "uint8")
    water_seen[RIVER] = 100  # percent of the years it was water
    land = np.full((SIZE, SIZE), 40, "uint8")  # cropland
    land[FOREST], land[TOWN], land[FLOODED_CLEARING] = 10, 50, 10
    reference = np.zeros((SIZE, SIZE), "uint8")
    reference[REFERENCE_FLOOD] = 1
    excluded = np.zeros((SIZE, SIZE), "uint8")
    excluded[REFERENCE_EXCLUDED] = 1
    official = Reference(
        flooded=[write(folder / "reference.tif", reference, nodata=255)],
        excluded=[write(folder / "excluded.tif", excluded, nodata=255)],
    )
    return Inputs(
        places=places(folder),
        reference=dict.fromkeys((FLOOD_DAY, PARTIAL_DAY, AFTER_DAY, JANUARY_DAY), official),
        images=images,
        # Height comes in tiles that do not say which Cells they cover, as the real ones do.
        height=[
            write(folder / "height-west.tif", height[:, :50]),
            write(folder / "height-east.tif", height[:, 50:], first_col=50),
        ],
        land_cover=[write(folder / "land.tif", land)],
        water_seen=[write(folder / "water.tif", water_seen)],
    )


def places(folder: Path) -> Places:
    """Two districts, a few buildings and a road, placed by hand around the Planted flood.

    The flood lies between 300 and 800 metres east of the corner, and 200 and 600 south of it.
    """
    east, south = AREA.left, AREA.top

    def box(x, y, size=10):
        x, y = east + x, south - y
        return f"POLYGON(({x} {y},{x + size} {y},{x + size} {y - size},{x} {y - size},{x} {y}))"

    def rectangle(x1, x2):
        x1, x2, y = east + x1, east + x2, south
        return f"POLYGON(({x1} {y},{x2} {y},{x2} {y - 1200},{x1} {y - 1200},{x1} {y}))"

    def save(name, rows):
        file = folder / f"{name}.parquet"
        db = duckdb.connect()
        db.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
        db.execute("CREATE TABLE t (id VARCHAR, class VARCHAR, name VARCHAR, wkt VARCHAR)")
        db.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
        db.execute(
            f"""COPY (SELECT id, class, name, ST_Transform(ST_GeomFromText(wkt), '{AREA.crs}',
            'OGC:CRS84') AS geometry FROM t) TO '{file}' (FORMAT parquet)"""
        )
        return str(file)

    road = f"LINESTRING({east} {south - 400},{east + 1200} {south - 400})"
    river = f"LINESTRING({east + 1000} {south},{east + 1000} {south - 1200})"
    return Places(
        rivers=save("rivers", [("river", "river", None, river)]),
        districts=save(
            "districts",
            [(None, None, "West", rectangle(0, 500)), (None, None, "East", rectangle(500, 1200))],
        ),
        buildings=save(
            "buildings",
            [
                ("in the water", None, None, box(400, 300)),
                ("15 metres away", None, None, box(815, 400)),
                ("25 metres away", None, None, box(825, 430)),
                ("far away", None, None, box(100, 1000)),
            ],
        ),
        roads=save("roads", [("through the flood", "primary", None, road)]),
    )


BACKUP_RAIN_DAY = date(2024, 11, 27)  # the main source has not published it yet
RAIN_BORDER = 50  # column: it rains to the west of it only


def rainfall(folder: Path) -> Path:
    """30 mm in the last three days and 1 mm before that, with two traps that must not count."""
    middle = AREA.left + RAIN_BORDER * 10, AREA.top - SIZE * 5
    (border,), (lat,) = transform(AREA.crs, "EPSG:4326", *([v] for v in middle))
    wet = {date(2024, 11, d): 10 for d in (26, 27, 28)}
    wet[date(2024, 11, 10)] = 1
    wet[date(2024, 10, 29)] = 500  # 31 days before
    wet[FLOOD_DAY] = 1000  # the day itself, which nobody could have known
    folder.mkdir(parents=True)
    for n in range(0, 33):
        day = FLOOD_DAY - timedelta(n)
        west = (day, border - 0.05, lat - 0.05, border, lat + 0.05, wet.get(day, 0))
        east = (day, border, lat - 0.05, border + 0.05, lat + 0.05, 0)
        ending = rain.BACKUP if day == BACKUP_RAIN_DAY else ".final.parquet"
        rain.write([west, east], rain.file_of(day, folder, ending))
    return folder


HALF = np.s_[20:60, 30:55]
THREE = {
    date(2022, 11, 20): FLOOD,
    date(2022, 11, 26): None,
    date(2023, 11, 20): HALF,
    date(2023, 11, 26): None,
    date(2024, 11, 20): None,
    date(2024, 11, 26): FLOOD,
}


def three_monsoons(folder: Path) -> Inputs:
    """The same land over three Monsoons, all seen from the south."""
    base = inputs(folder)

    def image(day, flood):
        values = np.full((SIZE, SIZE), GROUND, "float32")
        values[RIVER] = WATER
        if flood:
            values[flood] = WATER
        files = [
            write(folder / f"{day}-{n}.tif", v)
            for n, v in (("vh", values), ("vv", values * VV_IS_STRONGER))
        ]
        return Image(f"seen-{day}", day, "south", *files)

    dry = [image(date(y, 9, d), None) for y in (2022, 2023, 2024) for d in (5, 17, 29)]
    seen = [image(day, flood) for day, flood in THREE.items()]
    official = base.reference[FLOOD_DAY]
    return replace(base, images=dry + seen, reference=dict.fromkeys(THREE, official))


def known_rain(folder: Path) -> Path:
    """1 mm a day, 100 mm on 24 November 2024, and far too much on the two days after that."""
    middle = AREA.left + 600, AREA.top - 600
    (lon,), (lat,) = transform(AREA.crs, "EPSG:4326", *([v] for v in middle))
    square = lon - 0.05, lat - 0.05, lon + 0.05, lat + 0.05
    folder.mkdir(parents=True)
    for target in THREE:
        for n in range(0, 40):
            day = target - timedelta(n)
            fell = {date(2024, 11, 24): 100, date(2024, 11, 25): 1000, target: 1000}.get(day, 1)
            rain.write([(day, *square, fell)], rain.file_of(day, folder, ".final.parquet"))
        for lead in rain_ahead.LEADS:
            issue = target - timedelta(lead)
            kind = rain_ahead.SAVED if issue >= rain_ahead.SAVED_SINCE else rain_ahead.STAND_IN
            rows = [(issue, n, *square, 5.0 * (n + 1), kind) for n in rain_ahead.LEADS]
            rain_ahead.write(rows, rain_ahead.file_of(issue, folder))
    return folder
