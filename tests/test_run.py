"""A whole run on the Planted flood."""

import json
import os
from dataclasses import replace

import duckdb
import numpy as np
import planted
import pytest
import rasterio

from flood import cells, checker, dataset, history, page, pipeline, results
from flood.run import DRY, FLOODED, PERMANENT_WATER, UNKNOWN, land

DATABASE = os.environ.get("DATABASE_URL", "postgresql://postgres:local-only@127.0.0.1:5434/flood")


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    folder = tmp_path_factory.mktemp("planted")
    out = folder / "out"
    inputs = planted.inputs(folder / "in")
    assert len(pipeline.refresh(planted.AREA, inputs, out, DATABASE)) == 4
    summary = pipeline.summaries(out)["2024-11-29"]
    with rasterio.open(out / "flood_map" / "2024-11-29.tif") as f:
        summary["out"], summary["inputs"] = out, inputs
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


@pytest.fixture(scope="module")
def rows(result, tmp_path_factory):
    folder = tmp_path_factory.mktemp("cells")
    summary, _, _, _ = result
    out = summary["out"]
    land(planted.AREA, summary["inputs"], out)
    history.before(planted.AREA, out, 2024)
    rain = planted.rainfall(folder / "rain")
    cells.PER_KIND = 100_000
    made = cells.match(planted.AREA, planted.places(folder), rain, out, 2024)
    cells.PER_KIND = 5_000
    file = f"{out}/samples/day=2024-11-29/*.parquet"
    table = duckdb.sql(f"SELECT * FROM '{file}' WHERE lead = 1").df()
    return made, table.set_index(["row", "col"])


def test_only_cells_in_the_open_that_could_be_judged_become_rows(result, rows):
    _, found, _, _ = result
    _, table = rows
    found = found.copy()
    found[planted.FLOODED_CLEARING] = UNKNOWN  # called forest, so it could never be judged dry
    assert len(table) == np.isin(found, (DRY, FLOODED)).sum()
    assert table.flooded.sum() == (found == FLOODED).sum()


def test_each_cell_carries_facts_about_its_place(rows):
    _, table = rows
    cell = table.loc[(40, 40)]
    assert (cell.flooded, cell.district, cell.land_cover) == (True, "West", 40)
    assert (cell.height, cell.slope) == (0, 0)
    assert cell.river_metres == pytest.approx(595, abs=10)  # to the nearest Cell
    assert table.loc[(40, 70)].district == "East"


def test_rain_is_only_what_fell_before_the_issue_day_on_that_side_of_the_border(rows):
    _, table = rows
    west, east = table.loc[(65, 20)], table.loc[(65, 75)]
    assert (west.rain_3_days, west.rain_30_days) == (20, 521)  # the 25th to the 27th
    assert (east.rain_3_days, east.rain_30_days) == (0, 0)


def test_rows_say_when_rain_came_from_the_backup_source(rows):
    _, table = rows
    assert table.backup_rain.all()


def test_a_partial_pass_is_marked_and_gives_no_rows(result, rows):
    summary, _, _, _ = result
    passes = pipeline.summaries(summary["out"])
    assert [day for day, p in passes.items() if p["partial"]] == ["2024-12-04"]
    made, _ = rows
    assert made == ["2024-11-29", "2024-12-05", "2025-01-10"]


def test_a_january_pass_belongs_to_the_monsoon_of_the_year_before(result):
    summary, _, _, _ = result
    november, january = (
        pipeline.summaries(summary["out"])[day] for day in ("2024-11-29", "2025-01-10")
    )
    assert january["monsoon"] == november["monsoon"] == 2024
    assert january["dry_days"] == november["dry_days"]
    assert january["hectares"] == november["hectares"]


def test_a_summary_says_what_it_took_to_make(result):
    summary, _, _, _ = result
    assert (summary["images"], summary["dry_images"]) == (1, 4)
    assert summary["seconds"]["map"] > 0 and summary["seconds"]["reached"] > 0


def test_only_new_or_corrected_passes_need_their_images(result):
    summary, _, _, _ = result
    images, out = summary["inputs"].images, summary["out"]
    assert pipeline.outdated(images, out) == []
    renewed = [replace(i, version="new") if i.name == "dry-north-1" else i for i in images]
    assert [str(day) for day in pipeline.outdated(renewed, out)] == ["2024-12-04"]
    assert [str(day) for day in pipeline.outdated(images, out / "empty")] == [
        "2024-11-29",
        "2024-12-04",
        "2024-12-05",
        "2025-01-10",
    ]


def test_loading_the_same_images_again_changes_nothing(result):
    summary, _, _, _ = result
    assert pipeline.refresh(planted.AREA, summary["inputs"], summary["out"], DATABASE) == []


