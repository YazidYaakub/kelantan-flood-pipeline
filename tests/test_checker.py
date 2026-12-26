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
    "version": 2,
    "passes": [one_pass("2024-11-29", "aaa"), one_pass("2026-11-26", "bbb")],
    "cells": {
        "2024-11-29": {"flooded": 6_000, "dry": 4_000, "map": "aaa"},
        "2026-11-26": {"flooded": 6_000, "dry": 4_000, "map": "bbb"},
    },
    "dataset": {
        "made_from": {"2024-11-29": "aaa", "2026-11-26": "bbb"},
        "monsoons": {"2024": {"passes": 1}, "2026": {"passes": 1}},
    },
    "forecasts": [],
    "learned": [
        {
            "day": "2026-11-26",
            "in_use": {"name": "a model", "trained_until": "2026-11-20"},
            "compared": {"in_use": 0.4, "waiting": 0.5},
            "took_over": True,
            "gain": 0.1,
        }
    ],
}


def test_a_good_file_passes():
    assert checker.check(GOOD) == []


def test_a_january_pass_is_compared_with_the_autumn_before():
    results = copy.deepcopy(GOOD)
    results["passes"].append({**one_pass("2027-01-13", "ccc"), "dry_days": ["2026-09-01"]})
    results["cells"]["2027-01-13"] = {"flooded": 6_000, "dry": 4_000, "map": "ccc"}
    results["dataset"]["made_from"]["2027-01-13"] = "ccc"
    results["dataset"]["monsoons"]["2026"]["passes"] = 2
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
        (spoil(["version"], 1), "version"),
        (spoil(["passes"], []), "no passes"),
        (spoil(["passes", 1, "day"], "2024-11-29"), "counted twice"),
        (spoil(["passes", 0, "recount", "buildings"], 19), "DuckDB 19"),
        (spoil(["passes", 0, "recount", "road_km"], 7.5), "km of road"),
        (spoil(["passes", 0, "districts", "A", "flooded_hectares"], 50.0), "add up to"),
        (spoil(["passes", 0, "dry_days"], ["2024-09-01", "2024-12-01"]), "dry image"),
        (spoil(["passes", 0, "dry_days"], ["2023-09-01"]), "dry image"),
        (spoil(["passes", 0, "covered"], 0.5), "wrongly marked"),
        (spoil(["passes", 1, "made_from"], "aaa"), "same images"),
        (spoil(["cells", "2024-11-29", "dry"], 3_999), "disagree on what was dry"),
        (spoil(["cells", "2024-11-29", "flooded"], 5_999), "disagree on what was flooded"),
        (spoil(["cells", "2024-11-29", "map"], "old"), "older flood map"),
        (lambda r: r["cells"].pop("2026-11-26"), "not those of the whole passes"),
        (spoil(["dataset", "made_from", "2024-11-29"], "old"), "older than"),
        (spoil(["dataset", "monsoons", "2024", "passes"], 0), "missing from the training dataset"),
        (spoil(["learned", 0, "in_use", "trained_until"], "2026-11-26"), "already seen this pass"),
        (spoil(["learned", 0, "gain"], -0.1), "without being better"),
        (lambda r: r["forecasts"].extend([FORECAST, FORECAST]), "twice"),
    ],
)
def test_a_spoiled_file_is_refused(change, says):
    results = copy.deepcopy(GOOD)
    change(results)
    assert any(says in problem for problem in checker.check(results))


FORECAST = {
    "issue_day": "2026-12-26",
    "made_at": "2026-12-26T09:20:00+00:00",
    "model": {"name": "a model", "limit": 0.4, "trained_until": "2026-12-20"},
    "last_pass": "2026-12-20",
    "rain_until": "2026-12-25",
    "rain_forecast": "live",
    "leads": {
        str(n): {
            "day": f"2026-12-{26 + n}",
            "districts": {"A": dict(DISTRICT), "B": dict(DISTRICT)},
            "recount": {"buildings": 20, "road_km": 8.0},
        }
        for n in (1, 2, 3)
    },
}


def test_a_good_forecast_passes():
    assert checker.check_forecasts([FORECAST]) == []


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (spoil(["last_pass"], "2026-12-26"), "a pass on or after"),
        (spoil(["rain_until"], "2026-12-26"), "rain that fell on or after"),
        (spoil(["model", "trained_until"], "2026-12-27"), "a model that learned on or after"),
        (spoil(["made_at"], "2026-12-28T09:20:00+00:00"), "not made on its issue day"),
        (spoil(["model", "limit"], 40), "not a chance"),
        (spoil(["leads", "2", "day"], "2026-12-29"), "lead 2 is for the wrong day"),
        (spoil(["leads", "1", "recount", "buildings"], 21), "DuckDB 21"),
    ],
)
def test_a_forecast_that_saw_the_future_is_refused(change, says):
    record = copy.deepcopy(FORECAST)
    change(record)
    assert any(says in problem for problem in checker.check_forecasts([record]))


STANDS = {"districts": {"A": dict(DISTRICT)}, "recount": {"buildings": 10, "road_km": 4.0}}
RISK = {
    "shown": True,
    "hectares": {"checked": {"low": 700.0, "moderate": 200.0, "high": 100.0}},
    "stands": {"high": {"checked": copy.deepcopy(STANDS), "all": copy.deepcopy(STANDS)}},
    "tests": [
        {
            "learned_from": [2017, 2018],
            "monsoons": [2019],
            "marks": {
                "ranking": {"got": 0.3, "needed": 0.2},
                "caught": {"got": 0.8, "needed": 0.7},
            },
            "passed": True,
        }
    ],
}


def test_a_tested_risk_map_passes_and_none_is_needed():
    assert checker.check_risk(RISK) == []
    assert checker.check_risk(None) == []


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (spoil(["tests"], []), "never tested"),
        (spoil(["tests", 0, "learned_from"], [2018, 2019]), "which it learned from"),
        (spoil(["tests", 0, "marks", "caught", "got"], 0.6), "does not follow"),
        (spoil(["tests", 0, "marks", "ranking", "got"], 0.2), "does not follow"),
        (spoil(["tests", 0, "passed"], False), "although it failed"),
        (spoil(["hectares", "checked", "high"], 150.0), "not 10%"),
        (spoil(["stands", "high", "all", "recount", "buildings"], 11), "DuckDB 11"),
        (
            spoil(
                ["stands", "high", "all"],
                {"districts": {}, "recount": {"buildings": 0, "road_km": 0}},
            ),
            "more buildings",
        ),
    ],
)
def test_a_risk_map_without_a_fair_test_is_refused(change, says):
    risk = copy.deepcopy(RISK)
    change(risk)
    assert any(says in problem for problem in checker.check_risk(risk))


def test_two_forecasts_for_one_day_are_refused():
    assert "twice" in checker.check_forecasts([FORECAST, FORECAST])[0]
