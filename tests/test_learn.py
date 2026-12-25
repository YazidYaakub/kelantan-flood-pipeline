"""A new Pass arrives: Forecasts are scored, models compared, and a better one takes over."""

import hashlib
import json
from datetime import date

import duckdb
import numpy as np
import pandas as pd
import pytest
import rasterio

from flood import choose, learn, models
from flood.known import KNOWN
from flood.score import best_limit, score

GOOD, BAD = "last_nearby", "slope"  # one fact tells everything here, the other nothing


class Told:
    """A stand-in for a model: its chance is one of the facts."""

    def __init__(self, name, fact, trained_until="2026-11-01"):
        self.name, self.fact, self.trained_until, self.limit = name, fact, trained_until, 0.5

    def chance(self, rows):
        return rows[self.fact].to_numpy("float32")


def test_scores_are_worked_out_on_the_true_share_of_flooded_ground():
    # One flooded Cell found and one missed. One false alarm that stands for three Cells.
    found = score([1, 1, 0, 0], [0.9, 0.2, 0.8, 0.1], [1, 1, 3, 5], limit=0.5)
    assert found["share_flooded"] == pytest.approx(2 / 10)
    assert found["found"] == pytest.approx(1 / 2)
    assert found["false_alarms"] == pytest.approx(3 / 4)
    assert found["hit"] == pytest.approx(1 / 5)
    assert found["error"] == pytest.approx((0.01 + 0.64 + 3 * 0.64 + 5 * 0.01) / 10)
    # Best first: the hit at the top, then the miss after four Cells. 1/2 x 1/1 + 1/2 x 2/5.
    assert found["ranking"] == pytest.approx(0.7)


def test_the_best_limit_separates_wet_from_dry():
    assert 0.31 <= best_limit([1, 1, 0, 0], [0.9, 0.6, 0.3, 0.1], [1, 1, 1, 1]) <= 0.6


def rows_of(day, monsoon, seed):
    random = np.random.default_rng(seed)
    n = 600
    rows = pd.DataFrame({name: random.random(n).astype("float32") for name in KNOWN})
    rows["flooded"] = np.arange(n) % 2 == 0
    rows[GOOD] = rows.flooded * 0.6 + random.random(n) * 0.4
    rows["land_cover"] = 40
    rows["day"], rows["monsoon"] = pd.Timestamp(day).date(), monsoon
    rows["lead"] = np.arange(n) % 3 + 1
    rows["stands_for"] = np.where(rows.flooded, 1.0, 20.0)
    rows["issue_day"], rows["district"], rows["ahead_kind"] = rows.day, "A", "saved"
    rows["geometry"] = "none"
    return rows


@pytest.fixture
def out(tmp_path):
    """A season of six Passes with 200 hectares of flood each, and a dataset to go with it."""
    days = [f"2026-11-{d:02d}" for d in (2, 8, 14, 20, 26)] + ["2026-12-02"]
    earlier = [(f"{m}-11-20", m) for m in range(2018, 2026)]
    sample = pd.concat(
        rows_of(day, m, i) for i, (day, m) in enumerate(earlier + [(d, 2026) for d in days])
    )
    duckdb.from_df(sample).query(
        "sample", f"COPY (FROM sample) TO '{tmp_path}/training_dataset.parquet' (FORMAT parquet)"
    )
    for folder in ("passes", "flood_map", "model"):
        (tmp_path / folder).mkdir()
    for day in days:
        summary = {
            "partial": False,
            "monsoon": 2026,
            "hectares": {"flooded": 200.0},
            "districts": {"A": {"buildings": 7, "road_km": 2.0}},
        }
        (tmp_path / "passes" / f"{day}.json").write_text(json.dumps(summary))
        with rasterio.open(
            tmp_path / "flood_map" / f"{day}.tif", "w", width=2, height=2, count=1, dtype="uint8"
        ) as f:
            f.write(np.array([[1, 1], [0, 255]], "uint8"), 1)
    choice = {"learner": "logistic regression", "limit": 0.3}
    (tmp_path / "model" / "choice.json").write_text(json.dumps(choice))
    return tmp_path


def passes(out):
    return [date.fromisoformat(f.stem) for f in sorted((out / "passes").glob("*.json"))]


def put(out, in_use=None, waiting=None):
    for name, model in (("in_use", in_use), ("waiting", waiting)):
        if model:
            models.save(model, out / "model" / f"{name}.joblib")


def in_use(out):
    return models.load(out / "model" / "in_use.joblib").name


def test_a_better_model_takes_over_after_five_passes_and_not_before(out):
    put(out, Told("old", BAD), Told("new", GOOD))
    for n, day in enumerate(passes(out), 1):
        done = learn.after_pass(out, day)
        assert done["took_over"] == (n == 5)
        assert in_use(out) == ("old" if n < 5 else "logistic regression")
    assert done["passes_compared"] == 1  # it starts again after a change


def test_a_worse_model_never_takes_over(out, monkeypatch):
    put(out, Told("old", GOOD), Told("new", BAD))
    monkeypatch.setattr(models, "train", lambda *_: Told("new", BAD, "2026-11-01"))
    for day in passes(out):
        done = learn.after_pass(out, day)
        assert not done["took_over"]
        assert done["compared"]["in_use"] > done["compared"]["waiting"]
    assert done["passes_compared"] == 5
    assert in_use(out) == "old"


