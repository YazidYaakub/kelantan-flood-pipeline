"""Decides whether a results file may be published. Prints what is wrong with it if not."""

import json
import sys
from datetime import date
from pathlib import Path

from flood.season import monsoon_of

VERSION = 2
CELLS_PER_HECTARE = 100


def check(results: dict) -> list[str]:
    if results.get("version") != VERSION:
        return [f"results file version {results.get('version')}, expected {VERSION}"]
    if not results["passes"]:
        return ["there are no passes"]
    problems = []
    days = [p["day"] for p in results["passes"]]
    if len(days) != len(set(days)):
        problems.append("a pass is counted twice")
    for p in results["passes"]:
        problems += [f"{p['day']}: {problem}" for problem in _pass(p, results)]
    whole = {p["day"] for p in results["passes"] if not p["partial"]}
    if set(results["cells"]) != whole:
        problems.append("the matched cells are not those of the whole passes")
    if len({p["made_from"] for p in results["passes"]}) != len(days):
        problems.append("two passes claim to be made from the same images")
    return problems + _dataset(results)


def _pass(p: dict, results: dict) -> list[str]:
    problems = []
    year = str(monsoon_of(date.fromisoformat(p["day"])))
    if not p["dry_days"] or any(d[:4] != year or d >= p["day"] for d in p["dry_days"]):
        problems.append("its dry image is not from before the same monsoon")
    if p["partial"] != (p["covered"] < 0.95):
        problems.append("it is wrongly marked as whole or partial")
    buildings = sum(d["buildings"] for d in p["districts"].values())
    if buildings != p["recount"]["buildings"]:
        problems.append(
            f"PostGIS counted {buildings} buildings, DuckDB {p['recount']['buildings']}"
        )
    km = sum(d["road_km"] for d in p["districts"].values())
    if abs(km - p["recount"]["road_km"]) > max(0.05, 0.001 * km):
        problems.append(f"PostGIS measured {km:.2f} km of road, DuckDB {p['recount']['road_km']}")
    flooded = p["hectares"]["flooded"]
    by_district = sum(d["flooded_hectares"] for d in p["districts"].values())
    # Cells on a border are cut by it in one count and not in the other.
    if abs(by_district - flooded) > max(1, 0.005 * flooded):
        problems.append(
            f"districts add up to {by_district:.0f} ha flooded, the map says {flooded:.0f}"
        )
    if (cells := results["cells"].get(p["day"])) and not p["partial"]:
        for kind in ("flooded", "dry"):
            if cells[kind] != round(p["hectares"][kind] * CELLS_PER_HECTARE):
                problems.append(f"the matched cells and the flood map disagree on what was {kind}")
        if cells["map"] != p["made_from"]:
            problems.append("its cells were matched with an older flood map")
    return problems


def _dataset(results: dict) -> list[str]:
    made, problems = results["dataset"], []
    current = {p["day"]: p["made_from"] for p in results["passes"] if not p["partial"]}
    if made["made_from"] != current:
        problems.append("the training dataset is older than the flood maps")
    if sum(m["passes"] for m in made["monsoons"].values()) != len(current):
        problems.append("a pass is missing from the training dataset")
    return problems


def report(file: Path) -> int:
    problems = check(json.loads(file.read_text()))
    print("\n".join(f"FAIL {p}" for p in problems) or f"PASS {file}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(max(report(Path(f)) for f in sys.argv[1:]))
