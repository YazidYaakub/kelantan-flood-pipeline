"""The Training dataset: the samples of every Pass in one file, with a version."""

import hashlib
import json
from pathlib import Path

import duckdb

from flood import cells
from flood.area import CELL, Area
from flood.pipeline import summaries
from flood.season import RUNS_INTO


def build(area: Area, out: Path) -> dict:
    """One row for each sampled Cell, target day and lead. The same inputs give the same file."""
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    file = out / "training_dataset.parquet"
    db.execute(f"""
        COPY (
            SELECT day::DATE AS day, lead, issue_day,
                year(day::DATE) - if(month(day::DATE) <= {RUNS_INTO}, 1, 0) AS monsoon,
                "row", col, flooded, stands_for, district,
                * EXCLUDE (day, lead, issue_day, "row", col, flooded, stands_for, district),
                ST_Transform(ST_Point({area.left} + (col + 0.5) * {CELL},
                    {area.top} - ("row" + 0.5) * {CELL}), '{area.crs}', 'OGC:CRS84') AS geometry
            FROM read_parquet('{out}/samples/*/*.parquet', hive_partitioning = true)
            ORDER BY day, lead, "row", col
        ) TO '{file}' (FORMAT parquet, COMPRESSION zstd)""")
    by_monsoon = db.execute(f"""
        SELECT monsoon, count(DISTINCT day), count(*), count(*) FILTER (WHERE flooded),
            count(*) FILTER (WHERE rain_30_days IS NULL OR rain_ahead IS NULL)
        FROM read_parquet('{file}') GROUP BY 1 ORDER BY 1""").fetchall()
    ahead = db.execute(f"""
        SELECT ahead_kind, count(DISTINCT day) FROM read_parquet('{file}')
        WHERE ahead_kind IS NOT NULL GROUP BY 1 ORDER BY 1""").fetchall()
    matched = {f.stem: json.loads(f.read_text()) for f in sorted((out / "matched").glob("*.json"))}
    rules = [Path(m).read_text() for m in (cells.__file__, __file__)]
    text = json.dumps([{d: m["made_from"] for d, m in matched.items()}, rules], sort_keys=True)
    names = ("passes", "rows", "flooded", "without_rain")
    made = {
        "version": hashlib.sha256(text.encode()).hexdigest()[:12],
        "rows": sum(rows for _, _, rows, *_ in by_monsoon),
        "monsoons": {str(m): dict(zip(names, counts, strict=True)) for m, *counts in by_monsoon},
        "forecast_rain": dict(ahead),
        "made_from": {day: m["map"] for day, m in matched.items() if day in summaries(out)},
    }
    (out / "training_dataset.json").write_text(json.dumps(made, indent=2) + "\n")
    return made


def load(out: Path, before: int | None = None):
    """The rows a model can learn from: those with rain, fallen and forecast."""
    found = duckdb.sql(f"""
        SELECT * EXCLUDE (geometry, day, issue_day), day::VARCHAR AS day
        FROM read_parquet('{out}/training_dataset.parquet')
        WHERE rain_30_days IS NOT NULL AND rain_ahead IS NOT NULL AND district IS NOT NULL
            AND monsoon < {before or 9999}""")
    return found.df()
