"""The steps, one command each:

python -m flood places                        save buildings, roads, rivers and districts
python -m flood map AREA YEAR DIRECTION       Flood maps of one Monsoon from one Direction
python -m flood cells AREA            match judged Cells with their place and rain
"""

import argparse
import json
import os
from datetime import date
from pathlib import Path

from flood import overture, pipeline
from flood.area import AREAS

DATA = Path(os.environ.get("FLOOD_DATA", "data"))
OUT = Path(os.environ.get("FLOOD_OUT", "out"))
DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


def places() -> None:
    overture.extract(DATA / "overture" / overture.RELEASE)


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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="flood", description=__doc__)
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("places")
    step = steps.add_parser("map")
    step.add_argument("area", choices=AREAS)
    step.add_argument("year", type=int)
    step.add_argument("direction", choices=["north", "south"])
    step = steps.add_parser("cells")
    step.add_argument("area", choices=AREAS)
    args = parser.parse_args()
    if args.step == "places":
        places()
    elif args.step == "map":
        print("made:", map_monsoon(args.area, args.year, args.direction))
    else:
        print(json.dumps(match_cells(args.area), indent=2))
