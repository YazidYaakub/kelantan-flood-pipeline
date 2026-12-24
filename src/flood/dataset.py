"""The Training dataset: an equal number of flooded and dry Cells, with a version."""

import hashlib
import json
from pathlib import Path

import duckdb

from flood import cells, rain
from flood.area import CELL, Area
from flood.pipeline import summaries
from flood.season import RUNS_INTO

TEST_MONSOON = 2026
MONSOON = f"(year(day) - if(month(day) <= {RUNS_INTO}, 1, 0))"
HIGHEST = 2**63  # half the range of a hash, exactly representable
FACTS = ("height", "slope", "river_metres", "land_cover", "rain_3_days", "rain_30_days")


def build(area: Area, out: Path, per_class: int) -> dict:
    """Takes the same Cells every time, so the same inputs always give the same file."""
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    file = out / "training_dataset.parquet"
    # Rows without rain are left out: it was not published yet when the dataset was made.
    db.execute(f"""
        CREATE VIEW usable AS SELECT * FROM read_parquet('{out}/cells/*/*.parquet')
        WHERE rain_30_days IS NOT NULL AND district IS NOT NULL""")
    # A hash of the place and day picks Cells evenly over the map. Each part of the split gets
    # as many dry Cells as flooded ones, however rare floods are. Otherwise a model that always
    # says "dry" would look good.
    db.execute(f"""
        CREATE TABLE wanted AS
        SELECT split, flooded, take,
            (least(1.0, (1.1 * take + 1000) / there) * {HIGHEST})::UBIGINT AS highest
        FROM (
            SELECT *, least({per_class}, min(there) OVER (PARTITION BY split)) AS take
            FROM (
                SELECT if({MONSOON} = {TEST_MONSOON}, 'test', 'train') AS split, flooded,
                    count(*) AS there
                FROM usable GROUP BY ALL))""")
    db.execute(f"""
        COPY (
            SELECT day, "row", col, flooded, split, district, {", ".join(FACTS)}, backup_rain,
                ST_Transform(ST_Point({area.left} + (col + 0.5) * {CELL},
                    {area.top} - ("row" + 0.5) * {CELL}), '{area.crs}', 'OGC:CRS84') AS geometry
            FROM (
                SELECT *, if({MONSOON} = {TEST_MONSOON}, 'test', 'train') AS split,
                    hash(day, "row", col) // 2 AS lot
                FROM usable)
            -- Most rows can be passed over at once, instead of sorting billions of them.
            JOIN wanted USING (split, flooded) WHERE lot <= highest
            QUALIFY row_number() OVER (PARTITION BY split, flooded ORDER BY lot, "row", col)
                <= take
            ORDER BY day, "row", col
        ) TO '{file}' (FORMAT parquet, COMPRESSION zstd)""")
    rows = db.execute(f"""
        SELECT split, flooded, count(*) FROM read_parquet('{file}') GROUP BY ALL ORDER BY ALL
        """).fetchall()
    skipped = db.execute(f"""
        SELECT DISTINCT day::VARCHAR FROM read_parquet('{out}/cells/*/*.parquet')
        WHERE rain_30_days IS NULL ORDER BY 1""").fetchall()
    backup = db.execute(f"""
        SELECT DISTINCT day::VARCHAR FROM read_parquet('{out}/cells/*/*.parquet')
        WHERE backup_rain ORDER BY 1""").fetchall()
    made_from = {day: p["made_from"] for day, p in summaries(out).items() if not p["partial"]}
    rules = [Path(m.__file__).read_text() for m in (cells, rain)] + [Path(__file__).read_text()]
    text = json.dumps([made_from, rules, per_class], sort_keys=True)
    made = {
        "version": hashlib.sha256(text.encode()).hexdigest()[:12],
        "rows": sum(n for *_, n in rows),
        "by_split": [{"split": s, "flooded": f, "rows": n} for s, f, n in rows],
        "days_without_rain": [d for (d,) in skipped],
        "days_with_backup_rain": [d for (d,) in backup],
        "made_from": made_from,
    }
    (out / "training_dataset.json").write_text(json.dumps(made, indent=2) + "\n")
    return made
