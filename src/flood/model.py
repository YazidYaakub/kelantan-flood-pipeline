"""One simple model, to show that the Training dataset can be used. It is not a flood map.

It learns from the 2024 and 2025 Monsoons and is tested on 2026, which it has never seen.
"""

import json
from pathlib import Path

import duckdb
import numpy as np
from sklearn.compose import make_column_transformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from flood import raster
from flood.area import Area
from flood.dataset import FACTS, TEST_MONSOON
from flood.pipeline import summaries

NO_GUESS = 255


def test(area: Area, out: Path) -> dict:
    table = duckdb.sql(f"SELECT * FROM '{out}/training_dataset.parquet'").df()
    train, unseen = table[table.split == "train"], table[table.split == "test"]
    numbers = [f for f in FACTS if f != "land_cover"]
    model = make_pipeline(
        make_column_transformer(
            (StandardScaler(), numbers), (OneHotEncoder(handle_unknown="ignore"), ["land_cover"])
        ),
        LogisticRegression(max_iter=1000),
    )
    model.fit(train[list(FACTS)], train.flooded)
    chance = model.predict_proba(unseen[list(FACTS)])[:, 1]
    # The plainest rule anyone could use without a model: low ground floods.
    cut = train.height.median()
    result = {
        "trained_on": len(train),
        "tested_on": len(unseen),
        "model": {
            "accuracy": accuracy_score(unseen.flooded, chance > 0.5),
            "auc": roc_auc_score(unseen.flooded, chance),
        },
        "low_ground_rule": {
            "accuracy": accuracy_score(unseen.flooded, unseen.height < cut),
            "auc": roc_auc_score(unseen.flooded, -unseen.height),
        },
        "guessing": {"accuracy": 0.5, "auc": 0.5},
    }
    result["guess"] = guess(area, model, out)
    (out / "model.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def guess(area: Area, model, out: Path) -> dict:
    """The model's Guess for the largest flood of the Monsoon it was not trained on.

    A Guess is from 0 to 100. The model learned from as many flooded Cells as dry ones, so it is
    good for telling which Cells are likelier to flood, not how likely each one is.
    """
    unseen = {
        day: p["hectares"]["flooded"]
        for day, p in summaries(out).items()
        if p["monsoon"] == TEST_MONSOON and not p["partial"]
    }
    db = duckdb.connect()
    for day in sorted(unseen, key=unseen.get, reverse=True):
        cells = db.execute(f"""
            SELECT "row", col, flooded, {", ".join(FACTS)}
            FROM read_parquet('{out}/cells/day={day}/*.parquet')
            WHERE rain_30_days IS NOT NULL AND district IS NOT NULL""").df()
        if len(cells):
            break
    chance = model.predict_proba(cells[list(FACTS)])[:, 1]
    grid = np.full((area.height, area.width), NO_GUESS, "uint8")
    grid[cells["row"], cells["col"]] = np.round(chance * 100)
    raster.write(area, out / "guess.tif", grid, NO_GUESS)
    return {"day": day, "cells": len(cells), "auc": roc_auc_score(cells.flooded, chance)}
