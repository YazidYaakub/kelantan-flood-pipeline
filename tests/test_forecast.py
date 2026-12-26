"""Three small Monsoons, to check by hand what was known before each Pass.

2022: the whole planted flood on 20 November, gone on the 26th.
2023: its western half on 20 November, gone on the 26th.
2024: nothing on 20 November, the whole flood on the 26th.
"""

import json
import os
import shutil
from datetime import date, timedelta

import duckdb
import planted
import pytest
import rasterio

from flood import (
    cells,
    checker,
    dataset,
    forecast,
    history,
    learn,
    models,
    page,
    pipeline,
    rain,
    rain_ahead,
    results,
)
from flood.known import KNOWN
from flood.run import land

DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")
WEST, EAST = (45, 45), (45, 70)  # Cells in the two halves of the planted flood
FAR = (110, 60)  # a Cell that never floods
CLEARING = (45, 32)  # called forest. Radar could see it flooded, but could never call it dry


@pytest.fixture(scope="module")
def three(tmp_path_factory):
    cells.PER_KIND = 100_000  # keep every Cell, so any of them can be looked at
    folder = tmp_path_factory.mktemp("three")
    inputs, out = planted.three_monsoons(folder / "in"), folder / "out"
    pipeline.refresh(planted.AREA, inputs, out, DATABASE)
    land(planted.AREA, inputs, out)
    water = planted.known_rain(folder / "rain")
    made = {}
    for monsoon in (2022, 2023, 2024):
        history.before(planted.AREA, out, monsoon)
        made[monsoon] = cells.match(planted.AREA, inputs.places, water, out, monsoon)
        history.count(planted.AREA, out, monsoon)
    yield inputs, out, water, made
    cells.PER_KIND = 5_000


@pytest.fixture(scope="module")
def table(three):
    _, out, _, _ = three
    dataset.build(planted.AREA, out)
    found = duckdb.sql(f"SELECT * FROM '{out}/training_dataset.parquet'").df()
    found["day"] = found.day.dt.strftime("%Y-%m-%d")
    return found.set_index(["day", "lead", "row", "col"]).sort_index()


def test_history_counts_only_the_monsoons_before(table):
    assert table.loc[("2023-11-20", 1, *WEST)].history == 50  # one Pass of the two in 2022
    assert table.loc[("2024-11-26", 1, *WEST)].history == 50  # two of four
    assert table.loc[("2024-11-26", 1, *EAST)].history == 25  # one of four
    assert table.loc[("2024-11-26", 1, *FAR)].history == 0
    assert table.loc["2022-11-26"].history.isna().all()  # nothing is known before it


def test_ground_that_is_only_judged_when_flooded_teaches_nothing(table):
    """Every such row would say "flooded", and a model would learn that this ground always is."""
    assert ("2022-11-20", 1, *WEST) in table.index
    assert ("2022-11-20", 1, *CLEARING) not in table.index


def test_the_last_pass_is_from_before_the_issue_day_and_the_same_monsoon(table):
    row = table.loc[("2023-11-26", 2, *WEST)]
    assert (row.last_flooded, row.last_days_ago) == (1, 4)
    assert row.last_signal == pytest.approx(-12, abs=0.2)
    assert row.last_nearby > 0
    assert table.loc[("2023-11-26", 2, *EAST)].last_flooded == 0
    assert table.loc["2024-11-20"].last_flooded.isna().all()  # the first Pass of its Monsoon


def test_rain_stops_before_the_issue_day_and_continues_as_forecast(table):
    # 1 mm a day fell and 100 mm on the 24th. The forecast said 5 mm for every day.
    for lead, fell, ahead in ((1, 102, 10), (2, 3, 15), (3, 3, 20)):
        row = table.loc[("2024-11-26", lead, *WEST)]
        assert (row.rain_3_days, row.rain_ahead, row.ahead_kind) == (fell, ahead, "saved")
        assert (row.state_rain_3_days, row.state_rain_ahead) == (fell, ahead)
    assert table.loc[("2023-11-26", 1, *WEST)].ahead_kind == "stand-in"


def test_the_sample_can_be_weighted_back_to_the_whole_map(three, tmp_path, monkeypatch):
    inputs, out, water, _ = three
    monkeypatch.setattr(cells, "PER_KIND", 1_000)
    other = shutil.copytree(out, tmp_path / "out", ignore=shutil.ignore_patterns("matched"))
    cells.match(planted.AREA, inputs.places, water, other, 2024)
    one = duckdb.sql(
        f"SELECT * FROM '{other}/samples/day=2024-11-26/*.parquet' WHERE lead = 1"
    ).df()
    assert len(one) == pytest.approx(2_000, abs=150)
    hectares = pipeline.summaries(out)["2024-11-26"]["hectares"]
    in_the_open = hectares["flooded"] * 100 - 200  # without the clearing: 40 by 5 Cells
    assert one[one.flooded].stands_for.sum() == pytest.approx(in_the_open, rel=0.05)
    assert one[~one.flooded].stands_for.sum() == pytest.approx(hectares["dry"] * 100, rel=0.1)


def test_a_matched_pass_is_not_matched_again(three, table):
    inputs, out, water, made = three
    assert made[2024] == ["2024-11-20", "2024-11-26"]
    assert cells.match(planted.AREA, inputs.places, water, out, 2024) == []


