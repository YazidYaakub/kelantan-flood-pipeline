"""Buildings, roads, rivers and districts of Kelantan from Overture Maps, kept as GeoParquet.

Overture removes old releases, so the extract is saved under its release name.
"""

from pathlib import Path

import duckdb

RELEASE = "2026-12-16.0"
LAKE = f"s3://overturemaps-us-west-2/release/{RELEASE}"
BOX = "bbox.xmin < 102.7 AND bbox.xmax > 101.2 AND bbox.ymin < 6.4 AND bbox.ymax > 4.5"


def extract(folder: Path) -> None:
    """Skips what is already saved."""
    folder.mkdir(parents=True, exist_ok=True)
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs")
    db.execute("SET s3_region = 'us-west-2'; SET geometry_always_xy = true")
    db.execute(f"""
        CREATE TABLE areas AS SELECT id, subtype, region, names.primary AS name, geometry
        FROM read_parquet('{LAKE}/theme=divisions/type=division_area/*')
        WHERE {BOX} AND country = 'MY' AND subtype IN ('region', 'county')""")
    db.execute("""
        CREATE TABLE kelantan AS SELECT region, ST_Union_Agg(geometry) AS geometry FROM areas
        WHERE subtype = 'region' AND name LIKE '%Kelantan%' GROUP BY region""")
    # Some names carry the Jawi spelling first: "جيلي / Jeli".
    save(
        db,
        folder / "districts.parquet",
        """
        SELECT trim(split_part(name, '/', -1)) AS name, ST_Union_Agg(areas.geometry) AS geometry
        FROM areas JOIN kelantan USING (region) WHERE subtype = 'county' GROUP BY 1""",
    )
    for name, source, keep in (
        ("rivers", "theme=base/type=water", "subtype IN ('river', 'canal')"),
        ("buildings", "theme=buildings/type=building", "true"),
        ("roads", "theme=transportation/type=segment", "subtype = 'road'"),
    ):
        save(
            db,
            folder / f"{name}.parquet",
            f"""
            SELECT id, class, s.geometry FROM read_parquet('{LAKE}/{source}/*') s, kelantan k
            WHERE {BOX} AND {keep} AND ST_Intersects(s.geometry, k.geometry)""",
        )


def save(db: duckdb.DuckDBPyConnection, file: Path, query: str) -> None:
    if file.exists():
        return
    db.execute(f"COPY ({query}) TO '{file}' (FORMAT parquet, COMPRESSION zstd)")


if __name__ == "__main__":
    extract(Path("data/overture") / RELEASE)
