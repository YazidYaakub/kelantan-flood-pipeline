"""The same steps in Dagster: `make dagster`, then open http://localhost:3000.

A partition is one Monsoon seen from one Direction, because its Passes share a Dry image.
Within it, only Passes whose images or rules changed are made again.
"""

import json
import os

import dagster as dg

from flood import __main__ as steps
from flood import checker

AREA = os.environ.get("FLOOD_AREA", "kota-bharu")
OUT = steps.OUT / AREA
monsoons = dg.MultiPartitionsDefinition(
    {
        "year": dg.StaticPartitionsDefinition([str(year) for year in range(2017, 2027)]),
        "direction": dg.StaticPartitionsDefinition(["north", "south"]),
    }
)


@dg.asset(group_name="flood")
def places() -> None:
    """Buildings, roads, rivers and districts from Overture Maps."""
    steps.places()


@dg.asset(
    group_name="flood",
    deps=[places],
    partitions_def=monsoons,
    backfill_policy=dg.BackfillPolicy.multi_run(1),
    retry_policy=dg.RetryPolicy(max_retries=2, delay=60),
)
def flood_maps(context: dg.AssetExecutionContext) -> dg.MaterializeResult:
    """One Flood map per Pass, with the buildings and roads the water Reached."""
    key = context.partition_key.keys_by_dimension
    made = steps.map_monsoon(AREA, int(key["year"]), key["direction"])
    return dg.MaterializeResult(metadata={"passes made": made, "count": len(made)})


@dg.asset(group_name="flood", deps=[places])
def land() -> None:
    """Height, slope, land cover and distance to rivers."""
    steps.land(AREA)


@dg.asset(group_name="flood", deps=[flood_maps])
def history() -> None:
    """How often each Cell flooded before each Monsoon."""
    steps.count_history(AREA)


@dg.asset(group_name="flood", deps=[flood_maps])
def rain() -> None:
    """Rain that fell, and rain that was forecast, before every Pass."""
    steps.fetch_rain(AREA)


@dg.asset(group_name="flood", deps=[land, history, rain])
def matched_cells() -> dg.MaterializeResult:
    """A sample of Cells with what was known before each Pass, on Spark with Sedona."""
    year = os.environ.get("MONSOON")
    made = steps.match_cells(AREA, int(year) if year else None)
    return dg.MaterializeResult(metadata={"passes matched": made, "count": len(made)})


@dg.asset(group_name="flood", deps=[matched_cells])
def training_dataset() -> dg.MaterializeResult:
    """The samples of every Pass in one file."""
    steps.make_dataset(AREA)
    made = json.loads((OUT / "training_dataset.json").read_text())
    return dg.MaterializeResult(metadata={"dataset version": made["version"], "rows": made["rows"]})


@dg.asset(group_name="flood", deps=[training_dataset])
def model() -> dg.MaterializeResult:
    """Scores the saved Forecasts, compares the models and trains again, once for each new Pass."""
    return dg.MaterializeResult(metadata={"passes learned from": steps.learn_from_new(AREA)})


@dg.asset(group_name="flood", deps=[model])
def todays_forecast() -> dg.MaterializeResult:
    """How likely each Cell is to be flooded in 1, 2 and 3 days, and what that would reach."""
    return dg.MaterializeResult(metadata={"made": steps.make_forecast(AREA)})


@dg.asset(group_name="flood", deps=[todays_forecast])
def results() -> None:
    """Everything that was found, in one file."""
    steps.finish(AREA)


@dg.asset_check(asset=results, blocking=True)
def may_be_published() -> dg.AssetCheckResult:
    problems = checker.check(json.loads((OUT / "results.json").read_text()))
    return dg.AssetCheckResult(passed=not problems, metadata={"problems": problems})


@dg.asset(group_name="flood", deps=[results])
def web_page() -> None:
    """The pictures and numbers the web page shows. Made only if the results passed."""
    steps.page(AREA)


defs = dg.Definitions(
    assets=[
        places,
        land,
        flood_maps,
        history,
        rain,
        matched_cells,
        training_dataset,
        model,
        todays_forecast,
        results,
        web_page,
    ],
    asset_checks=[may_be_published],
)
