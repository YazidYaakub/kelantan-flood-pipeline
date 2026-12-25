"""The steps, one command each:

python -m flood places                        save buildings, roads, rivers and districts
python -m flood news AREA YEAR                the Directions with new Passes
python -m flood map AREA YEAR DIRECTION       Flood maps of one Monsoon from one Direction
python -m flood land AREA                     height, slope, land cover, distance to rivers
python -m flood cells AREA                    match a sample of Cells with what was known before
python -m flood finish AREA                   dataset, results and their check
python -m flood page AREA                     pictures and numbers for the web page
"""

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from flood import overture, pipeline
from flood.area import AREAS

DATA = Path(os.environ.get("FLOOD_DATA", "data"))
OUT = Path(os.environ.get("FLOOD_OUT", "out"))
DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


@contextmanager
def timed(area: str, step: str):
    """Notes how long a step took, for the Replay."""
    began = time.monotonic()
    yield
    file = OUT / area / "seconds" / f"{step}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"{time.monotonic() - began:.1f}\n")


def places() -> None:
    overture.extract(DATA / "overture" / overture.RELEASE)


def land(area: str) -> None:
    from flood.catalogue import ground
    from flood.run import land

    with timed(area, "land"):
        land(AREAS[area], ground(AREAS[area], DATA), OUT / area)


def map_monsoon(area: str, year: int, direction: str) -> list[str]:
    """Maps the Passes that are new, or whose images or rules changed."""
    from flood.catalogue import kept_places, listed, monsoon

    out = OUT / area
    images, too_small = listed(AREAS[area], year, direction, kept_places(DATA))
    made = []
    if days := pipeline.outdated(images, out):
        inputs = monsoon(AREAS[area], images, days, DATA)
        made = pipeline.refresh(AREAS[area], inputs, out, DATABASE)
    file = out / "too_small" / f"{year}-{direction}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(too_small) + "\n")
    return made


def news(area: str, year: int) -> list[str]:
    """The Directions from which there are Passes to map. Fetches no images."""
    from flood.catalogue import kept_places, listed

    found = []
    for direction in ("north", "south"):
        images, _ = listed(AREAS[area], year, direction, kept_places(DATA))
        days = pipeline.outdated(images, OUT / area)
        print(f"{year} {direction}: {', '.join(map(str, days)) or 'nothing new'}", file=sys.stderr)
        found += [direction] if days else []
    return found


def match_cells(area: str) -> list[str]:
    """Samples the Passes that are new, or whose sources changed."""
    from flood import cells, history, rain, rain_ahead
    from flood.catalogue import kept_places

    out, folder = OUT / area, DATA / "rain"
    known = cells.whole_passes(out)
    issues = sorted({t.issue for t in cells.targets(known, known)})
    for day in rain.fetch(issues, folder):
        print(f"backup rain for {day}")
    for day in rain_ahead.fetch(issues, folder):
        print(f"no forecast rain for {day}")
    made = []
    with timed(area, "cells"):
        for monsoon in sorted({p["monsoon"] for p in pipeline.summaries(out).values()}):
            if not (out / "history" / f"{monsoon}.tif").exists():
                history.before(AREAS[area], out, monsoon)
            made += cells.match(AREAS[area], kept_places(DATA), folder, out, monsoon)
            history.count(AREAS[area], out, monsoon)
    return made


def finish(area: str) -> int:
    from flood import checker, dataset, results

    out = OUT / area
    with timed(area, "dataset"):
        dataset.build(AREAS[area], out)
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
    step = steps.add_parser("news")
    step.add_argument("area", choices=AREAS)
    step.add_argument("year", type=int)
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
    elif args.step == "news":
        print(" ".join(news(args.area, args.year)))
    elif args.step == "finish":
        sys.exit(finish(args.area))
    else:
        print(json.dumps(match_cells(args.area), indent=2))
