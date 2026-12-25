"""What happens when a new Pass arrives: score, compare, train again, and perhaps replace.

In this order, so that no model is ever scored on a Pass it learned from:
1. the saved Forecasts for that day are scored against the Flood map;
2. the model in use and the waiting model are compared on the Pass;
3. the waiting model takes over if it was better on average over the last five Passes;
4. a new waiting model learns from everything, the new Pass included.
"""

import json
from datetime import date
from pathlib import Path

import numpy as np
import rasterio

from flood import forecast, models
from flood.choose import FIRST
from flood.dataset import load
from flood.pipeline import summaries
from flood.run import DRY, FLOODED
from flood.score import score

NEEDED = 5  # Passes in a comparison
ENOUGH = 100  # hectares of flood. A Pass with less says little about a model


def after_pass(out: Path, day: date) -> dict:
    """Does all of it for one Pass. A Pass that was handled before is left alone."""
    file = out / "model" / "log" / f"{day}.json"
    if file.exists():
        return json.loads(file.read_text())
    scores = score_forecasts(out, day)
    rows = load(out)
    decision = _compare(out, day, rows[rows.day == str(day)])
    if decision["took_over"]:
        (out / "model" / "waiting.joblib").replace(out / "model" / "in_use.joblib")
    waiting = _learn(out, rows[(rows.day <= str(day)) & (rows.monsoon >= FIRST)])
    done = {
        "day": str(day),
        "forecasts": scores,
        **decision,
        "waiting": {"name": waiting.name, "trained_until": waiting.trained_until},
    }
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(done, indent=1) + "\n")
    return done


def score_forecasts(out: Path, day: date) -> list[dict]:
    """Every saved Forecast for this day against its Flood map, and against the simple rule."""
    with rasterio.open(out / "flood_map" / f"{day}.tif") as f:
        found = f.read(1)
    actual = summaries(out)[str(day)]["districts"].values()
    scored = []
    for record in forecast.records(out):
        for lead, its in record["leads"].items():
            if its["day"] != str(day):
                continue
            folder = out / "forecasts" / record["issue_day"]
            with rasterio.open(folder / f"chance-{lead}.tif") as f:
                chance = f.read(1)
            judged = np.isin(found, (DRY, FLOODED)) & (chance != forecast.NO_CHANCE)
            flooded = found[judged] == FLOODED
            limit = record["model"]["limit"]
            rule = None
            if record["last_pass"]:
                with rasterio.open(out / "flood_map" / f"{record['last_pass']}.tif") as f:
                    rule = score(flooded, f.read(1)[judged] == FLOODED)
            said = its["districts"].values()
            scored.append(
                {
                    "issue_day": record["issue_day"],
                    "lead": int(lead),
                    "model": record["model"]["name"],
                    **score(flooded, chance[judged] / 100, limit=limit),
                    "same_as_last_pass": rule,
                    "buildings": [
                        sum(d["buildings"] for d in said),
                        sum(d["buildings"] for d in actual),
                    ],
                    "road_km": [
                        round(sum(d["road_km"] for d in said), 1),
                        round(sum(d["road_km"] for d in actual), 1),
                    ],
                }
            )
    return scored


def _compare(out: Path, day: date, rows) -> dict:
    """Both models on a Pass neither has seen."""
    decision = {"in_use": None, "compared": None, "took_over": False}
    files = [out / "model" / f"{which}.joblib" for which in ("in_use", "waiting")]
    if not files[0].exists():
        return decision
    in_use = models.load(files[0])
    decision["in_use"] = {"name": in_use.name, "trained_until": in_use.trained_until}
    flooded = summaries(out)[str(day)]["hectares"]["flooded"]
    if not files[1].exists() or flooded < ENOUGH or rows.empty:
        return decision
    waiting = models.load(files[1])
    for model in (in_use, waiting):
        if model.trained_until and model.trained_until >= str(day):
            raise ValueError(f"{model.name} already learned from {day}")
    ranking = [
        score(rows.flooded, m.chance(rows), rows.stands_for)["ranking"] for m in (in_use, waiting)
    ]
    decision["compared"] = {"in_use": ranking[0], "waiting": ranking[1]}
    recent = [*_since_last_change(out), decision["compared"]][-NEEDED:]
    gain = float(np.mean([c["waiting"] - c["in_use"] for c in recent]))
    decision["passes_compared"] = len(recent)
    decision["gain"] = gain
    decision["took_over"] = len(recent) == NEEDED and gain > 0
    return decision


def _since_last_change(out: Path) -> list[dict]:
    found = []
    for entry in log(out):
        if entry["took_over"]:
            found = []
        elif entry["compared"]:
            found.append(entry["compared"])
    return found


def _learn(out: Path, rows) -> models.Learned:
    choice = json.loads((out / "model" / "choice.json").read_text())
    model = models.train(choice["learner"], rows, choice["limit"])
    models.save(model, out / "model" / "waiting.joblib")
    return model


def log(out: Path) -> list[dict]:
    """What was done after each Pass, oldest first."""
    return [json.loads(f.read_text()) for f in sorted((out / "model" / "log").glob("*.json"))]
