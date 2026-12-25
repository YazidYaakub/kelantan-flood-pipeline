"""The checker must refuse a results file with something wrong in it."""

import copy

import pytest

from flood import checker

DISTRICT = {"buildings": 10, "road_km": 4.0, "flooded_hectares": 30.0}


def one_pass(day, made_from):
    return {
        "day": day,
        "dry_days": [f"{day[:4]}-09-01", f"{day[:4]}-10-01"],
        "covered": 1.0,
        "partial": False,
        "made_from": made_from,
        "hectares": {"flooded": 60.0, "dry": 40.0, "permanent_water": 1.0, "unknown": 9.0},
        "districts": {"A": dict(DISTRICT), "B": dict(DISTRICT)},
        "recount": {"buildings": 20, "road_km": 8.0},
    }


GOOD = {
    "version": 1,
    "passes": [one_pass("2024-11-29", "aaa"), one_pass("2026-11-26", "bbb")],
    "cells": {
        d: {"rows": 10_000, "flooded": 6_000, "without_rain": 0}
        for d in ("2024-11-29", "2026-11-26")
    },
    "dataset": {
        "made_from": {"2024-11-29": "aaa", "2026-11-26": "bbb"},
        "days_without_rain": [],
        "by_split": [
            {"split": split, "flooded": flooded, "rows": rows}
            for split, rows in (("train", 500), ("test", 300))
            for flooded in (False, True)
        ],
    },
    "model": {
        "trained_on": 1_000,
        "tested_on": 600,
        "model": {"accuracy": 0.75, "auc": 0.81},
        "guess": {"day": "2026-11-26"},
    },
}


def test_a_good_file_passes():
    assert checker.check(GOOD) == []


def test_a_dataset_of_one_monsoon_needs_no_model():
    results = copy.deepcopy(GOOD)
    results["dataset"]["by_split"] = results["dataset"]["by_split"][:2]
    results["model"] = None
    assert checker.check(results) == []


def test_a_january_pass_is_compared_with_the_autumn_before():
    results = copy.deepcopy(GOOD)
    results["passes"].append({**one_pass("2027-01-13", "ccc"), "dry_days": ["2026-09-01"]})
    results["cells"]["2027-01-13"] = {"rows": 10_000, "flooded": 6_000, "without_rain": 0}
    results["dataset"]["made_from"]["2027-01-13"] = "ccc"
    assert checker.check(results) == []
    results["passes"][-1]["dry_days"] = ["2025-09-01"]
    assert "dry image" in checker.check(results)[0]


def spoil(path, value):
    def change(results):
        *parents, last = path
        for key in parents:
            results = results[key]
        results[last] = value

    return change


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (spoil(["version"], 2), "version"),
        (spoil(["passes"], []), "no passes"),
        (spoil(["passes", 1, "day"], "2024-11-29"), "counted twice"),
        (spoil(["passes", 0, "recount", "buildings"], 19), "DuckDB 19"),
        (spoil(["passes", 0, "recount", "road_km"], 7.5), "km of road"),
        (spoil(["passes", 0, "districts", "A", "flooded_hectares"], 50.0), "add up to"),
        (spoil(["passes", 0, "dry_days"], ["2024-09-01", "2024-12-01"]), "dry image"),
        (spoil(["passes", 0, "dry_days"], ["2023-09-01"]), "dry image"),
        (spoil(["passes", 0, "covered"], 0.5), "wrongly marked"),
        (spoil(["passes", 1, "made_from"], "aaa"), "same images"),
        (spoil(["cells", "2024-11-29", "rows"], 9_999), "lost or repeated"),
        (spoil(["cells", "2024-11-29", "flooded"], 5_999), "disagree"),
        (lambda r: r["cells"].pop("2026-11-26"), "not those of the whole passes"),
        (spoil(["dataset", "made_from", "2024-11-29"], "old"), "older than"),
        (spoil(["cells", "2026-11-26", "without_rain"], 10_000), "without rainfall"),
        (spoil(["model"], None), "the model is missing"),
        (spoil(["model", "trained_on"], 999), "older than the training dataset"),
        (spoil(["model", "tested_on"], 599), "older than the training dataset"),
        (spoil(["model", "model", "auc"], 0.5), "no better than guessing"),
        (spoil(["model", "guess", "day"], "2024-11-29"), "guess is for a pass it learned from"),
    ],
)
def test_a_spoiled_file_is_refused(change, says):
    results = copy.deepcopy(GOOD)
    change(results)
    assert any(says in problem for problem in checker.check(results))
