"""Decides whether a results file may be published. Prints what is wrong with it if not."""

import json
import sys
from datetime import date
from pathlib import Path

from flood.season import monsoon_of

VERSION = 1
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
    return problems + _dataset(results) + _model(results)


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
        if cells["flooded"] != round(flooded * CELLS_PER_HECTARE):
            problems.append("the matched cells and the flood map disagree on what was flooded")
        if cells["rows"] != round((flooded + p["hectares"]["dry"]) * CELLS_PER_HECTARE):
            problems.append("some judged cells were lost or repeated when matching")
    return problems


def _dataset(results: dict) -> list[str]:
    made, problems = results["dataset"], []
    current = {p["day"]: p["made_from"] for p in results["passes"] if not p["partial"]}
    if made["made_from"] != current:
        problems.append("the training dataset is older than the flood maps")
    without = sorted(d for d, c in results["cells"].items() if c["without_rain"] == c["rows"])
    if not set(without) <= set(made["days_without_rain"]):
        problems.append("a pass without rainfall is not listed")
    return problems


def _model(results: dict) -> list[str]:
    rows = {"train": 0, "test": 0}
    for part in results["dataset"]["by_split"]:
        rows[part["split"]] += part["rows"]
    if not all(rows.values()):  # a run of a single Monsoon has nothing to test on
        return []
    if not (model := results["model"]):
        return ["the model is missing"]
    problems = []
    if (model["trained_on"], model["tested_on"]) != (rows["train"], rows["test"]):
        problems.append("the model is older than the training dataset")
    if model["model"]["auc"] <= 0.5:
        problems.append("the model is no better than guessing")
    latest = max(monsoon_of(date.fromisoformat(p["day"])) for p in results["passes"])
    if monsoon_of(date.fromisoformat(model["guess"]["day"])) != latest:
        problems.append("the guess is for a pass it learned from")
    return problems


def report(file: Path) -> int:
    problems = check(json.loads(file.read_text()))
    print("\n".join(f"FAIL {p}" for p in problems) or f"PASS {file}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(max(report(Path(f)) for f in sys.argv[1:]))
