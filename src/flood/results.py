"""Collects everything a run found into one file, which the checker and the page read."""

import json
from pathlib import Path

from flood import forecast, learn, risk
from flood.area import Area
from flood.overture import RELEASE
from flood.pipeline import summaries

VERSION = 2


def build(area: Area, out: Path) -> dict:
    passes = summaries(out)
    small = [day for f in sorted((out / "too_small").glob("*.json")) for day in read(f)]
    results = {
        "version": VERSION,
        "area": area.name,
        "places": RELEASE,
        "passes": list(passes.values()),
        "seconds": {f.stem: read(f) for f in sorted((out / "seconds").glob("*.json"))},
        "too_small": sorted(set(small)),
        "cells": {f.stem: read(f) for f in sorted((out / "matched").glob("*.json"))},
        "dataset": read(out / "training_dataset.json"),
        "forecasts": forecast.records(out),
        "learned": learn.log(out),
        "risk": risk.record(out),
    }
    (out / "results.json").write_text(json.dumps(results, indent=1) + "\n")
    return results


def read(file: Path):
    return json.loads(file.read_text())
