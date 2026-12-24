"""The steps, one command each:

python -m flood places                        save buildings, roads, rivers and districts
python -m flood map AREA YEAR DIRECTION       Flood maps of one Monsoon from one Direction
python -m flood cells AREA            match judged Cells with their place and rain
    python -m flood page AREA                     pictures and numbers for the web page
"""

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from flood import overture, pipeline
from flood.area import AREAS

DATA = Path(os.environ.get("FLOOD_DATA", "data"))
OUT = Path(os.environ.get("FLOOD_OUT", "out"))
PER_CLASS = 1_000_000  # rows of each kind, in each part of the split
DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


def places() -> None:
    overture.extract(DATA / "overture" / overture.RELEASE)


def land(area: str) -> None:
    from flood.catalogue import ground
    from flood.run import land

    land(AREAS[area], ground(AREAS[area], DATA), OUT / area)


def map_monsoon(area: str, year: int, direction: str) -> list[str]:
    from flood.catalogue import monsoon

    out = OUT / area
    inputs, too_small = monsoon(AREAS[area], year, direction, DATA)
    made = pipeline.refresh(AREAS[area], inputs, out, DATABASE)
    file = out / "too_small" / f"{year}-{direction}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(too_small) + "\n")
    return made


def match_cells(area: str) -> dict[str, int]:
    from flood import cells, rain
    from flood.catalogue import kept_places

    out = OUT / area
    days = [date.fromisoformat(d) for d, p in pipeline.summaries(out).items() if not p["partial"]]
    for day in rain.fetch(days, DATA / "rain"):
        print(f"no rain published yet for {day}")
    return cells.build(AREAS[area], kept_places(DATA), DATA / "rain", out)


def finish(area: str) -> int:
    from flood import checker, dataset, model, results

    out = OUT / area
    made = dataset.build(AREAS[area], out, PER_CLASS)
    # The model needs both parts of the split. A run of a single year has only one.
    if len({part["split"] for part in made["by_split"]}) == 2:
        model.test(out)
    results.build(AREAS[area], out)
    return checker.report(out / "results.json")


def page(area: str) -> None:
    from flood import page
    from flood.catalogue import kept_places

    page.build(AREAS[area], kept_places(DATA), OUT / area, Path("site"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="flood", description=__doc__)
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("places")
    step = steps.add_parser("map")
    step.add_argument("area", choices=AREAS)
    step.add_argument("year", type=int)
    step.add_argument("direction", choices=["north", "south"])
    for name in ("land", "cells", "finish", "page"):
        steps.add_parser(name).add_argument("area", choices=AREAS)
    args = parser.parse_args()
    if args.step == "places":
        places()
    elif args.step == "page":
        page(args.area)
    elif args.step == "land":
        land(args.area)
    elif args.step == "map":
        print("made:", map_monsoon(args.area, args.year, args.direction))
    elif args.step == "finish":
        sys.exit(finish(args.area))
    else:
        print(json.dumps(match_cells(args.area), indent=2))
