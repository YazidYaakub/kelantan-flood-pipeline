"""Chooses the model once, on Monsoons before 2026, always testing on a later Monsoon.

The 2026 Monsoon is looked at only after the choice is written down.
"""

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from flood import models
from flood.dataset import load
from flood.score import best_limit, score

FIRST = 2018  # 2017 has no history before it, so it serves only as history
TESTS = (2020, 2021, 2022, 2023, 2024, 2025)
KEPT_ASIDE = 2026


def choose(out: Path) -> dict:
    rows = load(out, before=KEPT_ASIDE)
    rows = rows[rows.monsoon >= FIRST].reset_index(drop=True)
    said = {name: np.full(len(rows), np.nan) for name in (*models.RULES, *models.KINDS)}
    for monsoon in TESTS:
        test = (rows.monsoon == monsoon).to_numpy()
        for name, rule in models.RULES.items():
            said[name][test] = rule.chance(rows[test])
        earlier = rows[rows.monsoon < monsoon]
        for name in models.KINDS:
            said[name][test] = models.train(name, earlier, 0.5).chance(rows[test])
            print(f"{name}: tested on {monsoon}", flush=True)
    tested = rows.monsoon.isin(TESTS).to_numpy()
    rows, said = rows[tested], {name: s[tested] for name, s in said.items()}
    report = {}
    for name, chance in said.items():
        limit = best_limit(rows.flooded, chance, rows.stands_for)
        by_monsoon = {str(m): _of(rows, chance, limit, rows.monsoon == m) for m in TESTS}
        report[name] = {
            "limit": limit,
            "ranking": float(np.mean([s["ranking"] for s in by_monsoon.values()])),
            "all": _of(rows, chance, limit, rows.monsoon > 0),
            "by_monsoon": by_monsoon,
            "by_lead": {str(n): _of(rows, chance, limit, rows.lead == n) for n in (1, 2, 3)},
            "by_rain": {
                kind: _of(rows, chance, limit, rows.ahead_kind == kind)
                for kind in sorted(rows.ahead_kind.dropna().unique())
            },
            "steady": _steady(rows, chance),
        }
    best = max(report, key=lambda name: report[name]["ranking"])
    learner = max(models.KINDS, key=lambda name: report[name]["ranking"])
    choice = {
        "chosen": best,  # may be a rule, if no model beats it
        "learner": learner,
        "limit": report[learner]["limit"],
        "tested": report,
    }
    file = out / "model" / "choice.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(choice, indent=1) + "\n")
    return choice


def look_at_the_last(out: Path) -> dict:
    """Scores everything once on the Monsoon that was kept aside, with the limits as chosen."""
    file = out / "model" / "choice.json"
    choice = json.loads(file.read_text())
    rows = load(out)
    rows = rows[rows.monsoon >= FIRST].reset_index(drop=True)
    unseen, earlier = rows[rows.monsoon == KEPT_ASIDE], rows[rows.monsoon < KEPT_ASIDE]
    found = {}
    for name, tested in choice["tested"].items():
        rule = models.RULES.get(name)
        model = rule or models.train(name, earlier, tested["limit"])
        if name == choice["learner"]:
            models.save(model, out / "model" / "look_back.joblib")
        found[name] = _of(unseen, model.chance(unseen), tested["limit"], unseen.lead > 0)
    choice["kept_aside"] = {"monsoon": KEPT_ASIDE, "passes": unseen.day.nunique(), "scores": found}
    file.write_text(json.dumps(choice, indent=1) + "\n")
    return choice


def put_in_use(out: Path) -> None:
    """Trains what was chosen on every Pass so far. From then on `learn` takes care of it."""
    choice = json.loads((out / "model" / "choice.json").read_text())
    rows = load(out)
    learned = models.train(choice["learner"], rows[rows.monsoon >= FIRST], choice["limit"])
    rule = models.RULES.get(choice["chosen"])
    if rule:
        rule = replace(rule, limit=choice["tested"][rule.name]["limit"])
        models.save(learned, out / "model" / "waiting.joblib")
    models.save(rule or learned, out / "model" / "in_use.joblib")
    choice["learned_until"] = learned.trained_until
    (out / "model" / "choice.json").write_text(json.dumps(choice, indent=1) + "\n")


def _of(rows: pd.DataFrame, chance: np.ndarray, limit: float, which) -> dict:
    which = np.asarray(which)
    its = rows[which]
    return score(its.flooded, chance[which], its.stands_for, limit)


def _steady(rows: pd.DataFrame, chance: np.ndarray) -> list[dict]:
    """Do stated chances hold? Of the Cells given about 30%, about 30% should have flooded."""
    edges = [0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0001]
    group = np.digitize(chance, edges) - 1
    found = []
    for n in range(len(edges) - 1):
        its = rows[group == n]
        if len(its) >= 500:
            weight = its.stands_for
            found.append(
                {
                    "said": float(np.average(chance[group == n], weights=weight)),
                    "flooded": float(np.average(its.flooded, weights=weight)),
                }
            )
    return found
