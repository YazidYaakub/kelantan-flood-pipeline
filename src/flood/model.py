"""One simple model, to show that the Training dataset can be used. It is not a flood map.

It learns from the 2024 and 2025 Monsoons and is tested on 2026, which it has never seen.
"""

import json
from pathlib import Path

import duckdb
from sklearn.compose import make_column_transformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from flood.dataset import FACTS


def test(out: Path) -> dict:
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
    (out / "model.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
