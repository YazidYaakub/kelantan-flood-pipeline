"""How good a Forecast was, on the true share of flooded ground."""

import numpy as np
from sklearn.metrics import average_precision_score


def score(flooded, chance, stands_for=None, limit: float = 0.5) -> dict:
    """`stands_for` says how many Cells each row counts for. Without it, each is one Cell.

    ranking: average precision. How far the Cells that flooded are at the top of the list.
        Pure luck gets the share of ground that flooded.
    error: the mean squared gap between the chance and what happened (Brier score).
    found: the share of the flood that was above the limit.
    false_alarms: the share of what was above the limit that stayed dry.
    hit: found and false alarms in one number, from 0 to 1 (critical success index).
    """
    flooded = np.asarray(flooded, bool)
    chance = np.asarray(chance, "float64")
    weight = np.ones(len(flooded)) if stands_for is None else np.asarray(stands_for, "float64")
    likely = chance >= limit
    wet, said = weight[flooded].sum(), weight[likely].sum()
    both = weight[flooded & likely].sum()
    return {
        "share_flooded": _share(wet, weight.sum()),
        "ranking": float(average_precision_score(flooded, chance, sample_weight=weight))
        if wet
        else None,
        "error": float(np.average((chance - flooded) ** 2, weights=weight)),
        "found": _share(both, wet),
        "false_alarms": _share(said - both, said),
        "hit": _share(both, wet + said - both),
    }


def best_limit(flooded, chance, stands_for) -> float:
    """The limit with the best `hit`, in whole percents."""
    tried = [n / 100 for n in range(2, 91)]
    hits = [score_hit(flooded, chance, stands_for, limit) for limit in tried]
    return tried[int(np.argmax(hits))]


def score_hit(flooded, chance, stands_for, limit: float) -> float:
    flooded, likely = np.asarray(flooded, bool), np.asarray(chance) >= limit
    weight = np.asarray(stands_for, "float64")
    either = weight[flooded | likely].sum()
    return float(weight[flooded & likely].sum() / either) if either else 0.0


def _share(part: float, whole: float) -> float | None:
    return float(part / whole) if whole else None
