"""What can make a Forecast: two rules that need no model, and models that learn.

Each one turns rows with what was known on the issue day into the chance, from 0 to 1, that the
Cell is flooded on the target day.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd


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
