"""Three small Monsoons, to check by hand what was known before each Pass.

2022: the whole planted flood on 20 November, gone on the 26th.
2023: its western half on 20 November, gone on the 26th.
2024: nothing on 20 November, the whole flood on the 26th.
"""

import os
import shutil
from datetime import date, timedelta

import duckdb
import planted
import pytest

from flood import cells, dataset, history, pipeline, rain, rain_ahead
from flood.run import land

DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")
WEST, EAST = (45, 45), (45, 70)  # Cells in the two halves of the planted flood
FAR = (110, 60)  # a Cell that never floods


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
    assert one[one.flooded].stands_for.sum() == pytest.approx(hectares["flooded"] * 100, rel=0.1)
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
    for name in cells.KNOWN:
        assert row[name] == pytest.approx(learned[name]), name
