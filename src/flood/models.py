"""What can make a Forecast: two rules that need no model, and models that learn.

Each one turns rows with what was known on the issue day into the chance, from 0 to 1, that the
Cell is flooded on the target day.
"""

from dataclasses import dataclass
from functools import partial
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import make_column_transformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier

from flood.known import KNOWN


@dataclass(frozen=True)
class LastPass:
    """It is flooded where it was on the last Pass. Before the first one, nowhere."""

    name: str = "same as the last pass"
    limit: float = 0.5
    trained_until: str | None = None

    def chance(self, rows: pd.DataFrame) -> np.ndarray:
        return rows["last_flooded"].fillna(0).to_numpy("float32")


@dataclass(frozen=True)
class History:
    """It floods as often as it did in earlier Monsoons."""

    name: str = "where it flooded before"
    limit: float = 0.5
    trained_until: str | None = None

    def chance(self, rows: pd.DataFrame) -> np.ndarray:
        return rows["history"].fillna(0).to_numpy("float32") / 100


@dataclass(frozen=True)
class Learned:
    name: str
    limit: float
    trained_until: str
    trained_on: int  # Passes
    estimator: object

    def chance(self, rows: pd.DataFrame) -> np.ndarray:
        return self.estimator.predict_proba(_facts(rows))[:, 1].astype("float32")


def _logistic():
    numbers = [name for name in KNOWN if name != "land_cover"]
    return make_pipeline(
        make_column_transformer(
            (
                make_pipeline(
                    SimpleImputer(strategy="median", add_indicator=True), StandardScaler()
                ),
                numbers,
            ),
            (OneHotEncoder(handle_unknown="ignore"), ["land_cover"]),
        ),
        LogisticRegression(max_iter=500),
    )


def _forest(leaf: int):
    return RandomForestClassifier(
        n_estimators=200, min_samples_leaf=leaf, max_samples=0.3, n_jobs=-1, random_state=1
    )


def _boosted(depth: int):
    return XGBClassifier(
        n_estimators=300,
        max_depth=depth,
        learning_rate=0.05,
        subsample=0.7,
        colsample_bytree=0.7,
        min_child_weight=20,
        n_jobs=-1,
        random_state=1,
    )


KINDS = {
    "logistic regression": _logistic,
    "random forest, small leaves": partial(_forest, 50),
    "random forest, large leaves": partial(_forest, 500),
    "xgboost, shallow": partial(_boosted, 3),
    "xgboost, deep": partial(_boosted, 6),
}
RULES = {rule.name: rule for rule in (LastPass(), History())}
MOST_ROWS = 1_500_000  # more rows of the same Passes add nothing, and this fits in memory


def train(name: str, rows: pd.DataFrame, limit: float) -> Learned:
    """`rows` hold a sample of each Pass. Each counts for as many Cells as it stands for, so
    the chances come out at the true share of flooded ground."""
    if len(rows) > MOST_ROWS:
        rows = rows.sample(MOST_ROWS, random_state=1)
    weights = (rows.stands_for / rows.stands_for.mean()).to_numpy()
    estimator = KINDS[name]()
    step = {"logisticregression__sample_weight": weights}
    how = step if name == "logistic regression" else {"sample_weight": weights}
    estimator.fit(_facts(rows), rows.flooded.astype("int8"), **how)
    until = str(pd.to_datetime(rows.day).max().date())
    return Learned(name, limit, until, rows.day.nunique(), estimator)


def _facts(rows: pd.DataFrame) -> pd.DataFrame:
    return rows[list(KNOWN)].astype("float32")


def save(model, file: Path) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, file, compress=3)


def load(file: Path):
    return joblib.load(file)
