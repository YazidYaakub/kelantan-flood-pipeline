"""The flood risk map of a made-up valley."""

import json
import os
import shutil
from datetime import date

import numpy as np
import pytest
import rasterio
import valley
from sklearn.metrics import average_precision_score, roc_auc_score

from flood import risk

DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


def layer(out, name):
    with rasterio.open(out / f"{name}.tif") as f:
        return f.read(1)


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    return valley.make(tmp_path_factory.mktemp("valley"))


def test_water_gathers_at_the_bottom_of_the_valley_and_not_on_its_sides(made):
    _, _, out = made
    wet = layer(out, "risk/wetness")
    bottom, side = wet[60:110, 58:63], wet[60:110, 85:95]
    assert np.median(bottom) > np.median(side) + 3
    # More land drains through the river further south.
    assert np.median(wet[90:110, 58:63]) > np.median(wet[5:25, 58:63])


def test_the_bottom_of_the_valley_is_hollow_and_its_sides_are_straight(made):
    _, _, out = made
    bend = layer(out, "risk/curvature")
    assert bend[60, 59:62].min() < -0.1
    assert abs(bend[40:80, 80:95]).max() < 0.05


def test_only_passes_after_a_very_wet_week_count(made):
    places, water, out = made
    wet = risk.very_wet(out, water, places)
    assert [d.year for d in wet] == [2018, 2019, 2020, 2021, 2022, 2023, 2024]
    assert date(2018, 11, 26) not in wet  # wide water, but a dry week
    assert wet[date(2020, 11, 20)] == pytest.approx(210)
    # A Monsoon counts only once it has ended.
    assert date(2024, 11, 20) not in risk.very_wet(out, water, places, today=date(2025, 3, 1))


def test_heights_are_measured_against_the_river_and_the_land_around(made):
    _, _, out = made
    above = layer(out, "risk/above_river")
    # The planted river runs south at 1,000 metres east, where the ground is 16 metres higher
    # than at the bottom of the valley.
    assert above[60, 98] == pytest.approx(0, abs=1.5)
    assert above[60, 60] == pytest.approx(-16, abs=1.5)
    around = layer(out, "risk/above_surroundings")
    assert around[60, 60] < -5 < 5 < around[60, 5]
    assert layer(out, "risk/slope")[60, 90] == pytest.approx(2.3, abs=0.2)


@pytest.fixture(scope="module")
def chosen(made):
    """Everything up to the choice, on a copy without the sealed maps: it must not miss them."""
    places, water, out = made
    apart = out.parent / "without-sealed"
    shutil.copytree(out, apart)
    for day in ("2019-11-20", "2022-11-20"):
        (apart / "flood_map" / f"{day}.tif").unlink()
        for kind in ("judged", "flooded"):
            (apart / "counts" / f"{day[:4]}-{kind}.tif").unlink()
    risk.learn(valley.AREA, places, water, apart)
    return places, water, apart


def test_the_choice_needs_no_sealed_monsoon_and_says_what_it_learned_from(chosen):
    _, _, out = chosen
    choice = json.loads((out / "risk" / "choice.json").read_text())
    assert choice["monsoons"] == [2018, 2020, 2021, 2023, 2024]
    assert choice["chosen"] in risk.KINDS
    assert set(choice["tested"]) == {*risk.KINDS, *risk.RULES}
    # The valley floods from the bottom up, so height alone is nearly right here.
    assert choice["tested"]["lower land floods first"]["ranking"] > 0.8
    assert choice["tested"][choice["chosen"]]["ranking"] > 0.8


@pytest.fixture(scope="module")
def drawn(chosen):
    places, water, out = chosen
    return out, risk.draw(valley.AREA, places, water, out, DATABASE)


def test_the_levels_have_their_shares_of_the_ground_radar_can_check(drawn):
    out, _ = drawn
    levels = layer(out, "risk/levels")
    checked = levels[(levels > 0) & (levels < 10)]
    shares = [np.mean(checked == n) for n in (risk.HIGH, risk.MODERATE, risk.LOW)]
    assert shares == pytest.approx([0.1, 0.2, 0.7], abs=0.03)


def test_the_bottom_of_the_valley_is_high_and_the_river_itself_is_left_out(drawn):
    out, _ = drawn
    levels = layer(out, "risk/levels")
    assert (levels[20:100, 56:59] == risk.HIGH).mean() > 0.9
    assert (levels[20:100, 5:20] == risk.LOW).mean() > 0.9
    assert (levels[:, valley.RIVER] == 0).all()


def test_hidden_ground_gets_an_estimate_that_is_marked(drawn):
    out, _ = drawn
    levels = layer(out, "risk/levels")
    assert (levels[valley.FOREST] >= risk.UNCHECKED).all()
    # A low chance there means not known. It must never read as safe.
    assert (levels != risk.UNCHECKED + risk.LOW).all()
    assert (levels[:, :90] < risk.UNCHECKED).all()


def test_buildings_on_checked_ground_are_part_of_all_of_them(drawn):
    _, made = drawn
    for level in ("high", "at_least_moderate"):
        its = made["stands"][level]
        for part in ("checked", "all"):
            buildings = sum(d["buildings"] for d in its[part]["districts"].values())
            assert buildings == its[part]["recount"]["buildings"]
        for name, district in its["checked"]["districts"].items():
            assert district["buildings"] <= its["all"]["districts"][name]["buildings"]


def test_ranking_from_counts_is_the_usual_average_precision():
    rng = np.random.default_rng(1)
    rank, flooded = rng.integers(0, 20, 2_000), rng.random(2_000) < 0.3
    rank[flooded] = np.minimum(rank[flooded] + 4, 19)
    count = [np.bincount(rank[its], minlength=20) for its in (flooded, ~flooded)]
    found = risk.ranking(*count)
    assert found["ranking"] == pytest.approx(average_precision_score(flooded, rank))
    assert found["roc"] == pytest.approx(roc_auc_score(flooded, rank))


def test_the_sealed_monsoons_are_opened_once_and_then_learned_from(made, drawn):
    places, water, whole = made
    out, _ = drawn
    for day in ("2019-11-20", "2022-11-20"):
        for file in (
            f"flood_map/{day}.tif",
            f"counts/{day[:4]}-judged.tif",
            f"counts/{day[:4]}-flooded.tif",
        ):
            shutil.copy(whole / file, out / file)
    # Copernicus sees the same water, but only in the north.
    reference = {}
    for day in (date(2019, 11, 20), date(2022, 11, 20)):
        theirs = (layer(out, f"flood_map/{day}") == 1).astype("float32")
        theirs[60:] = 0
        reference[day] = theirs, np.zeros_like(theirs)

    done = risk.test(valley.AREA, places, water, out, reference.get)

    assert done["monsoons"] == [2019, 2022]
    assert done["passed"]
    assert done["ground"]["high"] == pytest.approx(0.1, abs=0.03)
    # 19 and 14 columns on each side, less the river, of 120 rows.
    assert done["hectares"] == pytest.approx((36 + 26) * 120 / 100, rel=0.02)
    assert done["confirmed"]["hectares"] == pytest.approx(done["hectares"] / 2, rel=0.02)
    assert risk.test(valley.AREA, places, water, out, reference.get) is None
    again = risk.learn(valley.AREA, places, water, out)
    assert again["monsoons"] == [2018, 2019, 2020, 2021, 2022, 2023, 2024]
