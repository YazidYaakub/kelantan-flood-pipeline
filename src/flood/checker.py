"""Decides whether a results file may be published. Prints what is wrong with it if not."""

import json
import sys
from datetime import date, timedelta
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
    problems += _dataset(results) + _learned(results["learned"])
    return problems + check_forecasts(results["forecasts"]) + check_risk(results.get("risk"))


def _pass(p: dict, results: dict) -> list[str]:
    problems = []
    year = str(monsoon_of(date.fromisoformat(p["day"])))
    if not p["dry_days"] or any(d[:4] != year or d >= p["day"] for d in p["dry_days"]):
        problems.append("its dry image is not from before the same monsoon")
    if p["partial"] != (p["covered"] < 0.95):
        problems.append("it is wrongly marked as whole or partial")
    problems += _counts(p)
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


def _counts(p: dict) -> list[str]:
    """Two engines must count the same buildings and roads."""
    problems = []
    buildings = sum(d["buildings"] for d in p["districts"].values())
    if buildings != p["recount"]["buildings"]:
        problems.append(
            f"PostGIS counted {buildings} buildings, DuckDB {p['recount']['buildings']}"
        )
    km = sum(d["road_km"] for d in p["districts"].values())
    if abs(km - p["recount"]["road_km"]) > max(0.05, 0.001 * km):
        problems.append(f"PostGIS measured {km:.2f} km of road, DuckDB {p['recount']['road_km']}")
    return problems


def _dataset(results: dict) -> list[str]:
    made, problems = results["dataset"], []
    current = {p["day"]: p["made_from"] for p in results["passes"] if not p["partial"]}
    if made["made_from"] != current:
        problems.append("the training dataset is older than the flood maps")
    if sum(m["passes"] for m in made["monsoons"].values()) != len(current):
        problems.append("a pass is missing from the training dataset")
    return problems


def _learned(log: list[dict]) -> list[str]:
    """No model may be compared on a Pass it learned from, or take over without reason."""
    problems = []
    for entry in log:
        in_use = entry["in_use"]
        if (
            entry["compared"]
            and in_use["trained_until"]
            and in_use["trained_until"] >= entry["day"]
        ):
            problems.append(f"{entry['day']}: the model in use had already seen this pass")
        if entry["took_over"] and not entry["gain"] > 0:
            problems.append(f"{entry['day']}: a model took over without being better")
    return problems


def check_forecasts(records: list[dict]) -> list[str]:
    """Every Forecast must have been made from what was known on its issue day."""
    problems = []
    days = [r["issue_day"] for r in records]
    if len(days) != len(set(days)):
        problems.append("a forecast was made twice for one day")
    for r in records:
        problems += [f"forecast of {r['issue_day']}: {problem}" for problem in _forecast(r)]
    return problems


def _forecast(r: dict) -> list[str]:
    problems, issue = [], r["issue_day"]  # days written this way can be compared as text
    for what, day in {
        "a pass": r["last_pass"],
        "rain that fell": r["rain_until"],
        "a model that learned": r["model"]["trained_until"],
    }.items():
        if day and day >= issue:
            problems.append(f"it uses {what} on or after the issue day")
    if r["rain_forecast"] == "live" and r["made_at"][:10] != issue:
        problems.append("it was not made on its issue day")
    if not 0 < r["model"]["limit"] < 1:
        problems.append("its limit is not a chance")
    for lead, its in r["leads"].items():
        if its["day"] != str(date.fromisoformat(issue) + timedelta(int(lead))):
            problems.append(f"lead {lead} is for the wrong day")
        problems += _counts(its)
    return problems


def check_risk(risk: dict | None) -> list[str]:
    """The flood risk map must come with a fair test, and be shown only if it passed."""
    if not risk:
        return []
    if not risk["tests"]:
        return ["the risk map was never tested"]
    problems = []
    for test in risk["tests"]:
        if seen := set(test["learned_from"]) & set(test["monsoons"]):
            problems.append(f"the risk map was tested on {sorted(seen)}, which it learned from")
        ranking, caught = test["marks"]["ranking"], test["marks"]["caught"]
        passed = ranking["got"] > ranking["needed"] and caught["got"] >= caught["needed"]
        if test["passed"] != passed:
            problems.append("the risk map's test does not follow from its marks")
    if risk["shown"] and not risk["tests"][-1]["passed"]:
        problems.append("the risk map is shown although it failed its test")
    ground = risk["hectares"]["checked"]
    for level, share in {"high": 0.1, "moderate": 0.2}.items():
        if abs(ground[level] / sum(ground.values()) - share) > 0.01:
            problems.append(f"{level} risk is not {share:.0%} of the checked ground")
    for level, its in risk["stands"].items():
        for part in its.values():
            problems += [f"{level} risk: {problem}" for problem in _counts(part)]
        if its["checked"]["recount"]["buildings"] > its["all"]["recount"]["buildings"]:
            problems.append(f"{level} risk: more buildings on checked ground than on all")
    return problems


def report(file: Path) -> int:
    problems = check(json.loads(file.read_text()))
    print("\n".join(f"FAIL {p}" for p in problems) or f"PASS {file}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(max(report(Path(f)) for f in sys.argv[1:]))
