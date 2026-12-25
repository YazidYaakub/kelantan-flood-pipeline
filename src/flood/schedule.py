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


@dg.asset(group_name="flood", deps=[flood_maps, land])
def matched_cells() -> dg.MaterializeResult:
    """A sample of Cells with what was known before each Pass, on Spark with Sedona."""
    made = steps.match_cells(AREA)
    return dg.MaterializeResult(metadata={"passes matched": made, "count": len(made)})


@dg.asset(group_name="flood", deps=[matched_cells])
def results() -> dg.MaterializeResult:
    """The Training dataset and the results file."""
    steps.finish(AREA)
    made = json.loads((OUT / "training_dataset.json").read_text())
    return dg.MaterializeResult(metadata={"dataset version": made["version"], "rows": made["rows"]})


@dg.asset_check(asset=results, blocking=True)
def may_be_published() -> dg.AssetCheckResult:
    problems = checker.check(json.loads((OUT / "results.json").read_text()))
    return dg.AssetCheckResult(passed=not problems, metadata={"problems": problems})


@dg.asset(group_name="flood", deps=[results])
def web_page() -> None:
    """The pictures and numbers the web page shows. Made only if the results passed."""
    steps.page(AREA)


defs = dg.Definitions(
    assets=[places, land, flood_maps, matched_cells, results, web_page],
    asset_checks=[may_be_published],
)
