"""What happens when a new Pass arrives: score, compare, train again, and perhaps replace.

In this order, so that no model is ever scored on a Pass it learned from:
1. the saved Forecasts for that day are scored against the Flood map;
2. the model in use and the waiting model are compared on the Pass;
3. the waiting model takes over if it was better on average over the last five Passes;
4. a new waiting model learns from everything, the new Pass included.
"""

import hashlib
import json
from datetime import date, timedelta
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
KEPT = 30  # days a Forecast's maps are at hand, to be scored when a Pass is late
SHOWN = 8  # scored Passes whose Forecast can be seen beside what radar saw
ENOUGH = 100  # hectares of flood. A Pass with less says little about a model


def waiting_for(out: Path) -> list[date]:
    """The Passes to go through, oldest first: those since the models were chosen, and older ones
    that a saved Forecast speaks of."""
    since = _choice(out).get("learned_until", "")
    done = {entry["day"] for entry in log(out)}
    said = {its["day"] for r in forecast.records(out) for its in r["leads"].values()}
    whole = [day for day, p in summaries(out).items() if not p["partial"]]
    new = (d for d in whole if d not in done and (d > since or d in said))
    return [date.fromisoformat(d) for d in sorted(new)]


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
    # A Pass can arrive after a later one. What was learned from that one is kept.
    until = max([str(day), *(m.trained_until or "" for m in _both(out) if m)])
    waiting = _learn(out, rows[(rows.day <= until) & (rows.monsoon >= FIRST)])
    done = {
        "day": str(day),
        "forecasts": scores,
        **decision,
        "waiting": {"name": waiting.name, "trained_until": waiting.trained_until},
    }
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(done, indent=1) + "\n")
    return done


def score_forecasts(out: Path, day: date, of: str = "forecasts") -> list[dict]:
    """Every saved Forecast for this day against its Flood map, and against the simple rule."""
    with rasterio.open(out / "flood_map" / f"{day}.tif") as f:
        found = f.read(1)
    actual = summaries(out)[str(day)]["districts"].values()
    scored = []
    for record in forecast.records(out, of):
        for lead, its in record["leads"].items():
            if its["day"] != str(day):
                continue
            folder = out / of / record["issue_day"]
            file = folder / f"chance-{lead}.tif"
            if not file.exists():
                print(f"{day} came too late to score the forecast of {record['issue_day']}")
                continue
            _unchanged(file, its["fingerprint"])
            with rasterio.open(file) as f:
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


def _unchanged(file: Path, fingerprint: str) -> None:
    if hashlib.sha256(file.read_bytes()).hexdigest() != fingerprint:
        raise ValueError(f"{file} is not the forecast that was saved")


def wanted(out: Path, today: date) -> list[str]:
    """The issue days of Forecasts still needed as pictures: to be scored soon, or shown."""
    recent = [str(today - timedelta(n)) for n in range(KEPT)]
    shown = [s["issue_day"] for entry in log(out)[-SHOWN:] for s in entry["forecasts"]]
    latest = [r["issue_day"] for r in forecast.records(out)[-1:]]
    return sorted({*recent, *shown, *latest})


def _compare(out: Path, day: date, rows) -> dict:
    """Both models on a Pass neither has seen."""
    decision = {"in_use": None, "compared": None, "why": None, "took_over": False}
    in_use, waiting = _both(out)
    if in_use:
        decision["in_use"] = {"name": in_use.name, "trained_until": in_use.trained_until}
    if not (in_use and waiting):
        decision["why"] = "there was no new model yet"
    elif summaries(out)[str(day)]["hectares"]["flooded"] < ENOUGH or rows.empty:
        decision["why"] = "there was too little flood"
    elif any((m.trained_until or "") >= str(day) for m in (in_use, waiting)):
        decision["why"] = "a model may have learned from it"
    if decision["why"]:
        return decision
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


def _both(out: Path) -> list:
    """The model in use and the waiting one, or nothing in the place of one that is not there."""
    files = [out / "model" / f"{which}.joblib" for which in ("in_use", "waiting")]
    return [models.load(f) if f.exists() else None for f in files]


def _choice(out: Path) -> dict:
    return json.loads((out / "model" / "choice.json").read_text())


def _since_last_change(out: Path) -> list[dict]:
    """The comparisons of the two models there are now."""
    chosen = _choice(out).get("learned_until", "")
    found = []
    for entry in log(out):
        if entry["day"] <= chosen:
            continue
        if entry["took_over"]:
            found = []
        elif entry["compared"]:
            found.append(entry["compared"])
    return found


def _learn(out: Path, rows) -> models.Learned:
    choice = _choice(out)
    model = models.train(choice["learner"], rows, choice["limit"])
    models.save(model, out / "model" / "waiting.joblib")
    return model


def log(out: Path) -> list[dict]:
    """What was done after each Pass, oldest first."""
    return [json.loads(f.read_text()) for f in sorted((out / "model" / "log").glob("*.json"))]
