"""Which buildings and roads the water Reached, worked out in PostGIS and recounted in DuckDB."""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import psycopg
from rasterio import features
from shapely.geometry import shape

from flood.area import CELL, Area

NEAR = 20  # metres


@dataclass(frozen=True)
class Places:
    """GeoParquet files in longitude and latitude."""

    districts: str
    buildings: str
    roads: str
    rivers: str


def reached(
    area: Area, flooded: np.ndarray, places: Places, day: str, out: Path, database: str
) -> dict:
    water = out / "flood_area" / f"{day}.parquet"
    files = duckdb.connect()
    files.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    _outline(files, area, flooded, water)
    for name in ("districts", "buildings", "roads"):
        columns = "name" if name == "districts" else "id, class"
        files.execute(f"""
            CREATE TABLE {name} AS SELECT {columns}, shape FROM (
                SELECT {columns}, ST_Transform(geometry, 'OGC:CRS84', '{area.crs}') AS shape
                FROM read_parquet('{getattr(places, name)}'))
            WHERE ST_Intersects(shape, ST_MakeEnvelope({", ".join(map(str, _box(area)))}))""")

    with psycopg.connect(database) as db:
        _load(db, files, area)
        districts = _count(db)
        for name in ("buildings", "roads"):
            _save(db, files, f"reached_{name}", area, out / f"reached_{name}" / f"{day}.parquet")
    return {"districts": districts, "recount": _recount(files)}


def _box(area: Area) -> tuple:
    right, bottom = area.left + area.width * CELL, area.top - area.height * CELL
    return area.left, bottom, right, area.top


def _outline(files, area: Area, flooded: np.ndarray, water: Path) -> None:
    """The edges of the water, as shapes."""
    files.execute("CREATE TABLE water (shape GEOMETRY)")
    patches = features.shapes(flooded.astype("uint8"), flooded, transform=area.transform)
    rows = [(shape(patch).wkb,) for patch, _ in patches]
    if rows:
        files.executemany("INSERT INTO water SELECT ST_GeomFromWKB(?::BLOB)", rows)
    water.parent.mkdir(parents=True, exist_ok=True)
    files.execute(
        f"""COPY (SELECT ST_Transform(shape, '{area.crs}', 'OGC:CRS84') AS geometry FROM water)
        TO '{water}' (FORMAT parquet, COMPRESSION zstd)"""
    )


def _load(db, files, area: Area) -> None:
    number = area.crs.split(":")[1]
    tables = {
        "water": "shape",
        "districts": "name, shape",
        "buildings": "id, class, shape",
        "roads": "id, class, shape",
    }
    for table, columns in tables.items():
        others = [c.strip() for c in columns.split(",")[:-1]]
        fields = "".join(f"{c} text, " for c in others)
        db.execute(f"CREATE TEMP TABLE {table} ({fields}shape geometry)")
        rows = files.execute(
            f"SELECT {''.join(f'{c}, ' for c in others)}ST_AsHEXWKB(shape) FROM {table}"
        )
        with db.cursor().copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
            while batch := rows.fetchmany(50_000):
                for row in batch:
                    copy.write_row(row)
        db.execute(f"UPDATE {table} SET shape = ST_SetSRID(shape, {number})")
    # Small pieces make every later question much faster.
    db.execute("CREATE TEMP TABLE pieces AS SELECT ST_Subdivide(shape, 64) AS shape FROM water")
    for table in ("pieces", "districts", "buildings", "roads"):
        db.execute(f"CREATE INDEX ON {table} USING gist (shape)")
        db.execute(f"ANALYZE {table}")


def _count(db) -> dict:
    db.execute(
        """CREATE TEMP TABLE reached_buildings AS
        SELECT b.id, b.class, d.name AS district, b.shape FROM buildings b
        JOIN districts d ON ST_Intersects(d.shape, ST_PointOnSurface(b.shape))
        WHERE EXISTS (SELECT FROM pieces p WHERE ST_DWithin(p.shape, b.shape, %s))""",
        [NEAR],
    )
    db.execute(
        """CREATE TEMP TABLE reached_roads AS
        SELECT r.id, r.class, d.name AS district,
            ST_Intersection(ST_Intersection(r.shape, near.shape), d.shape) AS shape
        FROM roads r CROSS JOIN LATERAL (
            SELECT ST_Union(ST_Buffer(p.shape, %s)) AS shape FROM pieces p
            WHERE ST_DWithin(p.shape, r.shape, %s)) near
        JOIN districts d ON ST_Intersects(d.shape, r.shape)
        WHERE near.shape IS NOT NULL""",
        [NEAR, NEAR],
    )
    db.execute("DELETE FROM reached_roads WHERE ST_Length(shape) = 0")
    rows = db.execute("""
        SELECT d.name,
            (SELECT count(*) FROM reached_buildings b WHERE b.district = d.name),
            (SELECT coalesce(sum(ST_Length(shape)), 0) / 1000 FROM reached_roads r
             WHERE r.district = d.name),
            (SELECT coalesce(sum(ST_Area(ST_Intersection(p.shape, d.shape))), 0) / 10000
             FROM pieces p WHERE ST_Intersects(p.shape, d.shape))
        FROM districts d ORDER BY d.name""").fetchall()
    return {
        name: {"buildings": n, "road_km": round(km, 3), "flooded_hectares": round(ha, 2)}
        for name, n, km, ha in rows
    }


def _save(db, files, table: str, area: Area, file: Path) -> None:
    files.execute(f"CREATE TABLE {table} (id VARCHAR, class VARCHAR, district VARCHAR, wkb BLOB)")
    rows = db.execute(f"SELECT id, class, district, ST_AsBinary(shape) FROM {table}").fetchall()
    if rows:
        files.executemany(f"INSERT INTO {table} VALUES (?, ?, ?, ?)", rows)
    file.parent.mkdir(parents=True, exist_ok=True)
    files.execute(
        f"""COPY (SELECT id, class, district,
            ST_Transform(ST_GeomFromWKB(wkb), '{area.crs}', 'OGC:CRS84') AS geometry
            FROM {table} ORDER BY id, district) TO '{file}' (FORMAT parquet, COMPRESSION zstd)"""
    )


def _recount(files) -> dict:
    """The same totals without PostGIS, from the tables read out of the files."""
    files.execute(f"""
        CREATE TABLE near AS SELECT ST_Buffer(shape, {NEAR}) AS shape FROM water;
        CREATE TABLE land AS SELECT ST_Union_Agg(shape) AS shape FROM districts""")
    buildings = files.execute(f"""
        SELECT count(DISTINCT b.id) FROM buildings b
        JOIN water w ON ST_DWithin(w.shape, b.shape, {NEAR})
        JOIN districts d ON ST_Intersects(d.shape, ST_PointOnSurface(b.shape))""").fetchone()[0]
    km = files.execute("""
        SELECT coalesce(sum(ST_Length(ST_Intersection(ST_Intersection(r.shape, n.shape), l.shape))),
            0) / 1000
        FROM (SELECT r.id, any_value(r.shape) AS shape, ST_Union_Agg(near.shape) AS near_shape
              FROM roads r JOIN near ON ST_Intersects(r.shape, near.shape) GROUP BY r.id) r,
            LATERAL (SELECT r.near_shape AS shape) n, land l""").fetchone()[0]
    return {"buildings": buildings, "road_km": round(km, 3)}
