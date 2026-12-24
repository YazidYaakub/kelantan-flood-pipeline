"""A whole run on the Planted flood."""

import os

import duckdb
import numpy as np
import planted
import pytest
import rasterio

from flood.run import DRY, FLOODED, PERMANENT_WATER, UNKNOWN, run

DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    folder = tmp_path_factory.mktemp("planted")
    out = folder / "out"
    summary = run(planted.AREA, planted.inputs(folder / "in"), planted.FLOOD_DAY, out, DATABASE)
    with rasterio.open(out / "flood_map" / "2024-11-29.tif") as f:
        summary["out"] = out
        return summary, f.read(1), f.profile, f.tags(ns="IMAGE_STRUCTURE")


def test_the_planted_flood_is_found_and_nothing_else_is(result):
    _, found, _, _ = result
    expected = np.zeros((planted.SIZE, planted.SIZE), bool)
    expected[planted.FLOOD] = True
    judged = ~planted.corners(planted.FLOOD)
    assert ((found == FLOODED) == expected)[judged].all()


def test_steep_hillsides_are_unknown(result):
    _, found, _, _ = result
    assert (found[planted.HILLSIDE] == UNKNOWN).all()


def test_cells_the_satellite_missed_are_unknown_not_dry(result):
    _, found, _, _ = result
    assert (found[planted.MISSING] == UNKNOWN).all()
    beside = np.s_[planted.MISSING[0], 41 : planted.FLAT_COLS]
    assert (found[beside] == DRY).all()


def test_the_river_is_permanent_water_not_flood(result):
    _, found, _, _ = result
    assert (found[planted.RIVER][:, : planted.FLAT_COLS] == PERMANENT_WATER).all()


def test_a_field_that_always_looks_dark_from_this_direction_is_dry(result):
    _, found, _, _ = result
    assert (found[planted.FIELD] == DRY).all()


def test_the_summary_accounts_for_every_cell(result):
    summary, _, _, _ = result
    assert summary["day"] == "2024-11-29"
    assert summary["direction"] == "south"
    assert summary["dry_days"] == ["2024-09-01", "2024-09-13", "2024-09-25", "2024-10-20"]
    assert summary["covered"] == pytest.approx(0.972, abs=0.001)
    hectares = summary["hectares"]
    assert hectares["flooded"] == pytest.approx(20, abs=0.2)
    assert hectares["permanent_water"] == pytest.approx(5.94, abs=0.07)
    assert sum(hectares.values()) == pytest.approx(144)


def test_the_flood_map_is_a_cloud_optimized_geotiff_on_the_area(result):
    _, _, profile, structure = result
    assert structure["LAYOUT"] == "COG"
    assert profile["transform"] == planted.AREA.transform
    assert profile["nodata"] == UNKNOWN


def test_trees_on_flat_ground_are_not_a_steep_slope(result):
    _, found, _, _ = result
    assert (found[0:18, 40:63] == DRY).all()


def test_agreement_with_the_reference_counts_only_cells_both_can_judge(result):
    summary, _, _, _ = result
    # 30 rows are judged. Ours covers columns 30 to 80, theirs 35 to 85.
    assert summary["agreement"]["both"] == pytest.approx(13.5, abs=0.1)
    assert summary["agreement"]["only_ours"] == pytest.approx(1.5, abs=0.1)
    assert summary["agreement"]["only_reference"] == pytest.approx(1.5, abs=0.1)
    assert summary["agreement"]["overlap"] == pytest.approx(0.82, abs=0.01)


@pytest.mark.parametrize("hidden", [planted.FOREST, planted.TOWN])
def test_ground_hidden_by_trees_or_buildings_is_unknown_not_dry(result, hidden):
    _, found, _, _ = result
    assert (found[hidden] == UNKNOWN).all()


def test_a_newly_planted_field_is_dry(result):
    _, found, _, _ = result
    assert (found[planted.PADDY] == DRY).all()


def test_buildings_within_20_metres_of_the_water_are_reached(result):
    summary, _, _, _ = result
    file = summary["out"] / "reached_buildings" / "2024-11-29.parquet"
    rows = duckdb.sql(f"SELECT id, district FROM '{file}' ORDER BY id").fetchall()
    assert rows == [("15 metres away", "East"), ("in the water", "West")]
    assert summary["districts"]["West"]["buildings"] == 1
    assert summary["districts"]["East"]["buildings"] == 1


def test_road_and_flood_are_split_by_district(result):
    summary, _, _, _ = result
    west, east = summary["districts"]["West"], summary["districts"]["East"]
    # The road is in the water for 200 m in the west and 300 m in the east, plus 20 m each side.
    assert west["road_km"] == pytest.approx(0.22, abs=0.001)
    assert east["road_km"] == pytest.approx(0.32, abs=0.001)
    assert west["flooded_hectares"] == pytest.approx(8, abs=0.1)
    assert east["flooded_hectares"] == pytest.approx(12, abs=0.1)


def test_a_second_engine_counts_the_same(result):
    summary, _, _, _ = result
    assert summary["recount"]["buildings"] == 2
    assert summary["recount"]["road_km"] == pytest.approx(0.54, abs=0.002)