def test_better_rain_makes_a_pass_match_again(three, table):
    inputs, out, water, _ = three
    day = date(2024, 11, 24)  # known only when looking one day ahead to the 26th
    backup, final = (rain.file_of(day, water, e) for e in (rain.BACKUP, ".final.parquet"))
    final.rename(backup)
    assert cells.match(planted.AREA, inputs.places, water, out, 2024) == ["2024-11-26"]
    assert cells.match(planted.AREA, inputs.places, water, out, 2024) == []


def test_rows_for_a_forecast_are_made_like_those_the_model_learned_from(three, table):
    inputs, out, water, _ = three
    issue = date(2024, 11, 25)
    found = cells.everywhere(planted.AREA, inputs.places, water, out, issue).toPandas()
    assert set(found.day) == {str(issue + timedelta(lead)) for lead in rain_ahead.LEADS}
    row = found.set_index(["lead", "row", "col"]).loc[(1, *WEST)]
    learned = table.loc[("2024-11-26", 1, *WEST)]
    for name in KNOWN:
        assert row[name] == pytest.approx(learned[name]), name


ISSUE = date(2023, 11, 25)


def make(three, issue=ISSUE, model=None, out=None):
    inputs, usual, water, _ = three
    model = model or models.LastPass()
    return forecast.make(planted.AREA, inputs.places, water, out or usual, issue, model, DATABASE)


@pytest.fixture(scope="module")
def made(three):
    return make(three)


def chances(three, issue, lead):
    with rasterio.open(three[1] / "forecasts" / str(issue) / f"chance-{lead}.tif") as f:
        return f.read(1)


def test_a_forecast_says_where_it_will_be_wet_and_what_that_reaches(three, made):
    found = chances(three, ISSUE, 1)
    assert (found[WEST], found[EAST], found[FAR]) == (100, 0, 0)  # as on 20 November 2023
    assert found[planted.HILL][60, 10] == 255  # never judged
    assert found[CLEARING] == 255  # judged only when flooded
    tomorrow = made["leads"]["1"]
    assert (tomorrow["day"], tomorrow["hectares"]) == ("2023-11-26", pytest.approx(8, abs=0.2))
    # Of the four planted buildings, one lies in the western half.
    assert tomorrow["districts"]["West"]["buildings"] == tomorrow["recount"]["buildings"] == 1


def test_a_forecast_says_what_was_known(made):
    assert made["last_pass"] == "2023-11-20"
    assert made["rain_until"] == "2023-11-24"
    assert made["rain_forecast"] == "stand-in"
    assert checker.check_forecasts([made]) == []


def test_a_saved_forecast_is_never_made_again(three, made):
    before = chances(three, ISSUE, 1)
    assert make(three, model=models.History()) is None
    assert (chances(three, ISSUE, 1) == before).all()
    assert forecast.records(three[1]) == [made]


def test_a_missed_day_leaves_a_gap_and_does_not_stop_the_next(three, made, tmp_path):
    out = shutil.copytree(three[1], tmp_path / "out")
    make(three, date(2024, 11, 23), models.History(), out)
    make(three, date(2024, 11, 25), models.History(), out)
    days = [r["issue_day"] for r in forecast.records(out)]
    assert days == ["2023-11-25", "2024-11-23", "2024-11-25"]


def test_without_forecast_rain_there_is_no_forecast(three):
    with pytest.raises(LookupError, match="no forecast rain"):
        make(three, date(2024, 12, 24))
    assert not (three[1] / "forecasts" / "2024-12-24").exists()


def test_a_forecast_is_scored_when_the_pass_arrives_and_both_are_shown(three, table, tmp_path):
    inputs, _, _, _ = three
    out = shutil.copytree(three[1], tmp_path / "out")
    shutil.rmtree(out / "forecasts", ignore_errors=True)
    scores = {"ranking": 0.5, "all": {}, "by_rain": {}, "steady": []}
    choice = {
        "chosen": "logistic regression",
        "learner": "logistic regression",
        "limit": 0.3,
        "tested": {"logistic regression": scores},
        "kept_aside": {},
    }
    (out / "model").mkdir()
    (out / "model" / "choice.json").write_text(json.dumps(choice))
    models.save(models.LastPass(), out / "model" / "in_use.joblib")
    issue, day = date(2024, 11, 25), date(2024, 11, 26)
    make(three, issue, out=out)

    done = learn.after_pass(out, day)

    (one,) = done["forecasts"]
    # Nothing was wet on the 20th, so the rule expected nothing. Then the whole flood came.
    assert (one["found"], one["buildings"]) == (0, [0, 2])
    assert done["waiting"]["trained_until"] == "2024-11-26"
    results.build(planted.AREA, out)
    page.build(planted.AREA, inputs.places, three[2], out, tmp_path / "site")
    data = tmp_path / "site" / "data"
    shown = json.loads((data / "results.json").read_text())
    assert shown["shown"] == ["2022-11-20", "2023-11-20", "2024-11-20", "2024-11-26"]
    assert shown["forecast"]["issue_day"] == "2024-11-25"
    assert shown["record"][0]["forecasts"][0]["picture"]
    assert {f.name for f in (data / "north").glob("*-1.webp")} == {
        "forecast-1.webp",
        "said-2024-11-26-1.webp",
    }
