"""Collects everything a run found into one file, which the checker and the page read."""

import json
from pathlib import Path

import duckdb

from flood.area import Area
from flood.overture import RELEASE
from flood.pipeline import summaries

VERSION = 1


def build(area: Area, out: Path) -> dict:
    passes = summaries(out)
    small = [day for f in sorted((out / "too_small").glob("*.json")) for day in read(f)]
    counted = duckdb.sql(f"""
        SELECT day::VARCHAR, count(*), count(*) FILTER (WHERE flooded),
            count(*) FILTER (WHERE rain_30_days IS NULL)
        FROM read_parquet('{out}/cells/*/*.parquet') GROUP BY 1 ORDER BY 1""").fetchall()
    results = {
        "version": VERSION,
        "area": area.name,
        "places": RELEASE,
        "passes": list(passes.values()),
        "seconds": {f.stem: read(f) for f in sorted((out / "seconds").glob("*.json"))},
        "too_small": sorted(set(small)),
        "cells": {
            day: {"rows": n, "flooded": wet, "without_rain": dry} for day, n, wet, dry in counted
        },
        "dataset": read(out / "training_dataset.json"),
        "model": read(out / "model.json") if (out / "model.json").exists() else None,
    }
    (out / "results.json").write_text(json.dumps(results, indent=1) + "\n")
    return results


def read(file: Path):
    return json.loads(file.read_text())
