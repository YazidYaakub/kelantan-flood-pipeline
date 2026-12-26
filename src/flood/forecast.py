"""Makes the Forecast of one issue day and saves it for good.

A Forecast is a map for each lead: from 0 to 100, how likely each Cell is to be flooded on that
day. It is written once. A second run on the same day changes nothing, so what was said before
a flood can be compared with what came.
"""

import hashlib
import json
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np

from flood import cells, rain, rain_ahead, raster
from flood.area import Area
from flood.known import KNOWN
from flood.rain_ahead import LEADS
from flood.reached import Places, reached
from flood.season import monsoon_of, span

NO_CHANCE = 255  # radar cannot judge this Cell, or not when it is dry, so nothing can be learned
BATCH = 1_000  # of DuckDB's own chunks: about two million rows


def has_forecast(issue: date) -> bool:
    """Whether every day a Forecast made on this day speaks of is in its Monsoon."""
    first, last = span(monsoon_of(issue))
    return first <= issue <= last - timedelta(max(LEADS))


def make(
    area: Area,
    places: Places,
    water: Path,
    out: Path,
    issue: date,
    model,
    database: str,
    into: str = "forecasts",
) -> dict | None:
    """Returns the record of a new Forecast, or nothing if there is one for this day already."""
    folder = out / into / str(issue)
    if (folder / "record.json").exists():
        return None
    if not rain_ahead.file_of(issue, water).exists():
        raise LookupError(f"there is no forecast rain for {issue}")
    part = folder.with_suffix(".part")
    shutil.rmtree(part, ignore_errors=True)
    grids = _chances(area, places, water, out, issue, model, part)
    record = {
        "issue_day": str(issue),
        "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": {
            "name": model.name,
            "limit": model.limit,
            "trained_until": model.trained_until,
        },
        "last_pass": _text(_last_pass(out, issue)),
        "rain_until": str(_rain_until(issue, water)),
        "rain_forecast": _kind(rain_ahead.file_of(issue, water)),
        "leads": {},
    }
    coming = _rain_coming(rain_ahead.file_of(issue, water))
    for lead, grid in grids.items():
        file = part / f"chance-{lead}.tif"
        raster.write(area, file, grid, NO_CHANCE)
        likely = (grid != NO_CHANCE) & (grid >= round(100 * model.limit))
        day = str(issue + timedelta(lead))
        found = reached(area, likely, places, day, part / f"likely-{lead}", database)
        record["leads"][str(lead)] = {
            "day": day,
            "hectares": float(likely.sum()) / 100,
            "rain_mm": coming[lead],
            "fingerprint": hashlib.sha256(file.read_bytes()).hexdigest(),
            **found,
        }
    (part / "record.json").write_text(json.dumps(record, indent=1) + "\n")
    part.rename(folder)  # in one go, so a crash means "not made"
    return record


def records(out: Path, of: str = "forecasts") -> list[dict]:
    """Every saved Forecast, oldest first."""
    return [json.loads(f.read_text()) for f in sorted((out / of).glob("*/record.json"))]


def _chances(area, places, water, out, issue, model, part) -> dict[int, np.ndarray]:
    table = part / "rows"
    cells.everywhere(area, places, water, out, issue).write.parquet(str(table))
    grids = {n: np.full((area.height, area.width), NO_CHANCE, "uint8") for n in LEADS}
    found = duckdb.connect().execute(
        f"""SELECT lead, "row", col, {", ".join(KNOWN)}
        FROM read_parquet('{table}/*.parquet') WHERE district IS NOT NULL"""
    )
    while len(rows := found.fetch_df_chunk(BATCH)):
        chance = model.chance(rows)
        if not ((chance >= 0) & (chance <= 1)).all():
            raise ValueError(f"{model.name} gave something that is not a chance")
        percent = np.round(100 * chance).astype("uint8")
        for lead, grid in grids.items():
            its = (rows.lead == lead).to_numpy()
            grid[rows["row"][its], rows["col"][its]] = percent[its]
    shutil.rmtree(table)
    return grids


def _last_pass(out: Path, issue: date) -> date | None:
    first = issue + timedelta(min(LEADS))
    return cells.targets([first], cells.whole_passes(out))[0].last


def _rain_until(issue: date, water: Path) -> date | None:
    before = (issue - timedelta(n) for n in range(1, rain.LONGEST + 1))
    return next((d for d in before if any(water.glob(f"{d}.*.parquet"))), None)


def _rain_coming(file: Path) -> dict[int, float]:
    """Millimetres over the whole state, up to and including the day of each lead."""
    found = duckdb.sql(f"SELECT lead, avg(mm) FROM '{file}' GROUP BY 1").fetchall()
    return {lead: round(mm, 1) for lead, mm in found}


def _kind(file: Path) -> str:
    return duckdb.sql(f"SELECT any_value(kind) FROM '{file}'").fetchall()[0][0]


def _text(day: date | None) -> str | None:
    return str(day) if day else None