def test_a_new_model_learns_from_the_new_pass_but_is_not_compared_on_it(out):
    put(out, Told("old", BAD), Told("new", GOOD))
    first, second, *_ = passes(out)
    done = learn.after_pass(out, first)
    assert done["waiting"]["trained_until"] == str(first)
    assert models.load(out / "model" / "waiting.joblib").trained_on == 9  # eight and this one
    put(out, waiting=Told("cheat", GOOD, trained_until=str(second)))
    assert learn.after_pass(out, second)["compared"] is None


def test_a_pass_that_arrives_after_a_later_one_is_learned_from_but_not_compared_on(out):
    put(out, Told("old", BAD), Told("new", GOOD))
    first, second, third, *_ = passes(out)
    learn.after_pass(out, second)
    late = learn.after_pass(out, first)
    assert (late["compared"], late["why"]) == (None, "a model may have learned from it")
    assert late["waiting"]["trained_until"] == str(second)  # nothing is unlearned
    assert learn.after_pass(out, third)["compared"]


def test_comparisons_start_again_when_the_models_were_chosen_anew(out):
    put(out, Told("old", GOOD), Told("new", BAD))
    first, second, third, *_ = passes(out)
    learn.after_pass(out, first)
    learn.after_pass(out, second)
    file = out / "model" / "choice.json"
    file.write_text(json.dumps({**json.loads(file.read_text()), "learned_until": str(second)}))
    assert learn.after_pass(out, third)["passes_compared"] == 1


def test_passes_to_learn_from_are_new_or_have_a_forecast_to_score(out):
    first, second, *others = passes(out)
    file = out / "model" / "choice.json"
    file.write_text(json.dumps({**json.loads(file.read_text()), "learned_until": str(second)}))
    assert learn.waiting_for(out) == others
    folder = out / "forecasts" / "2026-11-01"
    folder.mkdir(parents=True)
    record = {"issue_day": "2026-11-01", "leads": {"1": {"day": str(first)}}}
    (folder / "record.json").write_text(json.dumps(record))
    assert learn.waiting_for(out) == [first, *others]


def test_the_last_forecast_is_always_needed_for_the_page(out):
    for day in ("2027-03-27", "2027-03-28"):
        (out / "forecasts" / day).mkdir(parents=True)
        (out / "forecasts" / day / "record.json").write_text(json.dumps({"issue_day": day}))
    assert "2027-03-28" in learn.wanted(out, date(2027, 6, 1))


def test_a_pass_is_handled_once(out):
    put(out, Told("old", BAD), Told("new", GOOD))
    day = passes(out)[0]
    done = learn.after_pass(out, day)
    put(out, waiting=Told("untouched", GOOD))
    assert learn.after_pass(out, day) == done
    assert models.load(out / "model" / "waiting.joblib").name == "untouched"


def test_a_pass_with_hardly_any_flood_decides_nothing(out):
    put(out, Told("old", BAD), Told("new", GOOD))
    day = passes(out)[0]
    file = out / "passes" / f"{day}.json"
    file.write_text(file.read_text().replace("200.0", "99.0"))
    assert learn.after_pass(out, day)["compared"] is None


def test_a_saved_forecast_is_scored_when_its_day_comes(out):
    folder = out / "forecasts" / "2026-11-13"
    folder.mkdir(parents=True)
    with rasterio.open(
        folder / "chance-1.tif", "w", width=2, height=2, count=1, dtype="uint8"
    ) as f:
        f.write(np.array([[90, 10], [80, 90]], "uint8"), 1)
    fingerprint = hashlib.sha256((folder / "chance-1.tif").read_bytes()).hexdigest()
    record = {
        "issue_day": "2026-11-13",
        "last_pass": "2026-11-08",
        "model": {"name": "old", "limit": 0.5},
        "leads": {
            "1": {
                "day": "2026-11-14",
                "districts": {"A": {"buildings": 5, "road_km": 1.0}},
                "fingerprint": fingerprint,
            },
            "2": {"day": "2026-11-15", "districts": {}},
        },
    }
    (folder / "record.json").write_text(json.dumps(record))
    (one,) = learn.score_forecasts(out, date(2026, 11, 14))
    # Flooded, flooded, dry. The fourth Cell cannot be judged and does not count.
    assert (one["found"], one["false_alarms"]) == (0.5, 0.5)
    assert one["same_as_last_pass"]["hit"] == 1  # nothing had changed
    assert one["buildings"] == [5, 7]
    (folder / "chance-1.tif").rename(folder / "away.tif")
    assert learn.score_forecasts(out, date(2026, 11, 14)) == []  # too late, and no crash
    (folder / "away.tif").rename(folder / "chance-1.tif")
    record["leads"]["1"]["fingerprint"] = "another"
    (folder / "record.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="not the forecast that was saved"):
        learn.score_forecasts(out, date(2026, 11, 14))


def test_the_choice_never_looks_at_the_monsoon_kept_aside(out, monkeypatch):
    seen = []
    monkeypatch.setattr(models, "KINDS", {"a model": None, "a worse one": None})

    def train(name, rows, limit):
        seen.append(int(rows.monsoon.max()))
        return Told(name, GOOD if name == "a model" else BAD)

    monkeypatch.setattr(models, "train", train)
    made = choose.choose(out)
    assert made["chosen"] == made["learner"] == "a model"
    assert sorted(set(seen)) == [2019, 2020, 2021, 2022, 2023, 2024]
    assert "kept_aside" not in made
    assert choose.look_at_the_last(out)["kept_aside"]["passes"] == 6