def test_a_corrected_image_rebuilds_only_the_passes_that_use_it(result):
    summary, _, _, _ = result
    inputs, out = summary["inputs"], summary["out"]

    def corrected(name):
        old = next(i for i in inputs.images if i.name == name)
        return replace(inputs, images=[*inputs.images, replace(old, version="2025-01-01")])

    # A correction to the flood image: that Pass only.
    assert pipeline.refresh(planted.AREA, corrected("flood"), out, DATABASE) == ["2024-11-29"]
    # A correction to a dry image from the north: only the Pass seen from the north. The flood
    # Pass is rebuilt too, as this delivery no longer holds its corrected image.
    assert pipeline.refresh(planted.AREA, inputs, out, DATABASE) == ["2024-11-29"]
    assert pipeline.refresh(planted.AREA, corrected("dry-north-1"), out, DATABASE) == ["2024-12-04"]


def test_the_dataset_has_a_version_that_changes_only_with_its_sources(result, rows):
    summary, _, _, _ = result
    out = summary["out"]
    made = dataset.build(planted.AREA, out)
    table = duckdb.sql(f"SELECT * FROM '{out}/training_dataset.parquet'").df()
    assert not table.duplicated(["day", "lead", "row", "col"]).any()
    assert made["rows"] == len(table)
    assert made["monsoons"]["2024"]["passes"] == 3
    assert "value" not in table and "found" not in table
    assert dataset.build(planted.AREA, out)["version"] == made["version"]


def test_the_whole_run_passes_the_checker(result, rows):
    summary, _, _, _ = result
    out = summary["out"]
    pipeline.refresh(planted.AREA, summary["inputs"], out, DATABASE)
    dataset.build(planted.AREA, out)
    assert checker.check(results.build(planted.AREA, out)) == []


def test_the_page_shows_the_flood(result, rows, tmp_path):
    summary, _, _, _ = result
    out = summary["out"]
    pipeline.refresh(planted.AREA, summary["inputs"], out, DATABASE)
    dataset.build(planted.AREA, out)
    results.build(planted.AREA, out)

    fell = planted.rainfall(tmp_path / "rain")
    page.build(planted.AREA, summary["inputs"].places, fell, out, tmp_path)

    shown = json.loads((tmp_path / "data" / "results.json").read_text())
    assert shown["peak"] == "2024-11-29"
    # 30 mm in the west and none in the east, in the seven days before. What fell on the day
    # itself is not counted, and a day without a file makes the week unknown, not dry.
    week = {p["day"]: p["rain_week"] for p in shown["passes"]}
    assert week["2024-11-29"] == pytest.approx(15)
    assert week["2024-12-05"] is None

    def picture(name):
        with rasterio.open(tmp_path / "data" / "north" / f"{name}.webp") as f:
            return f.read().astype(int)

    def middle(block):  # a picture's pixel is 4 Cells wide
        return tuple((s.start + s.stop) // 2 // 4 for s in block)

    strength = picture("2024-11-29")[3]
    assert strength[middle(planted.FLOOD)] > 200
    assert strength[middle(planted.RIVER)] == 0
    red, _, blue = picture("land")[:3, *middle(planted.RIVER)]
    assert blue > red + 20  # drawn as water


def layer(out, name):
    with rasterio.open(out / f"{name}.tif") as f:
        return f.read(1)


def test_a_pass_keeps_how_wet_the_ground_looked(result):
    summary, _, _, _ = result
    signal = layer(summary["out"], "signal/2024-11-29")
    # From -14 dB to -26 dB. Both were planted, so 12 dB weaker, in tenths.
    assert signal[45, 55] == pytest.approx(-120, abs=2)
    assert signal[65, 25] == 0
    assert signal[115, 5] == -32768  # no image there


def test_a_pass_keeps_how_much_was_flooded_nearby(result):
    summary, _, _, _ = result
    nearby = layer(summary["out"], "nearby/2024-11-29")
    assert nearby[45, 55] > nearby[100, 55] > 0
    assert nearby[115, 55] == 0  # 600 metres away
    assert not layer(summary["out"], "nearby/2024-12-05")[45, 55]


def test_the_ground_is_measured_against_the_river_and_its_surroundings(result, rows):
    summary, _, _, _ = result
    out = summary["out"]
    # The planted river runs along the foot of the hill, 5 metres up or less.
    assert abs(layer(out, "land/above_river")[60, 50]) <= 5
    assert layer(out, "land/above_river")[60, 117] == pytest.approx(85, abs=8)
    assert layer(out, "land/above_surroundings")[60, 110] > 10
    assert layer(out, "land/above_surroundings")[60, 90] < 0
